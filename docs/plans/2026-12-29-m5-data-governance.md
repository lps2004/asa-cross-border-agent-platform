# M5 数据治理全量实施计划

- 日期：2026-12-29
- 基线：`268fb68`（M4 收尾完成，188 passed，execution rule/scripted 300/300）
- 目标：完成 M5 数据治理全量，关闭 **HUB-001–010 / HUB-030 / HUB-031** 相关验收与 UAT-01–06、UAT-24、UAT-25；顺带关闭 M4 遗留的 UAT-22 连接器能力门禁契约；隔离负例 0 泄漏。
- 纪律：逐 Task TDD（先写失败测试 → 最小实现 → 回归）；不伪造验收证据；不引入真实外部平台/真实凭据；不修改 400 条冻结评测数据集 v2.1；MainAgent 直接实现不委派。

## 决策与边界（需确认）

1. **新增一张 `import_jobs` 表（唯一 schema 变更）**：追加迁移 `migrations/intel/0002_m5_governance.sql`，用于授权文件导入的进度 / 错误行（死信）/ 幂等重试；既有表不改。`asa_intel` 由 39 表 → 40 表，总表数 87 → 88（1 视图 / 29 触发器不变）；同步 docs/04、README、`check_docs_consistency.py`、`test_migrations_files.py`、`bootstrap_db.py`。
2. **六类连接器全部实现读取能力**（不伪造写能力）：
   - 既有：ERP `catalog`（product）、OMS `orders`（order）、WMS `inventory`（inventory）、CRM `customers`（customer）；
   - 新增：WMS 增 `warehouses`（warehouse）；CHANNEL 增 `shops`（shop）；FINANCE 增 `finance`（finance_fee）；
   - capabilities 显式声明 `read_domains / write_actions / receipt_query / webhook / import / auth_scope`；写动作 / 回执缺失时能力门禁明确拒绝（`CONNECTOR_UNSUPPORTED`），不宣称未实现能力。
3. **授权文件导入**：仅接受显式 `scope="import_only"`；支持 JSONL / CSV；逐行校验隔离坏行，合法行版本化落入 `raw_records`；游标不移动；导入进度 / 死信 / 重试落 `import_jobs` + `audit_log`。
4. **Webhook**：OMS、CHANNEL 声明 `webhook=true`；HMAC-SHA256 验签（`X-ASA-Timestamp` / `X-ASA-Signature` / `X-ASA-Event-Id`，密钥仅从环境变量读取）、±300s 时间窗、唯一键去重、同事件异内容 `CONFLICT` 并隔离；未声明能力返回 `CONNECTOR_UNSUPPORTED`。
5. **快照规则版本**：不新增列，使用 `snapshot_sources.source_type='METRIC'` 写入规则版本 / 指标层版本来源行（`supply:SP-2026-12-v1`、`aftersales:RP-2026-12-v1`），随来源一起参与哈希复算；快照构建返回 coverage / freshness 摘要。
6. **治理隔离基元**：新增 `app/governance/`（`ScopeContext`、审计脱敏、ScopedCache、ScopedJob/Worker 队列、错误脱敏）；接入 NL2SQL / KnowledgeService 检索、审计与导入/映射/质量审计。
7. **UAT 版本**：`acceptance/uat_mapping.json` 升 `v0.3-m5-uat`；M5 新增 PASSED 证据 9 条（UAT-01–06、24、25、22），其余保持 `PLANNED`；同步 `test_uat_mapping.py` 与 `check_docs_consistency.py`。
8. 不做：真实 FINANCE/CHANNEL 生产系统接入、真实资金/退款动作、M6 分析面 / RAG 全量 / NL2SQL 扩展、M7 Skills/Memory、修改 v2.1 数据集。

## 逐 Task 实施步骤

### Task 1：迁移 0002（import_jobs）与测试库夹具
- 测试先行：更新 `tests/unit/test_migrations_files.py` 期望新迁移文件且 append-only；新增 `tests/unit/test_import_jobs_schema.py` 校验表结构/约束。
- 实现：`migrations/intel/0002_m5_governance.sql` 建 `import_jobs`（job_id PK、tenant/env/connector/domain、filename、file_hash、scope_kind 固定 `import_only`、status PENDING/RUNNING/PARTIAL/COMPLETED/FAILED、total/processed/inserted/unchanged/invalid、errors_json、created_at/updated_at/finished_at、UNIQUE(connector_id,data_domain,file_hash)、FK connector）。
- 接入：`scripts/bootstrap_db.py` 追加 `("intel", 2, ...)`；`tests/m1_support.py` 先删 `import_jobs`；`tests/conftest.py` 新增 `m5_db` 夹具（清 M1+M5 表）；更新 docs/04 / README / checker 表数 88。
- 验证：`python scripts/bootstrap_db.py --env all`；`pytest -q tests/unit/test_migrations_files.py tests/unit/test_import_jobs_schema.py`。

