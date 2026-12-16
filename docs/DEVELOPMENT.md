# 开发、构建与安装（0.5.2）

桌面采用 Tauri 2 + React 18 + TypeScript + Tailwind CSS，与 CC Switch 的主要桌面技术相同。Rust 管理内置 Python 协议引擎，管理命令通过私有 stdin/stdout 管道传递，不开放管理 HTTP 端口。

## 环境

需要 macOS 13+、Command Line Tools、Node/npm、Rust/Cargo 和项目 Python 环境。当前构建验证使用独立 Python 3.14.5；无需安装完整 Xcode。

```sh
uv python install 3.14.5
uv venv --python 3.14.5 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
cd desktop
npm ci
```

Rust 的准备方式见 [Tauri 官方前置要求](https://v2.tauri.app/start/prerequisites/)。首次构建会下载并编译 Rust 依赖，后续使用缓存。

## 开发

从项目根目录准备内置资源，然后启动 Tauri：

```sh
.venv/bin/python desktop/build.py --prepare-only
cd desktop
npm run desktop
```

Cargo 需要在 PATH 中；用 rustup 安装时通常位于 `~/.cargo/bin`。正式构建脚本会将这个目录加入子进程 PATH，不修改 shell 配置。
开发桌面复用当前用户的凭据与端口偏好，不自动启动代理。

只查看界面时可运行显式预览：

```sh
cd desktop
VITE_DESKTOP_PREVIEW=1 npm run dev
```

打开输出的 localhost 地址。预览带有明显标识，使用开发数据，不连接真实上游；生产构建不启用这个模式。

## 测试

从项目根目录：

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/verify_recovery.py
npm --prefix desktop test
npm --prefix desktop run build
```

Python 测试包括实际监听端口、不同提供方的密码隔离、上游健康检测与缓存、管理管道 EOF 后清理、模型原样转发与日志隐私。前端测试包括提供方控件、密码隔离、端口冲突、失败重试和日志筛选。

可选浏览器验收需要本机 Chrome 与 Playwright。先启动上述显式预览，再执行：

```sh
uv pip install --python .venv/bin/python -e '.[ui-test]'
.venv/bin/python scripts/smoke_desktop_ui.py
```

该脚本验证页面操作，截图保存到忽略的 `.runtime/`。它只接受带预览标识的页面，不启动真实服务。真实客户端协议脚本和账号测试见 [COMPATIBILITY.md](COMPATIBILITY.md)。

## 构建

```sh
.venv/bin/python desktop/build.py
```

脚本准备内置运行时、执行 Python/前端测试、TypeScript 构建、Tauri release 编译、打包、ad-hoc 签名和 bundle 检查。输出：

`dist/Model API Proxy.app`

`--skip-tests` 只跳过已单独运行的 Python/前端测试；仍执行类型检查、构建和 bundle 检查。`--prepare-only` 仅准备开发资源。
安装包包含运行依赖，不要求使用者安装 Python/Node/Rust。Tauri 使用 macOS WebKit，未做 Developer ID 公证；产物架构随构建机器。

## 安装与验证

确认旧应用已退出。更新时替换整个应用包，避免旧 Tk 启动器和资源残留；可以先将旧包移动到备份目录，再复制新包。

```sh
ditto 'dist/Model API Proxy.app' '/Applications/Model API Proxy.app'
codesign --verify --deep --strict '/Applications/Model API Proxy.app'
.venv/bin/python scripts/verify_desktop_bundle.py
```

bundle 检查覆盖版本、源码副本一致性、原生 Rust→内置 Python 的实际 IPC、自带运行时 HTTP smoke 和签名。`model-api-proxy-desktop` 或 `python -m codex_api_proxy.desktop.app` 现在都打开 Tauri 应用，不再打开 Tk 窗口。

## 代码入口

| 路径 | 作用 |
|---|---|
| desktop/src/App.tsx | 提供方控件、端口、独立密码、日志 |
| desktop/src-tauri/src/main.rs | 原生外壳、单实例、IPC 与退出清理 |
| codex_api_proxy/desktop/manager.py | 提供方状态、端口偏好、独立管理 |
| codex_api_proxy/desktop/controller.py | 预留监听 socket 和代理子进程 |
| codex_api_proxy/desktop/events.py | 200 条活动历史与连接中间件 |
| codex_api_proxy/desktop/providers.py | 提供方目录与已有凭据复用 |
| codex_api_proxy/gateway/ | 原生协议转发、认证刷新、流与 WebSocket |

构建产物、依赖缓存、运行日志、个人配置与密钥均不提交。原版恢复内容仍按 SHA-256 单独校验。
