# 通用模型中转架构

## 目标与约束

桌面端选择自动或固定模型及监听端口；高级 CLI 可按 `model` 路由供应商。供应商差异由适配器处理。
“任意模型”指可以配置任意上游模型 ID，不内置型号白名单；模型实际存在、账号权限和协议能力仍由上游决定。
协议能力必须显式声明，不能靠替换 URL 就宣称跨协议兼容。

## 分层

```mermaid
flowchart LR
    Client[调用方] --> API[HTTP / WebSocket 入口与本地鉴权]
    API --> Native[默认供应商原生通路]
    Native --> Transport
    Native --> WS[双向 WebSocket]
    API --> Router[ModelRouter]
    Config[TOML 配置] --> Router
    Router --> Route[模型别名 / provider/model / 默认供应商]
    Route --> Policy[参数默认值 / 删除 / 强制覆盖 / 端点约束]
    Policy --> Registry[AdapterRegistry]
    Registry --> OpenAI[OpenAI 兼容透传]
    Registry --> Anthropic[Anthropic 原生与 Chat 转换]
    Registry --> Codex[复用恢复的 Codex 服务]
    OpenAI --> Transport[共享 httpx 连接与流释放]
    Anthropic --> Transport
    Codex --> Legacy[原有认证、刷新与 Responses 转换]
```

1. **配置层**：供应商定义协议、base URL、凭据环境变量、允许端点与静态头；模型路由定义别名、上游模型 ID、参数策略。
2. **路由层**：精确别名优先，然后显式 `provider/model`，最后可选默认供应商。显式前缀拼错直接失败，不回落到其他供应商。
3. **协议适配层**：统一 `handle(endpoint, payload, request)`，原生协议保持工具、多模态和扩展字段；跨协议只实现可验证的映射。
4. **传输层**：复用连接，逐块传流，保留上游错误状态，移除逐跳头，区分超时与连接失败，不自动重试生成请求以避免重复计费。
5. **运行层**：独立 `model-api-proxy` 命令，原 `codex-api-proxy` 命令继续可用；支持配置验证、健康、就绪和模型目录。

## 参数策略

模型 `defaults` 仅补缺省参数，`drop_params` 移除不兼容参数，`overrides` 最后强制覆盖。
`model` 始终由路由决定，策略不得覆盖；`stream` 由调用方决定，策略不得暗改流模式。
模型级端点约束可以比供应商更窄，不能扩大供应商能力。

## 能力矩阵（0.4.0）

| 适配器 | Chat Completions | Responses | Messages | 其他 |
|---|---|---|---|---|
| openai | 原生透传 | 原生 HTTP/SSE/WebSocket | 不支持 | files、uploads、batches、vector_stores、音频、图像、模型与资源子路径 |
| anthropic | 转 Messages，含工具和图像、流与非流 | 不支持 | 原生透传 | count_tokens、thinking/压缩字段、签名、usage、文件、Skills、模型 |
| codex | Chat ↔ Responses 转换 | 原生 HTTP/SSE/WebSocket | 基础兼容转换；专属能力拒绝 | 原模型发现和认证刷新、压缩触发项、usage、原生资源子路径 |

原生自动模式将请求、响应与未知事件视为不透明字节，避免用字段白名单损失新能力；本地鉴权替换为供应商凭据。模型路由和固定模式仍按需解析 JSON 应用策略。上游开放哪些端点由其协议与账号决定，代理保留真实错误。

Gemini、DeepSeek、Qwen、Ollama 等可在具备 OpenAI 兼容服务时配置 `openai` 适配器；尚未逐家验证。Gemini 原生协议、双向实时音视频和通用 Responses ↔ Chat 转换仍需独立适配器。原生 Claude 需要其自己的凭据；Codex 登录不能提供 Claude 签名或精确 token 语义。验收边界见 [COMPATIBILITY.md](COMPATIBILITY.md)。

## 扩展约定

新增供应商优先复用 `openai` 或 `anthropic`；协议确有差异再注册新适配器。
适配器负责请求映射、响应映射、流事件、错误语义及凭据，路由器不增加供应商分支。
新增能力须覆盖对应模拟上游的流/非流、工具/多模态与错误路径，再按真实凭据进行联调。

## macOS 客户端

桌面版使用 Python/Tkinter。每条映射只有模型、端口和启动/停止，密码对所有映射共用且只保存在会话中。
模型名称从本机 Codex 配置、缓存和后台模型发现自动填充。桌面无需 TOML 配置。
每个监听端口运行一个受管理代理。新映射默认自动模式，保留客户端模型；固定映射在路由前覆盖 model。Claude 原生选项读取现有环境或 Claude settings.env 的 API Key，没有凭据时启动前提示。
监听 0.0.0.0 供其他机器连接；根地址和 /v1 均可用。固定端口的模型目录只展示绑定模型，自动模式提供上游目录。
应用内端口唯一、模型可重复；操作系统监听 socket 在父进程中预留并继承给服务，避免检查与启动之间的抢占。
macOS 额外检查 loopback 特定地址监听，防止 wildcard 地址绑定掩盖已有服务。
退出时只清理自己启动的映射进程。保存偏好只包含模型与端口。
