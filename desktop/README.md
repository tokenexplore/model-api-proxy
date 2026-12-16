# Tauri 桌面版

采用与 CC Switch 相同的主要桌面技术：Tauri 2、React、TypeScript、Tailwind CSS。图标使用 Lucide，界面不再使用 Python/Tkinter。

每个提供方只有端口、独立密码和启停；模型由 B 机器选择。基本日志展示启动、停止和连接，支持提供方筛选。密码仅在会话内保存。

- `src/`：React 页面、样式与界面测试。
- `src-tauri/`：Rust 桌面外壳、单实例和私有 IPC。
- `../codex_api_proxy/desktop/`：提供方进程管理、凭据复用与基本日志。
- `package_runtime.py`：将 Python 协议引擎与依赖打包为 Tauri 私有资源。
- `build.py`：验证、编译和打包。

```sh
.venv/bin/python desktop/build.py
```

详细开发步骤见 [DEVELOPMENT.md](../docs/DEVELOPMENT.md)，使用方式见 [USER_GUIDE.md](../docs/USER_GUIDE.md)。
