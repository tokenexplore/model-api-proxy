# 原生协议、跨协议与实际验收（0.5.1）

## 提供方通路

| 提供方 | 上游凭据 | 模型选择 | 实现方式 |
|---|---|---|---|
| Codex | 本机 Codex 登录或其 OpenAI API Key | B 客户端选择 | Responses HTTP/SSE/WebSocket 原生转发 |
| Claude | 已有 ANTHROPIC_API_KEY 与可选 ANTHROPIC_BASE_URL | B 客户端选择 | Anthropic HTTP/SSE 原生转发 |
| OpenCode | 已有 Console API Key | B 客户端选择 | Console OpenAI / Anthropic 原生端点转发 |

0.5.0 桌面不暴露固定模型，按提供方映射独立端口和密码。旧模型映射会移除模型限制。高级 Python 工厂的 fixed_model 参数仅保留作旧 API 兼容。
Claude 原生凭据从环境或用户 Claude settings.env 读取；不实现 Pro/Max OAuth、钥匙串读取或令牌续期。OpenCode 当前复用 API key，不支持其 Console OAuth 登录。它们不能使用 Codex 登录替代。
OpenCode 客户端可以连接任意兼容提供方；桌面 OpenCode 项专指 Console 上游服务，参考 [官方 API 概览](https://opencode.ai/docs/console/api/)。

## 原生转发的内容

- 未知 JSON 扩展字段不经过字段白名单，不重建 thinking、context_management、compaction、reasoning、tool 或 usage。
- 保留扩展请求头，如 OpenAI-Beta、anthropic-beta、session 和 SDK 标识；本地代理密码被上游凭据替换，不向上游泄露。
- 提供方模式转发压缩请求原始字节与 Content-Encoding；响应原始编码和未知 SSE 事件也保留。
- Codex：responses、responses/compact、responses/input_tokens、response 资源查询/删除及相关子路径、模型目录和 web_search 路由。
- Claude：messages、messages/count_tokens、文件、Skills、模型目录及其子路径；压缩和 thinking 等 Messages 请求字段、签名与缓存 usage 原样透传。
- Responses WebSocket 转发文本、二进制帧、stream_id、previous_response_id 和未知事件，支持本地鉴权和上游 OAuth 401 后一次重试，保留上游握手中的 turn-state、reasoning 和模型元数据。
- HTTP GET/DELETE/PUT/PATCH 资源操作和 multipart 文件上传走原生通路。

Codex 当前压缩链路可在 `/responses` 的 input 中使用 `compaction_trigger`，实测获得压缩输出和 usage。独立 `/responses/compact` 在本机账号返回 404；代理不会将其伪造为成功。

这些表示代理能中继该协议，不保证上游账号开放所有功能。例如上游不支持 input_tokens 时，代理仍会返回真实的上游错误。周额度、账号管理、网页界面等不属于上述 API 功能验收。

参考：[OpenAI WebSocket 协议](https://developers.openai.com/api/docs/guides/websocket-mode)、[Claude thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)、[Claude 压缩](https://platform.claude.com/docs/en/build-with-claude/compaction)、[Claude token 计数](https://platform.claude.com/docs/en/build-with-claude/token-counting)。

## 跨协议通路的边界

Claude→Codex 不等同于 Claude 原生。Claude 签名、原生压缩和精确的 Claude token 计数无法由 GPT 的回答假冒。专属请求会返回 native_upstream_required；兼容通路成功完成时报告 Codex 上游实际 usage，不再用固定 0 作为最终结果。流刚开始的 provisional usage 不能当作最终计数。

需要官方语义时使用同协议上游。即使切换 Base URL，也不会把模型本身的能力变成另一个供应商的能力。

## 验收分层

| 范围 | 当前证据 |
|---|---|
| HTTP 原生协议 | 自动化测试覆盖原始字段、加密 reasoning、压缩、token 响应、签名、usage、未知事件、文件、资源操作、401 重试 |
| WebSocket 协议 | 真实本地 WebSocket 服务验证双向文本/二进制帧、多轮事件、鉴权和关闭清理；真实 Codex CLI 经代理连接官方 WebSocket 的最小生成及高 reasoning 工具往返均通过，并确认实际收到帧 |
| Codex CLI 0.178.0 | 隔离客户端→代理→模拟上游通过；真实账号最小生成、HTTP 高 reasoning 请求与临时文件工具往返通过 |
| Claude Code 2.1.128 | 隔离客户端→原生代理→模拟 Anthropic 上游的一次完整请求通过 |
| OpenCode Console | 模拟上游验证 Responses / Messages / 模型目录的地址、凭据替换和 B 客户端模型保留；没有可用真实凭据，尚未完成官方上游验收 |
| Claude 官方上游 | 当前机器没有可用 ANTHROPIC_API_KEY，尚未完成真实 Claude 账号的端到端验收 |
| 真实客户端长时间编码、自动压缩、复杂多工具链 | 尚未完成逐项真实上游验收，不宣称“全部已与官方等价” |

## 复验命令

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/smoke_codex_client.py
.venv/bin/python scripts/smoke_claude_client.py
```

这两个客户端脚本默认使用模拟上游、临时客户端配置和临时工作目录，不调用真实模型。
可选的真实 Codex 最小生成会使用本机账号与额度：

```sh
.venv/bin/python scripts/smoke_codex_client.py --live
.venv/bin/python scripts/smoke_codex_client.py --live --websocket
.venv/bin/python scripts/smoke_codex_client.py --live --tools
.venv/bin/python scripts/smoke_codex_client.py --live --websocket --tools
```

真实压缩探针同样使用本机账号与额度，但只发送合成对话，不读取个人会话：

```sh
.venv/bin/python scripts/smoke_codex_compaction.py --live
```

真实 Claude 验收还需要可用的原生凭据。不要在聊天、Git 或示例文件中提交密钥。

## 健康检测

/healthz 与 /status 检查模型目录的上游连接和访问权限，不检查生成额度或逐模型能力。真实 Codex 账号已验证健康成功；Claude / OpenCode 失败路径和目录协议使用模拟上游验证，不能视为其真实账号验收。
