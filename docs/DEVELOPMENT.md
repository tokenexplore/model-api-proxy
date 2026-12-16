# 源码运行与 macOS 构建

日常使用不需要执行这些命令；桌面操作请看[使用指南](USER_GUIDE.md)。

## 准备环境

在具有桌面会话的 macOS 上使用 uv 管理独立 Python。当前打包流程已验证的是 Python 3.14.5 / Tcl/Tk 9；并非所有系统或 Homebrew Python 都附带 Tk。

```sh
git clone git@github.com:tokenexplore/model-api-proxy.git
cd model-api-proxy
uv python install 3.14.5
uv venv --python 3.14.5 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -c 'import tkinter; print(tkinter.TkVersion)'
```

uv 需要预先安装。上面的安装步骤需要联网；有缓存时可自行使用 uv 的 offline 选项。项目使用 Python >=3.11，但当前桌面打包脚本针对上述独立 Python/Tk 布局。

## 开发运行

```sh
.venv/bin/python -m codex_api_proxy.desktop.app
```

窗口自动读取运行账户的 Codex 登录和模型列表，使用该账户的偏好目录。程序启动映射后绑定所有 IPv4 接口；开发时使用空闲端口。

## 验证

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m codex_api_proxy.desktop.app --self-test
.venv/bin/python scripts/smoke_gateway.py
python3 scripts/verify_recovery.py
```

pytest 包含 localhost 监听测试。窗口自检使用临时偏好和模拟模型名，不请求真实模型生成；需要 macOS 图形会话。
smoke 使用临时模拟上游，不需要真实 API key。恢复校验确认原始 11 个模块保持原样。真实客户端、可选真实账号和压缩探针见 [COMPATIBILITY.md](COMPATIBILITY.md)。

## 构建与验证安装包

```sh
.venv/bin/python desktop/build.py
.venv/bin/python scripts/verify_desktop_bundle.py
```

输出 `dist/Model API Proxy.app`，内置 Python、Tcl/Tk、后端和运行依赖。脚本会重新生成 dist 中的同名应用，并运行窗口自检与签名检查。
不需要 Swift/Xcode 编译；使用 macOS 自带的 codesign 做本地 ad-hoc 签名，没有 Developer ID 公证。产物架构跟随构建机器。
`--skip-tests` 只适合明确单独执行测试的构建场景，不代表应用已验证。

确认旧应用已退出后，可以安装或更新：

```sh
ditto 'dist/Model API Proxy.app' '/Applications/Model API Proxy.app'
codesign --verify --deep --strict '/Applications/Model API Proxy.app'
```

应用内部包含构建时的代码副本。修改源码后须重新构建并更新应用，已安装版本不会自动跟随源码变化。dist、.venv、运行日志和本地配置不提交到 Git。

## 代码入口

| 文件 | 作用 |
|---|---|
| `codex_api_proxy/desktop/app.py` | 窗口和映射操作 |
| `codex_api_proxy/desktop/controller.py` | 端口占用检查、继承监听 socket、服务启停 |
| `codex_api_proxy/desktop/server.py` | 自动/固定模型与原生供应商入口 |
| `codex_api_proxy/desktop/bindings.py` | 重复端口检查、模型发现和本机地址 |
| `codex_api_proxy/gateway/` | 协议适配、请求路由和 HTTP 转发 |
| `desktop/build.py` | .app 打包 |

架构见 [ARCHITECTURE.md](ARCHITECTURE.md)，原包恢复依据见 [RECOVERY.md](RECOVERY.md)。
