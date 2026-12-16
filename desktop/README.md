# Python 桌面版

日常操作、B 机器客户端连接和排错见 [完整使用指南](../docs/USER_GUIDE.md)。源码环境与打包步骤见 [构建说明](../docs/DEVELOPMENT.md)。

界面只有模型端口映射和可选密码。每条映射可独立启动或停止。端口唯一，模型可重复。默认自动模式保留客户端选模，选择具体模型时才固定模型。
模型优先从本机 Codex 配置和缓存读取，后台更新可用模型列表；列表暂不可用时也可直接输入模型 ID。
具体模型端口会覆盖客户端 model；自动模式则原样保留。Claude 官方协议请选择“Claude 原生”，需要已有 Claude API Key。服务监听 0.0.0.0，复制的地址供其他机器使用。

代码全部位于 `codex_api_proxy/desktop/`。使用标准库 Tkinter；Python 运行时已带 Tcl/Tk。

```sh
.venv/bin/python desktop/build.py
```

产物 `dist/Model API Proxy.app` 内置运行时和后端，采用本地 ad-hoc 签名。
保存的偏好只有模型和端口，路径为 `~/Library/Application Support/Model API Proxy/preferences.json`；密码不落盘。
关闭窗口或 Cmd-Q 会结束本应用启动的所有映射，不接管其他进程。

旧 Swift 版本保存在 Git 标签 `gateway-v0.2.0`；当前源代码与构建流程均已移除 Swift。
