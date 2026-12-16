# Model API Proxy

Python 编写的极简 macOS 模型端口代理。

**第一次使用请看 [完整使用指南](docs/USER_GUIDE.md)**，其中包含 A 机器启动、B 机器连接、Codex / Claude Code 示例和常见问题。

## 使用

1. 打开“应用程序”中的 **Model API Proxy**。
2. 每行选择“自动（客户端选择模型）”或指定模型，填写端口后点击“启动”。Claude 官方协议选择“Claude 原生（客户端选择模型）”。
3. 在其他机器的 Codex、Claude 或 API 客户端中使用该行复制的地址。

可选设置一个所有端口共用的密码。Codex 模式自动读取本机登录；Claude 原生模式读取已有 ANTHROPIC_API_KEY（环境变量或 ~/.claude/settings.json 的 env 字段）。没有 Claude 凭据时会明确提示，Codex 登录不能替代 Claude 凭据。无需编辑代理配置文件。
应用会记住模型与端口，密码只保存在本次会话内。

**端口不能重复，模型可以重复。** 自动模式保留客户端的模型选择和原生请求；选择具体模型时才固定该端口的模型。原有固定映射会保留，不自动改变。
应用内重复端口会即时提示；其他程序占用的端口会阻止启动。每条映射可单独停止，退出应用会停止全部映射。

服务监听本机所有 IPv4 接口，其他机器通过本机 IP 和对应端口访问。支持根地址和 `/v1` 地址的 Chat Completions、Responses、Messages 请求。
原生 Codex / Claude 通路保留未知扩展字段、请求头、流事件和上游 usage，支持压缩接口、token 计数接口及资源操作；Responses 另支持 WebSocket。实际能力受上游接口和账号权限约束。详见 [协议兼容性与验收范围](docs/COMPATIBILITY.md)。

## 文档入口

- [日常使用与客户端连接](docs/USER_GUIDE.md)
- [源码运行、构建与安装](docs/DEVELOPMENT.md)
- [高级 CLI 与供应商接入](docs/ADVANCED.md)
- [架构说明](docs/ARCHITECTURE.md) · [验证记录](docs/VALIDATION.md) · [源码恢复](docs/RECOVERY.md)

## 源码与构建

桌面代码位于 `codex_api_proxy/desktop/`，全部使用 Python：`app.py` 是窗口、`controller.py` 管理服务进程、`server.py` 创建自动或固定模型的原生代理、`bindings.py` 检测端口冲突。

```sh
.venv/bin/python -m codex_api_proxy.desktop.app
.venv/bin/python desktop/build.py
.venv/bin/python -m pytest -q
.venv/bin/python scripts/verify_desktop_bundle.py
```

构建后的 `dist/Model API Proxy.app` 内置 Python 和 Tcl/Tk，不需要 Swift、Xcode 或额外安装运行环境。
原版源码恢复记录见 [恢复报告](docs/RECOVERY.md)，高级 CLI 见 [高级用法](docs/ADVANCED.md)。
