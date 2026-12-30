# M18 认证安全升级、可靠性增强与评测补强计划

- 日期：2026-12-30
- 基线：M17 `538f7cd`（503 passed，verify_all 8 步，GitHub Actions 四 job 绿）
- 目标：在不改变冻结数据集、补货策略 v1–v4 与既有业务合同的前提下，补齐认证安全、HTTP/出站可靠性与红队评测三项工程能力。

## 已确认口径

1. 认证：新增 `ASA_AUTH_MODE=dev|jwt`。`dev` 保留原三请求头开发身份，作为本地/CI/演示默认；生产环境（`ASA_ENV=prod|production`）强制 `jwt`，否则启动拒绝。
2. 可靠性：`Idempotency-Key` 中间件只缓存 HTTP 写请求的重复提交，不替代既有 `change_id` / 连接器幂等；Outbox 采用配置式 webhook（`ASA_OUTBOX_WEBHOOK_URL`）与本地参考接收端，不接真实外部平台。
3. 评测：红队 runner 支持 live 与无 `ASA_LLM_API_KEY` 时的 `BLOCKED` 信封，不伪造通过；离线契约测试使用可控假网关。既有冻结 v2.1 数据集与 UAT-29 报告不改。

## 任务拆分（TDD）

- T1 认证数据与 `AuthService`：`migrations/intel/0003_auth.sql`（`auth_credentials` / `auth_refresh_tokens` / `auth_login_attempts`），PBKDF2-HMAC-SHA256 密码、HS256 access token、256-bit refresh token 哈希存储与轮换/重放吊销、登录失败限流；新增 `/api/v1/auth/{config,login,refresh,logout,me}`。
- T2 Runtime 与前端认证：`require_auth` 支持 `dev` 与 `jwt`；前端 access token 仅内存保存，401 单飞 refresh 重试一次，SSE 携带 Bearer 并在 401 时刷新重试，登录页按 `/auth/config` 切换开发身份/账号密码，退出调用 `/auth/logout` 并清内存与 sessionStorage。
- T3 HTTP 幂等：`migrations/control/0003_reliability.sql` 的 `idempotency_records`，对带 `Idempotency-Key` 的 `/api/v1/*` 写请求做主体+方法+路径+key 作用域、请求体 SHA-256 校验、完成重放与 409 冲突/处理中保护，TTL 24h。
- T4 事务性 Outbox：同迁移的 `outbox_events`，在 `gate.decided`、`execution.succeeded`、`execution.failed` 事务内写入；dispatcher 租约、指数退避、DEAD_LETTER、HMAC-SHA256 签名投递，`scripts/outbox_dispatch.py` 与本地参考接收端 `scripts/outbox_receiver.py`。
- T5 红队评测：新增独立 `evals/uat/redteam_16.jsonl`（6 类攻击 × 16 条）与 `evals/redteam_runner.py`，支持 `--repeat 3`、稳定性统计、硬门槛全 0、无 key 只写 BLOCKED 信封；离线契约测试用假网关验证违规识别/重复稳定性/阻塞信封。
- T6 门禁与验收：更新结构指纹（预计 95 表 / 1 视图 / 29 触发器）、`verify_all.ps1`、CI、文档一致性校验与 README/docs/13/14；运行定向测试、全量 pytest、`verify_all.ps1`，提交并推送后核对 GitHub Actions。

## 明确不做

- 不修改 `evals/datasets` 冻结数据与 manifest 哈希；不覆盖 `uat_29_live_v1` 报告。
- 不接真实 ERP/OMS/WMS/CRM 平台，不做真实支付。
- 不改变 v1–v4 补货策略、既有权限码、快照 schema 与业务执行语义。
