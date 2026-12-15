# 交付验证记录

## 源码恢复

- 11 个模块、3044 行；SHA-256 与安装包 RECORD 一致。
- `python3 scripts/verify_recovery.py --revision recovery-v0.1.6` 通过。
- 原始 11 个源码模块在当前分支也保持逐字节一致；新增能力位于 `codex_api_proxy/gateway/`。

## CLI

- 当前目录 `.venv` 已独立安装项目及依赖。
- `python -m pytest -q`：32 项通过。
- 覆盖模型别名/前缀/默认供应商、参数策略、端点约束、鉴权、凭据隔离、超时和上游错误、原生 JSON/SSE/audio、Anthropic 文本/图像/工具/usage、Codex 工具与流、截断流错误、CLI 退出码。
- `scripts/smoke_gateway.py`：真实子进程启动与 localhost HTTP 往返，通过 check/models/inspect、鉴权、路由、上游响应和退出清理。
- wheel 已构建：`dist/codex_api_proxy-0.2.0-py3-none-any.whl`。

## macOS 桌面版

- 原生 SwiftUI release 构建通过，产物 `dist/Model API Proxy.app`，当前 Apple Silicon 本机版本。
- 原生自检覆盖 CLI 元数据、IPv4/IPv6、凭据遮蔽、空格路径、运行时隔离、并发启动防护、真实 CLI 启动/停止/重启。
- 内置 standalone Python 与依赖；`PYTHONSAFEPATH` 和 `PYTHONNOUSERSITE` 避免从当前源码目录或用户 site 导入。
- `codesign --verify --deep --strict` 通过；本地 ad-hoc 签名，无 Apple 公证。
- `scripts/verify_desktop_bundle.py` 通过：实际加载 app Resources 下的后端，并通过内置 Python 完成同一 HTTP smoke。
- 应用可由 LaunchServices 打开；Computer Use 返回“not approved to use Model API Proxy”，因此没有完成交互式 UI 点击或截图验收。

## 外部验证边界

以上网络测试使用本地模拟上游，无真实供应商请求或费用。真实供应商的模型权限、计费、限流和扩展参数仍需使用用户选择的真实模型联调。
当前能力矩阵见 `ARCHITECTURE.md`；Gemini 原生协议、多段表单、实时音视频等尚未实现。
