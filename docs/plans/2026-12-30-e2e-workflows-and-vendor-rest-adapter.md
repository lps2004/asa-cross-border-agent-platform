# 2026-12-30 · Playwright 页面级 E2E 扩容 + 真实协议 vendor_rest adapter 纵向切片

> 目标：① 把 Playwright 从 4 条核心冒烟扩成页面级 E2E（登录后逐页巡检、审批部分 SKU、执行回执与核对、经营问答提交与 SSE 进度）；② 用真实协议平台 adapter 替换 sandbox 路径（OMS 订单读取 + 退款写/回执 + WMS 读取，可配置 adapter factory，sandbox 保留为默认测试替身，不接真实生产账号/凭据）。

## 1. 交付清单

### 方向 ①：Playwright 7 条 E2E

- 保留 `web/e2e/smoke.spec.ts` 4 条核心冒烟（登录驾驶舱、补货计划与 SKU 抽屉跳转审批、数据健康/评测结论卡、390×844 窄屏无横向溢出）。
- 新增 `web/e2e/workflows.spec.ts` 3 条页面级工作流：
  1. 登录后逐页巡检全部菜单（补货计划、经营问答、预警与方案、审批与执行、数据健康、评测看板、驾驶舱）：URL、h1、无 loading、无 error alert、无 `pageerror`。
  2. A-01 部分批准补货 SKU（仅勾选第一个 SKU 并二次确认）→ 切 U-2001 触发执行 → 在回执与核对 tab 轮询回执 → 回读核对通过；断言执行 banner 出现 `采购单 PO-` 与 `头程运输单 SHP-`、回执轮询完成与核对通过、抽屉关闭无残留。
  3. U-2001 提交经营问答 → 跳转 `/analysis/ANL-...` → 等待完成/降级 → 在“实时进度与事件”断言 `run.completed`、`运行结束：`、`Last-Event-ID:` 与事件数 → 在“报告与引用”断言 `报告摘要 · RPT-` 与 `引用与来源`。
- CI `.github/workflows/ci.yml`：还原 canonical seed 时追加 `python scripts/seed_demo_workflow.py` 生成待审批补货 gate；Backend job 运行全部 7 条 E2E。

### 方向 ②：真实协议 vendor_rest adapter（不接真实生产平台）

- `services/vendor_gateway/`：独立 FastAPI 参考外部 OMS/WMS 网关（`:8051`），非 sandbox：
  - 认证 `X-Vendor-Api-Key`（env `ASA_VENDOR_API_KEY`，默认 `vendor-dev-api-key`）+ `X-Vendor-Tenant` / `X-Vendor-Env`（仅允许 `TNT-000001` / `ENV-000001`）。
  - `/health`、`/v2/{kind}/test-connection`；OMS orders 游标分页、退款 POST（`Idempotency-Key`：同键同 payload 返回同回执 200，同键不同 payload 409 `IDEMPOTENCY_CONFLICT`，未知 order 404）、回执查询、operations 查询；WMS inventory / warehouses。
  - 金额 decimal string，`threading.Lock` 内存幂等存储；`run.py` 默认 `127.0.0.1:8051`。
- `app/connectors/vendors/vendor_rest.py`：`VendorRestAdapter`（kind OMS/WMS）
  - 能力来自 `VENDOR_CONNECTOR_CAPABILITIES`；生产环境强制 HTTPS（localhost http 仅非 production 允许）。
  - 请求头、超时、429/5xx 最多 2 次重试（可注入 `sleep`）；401/403/404/409/400/429/5xx 映射平台错误码；订单/库存/仓库映射为 `ConnectorRecord`（金额 decimal→integer cents）。
  - `write_action("refund")` 要求 `idempotency_key` 或 `change_id`；`query_receipt` 404 返回 `{state:"NOT_FOUND", receipt:None}`；`webhook_verify` 兼容 `X-Vendor-*` / `X-ASA-*`，HMAC-SHA256 `f"{ts}."+body`、±300s，返回 `{ok, kind, event_id, timestamp, payload_hash}`。
