# 使用指南

这是给日常使用者的说明。运行代理的 Mac 称为 **A 机器**，使用 Codex、Claude Code 或其他客户端的电脑称为 **B 机器**。两者也可以是同一台电脑。

## 1. A 机器：启动模型端口映射

1. 打开“应用程序”里的 **Model API Proxy**。本机已安装在 `/Applications/Model API Proxy.app`。
2. 默认选择“自动（客户端选择模型）”，填写端口（例如 `8766`），点击“启动”。这样 Codex 客户端保留自己的模型选择。需要固定模型时再选择具体模型。
3. 需要另一个模型时，点击“添加映射”，选择模型并使用另一个端口，例如 `8767`。
4. 点击该行的“复制地址”，把地址交给 B 机器的使用者。

模型从 A 机器的 Codex 配置、缓存及可用模型接口自动读取。列表暂时无法加载时，可以输入账号实际支持的模型 ID。
使用 Codex 模式时，A 机器需要已有可读取的 Codex 登录凭据；当前读取 `~/.codex/auth.json`，设置了 `CODEX_HOME` 则读取该目录的 `auth.json`。如果只有系统钥匙串中的登录、没有这个文件，当前版本还无法读取。

不需要编辑代理的 TOML、供应商配置或模型别名文件。后面的客户端设置都在 B 机器完成。

### 自动模式、Claude 原生与固定模型

- **自动（客户端选择模型）**：使用 Codex 登录，原样转发 Responses 请求、思考与工具字段、压缩请求、实际 usage 和 WebSocket 事件。客户端仍需提供模型。
- **Claude 原生（客户端选择模型）**：原样转发 Claude Messages、count_tokens、思考签名、压缩字段、文件和 Skills 请求；需要已有 `ANTHROPIC_API_KEY`。应用会从环境或 `~/.claude/settings.json` 的 env 字段读取它，以及可选的 `ANTHROPIC_BASE_URL`。它不会冒充 Claude，也不把 Codex 登录当作 Claude 凭据。
- **具体模型**：保留旧版端口固定功能；调用方省略或传入其他模型时都使用这个绑定。

同协议上游支持的扩展由上游执行，代理不再挑选和重建字段。上游不支持或账号无权限时，保留真实错误，不制造结果。

### 固定模型端口示例

以下只是示意，模型 A/B 要换成账号实际支持的模型：

| A 机器上的映射 | B 机器连接地址 | 实际调用 |
|---|---|---|
| 模型 A → 8766 | `http://192.168.1.10:8766` | 模型 A |
| 模型 B → 8767 | `http://192.168.1.10:8767` | 模型 B |
| 模型 A → 8768 | `http://192.168.1.10:8768` | 模型 A |

- **端口不能重复，模型可以重复。** 同一模型可以提供多个端口。
- 选择具体模型时才固定模型；自动模式不覆盖客户端 `model`。
- 固定端口的 `/v1/models` 只返回绑定模型；自动模式查询上游模型目录。
- 不同机器可以使用相同端口；冲突检测针对运行代理的 A 机器。

### 可选密码

在启动第一条映射前填写“密码”，所有端口共用这个密码。留空表示不校验密码。
运行期间密码输入框锁定；要修改，先停止全部映射，再修改并重新启动。
密码仅在本次应用会话中保留，退出应用后需要重新输入。

客户端通常把这个密码填在 **API Key** 或 **Token** 中；这是代理的访问密码，不是上游 OpenAI/Codex 的密钥。
如果客户端强制要求填写 API Key、而代理没有设密码，可填任意非空占位值，例如 `unused`。

## 2. B 机器：先检查地址是否能访问

以下 `192.168.1.10:8766` 均应替换为 A 机器复制出来的真实地址。
同机使用可改为 `127.0.0.1:8766`；B 机器上的 `127.0.0.1` 指向 B 自己，不能代替 A 的 IP。

先检查服务是否启动，此请求不会调用模型：

```sh
curl --connect-timeout 3 http://192.168.1.10:8766/health
```

返回包含 `"ok": true` 的 JSON，说明这个地址可访问。
再确认端口绑定的模型和密码，此请求同样不会生成内容：

