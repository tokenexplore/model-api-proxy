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

## 验证

```sh
python -m pytest
python scripts/verify_recovery.py
```