- `app/connectors/capabilities.py`：新增 `VENDOR_CONNECTOR_CAPABILITIES`（OMS：`read_domains=["orders"]`、`write_actions=["refund"]`、`receipt_query=True`、`webhook=True`、`adapter_type="vendor_rest"`；WMS：`["inventory","warehouses"]`）。
- `app/connectors/factory.py`：`resolve_secret_ref("env:NAME")` 仅允许 env 引用、拒明文、缺环境变量 `CONNECTOR_UNAVAILABLE`；`adapter_for_connector` 按 `capabilities.adapter_type` 选择 `HttpConnectorAdapter`（空/sandbox/sandbox_http/http）或 `VendorRestAdapter`（vendor_rest），webhook secret 可选解析；未知类型 `CONNECTOR_UNSUPPORTED`。
- `app/ingestion/service.py`：`IngestionService.pull_configured(connector_id, data_domain, *, limit=100, observed_at=None, client=None)` 从 DB 取 connector、经 factory 构造 adapter 后复用既有 `pull` 游标事务提交。
- `app/connectors/service.py`：`ConnectorService.test_configured_connection(connector_id, *, client=None)`。
- `app/connectors/write_service.py`：`ConnectorWriteService.execute/query_receipt`，先过 `assert_capability("write_actions"/"receipt_query")` 再经 factory 调 adapter；要求幂等键。
- CLI/演示脚本：`scripts/sync_connector.py`（配置化拉取）、`scripts/demo_vendor_adapter.py`（自动拉起参考网关走真实 HTTP：连接测试、OMS 分页、WMS 库存、退款幂等重放、回执查询、webhook 验签）。

### 测试

- 新增 `tests/contract/test_vendor_rest_adapter.py`（6 条）：OMS 连接/分页/订单映射/过滤；WMS 读与能力门禁；401/429/503 重试与畸形数据错误映射；退款幂等/回执/409 冲突/404/参数校验/跨租户 403；webhook HMAC/时间窗/未配置 secret；secret_ref/HTTPS 生产策略/默认 sandbox 选择。
- 新增 `tests/integration/test_vendor_rest_connector.py`（2 条）：注册 `vendor_rest` OMS 连接器后 `test_configured_connection` + `pull_configured` 两页游标提交/重放无新增/明文 secret 拒绝；`ConnectorWriteService` 退款幂等重放同回执 + 回执查询 + WMS 能力门禁 + WebhookService 接收 `X-ASA-*` 验签事件。
- 既有连接器/ingestion 回归 33 passed；全量后端 441 passed（见下）。

## 2. 验证结果

- 新增后端测试定向运行：`tests/contract/test_vendor_rest_adapter.py tests/integration/test_vendor_rest_connector.py` → **8 passed**。
- 相关后端回归（connector ports、UAT-22、m5 connectors、UAT-25、UAT-03、m1 ingestion authority）→ **33 passed**。
- `scripts/demo_vendor_adapter.py` 真实 HTTP 冒烟 → **VENDOR ADAPTER LIVE DEMO OK**（OMS 3 单两页、WMS 3 条库存、退款 `RF-...` 幂等重放同回执、回执查询 SUCCEEDED、webhook 验签通过）。
- 本地 Playwright 全量（4 smoke + 3 workflows，`PLAYWRIGHT_CHANNEL=chrome`）→ 最终代码实跑 **7 passed (39.3s)**（首次 38.8s；修复 `workflows.spec.ts` 无用赋值 lint 后复跑通过）。
- 前端 `pnpm verify`（ESLint + TypeScript + Vitest 4 + Vite build）→ 通过（主入口 421.28 KB / gzip 134.35 KB）。
- 全量后端 441 条 pytest（启动本机 `asa-neo4j` 并恢复 canonical dev/test seed 后）→ **441 passed, 3 warnings in 520.52s**（3 warnings 为既有的 neo4j driver DeprecationWarning，无 failed/error/skipped）。
- 文档/验收一致性：`scripts/check_docs_consistency.py`、`scripts/check_acceptance.py` 通过。

## 3. 诚实边界

- 不接任何真实生产 ERP/OMS/WMS/CRM 账号或凭据，不接真实打款/物流/客户消息；`services/vendor_gateway` 是自建参考外部协议端，用于验证可替换的 `VendorRestAdapter`/factory/能力门禁/幂等契约。
- 现有 `ExecutionService` 五类写动作仍走本地 SupplyService/TradeService/CrmTicketService；外部厂商退款写入与回执查询通过 `ConnectorWriteService` 边界提供，不宣称已切换审批执行的本地域回执路径。
- sandbox `:8050` 保持默认测试替身；生产环境拒绝 sandbox URL 与 `http://` vendor URL（`ASA_ENV=production`）。
- Playwright 7 条 E2E 覆盖核心链路与三个高频工作流，不等于全站穷尽 E2E；仍保留 `docs/11` 手工清单兜底。