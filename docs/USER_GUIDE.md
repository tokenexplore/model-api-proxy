# 使用指南（0.5.2）

运行代理的 Mac 称为 **A 机器**，使用 Codex、Claude Code、OpenCode 等客户端的电脑称为 **B 机器**，也可以同机使用。

## A 机器：只开启提供方

打开 `/Applications/Model API Proxy.app`。界面显示 Codex、Claude、OpenCode 三项，每项独立设置：

| 设置 | 作用 |
|---|---|
| 端口 | B 机器通过这个端口连接该提供方，默认 8766 / 8767 / 8768 |
| 独立密码 | 可选；只对当前提供方生效，其他提供方可设置不同密码 |
| 启停开关 | 只控制当前提供方 |
| 复制地址 | 直接复制对应客户端的 Base URL；Codex 带 /v1，Claude 使用根地址 |
| 检测地址 | 立即检测当前提供方上游，执行时显示“检测中” |

**A 机器不选择模型。** 同一提供方端口可以处理不同模型，B 机器自行选择账号支持的模型。

端口不能重复；其他程序占用端口时会阻止启动。修改端口或密码前先停止对应提供方，不必停止其他服务。
端口偏好自动保存；密码只保存在本次应用会话中，退出后需要重新填写。留空表示不验证代理密码。
关闭窗口或 Cmd-Q 会停止本应用启动的所有代理，不接管其他程序的进程。

### 上游凭据

应用复用 A 机器已有的凭据，不要求填写模型、路由或代理 TOML。

| 提供方 | 当前读取来源 |
|---|---|
| Codex | `~/.codex/auth.json`；设置了 CODEX_HOME 则使用该目录。支持原包的登录与刷新流程 |
| Claude | 进程环境的 ANTHROPIC_API_KEY，或 `~/.claude/settings.json` 的 env 字段；可选 ANTHROPIC_BASE_URL |
| OpenCode | OPENCODE_API_KEY / OPENCODE_ZEN_API_KEY，或 `~/.local/share/opencode/auth.json` 中 opencode 的 API key 类型凭据；可选 OPENCODE_BASE_URL |

Claude 当前不读取 Pro/Max OAuth 或钥匙串；OpenCode 当前读取 API key，不读取 Console OAuth 会话。没有对应凭据时会提示，Codex 登录不能替代另外两家的凭据。
从 Finder 打开的应用通常不会继承终端里临时 export 的变量；已有设置文件会自动读取。环境变量方式需要从继承了这些变量的进程启动应用。

