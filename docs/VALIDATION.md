# 交付验证记录（0.4.0）

- 原始 11 个模块、3044 行由 `scripts/verify_recovery.py` 校验，保持恢复版本的 SHA-256。
- Python 测试 62 项：涵盖原网关、端口冲突、自动/固定模型、原生 HTTP/SSE/WebSocket、压缩字节、扩展字段、401 刷新、usage、签名、文件和资源子路径。
- Codex CLI 0.178.0：隔离客户端经本地代理与模拟上游完成一次请求；经真实 Codex 账号上游的最小生成也已通过；HTTP 高 reasoning 请求和读取临时随机文件的工具往返通过。
- Codex 真实压缩：合成对话经 `/responses` 发送 `compaction_trigger`，收到压缩事件、compaction 输出与真实 usage。独立 `/responses/compact` 在本机账号返回 404，代理保留该错误。
- Claude Code 2.1.128：隔离客户端经 Claude 原生代理与模拟 Anthropic 上游完成一次请求。当前没有原生 Claude 凭据，尚未完成真实 Claude 上游验收。
- WebSocket 使用真实本地上游服务验证双向文本/二进制帧、未知事件、多轮消息和关闭清理；真实 Codex CLI 经代理连接官方 WebSocket 并收到响应帧、最终回答的最小请求，以及高 reasoning 工具往返均已通过；握手元数据有回归测试。
- 桌面自检覆盖自动/Claude 原生选项、映射启停、冲突提示、密码、偏好保存和退出清理。同模型不同端口允许；重复端口拒绝。
- .app 内置 Python/Tcl/Tk 与 websockets，构建不使用 Swift；构建脚本验证本地 ad-hoc 签名和窗口自检，bundle 验证脚本检查源码一致性与内置运行时 localhost HTTP smoke。

真实生成和压缩探针使用本机 Codex 账号与额度。其他协议测试使用模拟上游；没有宣称真实长会话、自动压缩与所有工具工作流已经逐项完成官方验收。复验命令和能力边界见 [COMPATIBILITY.md](COMPATIBILITY.md)。
