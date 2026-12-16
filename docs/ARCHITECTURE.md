# 通用模型中转架构

## 目标与约束

桌面端只选择提供方与监听端口；高级 CLI 可按 `model` 路由供应商。供应商差异由适配器处理。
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

## 能力矩阵（0.5.0）

| 适配器 | Chat Completions | Responses | Messages | 其他 |
|---|---|---|---|---|
| openai | 原生透传 | 原生 HTTP/SSE/WebSocket | 不支持 | files、uploads、batches、vector_stores、音频、图像、模型与资源子路径 |
| anthropic | 转 Messages，含工具和图像、流与非流 | 不支持 | 原生透传 | count_tokens、thinking/压缩字段、签名、usage、文件、Skills、模型 |
| codex | Chat ↔ Responses 转换 | 原生 HTTP/SSE/WebSocket | 基础兼容转换；专属能力拒绝 | 原模型发现和认证刷新、压缩触发项、usage、原生资源子路径 |

原生提供方模式将请求、响应与未知事件视为不透明字节，避免用字段白名单损失新能力；本地鉴权替换为供应商凭据。模型路由和固定模式仍按需解析 JSON 应用策略。上游开放哪些端点由其协议与账号决定，代理保留真实错误。

Gemini、DeepSeek、Qwen、Ollama 等可在具备 OpenAI 兼容服务时配置 `openai` 适配器；尚未逐家验证。Gemini 原生协议、双向实时音视频和通用 Responses ↔ Chat 转换仍需独立适配器。原生 Claude 需要其自己的凭据；Codex 登录不能提供 Claude 签名或精确 token 语义。验收边界见 [COMPATIBILITY.md](COMPATIBILITY.md)。

## 扩展约定

新增供应商优先复用 `openai` 或 `anthropic`；协议确有差异再注册新适配器。
适配器负责请求映射、响应映射、流事件、错误语义及凭据，路由器不增加供应商分支。
新增能力须覆盖对应模拟上游的流/非流、工具/多模态与错误路径，再按真实凭据进行联调。

## macOS 客户端（0.5.0）

桌面采用 Tauri 2 + React + TypeScript + Tailwind CSS。前端只展示提供方、端口、独立密码和启停，不发现、不选择或覆盖模型。
Rust 通过私有 JSON lines 管道管理 Python ProviderManager，不开放控制面 HTTP 端口。密码经私有管道传入，再经环境传给对应代理进程，不进入命令行或偏好文件。

ProviderManager 为 Codex、Claude、OpenCode Console 各管理一个独立 ProxyController。每个端口使用本提供方凭据与本地密码，同一端口内保留 B 客户端的模型选择。
旧偏好按提供方保留第一条端口，模型限制移除；新偏好仅保存提供方和端口。

监听 0.0.0.0 供其他机器连接；根地址和 /v1 均可用。端口必须唯一。操作系统监听 socket 在父进程中预留并继承给服务，避免检查与启动之间的抢占；macOS 额外检查 loopback 特定地址监听。
应用退出或私有管道 EOF 时清理自己启动的代理。原生单实例处理避免同时运行多个窗口管理同一配置。

EventLog 将应用生命周期与各提供方连接记录合并为同一份近期活动。只保存时间、事件、来源 IP、协议、端点类别和状态；不读取请求体，不存储查询、头、密码、提示词或回答。所有进程在文件锁下原子写入 activity.jsonl，只保留最新 200 条，不再保存额外轮转历史。

OpenCode 项指 Console 上游服务，不等于 OpenCode 客户端。OpenCodeAdapter 根据原生请求端点选择对应 Console 推理地址；不在 A 机器选择模型。API key 来自现有环境或 OpenCode API 凭据，当前没有 Console OAuth 适配。

## 提供方健康检查（0.5.1）

每个监听端口的 /healthz、/status 及 /v1 别名都经本地密码鉴权。ProviderHealth 访问本提供方的模型目录，约 6 秒总超时，60 秒缓存与并发合并，不进行模型生成。健康与进程存活分开；/health 仍只用于本地监听就绪。
桌面通过后台线程访问自己拥有的监听端口，结果按启停代次匹配，防止旧检查覆盖重启后的状态；轮询不占用管理 IPC，不写连接日志。复制地址由提供方协议决定，检测地址始终基于根地址。