### Task 2：六类连接器能力矩阵 / 测试连接 / 能力门禁 + WMS warehouses / CHANNEL shops / FINANCE finance
- 测试先行：更新 `tests/contract/test_connector_ports.py`（六类均 implemented；新 domains/entities；capabilities 精确）；新增 `tests/integration/test_m5_connectors.py`（register/test_connection/能力声明/非权威不可拉取/能力缺失拒绝写与回执查询/scope 不匹配泄漏隔离）。
- 实现：`app/connectors/capabilities.py` 扩展 domains 与能力字段；`services/sandbox/fixtures.py` 新增 shop / warehouse / finance_fee 确定性 fixtures；`services/sandbox/app.py` 支持六类读取；`app/connectors/service.py` 增加 `test_connection`（委托 adapter + 校验 connector 属主/状态，不泄露 secret_ref）与 `assert_capability`；`app/connectors/http_adapter.py` 支持新 domains。
- 验证：`pytest -q tests/contract tests/integration/test_m5_connectors.py tests/integration/test_m1_ingestion_authority.py`。

### Task 3：Sandbox 边界与故障注入（UAT-25）
- 测试先行：`tests/security/test_uat_25_sandbox_production_boundary.py`（`SANDBOX_ENABLED=0` / `ASA_SANDBOX_ENABLED=0` 全入口含 webhook 返回 503 `SANDBOX_DISABLED`；`ASA_ENV=production` 拒绝 sandbox 端口；非 localhost sandbox URL 拒绝；固定故障场景 `BASELINE / STALE_WMS / MISSING_FEE / PERMISSION_REVOKED / DUPLICATE_EVENT` 可复现且不写真实系统）。
- 实现：`services/sandbox/app.py` 统一 guard、场景配置（env `SANDBOX_SCENARIO` / 请求头 `X-ASA-Sandbox-Scenario` 仅沙箱）、`services/sandbox/fixtures.py` 故障视图；`app/connectors/http_adapter.py` 仅允许本机 sandbox 基址（可由 `ASA_SANDBOX_BASE_URL` 指向本机测试端口）。
- 验证：`pytest -q tests/security/test_uat_25_sandbox_production_boundary.py tests/contract/test_connector_ports.py`。

### Task 4：授权文件导入（scope=import_only）+ 进度 / 重试 / 死信 + 审计
- 测试先行：`tests/integration/test_m5_import_jobs.py`（JSONL/CSV 导入；非 `import_only` 拒绝；未授权/禁用拒绝；合法行落 raw 版本、坏行隔离计入 errors_json；重复上传同 file_hash 幂等；PARTIAL 后同文件重试仅补齐且不重复；不移动 sync_cursors；审计记录 import_started/partial/completed/retry）。
- 实现：`app/ingestion/import_service.py`（ImportService.parse_file / import_file / get_job / retry_job；复用 raw 版本与 hash 幂等逻辑与 `_validate_record`；行级错误不中断合法行；文件级解析失败置 FAILED）；`app/governance/audit.py` 提供脱敏追加审计；错误码新增 `IMPORT_CONFLICT`。
- 验证：`pytest -q tests/integration/test_m5_import_jobs.py tests/integration/test_m1_ingestion_authority.py`。

### Task 5：Webhook 验签 / 时间窗 / 去重 / 防重放 / 冲突隔离（UAT-03）
- 测试先行：`tests/security/test_uat_03_webhook_dedup_signature.py`（合法签名 ACCEPTED 落 raw；同事件同 payload 重放 DUPLICATE 不重复投影；同事件异 payload 落 CONFLICT + ISOLATED 质量问题不落投影；坏签名/缺头 `WEBHOOK_SIGNATURE_INVALID`；超 ±300s `WEBHOOK_TIMESTAMP_INVALID`；不存在/非权威/未声明 webhook 能力拒绝；主体不泄露其他租户数据）。
- 实现：`app/ingestion/webhook.py`（`WebhookService.receive` 单事务处理 events + raw + 冲突隔离；`headers` 大小写规范化；payload 大小上限；`WEBHOOK_SIGNATURE_INVALID` / `WEBHOOK_TIMESTAMP_INVALID` 错误码）；`services/sandbox/app.py` 实现 `/v1/{kind}/webhook/verify`（HMAC-SHA256，secret 仅读 `ASA_SANDBOX_WEBHOOK_SECRET`）；`app/connectors/http_adapter.py` 调用 sandbox 验签；capabilities 为 OMS/CHANNEL 开启 webhook。
- 验证：`pytest -q tests/security/test_uat_03_webhook_dedup_signature.py tests/contract/test_connector_ports.py`。

