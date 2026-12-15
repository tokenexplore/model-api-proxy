# Model API Proxy

本仓库先恢复本机安装的 `codex-api-proxy 0.1.6`，随后逐步建设可配置的通用模型中转。

原包提供 `/v1/chat/completions`、`/v1/responses`、`/v1/messages`、`/v1/models`，支持 Codex 登录凭据、令牌刷新、流式输出和图像输入。原始使用说明保存在 `docs/recovery/METADATA`。

## 源码恢复

- 安装方式：pipx；命令入口：`codex_api_proxy.cli:main`。
- 恢复方式：直接提取安装包附带的 Python 源文件，无反编译、无推测重写。
- `docs/recovery/manifest.json` 记录每个模块的 SHA-256；全部与安装 wheel 的 `RECORD` 匹配。
- `docs/recovery/` 保留原包元数据、入口和校验依据；没有复制用户的认证文件、令牌或运行日志。
- 打包配置为重建文件；原始项目的开发测试、Git 历史和未发布文件不在安装包内，无法从本次提取恢复。
- 原包元数据未声明许可证；本仓库没有替原作者添加许可证。

## 运行原始代理

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/codex-api-proxy start --foreground
```

默认监听 `127.0.0.1:8765`，读取 `~/.codex/auth.json`（或 `$CODEX_HOME/auth.json`）。`/health` 不读取认证、不访问上游。

## 通用网关 CLI

```sh
cp gateway.example.toml gateway.local.toml
# 编辑模型 ID、供应商 base_url 和凭据环境变量名
.venv/bin/model-api-proxy inspect --config gateway.local.toml
.venv/bin/model-api-proxy check --config gateway.local.toml
.venv/bin/model-api-proxy models --config gateway.local.toml
.venv/bin/model-api-proxy serve --config gateway.local.toml
```

默认监听 `127.0.0.1:8766`。原始代理命令默认仍使用 8765。使用 `Ctrl-C` 停止前台网关。
`check` 检查本地配置和凭据，不访问模型上游、不刷新 OAuth；退出码 0 表示本地检查通过、1 表示凭据缺失、2 表示配置错误。

选择模型有三种方式：

- 配置别名：`{"model":"coding", ...}`。
- 显式供应商：`{"model":"remote/org/your-model", ...}`，上游收到 `org/your-model`。
- 未带前缀的型号：交给 `[gateway].default_provider`；未配置默认供应商时必须使用别名或前缀。

```sh
curl http://127.0.0.1:8766/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"coding","messages":[{"role":"user","content":"hello"}]}'
```

设置 `MODEL_PROXY_API_KEY` 可保护本地接口；也可通过 `[server].api_key_env` 指定变量名。外部地址绑定必须配置本地密钥。
本地密钥与上游凭据分开：上游配置 `api_key_env`，不会收到调用方的 Authorization、x-api-key 或密钥查询参数。

当前适配器为 `openai`、`anthropic`、`codex`。OpenAI 兼容服务原生透传 JSON 与 SSE；Anthropic 额外支持 Chat 的文本、图像、工具调用和流事件转换；通用 Codex Chat 通路补齐原版工具与 usage 转换。
供应商或模型不支持的端点直接报错。跨协议未覆盖的 Chat 字段会报 400，可在模型配置中显式适配或移除。
`/v1/models` 展示配置别名，不主动探测上游型号；任意实际型号可以使用供应商前缀调用。
`/ready` 只检查本地凭据；`/metrics` 计数以收到上游响应头为界，流中后续失败不等同于请求头阶段失败。

设计见 [架构说明](docs/ARCHITECTURE.md)，源码恢复见 [恢复报告](docs/RECOVERY.md)。

## macOS 桌面版

原生 SwiftUI 应用位于 `dist/Model API Proxy.app`，内置 Python 和运行依赖；双击即可打开。
包含服务启停、模型路由、配置编辑、会话凭据、状态与实时日志。

```sh
# 重新构建本机应用（需要 Swift Command Line Tools）
.venv/bin/python desktop/build.py
```

使用说明见 [桌面版说明](desktop/README.md)，验证范围见 [验收记录](docs/VALIDATION.md)。
CLI 的独立安装包同时保存在 `dist/codex_api_proxy-0.2.0-py3-none-any.whl`。

## 验证

```sh
python -m pytest
python scripts/verify_recovery.py
python scripts/smoke_gateway.py
python scripts/verify_desktop_bundle.py
```

测试使用模拟上游，不需要真实 API 密钥；smoke 脚本会启动临时 localhost 服务并在结束时清理。