```sh
curl --connect-timeout 3 http://192.168.1.10:8766/v1/models \
  -H 'Authorization: Bearer your-proxy-password'
```

未设密码时可以省略 `-H`。使用 Anthropic 风格的客户端也可发送 `x-api-key: your-proxy-password`。
`/health` 只证明进程可访问；`/v1/models` 在固定模式展示绑定，在自动模式查询上游目录。它们都不证明上游账号有权限或模型生成一定成功。

## 3. CC Switch / Codex 连接

### 使用 CC Switch（推荐）

在 B 机器的 CC Switch 中新增并启用一个 Codex 自定义供应商，填写：

| 项目 | 示例 |
|---|---|
| 名称 | A 机器 · 8766 |
| API 地址 / Base URL | `http://192.168.1.10:8766/v1` |
| API Key | A 上设置的代理密码；未设密码填 `unused` |
| 模型 | 自动模式填账号支持的模型；固定模式填该行模型 ID |
| 接口格式（如有此项） | Responses |

切换到这个供应商后，重新启动或新建一个 Codex 会话。自动模式可在客户端切换模型；固定模式可在 CC Switch 中为另一个端口建立另一项供应商，例如 8767。
具体模型端口以绑定为准；自动端口保留客户端模型选择。

CC Switch 负责写入客户端配置，不负责建立网络通道。只要 B 能直接访问 A 的代理端口，就不需要 SSH 转发；可先运行上一节的 health 检查。

字段依据：[CC Switch 项目配置说明](https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/en/5-faq/5.1-config-files.md)。不同版本界面名称可能有所不同。

### 不使用 CC Switch 时：从终端运行 Codex

Codex 使用 Responses API，客户端地址建议填写 **复制的地址加 `/v1`**，例如 `http://192.168.1.10:8766/v1`。
下面只影响这一次运行，不修改 B 机器的 Codex 配置文件：

```sh
export MODEL_PROXY_PASSWORD='your-proxy-password'
codex \
  -c 'model_provider="port_proxy"' \
  -c 'model_providers.port_proxy={name="Model API Proxy",base_url="http://192.168.1.10:8766/v1",env_key="MODEL_PROXY_PASSWORD",wire_api="responses"}' \
  --model 'your-bound-model'
```

替换三处内容：密码、A 机器的 IP/端口、`your-bound-model`（该行显示的实际模型 ID）。未设密码时将变量值设为 `unused` 即可。
Codex 自己仍可能要求一个模型名；填写绑定模型最直观，自动模式使用这个模型名；具体模型端口则以绑定为准。

需要持久保存时，可参考 [Codex 配置示例](../examples/clients/codex.toml)，把对应字段合并到 B 机器用户级 `~/.codex/config.toml`；请保留已有的其他设置。不要把服务商和认证配置写进项目级 `.codex/config.toml`。

