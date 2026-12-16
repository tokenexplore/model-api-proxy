# 交付验证记录（0.5.2）

- 原始 11 个模块、3044 行由 `scripts/verify_recovery.py` 校验，保持恢复版本 SHA-256。
- Python 测试 **81 项通过**：原协议测试继续通过；新增提供方映射、不同密码隔离、实际双端口监听、私有管理管道 EOF 后清理、旧偏好迁移、日志隐私和 OpenCode 原生路由。
- React 交互测试 **8 项通过**：无模型选择、独立密码、启停、端口冲突即时恢复、失败重试与日志筛选。
- TypeScript 类型检查、Vite 生产构建、Rust 编译检查与 Tauri release 构建通过。
- Headless Chrome 对显式界面预览完成操作验收；最小窗口宽度无横向溢出，无浏览器运行异常。截图保存在忽略的 `.runtime/`，没有将预览当成真实上游。
- Tauri 应用内置运行时的原生 Rust→Python IPC 自检通过；模型字段不出现在桌面状态。自带运行时 localhost HTTP smoke、源码一致性和 ad-hoc 签名检查通过。
- 安装包更新到 `/Applications/Model API Proxy.app`，旧应用备份在忽略的 `.runtime/installed-backups/`。安装后的签名、源码副本和原生 IPC 再次验证。

## 0.5.2 新增验收

- 手动检测立即显示检测中并绕过缓存；自动检查间隔与接口缓存均为 60 秒。
- 日志只保留最新 200 条，每页 20 条，最多 10 页；验证多进程并发写入无丢失或损坏，以及旧日志迁移保留最新记录。
- 原生 bundle 自检使用独立临时目录，不污染用户日志。

## 0.5.1 新增验收

- 健康接口覆盖本地鉴权、四个路径别名、并发合并与缓存、HTTP 401/403/429/5xx、缺少凭据、总超时、无效网页响应及敏感信息脱敏。
- 后台轮询不会阻塞 IPC，且独立密码不出现在状态结果中；地址复制按 Codex / Claude / OpenCode 协议返回不同 Base URL。
- 真实 Codex 上游的 /healthz 探针已获得 healthy / upstream_status=200，未生成模型输出。

## 继承的真实客户端协议验收

0.4.0 已验证真实 Codex CLI 经代理到官方上游的 HTTP、WebSocket 最小生成、高 reasoning 请求和临时文件工具往返；独立压缩请求通过 `/responses` 的 compaction_trigger 获得压缩输出和实际 usage。此次保留该协议实现，原回归测试继续通过。

Claude Code 真实客户端经原生代理和模拟 Anthropic 上游的请求已通过；本机缺少 Claude 原生凭据，尚未验收官方上游。OpenCode Console 当前只完成模拟上游的端点、凭据与模型保留测试；尚未完成真实账号验收。

不宣称长时间编码、自动压缩、复杂多工具链与所有上游功能均已逐项完成真实账号验收。能力、边界和可选复验脚本见 [COMPATIBILITY.md](COMPATIBILITY.md)。