**“OpenCode”项指 OpenCode Console 模型服务。** OpenCode 客户端本身也可以连接其他提供方，因此 B 机器用 OpenCode 不代表 A 机器必须开启 OpenCode 项。服务的官方说明见 [OpenCode Console API](https://opencode.ai/docs/console/api/)。

### 从旧版本升级

旧模型映射按提供方迁移，保留各提供方第一条映射的端口，移除模型限制。新偏好保存在：

`~/Library/Application Support/Model API Proxy/providers.json`

旧 `preferences.json` 保留。上游凭据不被重写，旧密码本来就不落盘。

## B 机器：健康检查与最终地址

默认端口对应以下配置；实际以应用显示与复制的地址为准：

| 提供方 / 使用客户端 | 可直接填写的 Base URL | 健康检查 |
|---|---|---|
| Codex / CC Switch 的 Codex 项 | `http://A机器IP:8766/v1` | `http://A机器IP:8766/healthz` |
| Claude / CC Switch 的 Claude 项 | `http://A机器IP:8767` | `http://A机器IP:8767/healthz` |
| OpenCode Console / OpenAI、Responses 或 OpenCode 客户端 | `http://A机器IP:8768/v1` | `http://A机器IP:8768/healthz` |
| OpenCode Console / Claude Code | `http://A机器IP:8768` | 同上 |

每项的 API Key 都填写 **A 上该提供方的独立密码**。未设置密码但客户端强制要求时填 `unused`。模型在 B 机器选择。
按钮已经按这些规则复制，无需再手工追加 /v1。所有提供方按钮统一为“复制地址”；OpenCode 使用默认 /v1 地址。

### 三种检查的区别

- `/health`：只检查本地代理进程；不检查上游。启动检测使用此接口。
- `/ready`：只检查本地凭据是否存在；不验证网络或凭据有效性。
- **`/healthz` 或 `/status`**：实际请求该提供方的模型目录，验证连接和目录访问，不生成模型回答。

`/v1/healthz`、`/v1/status` 也可使用。健康接口与当前提供方使用同一端口和密码，支持 Authorization Bearer 或 x-api-key，不接受 URL 中的密码。

```sh
curl --connect-timeout 3 --max-time 10   http://192.168.1.10:8766/healthz   -H 'Authorization: Bearer codex-proxy-password'
```

成功返回 HTTP 200，例如：

```json
{
  "ok": true,
  "provider": "codex",
  "proxy": "running",
  "status": "healthy",
  "upstream_reachable": true,
  "upstream_status": 200,
  "check": "upstream_models",
  "cached": false,
  "cache_ttl_seconds": 60
}
```

结果还包含 checked_at、latency_ms 和简短 message。失败返回 HTTP 503：credentials_missing、auth_error、timeout、unreachable、rate_limited、upstream_error 或 invalid_response。`upstream_reachable: true` 只表示收到上游 HTTP 响应，不代表鉴权成功；请以 **HTTP 200 且 ok=true** 判断健康。
本地密码错误返回 401，且不会探测上游。检查总超时约 6 秒，结果缓存 60 秒，并发轮询只触发一次检查；建议每 60 秒轮询。

桌面对已启动的提供方每约 60 秒后台检测一次，结果显示在该行下方，检测不会阻塞启停。健康轮询不会写成连接日志，以免刷屏。
检查证明模型目录可访问，不保证每个模型、额度和生成权限都可用。

同机可使用 127.0.0.1；B 机器的 127.0.0.1 指向 B 自己。B 能直接访问 A 时无需 SSH 转发；无法访问时检查网络、防火墙和 A 是否休眠。

## CC Switch / Codex

在 B 机器的 CC Switch 中添加 Codex 自定义供应商：

| 项目 | 示例 |
|---|---|
| Base URL | `http://192.168.1.10:8766/v1` |
| API Key | A 的 **Codex 项独立密码**，未设密码填 unused |
| 接口格式 | Responses |
| 模型 | 在 B 机器选择账号支持的模型，不由 A 绑定 |

重新启动或新建 Codex 会话。切换同一提供方内的模型无需改端口。

也可以只对一次终端会话设置：

```sh
export MODEL_PROXY_PASSWORD='codex-proxy-password'
codex \
  -c 'model_provider="provider_proxy"' \
  -c 'model_providers.provider_proxy={name="Model API Proxy",base_url="http://192.168.1.10:8766/v1",env_key="MODEL_PROXY_PASSWORD",wire_api="responses",supports_websockets=true}' \
  --model 'your-chosen-model'
```

未设置代理密码时使用 `unused` 占位。持久配置见 [Codex 示例](../examples/clients/codex.toml)，合并到用户级配置并保留原有其他设置。
原生请求、reasoning、工具、压缩与 usage 保留上游语义，实际可用性由上游和账号权限决定。

## Claude Code

在 A 启动 Claude 项，在 B 设置：

```sh
export ANTHROPIC_BASE_URL='http://192.168.1.10:8767'
export ANTHROPIC_AUTH_TOKEN='claude-proxy-password'
claude
```

Claude Code 使用复制的**根地址，不加 /v1**；密码必须对应 Claude 项。在客户端内选择 Claude 模型。
示例见 [Claude 配置](../examples/clients/claude-settings.json)。这不会改变 Claude Code 的文件操作权限。
原生 Messages、thinking、压缩、count_tokens、签名与 usage 直接转发；没有真实 Claude 凭据的环境不能宣称完成官方上游验收。

## OpenCode 客户端

B 的 OpenCode 可以连接 A 的 Codex 或 Claude 项，也可以连接 A 的 OpenCode Console 项。端口对应的是上游服务，客户端仍自行选模。
当前 OpenCode 文档使用 `providers`、`settings.baseURL` 配置；不同版本格式可能不同，按安装版本的说明配置，不要直接覆盖整个配置文件。

Codex/Responses 的 OpenCode v2 结构示例：

```json
{
  "$schema": "https://opencode.ai/config.json",
  "providers": {
    "local_codex": {
      "name": "A 的 Codex",
      "package": "@opencode/ai/providers/openai/responses",
      "settings": {
        "baseURL": "http://192.168.1.10:8766/v1",
        "apiKey": "codex-proxy-password"
      },
      "models": {"your-chosen-model": {}}
    }
  }
}
```

模型信息仅在 B 配置。Claude 使用 Anthropic 对应的运行包和 A 的 Claude 地址；OpenCode Console 根据请求协议转发到对应原生接口。
本项目没有完成 OpenCode 客户端的真实账号端到端验收；以上结构依据 [OpenCode providers 官方文档](https://opencode.ai/docs/providers/)。

## 基本日志

主页“最近活动”显示最新记录，左侧“运行日志”可查看全部或按提供方筛选。按每页 20 条分页，最多 10 页。点击“打开日志目录”查看文件：

`~/Library/Logs/Model API Proxy/`

记录应用启动/退出、提供方启动/停止/失败、进程意外退出、连接来源 IP、HTTP/WebSocket、端点类别和状态。连接日志不逐条记录 SSE 或 WebSocket 消息。
不记录提示词、模型回答、密码、请求头或查询参数。未知路径只记录 `/other`，资源 ID 不进入日志。所有提供方共用 activity.jsonl，只保留最新 200 条；每次写入时自动移除超出的旧记录，多个进程通过文件锁协调。手动点击“检测地址”会立即重新检测，不使用健康缓存。

## 常见问题

| 问题 | 检查方式 |
|---|---|
| 启动提示端口冲突 | 修改该提供方端口，其他提供方可继续运行 |
| 401 | B 的密码是否对应当前提供方，而非另一项密码；重启应用后需重填密码 |
| 找不到模型 | 在 B 选择当前上游账号支持的模型，A 不替换模型名 |
| 缺少凭据 | 检查 A 的对应提供方登录/API key，代理密码不能当作上游凭据 |
| B 连接超时 | 先用 health 检查 IP、端口、网络和防火墙 |
| 上游返回 404 / 不支持功能 | 查看实际上游接口与账号权限，代理不会伪造成功 |
| Codex 固定旧模型 | 检查 B 自己的配置；新版 A 不固定模型 |

源码运行与打包见 [开发文档](DEVELOPMENT.md)，协议和验收限制见 [COMPATIBILITY.md](COMPATIBILITY.md)。
