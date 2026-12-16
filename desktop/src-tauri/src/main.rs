use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::Manager;

struct Backend {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
}

impl Backend {
    fn start(runtime: &Path) -> Result<Self, String> {
        let bundled = runtime.join("python/bin/python3").exists();
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let python = if bundled { runtime.join("python/bin/python3") } else { root.join(".venv/bin/python") };
        let backend = if bundled { runtime.join("backend") } else { root };
        let mut command = Command::new(python);
        command.args(["-u", "-m", "codex_api_proxy.desktop.bridge"])
            .env("PYTHONPATH", backend).env("PYTHONNOUSERSITE", "1")
            .env("PYTHONSAFEPATH", "1").env("PYTHONDONTWRITEBYTECODE", "1")
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        if bundled { command.env("PYTHONHOME", runtime.join("python")); }
        else { command.env_remove("PYTHONHOME"); }
        let mut child = command.spawn().map_err(|_| "无法启动内置代理，请重新安装应用".to_string())?;
        let input = child.stdin.take().ok_or("无法连接代理输入")?;
        let output = BufReader::new(child.stdout.take().ok_or("无法连接代理输出")?);
        Ok(Self { child, input, output })
    }

    fn call(&mut self, action: &str, payload: Value) -> Result<Value, String> {
        let request = json!({"action": action, "payload": payload});
        writeln!(self.input, "{}", request).and_then(|_| self.input.flush()).map_err(|_| "代理管理进程已退出，请重新打开应用".to_string())?;
        let mut line = String::new();
        self.output.read_line(&mut line).map_err(|_| "无法读取代理状态".to_string())?;
        let response: Value = serde_json::from_str(&line).map_err(|_| "代理管理进程不可用，请重新打开应用".to_string())?;
        if response["ok"] == true { Ok(response["result"].clone()) }
        else { Err(response["error"].as_str().unwrap_or("操作失败").to_string()) }
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        let _ = writeln!(self.input, "{}", json!({"action":"shutdown"}));
        let _ = self.input.flush();
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) { return; }
            std::thread::sleep(Duration::from_millis(40));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[derive(Clone, Default)]
struct BackendState(Arc<Mutex<Option<Backend>>>);

#[tauri::command]
async fn desktop_call(action: String, payload: Value, app: tauri::AppHandle, state: tauri::State<'_, BackendState>) -> Result<Value, String> {
    let runtime = app.path().resource_dir().map_err(|_| "无法找到应用资源".to_string())?.join("runtime");
    let shared = state.0.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let mut guard = shared.lock().map_err(|_| "代理管理器不可用".to_string())?;
        if guard.is_none() { *guard = Some(Backend::start(&runtime)?); }
        guard.as_mut().unwrap().call(&action, payload)
    }).await.map_err(|_| "操作未能完成".to_string())?
}

fn main() {
    if std::env::args().any(|arg| arg == "--backend-self-test") {
        let isolated = std::env::temp_dir().join(format!("model-proxy-self-test-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        std::fs::create_dir_all(&isolated).expect("isolated test directory");
        std::env::set_var("MODEL_PROXY_DESKTOP_PREFERENCES", isolated.join("providers.json"));
        std::env::set_var("MODEL_PROXY_DESKTOP_LOG_DIRECTORY", isolated.join("logs"));
        let executable = std::env::current_exe().expect("executable path");
        let runtime = executable.parent().unwrap().join("../Resources/runtime");
        let mut backend = Backend::start(&runtime).expect("bundled Python bridge startup");
        let state = backend.call("snapshot", json!({})).expect("private IPC round trip");
        assert_eq!(state["providers"].as_array().unwrap().len(), 3);
        assert!(state["providers"].as_array().unwrap().iter().all(|row| row.get("model").is_none()));
        backend.call("logs", json!({})).expect("operational log IPC");
        drop(backend);
        std::fs::remove_dir_all(isolated).expect("self-test cleanup");
        println!("Tauri backend self-test passed: bundled runtime, provider-only state, private IPC and logs");
        return;
    }
    let state = BackendState::default();
    let shutdown_state = state.clone();
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") { let _ = window.show(); let _ = window.set_focus(); }
        }))
        .manage(state)
        .invoke_handler(tauri::generate_handler![desktop_call])
        .on_window_event(|window, event| {
            if matches!(event, tauri::WindowEvent::CloseRequested { .. }) { window.app_handle().exit(0); }
        })
        .build(tauri::generate_context!()).expect("Could not start Model API Proxy");
    app.run(move |_app, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            if let Ok(mut guard) = shutdown_state.0.lock() { drop(guard.take()); }
        }
    });
}
