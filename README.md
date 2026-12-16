# Model API Proxy

极简 macOS 提供方代理，使用 Tauri 2 + React + TypeScript + Tailwind CSS。

1. 在 A 机器打开 **Model API Proxy**。
2. 为 Codex、Claude 或 OpenCode 填写端口，可选设置各自独立的密码，然后启动。
3. 在 B 机器的客户端或 CC Switch 中使用对应地址和密码，自行选择模型。

桌面不选择、不固定模型。每个提供方独立启停；端口不能重复。密码只在本次应用会话中保留，不写入偏好文件。服务监听所有 IPv4 接口，支持局域网直接连接。

Codex 复用本机登录；Claude 复用已有 `ANTHROPIC_API_KEY`；OpenCode 项代理 **OpenCode Console 模型服务**，使用已有 Console API Key。OpenCode 客户端本身也能连接 Codex / Claude 端口。缺少上游凭据时会显示提示。

复制按钮直接返回可用于客户端的 Base URL：Codex 带 `/v1`，Claude 使用根地址；按钮统一显示“复制地址”。每个端口还提供 `/healthz` / `/status` 检查真实上游目录访问，支持独立密码和 60 秒缓存。

运行日志包含启动、停止、连接来源、协议和状态，不记录提示词、回答、查询参数或密钥。界面支持按提供方筛选，保留最新 200 条，每页 20 条，超出后自动清理。

- [使用指南与 B 机器连接](docs/USER_GUIDE.md)
- [开发、构建与安装](docs/DEVELOPMENT.md)
- [原生协议能力与实际验收](docs/COMPATIBILITY.md)
- [高级 CLI](docs/ADVANCED.md) · [架构](docs/ARCHITECTURE.md) · [恢复报告](docs/RECOVERY.md)

原生 HTTP/SSE/WebSocket 转发继续使用已验证的 Python 协议引擎，由 Rust 通过私有管道管理。安装包内置运行时，用户不需要安装 Python、Node 或 Rust。原版恢复的 11 个模块保持不变。

```sh
.venv/bin/python desktop/build.py
```

产物为 `dist/Model API Proxy.app`。旧 Python/Tk 桌面版可从 Git 标签 `gateway-v0.4.0` 查看。
