# 本机 codex-api-proxy 恢复报告

## 结论

本机安装版本为 `0.1.6`，通过 pipx 环境运行，控制台命令最终调用 `codex_api_proxy.cli:main`。
分发包含完整 Python 源码；11 个模块、3044 行已原样提取，逐个与 wheel `RECORD` 中的 SHA-256 一致。
原始基线为 Git 标签 `recovery-v0.1.6`，提交 `107ed78`。

```sh
python3 scripts/verify_recovery.py --revision recovery-v0.1.6
git show recovery-v0.1.6:codex_api_proxy/main.py
```

`docs/recovery/manifest.json`、`RECORD`、`METADATA`、`WHEEL`、`entry_points.txt`、`console-script.txt` 保留恢复依据。
源码无需反编译；重建的是项目目录、打包配置和验证用例。原仓库测试、构建源配置、历史提交等未随 wheel 分发，不能声称已恢复。

## 行为与调用链

```mermaid
flowchart LR
    CLI[cli.main / start / _serve] --> APP[main.create_app]
    APP --> AUTH[auth.load_proxy_auth_auto_refresh]
    AUTH --> KEY[OpenAI API key]
    AUTH --> TOKEN[Codex OAuth token]
    CHAT[chat/completions] --> APP
    RESP[responses] --> APP
    MSG[messages] --> APP
    KEY --> NATIVE[OpenAI chat/completions 或 responses]
    TOKEN --> CONVERT[chat_completions / anthropic_messages]
    CONVERT --> CODEX[Codex responses SSE]
    CODEX --> OUTPUT[收集 JSON 或转换流事件]
```

- `cli.py`：start、restart、stop、status、doctor；后台通过当前 Python 启动 `_serve`。
- `auth.py`：从 Codex auth.json 识别 API key 或 OAuth；按过期时间刷新并在 401 后重试一次。
- `main.py`：FastAPI 路由、鉴权、上游 HTTP 连接、流资源释放、请求 ID、日志和计数。
- `chat_completions.py`：Chat → Responses；原始实现以文本转换为主，会忽略 Chat 工具调用等字段。
- `anthropic_messages.py`：Messages → Responses；实际源码包含基本工具调用转换，原包 README 对此描述滞后。不能据此认为所有 Anthropic 特性都兼容。
- `models.py`：模型列表转换和 TTL 缓存。
- `config.py`：默认地址、网络代理、CA、Codex 特有头、推理参数。
- `sse_utils.py`：原始 SSE 解析只识别部分格式；保留基线时未修改。

## 验证边界

基线验证通过了 CLI 帮助、无凭据 health、鉴权拒绝、无效 JSON，以及全部源码哈希校验。
后续测试使用本地模拟上游覆盖转发与协议转换；不把模拟测试称作真实供应商端到端验证。
没有读取或复制用户 auth.json，没有运行令牌刷新，也没有更改已安装命令或正在运行的服务。

## 已识别的改进点

上游地址与凭据模式耦合；模型不参与供应商选择；Messages 默认转 Responses；Chat 转换可能丢弃工具信息；CLI 后台启动遗漏部分推理参数。
这些是通用化需要隔离或修复的内容，原始基线保留不变，改动通过后续提交追踪。