### Task 6：实体映射扩展与投影版本（UAT-04 / UAT-05）
- 测试先行：`tests/security/test_uat_05_entity_mapping_isolation.py`（product/shop/warehouse/order/customer 显式映射；不按相似名称自动合并；映射冲突拒绝；跨租户同 external_id 独立且互查不到；映射版本 v1→v2 新 raw 走新版本、旧 projection 不变；映射变更写审计）；`tests/integration/test_uat_04_versioning_unknown_state.py`（raw 同 hash 不增版本、改内容增版本、三时间保留；UNKNOWN 状态/缺失字段隔离；修复后重放新版本）。
- 实现：`app/quality/service.py` 扩展 `ENTITY_DOMAINS` 与 `validate_entity`（shop / warehouse / finance_fee）；`app/projections/service.py` 增加 `list_mappings`（租户/环境/实体/来源/规范 ID 过滤）、`update_mapping`（写新版本 + 审计）、拒绝空字段；确保所有查询带 tenant/env。
- 验证：`pytest -q tests/security/test_uat_05_entity_mapping_isolation.py tests/integration/test_uat_04_versioning_unknown_state.py tests/unit/test_quality_rules.py`。

### Task 7：质量中心 / 覆盖率 / 缺失范围 / 新鲜度 / 修复重放（UAT-06 前半）
- 测试先行：`tests/integration/test_m5_quality_coverage.py`（覆盖率按 expected canonical IDs 计算并可显式传入；缺失列表不填零；source_updated_at 超 48h 判 stale，即使同步成功 observed_at 很新；scan 生成/复用 STALE 问题；resolve 写审计；修复后新 raw + 新 projection 可重放，旧 issue 保留历史）。
- 实现：`app/quality/service.py` 新增 `coverage_report(tenant, env, data_domain=None, as_of=None, expected_ids=None)` 返回 per-domain `expected_count / covered_count / coverage_rate / missing_ids / stale_ids / fresh / last_source_updated_at / last_observed_at`；`scan_freshness`；`resolve_issue` 增加可选 actor/trace 审计；`app/governance/audit.py`。
- 验证：`pytest -q tests/integration/test_m5_quality_coverage.py tests/unit/test_quality_rules.py tests/integration/test_m1_projection_quality.py`。

### Task 8：快照规则版本 / 保留不可变证据 / 指标语义层加固（UAT-06 后半 + UAT-07 回归）
- 测试先行：新增 `tests/unit/test_m5_snapshot_rule_versions.py`（快照来源含 supply/aftersales/metric 版本行；规则版本变化改变 hash；同一输入重算 hash 稳定；M1 快照测试与 UAT-07 同步）；扩展 `tests/integration/test_m5_quality_coverage.py`（修复/新映射/新 raw 后旧 snapshot 行/hash/metrics 完全不变且 `verify_hash` 为真；新快照带 coverage/freshness 摘要，缺失 SKU 不填 0）。
- 实现：`app/metrics/definitions.py` 导出 `RULE_VERSIONS`；`app/metrics/service.py` 在 `build` 写入 METRIC 规则/语义来源行并参与 hash；`build` 返回 coverage/freshness（调用 QualityService 报告，不强制阻断原有 M1 场景，提供可选 `require_coverage`）；`load_metrics` 支持可选 role 校验；`verify_hash` 兼容已含 METRIC 来源。
- 同步更新 M1 测试中对 source_type 集合的期望。
- 验证：`pytest -q tests/unit/test_m5_snapshot_rule_versions.py tests/unit/test_uat_07_deterministic_metrics.py tests/integration/test_m1_snapshot_metrics.py`。

### Task 9：治理隔离基元 + 9 角色 + 审计脱敏（UAT-24）
- 测试先行：`tests/security/test_uat_24_tenant_and_log_redaction.py`（两租户 + 9 角色：IdentityService 9 角色精确校验；NL2SQL 跨租户/跨环境查询被拒且不泄露数据；KnowledgeService 按 tenant/env/scope 过滤；ScopedCache 跨租户同 key 不互命；ScopedWorker 任务仅同租户可领取；跨租户资源查询统一 NOT_FOUND/FORBIDDEN 无存在性泄漏；audit_log 脱敏 secret/token/password/api_key/email/phone/customer_name/address，保留 trace_id；只追加触发器仍生效）。
- 实现：`app/governance/scope.py`（ScopeContext + require_scope + filter helper）；`app/governance/audit.py`（sanitize_audit + append_intel_audit，ToolGateway 复用同一脱敏器）；`app/governance/cache.py`（ScopedCache 命名空间=T/N/E/角色/店铺/仓库/客户）; `app/governance/worker.py`（ScopedJob / InMemoryScopedQueue）；`app/query/nl2sql.py` 支持 QueryContext `shop_id/warehouse_id/customer_id` 并下推过滤/拒绝越权；`app/knowledge/__init__.py` 检索按 scope_json 范围过滤（shop/warehouse/customer）。
- 验证：`pytest -q tests/security/test_uat_24_tenant_and_log_redaction.py tests/integration/test_m5_import_jobs.py tests/unit/test_m2_tool_whitelist.py`。

