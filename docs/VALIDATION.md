# 交付验证记录（0.3.1）

- 原始 11 个模块、3044 行保持与 recovery-v0.1.6 的 SHA-256 一致。
- Python 测试：44 项，包含原有网关测试和模型端口绑定测试；0.3.1 新增 Anthropic 风格 x-api-key 查询模型目录的回归用例。
- 固定模型覆盖客户端 model，省略 model 可用；覆盖 Chat Completions、Codex Responses 和 Anthropic Messages 路由。
- 实际启动两个端口，验证模型目录各自绑定、独立停止和重复监听拦截。
- 验证应用内端口重复、外部 loopback 端口占用、停止后立即重启；同模型不同端口允许。
- Python/Tk 窗口自检通过：冲突提示、启动按钮状态、密码、偏好保存和退出清理。
- .app 内置 Python/Tcl/Tk，构建不使用 Swift；本地 ad-hoc 签名验证通过。
- 已用内置运行时完成真实 localhost HTTP smoke，确认从 .app 内加载后端。

模型生成测试使用模拟上游，未产生真实模型调用费用；没有声称完成真实 Codex 或 Claude 客户端全流程联调。