参数依据：[Codex 官方高级配置](https://developers.openai.com/codex/config-advanced/)。客户端侧配置方式经过文档核对，已完成真实 Codex CLI 经代理访问真实上游的一次最小生成；这不等于每项客户端功能都经过真实上游验收，详见兼容性记录。

## 4. Claude Code 连接

要保留 Claude 官方协议的思考、压缩和 token 统计，先在 A 机器选择“Claude 原生（客户端选择模型）”并启动，确认该账户有可用 Claude API 凭据。Claude Code 的地址使用 **复制的根地址，不加 `/v1`**。在 B 机器准备一个终端执行：

```sh
export ANTHROPIC_BASE_URL='http://192.168.1.10:8766'
export ANTHROPIC_AUTH_TOKEN='your-proxy-password'
claude
```

未设密码时 token 可填 `unused`。如原环境同时设置了 `ANTHROPIC_API_KEY`，本次使用 bearer token 时应先在这个终端执行 `unset ANTHROPIC_API_KEY`，避免两个凭据来源混用。
进入会话后用 `/status` 检查网关地址；如果地址仍是其他服务，检查启动 Claude 的终端和已有 settings 是否覆盖了这些变量。

需要长期保存时，可将 [Claude Code 配置示例](../examples/clients/claude-settings.json) 的 `env` 字段合并到 B 机器的用户级 `~/.claude/settings.json`，保留其他设置。
这里仅切换 API 目的地址和访问凭据，不更改 Claude Code 自身的文件操作权限。

连接变量依据：[Claude Code 官方网关连接说明](https://code.claude.com/docs/en/llm-gateway-connect)。Claude 原生模式不转换这些协议数据，直接保留上游结果。若选择 Codex 具体模型，则仍是跨协议兼容通路：可以转换基础 Messages，但 Claude 专属思考、压缩请求会明确拒绝，不能宣称等同原生 Claude。真实客户端与模拟上游、真实上游的不同测试范围见 [兼容性记录](COMPATIBILITY.md)。

## 5. 其他 API 客户端

| 客户端类型 | Base URL | 密钥字段 | 请求端点 |
|---|---|---|---|
| OpenAI / Codex Responses | `http://A机器IP:端口/v1` | API Key = 代理密码 | `/responses` |
| OpenAI Chat Completions | `http://A机器IP:端口/v1` | API Key = 代理密码 | `/chat/completions` |
| Anthropic Messages | `http://A机器IP:端口` | Token 或 API Key = 代理密码 | `/v1/messages` |

注意客户端是否自动拼接 `/v1`，避免出现 `/v1/v1/messages`。
以下请求会实际调用模型，可能消耗账号额度；下面示例对应具体模型端口，不填写 model 来验证固定绑定；自动模式请在 JSON 中提供账号支持的 model：

```sh
curl -sS http://192.168.1.10:8766/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer your-proxy-password' \
  -d '{"messages":[{"role":"user","content":"请只回复 pong"}]}'
```

流式输出：在同一 JSON 中增加 `"stream": true`，并给 curl 增加 `-N`。

## 6. 停止、退出和下次打开

- 每行“停止”仅停止该端口，其他端口继续运行。
- 修改已启动的模型或端口前，先停止该行。
- 删除映射前先停止；至少保留一行供下一次操作。
- 关闭窗口或 Cmd-Q 会停止本应用启动的全部映射。
- 下次打开会恢复有效的模型与端口，但需要手动启动，密码也需要重新输入。

偏好自动保存在 `~/Library/Application Support/Model API Proxy/preferences.json`。通常无需手动查看或修改。

## 7. 常见问题

| 现象 | 检查和处理 |
|---|---|
| 提示端口重复 | 本应用另一行使用了相同端口，修改其中一行；模型重复不是冲突。 |
| 提示端口被占用或不可用 | A 机器其他程序或另一份代理正在监听，换端口或停止自己确认不再使用的服务。 |
| 模型列表空白 | 确认 A 机器已登录 Codex、有可读取的 auth.json、可访问上游；也可输入有效模型 ID。 |
| B 机器连接超时/拒绝连接 | A 对应行须为运行中；确认 IP、端口和网络可达，并检查 A 的休眠、防火墙或 VPN。可先在 A 用 127.0.0.1 执行 health 检查，再到 B 重试。 |
| health 可访问但请求 401 | 服务已启动，访问密码不匹配；检查客户端实际使用的凭据变量。 |
| 请求 503 / provider_not_ready | A 的上游登录凭据缺失或无法读取；检查 A 的 Codex 登录。 |
| 请求 502 / 504 | 查看上游网络、账号或服务是否可用；health 不检查这些内容。 |
| 选的模型与响应模型名不同 | 确认连接的是哪个端口；该端口的绑定优先于客户端选择。 |
| Claude 客户端报不支持的字段或功能 | 先用上面的 curl 确认基础生成通路，再检查具体客户端扩展的兼容性。 |
| 代理重新打开后密码消失 | 正常行为，密码没有保存到磁盘，重新输入后再启动。 |
| 从 GitHub 克隆后没有 .app | dist 不纳入 Git；本仓库目前没有提供已发布的安装附件，按[构建说明](DEVELOPMENT.md)生成。 |

当前服务提供 HTTP，面向可互通的可信网络；没有内置 HTTPS 或跨网络穿透。远程连接是否可达还取决于实际网络环境。

## 文档范围

以上操作对应 Python 桌面版。高级供应商路由和配置文件属于[高级 CLI](ADVANCED.md)，不是桌面启动的前置条件。
测试范围及未完成的真实客户端验收见[验证记录](VALIDATION.md)。