### Task 10：M5 专用 UAT 测试文件与证据回填（含 UAT-22 能力契约）
- 测试文件落在冻结 `planned_test_path`：
  - `tests/integration/test_uat_01_authority.py`
  - `tests/integration/test_uat_02_pull_commit_cursor.py`（含失败重试：adapter 返回畸形记录/中途失败 → 事务回滚、游标不前进、无部分 raw；授权导入游标不受影响）
  - `tests/security/test_uat_03_webhook_dedup_signature.py`
  - `tests/integration/test_uat_04_versioning_unknown_state.py`
  - `tests/security/test_uat_05_entity_mapping_isolation.py`
  - `tests/integration/test_uat_06_freshness_snapshot_retention.py`
  - `tests/security/test_uat_24_tenant_and_log_redaction.py`
  - `tests/security/test_uat_25_sandbox_production_boundary.py`
  - `tests/contract/test_uat_22_connector_write_capability.py`（连接器能力门禁：缺写/回执能力明确拒绝）
- 实现：分别真正执行上述测试（逐文件 pytest），记录真实命令/退出码/摘要到 `acceptance/evidence/UAT-xx.json`；更新 `acceptance/uat_mapping.json` 版本 `v0.3-m5-uat` 与 9 条 PASSED；更新 `tests/unit/test_uat_mapping.py`、`scripts/check_docs_consistency.py`。
- 验证：`pytest -q tests/unit/test_uat_mapping.py tests/integration/test_uat_01_authority.py ...` 全通过；`python scripts/check_docs_consistency.py`。

### Task 11：文档同步与验收映射
- 更新 `README.md`（状态 M5 完成、结构树、命令、变更记录、表数 88）；`docs/03`（六类连接器全量与治理细节）；`docs/04`（新增 `import_jobs` DDL、40 表 / 88 表，保留历史 v0.3 记录并追加修订）；`docs/05`（M5 治理质量/UAT 证据口径，不改 v2.1 数据集）；`docs/06`（M5 标 ✅，M6 下一步）；`docs/07`（M5 实施记录、ADR/门禁事实）；`docs/08`/`docs/10` 中 REF-02/03/12 进度注记（按已有记录追加，不改 CK-20 的 `58 passed`）。
- 同步 `scripts/check_docs_consistency.py` 的表数 / mapping 版本 / 期望输出。

### Task 12：M5 门禁 `scripts/verify_m5.ps1`、全量回归与提交
- 新增 `scripts/verify_m5.ps1`：docs consistency → bootstrap_db（dev+test）→ seed_fixtures（幂等）→ M4 报告校验（rule/scripted 300 PASS、live BLOCKED，不重跑 300 条）→ `pytest -q tests/unit tests/integration tests/contract tests/security` → sandbox 启动/关闭 smoke → UAT evidence 校验。
- 回归：M1/M2/M3/M4 既有测试全部通过；M5 新增安全/集成测试通过；`git status` 清理临时文件。
- 提交：单个 M5 commit（例如 `feat(m5): full data governance, six connectors, import/webhook, isolation gate`），汇报真实测试数量、UAT 9 条 PASSED、隔离 0 泄漏结论、遗留项（仅非 M5 项如 live BLOCKED、分析面 100 条）。

## 验收清单（M5 退出）
- [ ] 六类连接器（ERP/OMS/WMS/CRM/FINANCE/CHANNEL）注册、测试连接、能力声明与能力门禁可用
- [ ] 全量 + 游标增量（失败不前进）+ 授权文件导入 `import_only`（进度/重试/死信）
- [ ] Webhook 验签、±300s 时间窗、去重、防重放、同事件异内容隔离
- [ ] 5 类实体映射（product/shop/warehouse/order/customer）显式、隔离、版本化
- [ ] 质量中心缺字段/冲突/延迟/未知态 + 覆盖率/缺失/新鲜度（缺失不填零）
- [ ] 快照来源含规则/指标版本、不可变保留、指标语义层 Decimal
- [ ] 两租户 + 9 角色 + SQL/RAG/缓存/Worker/错误隔离测试 0 泄漏；审计脱敏只追加
- [ ] UAT-01–06 / 24 / 25（+ UAT-22）证据回填 PASSED；`scripts/verify_m5.ps1` 退出码 0