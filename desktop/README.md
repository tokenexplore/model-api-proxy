# macOS 桌面版

使用本机 SwiftUI/AppKit 和 Foundation Process，后端复用同一个 Python CLI，无 Node、Electron 或第三方 Swift 依赖。

## 构建与运行

在仓库根目录：

```sh
.venv/bin/python desktop/build.py
open 'dist/Model API Proxy.app'
```

构建脚本编译 release 应用，运行原生自检，将当前 standalone Python 运行时、已安装依赖和网关代码复制到 app，最后进行本地 ad-hoc 签名。
产物默认针对本机构架，当前为 Apple Silicon；没有进行 Developer ID 签名或 Apple 公证。
构建依赖 macOS Command Line Tools 和已安装项目的 `.venv`；应用运行不需要全局 Python 命令。
构建后修改 Python 源码需要重新构建 app，内置后端不会自动使用源码目录。

## 操作

1. “配置与凭据”中编辑 TOML，设定真实模型 ID 和供应商地址。首次启动会把示例复制为仓库中的 `gateway.local.toml`。
2. 供应商凭据可填入会话 SecureField，或在启动应用的环境中提供。输入值不写入配置或偏好文件，退出后清除。
3. 点击“检查配置”，检查本地凭据和端点配置。
4. 点击“启动网关”，将客户端连接到总览中显示的 `/v1` 地址；启动前自动保存编辑。
5. “模型路由”展示配置别名，“运行日志”展示子进程输出；点“停止网关”结束当前应用启动的进程。

停止网关后才能编辑配置和凭据。关闭最后一个窗口或退出应用，会清理受管理网关；不会停止用户已有的 CLI 或原版代理。
应用默认使用构建时的仓库目录保存配置选择偏好，路径为 `.runtime/desktop/preferences.json`；其中没有密钥。
`--config /path/to/gateway.toml` 可在启动时选择其他配置；`MODEL_PROXY_WORKSPACE` 可覆盖工作目录。
`/ready` 只是本地凭据检查，界面的“可用”不表示已请求真实模型。

## 验证

```sh
# desktop/build.py 默认包含原生自检；Python 和真实 HTTP 另行验证
.venv/bin/python -m pytest -q
.venv/bin/python scripts/smoke_gateway.py
codesign --verify --deep --strict 'dist/Model API Proxy.app'
.venv/bin/python scripts/verify_desktop_bundle.py
```

原生 `--self-test` 覆盖 CLI 元数据解码、IPv4/IPv6 地址、参数中空格路径、环境变量注入、凭据遮蔽，以及桌面控制器真实启动/停止/重启 CLI。
该自检不依赖 XCTest，因此仅有 Command Line Tools 的机器也可构建和验证。
Python 集成测试覆盖协议和流行为；本地 HTTP smoke 覆盖真实服务进程。
