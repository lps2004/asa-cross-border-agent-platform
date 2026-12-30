# M17 工程收口包（Compose 演示栈 / 不变量检查 / 并发竞争测试 / Metrics 与模型退避）实施计划

日期：2026-12-30
状态：已完成（2026-12-30 按 T1→T5 实施并实测验收；见文末“实施结果”）
基线：`main @ 71c5bd5`；当前全量 `477 passed`；结构指纹 `90 表 / 1 视图 / 29 触发器`；`verify_all.ps1` 8 步。
范围决定：只做工程收口，不新增业务模块、权限码、策略版本或数据库迁移；不改 v1–v4 补货规则、schema 1/2 快照格式、冻结数据集和历史评测报告。

## 1. 背景与证据基线

1. **交付栈**：仓库目前没有 Dockerfile / compose；README 的运行方式依赖本机 MySQL `:33306`、Neo4j `:17687`、PowerShell 脚本和 Vite 开发服务。`services/vendor_gateway/run.py` 绑定 `127.0.0.1`。
2. **不变量**：`scripts/verify_all.ps1` 第 2 步已有 seed 计数与图投影哈希/PO=0 检查，但没有统一数据库不变量脚本，也没有“篡改数据必须被检出”的反向测试。`app/rules/snapshot_hashes.py` 与 `app/graph/projection.py` 已有可复算哈希能力，可直接复用。
3. **并发**：目前只有少量线程测试（事件账本、并行调度、SSE）；`ChangeService.decide_gate`、`ExecutionService.apply_change` 已有条件更新/行锁，但 `AlertService.claim`（`app/decisions/alerts.py`）先读状态再 `UPDATE ... WHERE status='OPEN'`，未检查 `rowcount`，并发抢占时可能双成功或重复写审计。M17 用真实并发用例验证，并修复暴露出的竞态。
4. **可观测与模型**：`app/api/main.py` 已有 `/health`、`/ready`、`X-Trace-Id` 和结构化访问日志，但没有 `/metrics`；`ModelConfig.max_retries=1`，`ModelGateway._call_live`（`app/intelligence/model_gateway.py`）遇到 429/5xx/timeout 后直接 `continue`，没有退避等待。

## 2. 边界与明确不做

- 不做完整 JWT / refresh cookie / 登录限流，保留 ASA 现有 fixture 身份模型。
- 不拆独立 AI Harness 服务，不引入 outbox。
- 不做通用 HTTP `Idempotency-Key` 中间件、真实模型红队与 `--repeat 3` 报告；这些保留为后续可选增强。
- 不接真实生产平台/凭据；不新增数据库迁移；不修改旧补货策略、旧快照、旧评测报告和冻结数据。
- Compose 只新增“一键演示栈”，不替换本地开发与测试流程。

## 3. 任务拆分

### T1 Docker Compose 一键演示栈（含 CI compose-build）

交付物：

- `Dockerfile`：Python 3.13-slim，安装 `requirements.txt`，默认运行 Runtime API。
- `web/Dockerfile`：Node 24 + pnpm 11.5.0 构建，Nginx 静态托管；`web/nginx.conf` 提供 SPA fallback，代理 `/api`、`/ready`、`/health` 到 `runtime:8030`，对 SSE 关闭代理缓冲（`proxy_buffering off`）。
- `compose.yaml`：`mysql`（mysql:8.0.46）、`neo4j`（neo4j:5.26）、`bootstrap`（一次性）、`runtime`、`vendor-gateway`、`web` 六个服务，带健康检查与依赖条件；MySQL/Neo4j 不映射宿主端口，Runtime/Web/Vendor 宿主端口用变量可覆盖（默认 `8030` / `5174` / `8051`）。
- `scripts/compose_bootstrap.py`：等待 MySQL/Neo4j 可用后依次执行 `init_neo4j_roles.py`、`check_neo4j_ready.py`、`bootstrap_db.py --env dev`、`seed_fixtures.py --env dev`、`seed_m2.py --dev-only`、`seed_supply.py --env dev`、`seed_trade.py --env dev`、`seed_m3.py --dev-only`、`build_graph_projection.py --database asa_intel`；只调用现有脚本，不改 seed 逻辑。
- `.dockerignore`：排除 `.git`、虚拟环境、`web/node_modules`、运行时数据与日志。
- `.github/workflows/ci.yml` 新增 `compose-build` job：仅执行 `docker compose config -q` 与 `docker compose build`，不启动整套服务。

TDD 步骤：

1. 先写 `tests/unit/test_m17_delivery_stack.py` 静态合同测试（不依赖 Docker daemon）：断言 compose 服务/健康检查/依赖关系/SSE 关闭缓冲/数据库不映射宿主端口、Dockerfile 使用 `requirements.txt` 与 `pnpm install --frozen-lockfile`、`.dockerignore` 排除 `web/node_modules`、bootstrap 脚本包含现有 seed 顺序。
2. 运行测试确认失败后，再实现上述文件。
3. 在 Windows 本机用真实 Docker 验证：`docker compose config -q`、`docker compose build`、`docker compose up -d`（若 5174/8030 被本地服务占用，用 `ASA_WEB_PORT` / `ASA_RUNTIME_PORT` / `ASA_VENDOR_PORT` 覆盖跑通）、等待 `http://127.0.0.1:<runtime>/ready` 与 Web 页面可用，再 `docker compose down -v` 清理测试卷。
4. README 增加 Compose 快速启动、端口覆盖、演示数据与停止/清卷说明。

验收口径：Compose 配置合法、镜像可构建、栈可启动并返回 `/ready`；现有本地启动流程和前端源码不被改动。

### T2 不变量检查与“篡改必失败”反向测试

交付物：

- `app/quality/invariants.py`：只读检查逻辑，返回结构化违规列表（检查码、对象、说明）。
- `scripts/check_invariants.py`：CLI 支持 `--env dev|test|all`，全部通过输出 `OK: invariants clean`，有违规打印明细并以非零退出。
- `tests/integration/test_m17_invariants.py`：反向篡改用例（仅操作 test 库，结束恢复）。
- `scripts/verify_all.ps1` 第 2 步在 canonical seed 后调用不变量检查；CI 在 bootstrap/seed 后同样调用。

检查项（以现有状态机与 canonical seed 为口径，不新增业务约束）：

1. **Supply**：所有 `inventory_snapshots` 按 schema 1/2 复算哈希并与存储值一致（schema 1 沿用 `meta.as_of_frozen`）；schema 2 满足 `reserved + frozen + unusable <= on_hand`；`inventory_receipt_facts` 满足 `qualified <= received`。
2. **Control**：每个 session 最多一个 `active=1` 的 run；每个 run 的 `events.seq` 从 1 连续无缺口且 `(run_id, seq)` 不重复；`mutation_receipts` 的 `pending/completed` 与 `response_status/response_json/completed_at` 字段一致、无半完成行；gate/change/task/execution 的字段与状态链路符合现有服务允许的映射；执行 `SUCCEEDED` 必有回执，`FAILED` 必有错误码。
3. **跨 schema 回执**：control `executions` 的补给/售后动作能在对应 supply `replenish_executions` 或 trade `executions` 找到回执；`changes.status='APPLIED'` 必有 `SUCCEEDED` 执行和对应域回执；本地域回执能回链到 control execution（若 canonical seed 存在合法独立历史记录，先核实并只把真实不变量写入检查，不制造误报）。
4. **Intel**：`graph_projections` 为 `READY` 的投影复用 `collect_graph` 复算 hash 与节点/边数；`analysis_tasks` 的终态（`COMPLETED/FAILED/BLOCKED/DEGRADED`）必须有 `finished_at`，非终态必须为空，且 `report_id`/`snapshot_id` 引用存在；`alerts` 的 `OPEN/CLAIMED/CLOSED` 字段一致（claimed 必有 claimed_by/claimed_at，closed 必有 closed_at）；`quality_issues` 的 `RESOLVED` 必有 `resolved_at`；`effect_records.status='OBSERVED'` 必有 `observed_json`。

TDD 步骤：

1. 先写集成测试：canonical test 库检查通过；逐项篡改并断言检出：
   - 改一条 `inventory_items` 数量 → 快照哈希违规（恢复原值）；
   - 改一条 `graph_projections.hash` → 图哈希违规（恢复原值）；
   - 插入一条字段不完整的 `mutation_receipts` → 违规（删除）；
   - 插入一条 `COMPLETED` 但 `finished_at IS NULL` 的临时 `analysis_tasks` → 违规（删除）；
   - 插入一条无 execution 的 `changes.status='APPLIED'` 或 `SUCCEEDED` 但无本地域回执的 execution → 违规（清理临时行）；
   - 每个篡改用例结束都恢复 test 库并再次确认检查通过；禁止修改 dev 库。
2. 再实现检查模块与 CLI，运行 `check_invariants.py --env all` 对齐 canonical dev/test 数据。
3. 接入 `verify_all.ps1` 与 CI，更新 README/文档说明。

验收口径：canonical dev/test 检查全绿；所有篡改用例能稳定检出；无新表、无迁移、结构指纹保持 `90/1/29`。

### T3 真并发竞争测试与竞态修复

交付物：

- `tests/integration/test_m17_concurrency.py`：使用 `threading.Barrier` + 每线程独立连接/服务实例，在真实 MySQL test 库上制造竞争。
- 若测试暴露竞态，只做最小修复（修复 `AlertService.claim/close` 的原子抢占/行锁/`rowcount` 检查；必要时加固 gate/apply 的条件更新），不改变既有状态机对外契约。

用例：

1. **同 session 并发建 run**：两个线程同时 `ExecutionControl.create_run(session_id, ...)`，仅一个成功，另一个 `RUN_ALREADY_ACTIVE`，DB 只有一个 `active=1`。
2. **并发审批同一 gate**：两个 MANAGER（如 A-01/A-02）同时 approve/reject 同一 PENDING gate；只有一个真实状态迁移；只写一条 `gate.decided` 事件；run 的 `consumer_generation` 只递增一次；gate 终态不可再改。
3. **并发 apply 同一已批准 change**：两个 X01 线程同时 `apply_change`；只产生一条 execution、一次外部域写入（采购单/退款/改址记录数=1）、一条 `execution.started` 事件；另一个得到幂等重放或 `CHANGE_NOT_APPLYABLE`，不重复写。
4. **并发 claim 同一 OPEN 预警**：两个用户同时 `AlertService.claim`；只能一个成功成为 `claimed_by`，另一个 `FORBIDDEN`；`alert_claim` 审计只写一条；同一用户重复调用保持既有幂等返回，不重复审计。
5. **并发 close 与 claim**：验证一先一后串行化，最终状态与 `claimed_at/closed_at` 一致，不出现双写审计。

TDD 步骤：

1. 先写并发测试并运行，确认当前 `AlertService.claim` 等竞态能被稳定复现（预计至少 claim 用例失败）。
2. 修复竞态：`AlertService.claim/close` 使用事务 + `SELECT ... FOR UPDATE` 或带 `rowcount` 检查的条件更新，再复读结果；保持错误码与现有接口语义。
3. 重复运行并发用例 3–5 轮确认不抖动；跑 M4/M6/M7 相关既有测试确认无回归。

验收口径：所有并发用例稳定通过，真实 MySQL 下无重复外部写、重复事件或重复审计；既有 477 测试不回归。

### T4 `/metrics` 可观测性、可选 Bearer 鉴权与模型重试退避

交付物：

- `app/infrastructure/metrics.py`：线程安全进程内计数注册表 + Prometheus 0.0.4 文本渲染（手写格式，不新增依赖），包含：
  - `asa_http_requests_total{method,path,status}`、`asa_http_request_duration_seconds_sum/count{method,path,status}`；
  - `asa_model_calls_total{mode,purpose,outcome}`、`asa_model_retries_total{mode,purpose}`、`asa_model_tokens_total{mode,kind}`、`asa_model_degraded_total{reason}`；
  - 每次抓取从 DB 聚合的 gauge/counter：`asa_analysis_tasks{status,mode}`、`asa_runs{status,active}`、`asa_gates{kind,status}`、`asa_executions{state,verify_state}`、`asa_alerts{status}`、`asa_analysis_snapshots{status}`、`asa_graph_projections{status}`、`asa_quality_issues{status}`、`asa_mutation_receipts{status}`。
- `app/api/routes/observability.py`：`GET /metrics`（不进入 OpenAPI）：
  - 设置 `ASA_METRICS_TOKEN` 时，要求 `Authorization: Bearer <token>`（常数时间比较），缺失/错误返回 401 + `WWW-Authenticate: Bearer`；
  - 未设置 token 时，dev/test 允许匿名访问；`ASA_ENV` 为 `prod`/`production` 时返回 503 `METRICS_TOKEN_NOT_CONFIGURED`；
  - DB 聚合失败返回 503，不泄露连接串/密钥；不输出 PII 标签。
- `app/api/main.py`：trace middleware 记录 HTTP 指标（路径优先取路由模板，未匹配用 `unmatched` 降低基数）；注册 observability 路由。
- `app/intelligence/model_gateway.py`：`ModelConfig` 增加 `retry_backoff_s`（env `ASA_LLM_RETRY_BACKOFF_S`，默认 `0.5`，下限 0），`ModelGateway` 支持注入 `sleep_fn`（默认 `time.sleep`）；`_call_live` 对当前可重试错误（429/5xx/timeout/transport/invalid payload）重试前做指数退避（`min(5.0, base * 2**attempt)`），最后一次重试、不可重试 4xx 和切换 fallback 模型前不额外等待；记录模型调用/重试/token/降级指标；`ModelResponse` 字段与对外行为不变。
- `.env.example` 增加 `ASA_LLM_RETRY_BACKOFF_S=0.5` 与 `ASA_METRICS_TOKEN=`。

TDD 步骤：

1. 先写 `tests/unit/test_m17_metrics.py`：标签转义/HELP/TYPE 输出、计数器累加与测试重置；`tests/unit/test_m17_model_retry_backoff.py`：429→200、timeout→200、max_retries=2 的等待序列（0.5、1.0）、最终失败不 sleep、401 不重试、fallback 模型仍可用、env 解析、指标累加。
2. 先写 `tests/contract/test_m17_observability.py`：dev 无 token 200 且包含主要指标名、配置 token 后错误/缺失 401 与正确 token 200、`ASA_ENV=production` 无 token 503、DB 聚合指标来自 test 库；并更新/确保既有 `test_m12_observability.py` 全过。
3. 运行测试确认失败，再实现 metrics 模块、路由、middleware 记录与 ModelGateway 退避。
4. 手工验证：启动本地 Runtime API 后 `curl http://127.0.0.1:8030/metrics`（以及带 Bearer 的 401/200 与 prod 503 行为）。

验收口径：`/metrics` 输出符合 Prometheus 文本格式；生产无 token 安全降级；重试退避测试使用注入的 sleep，不拖慢测试；现有模型调用/降级测试不回归。

### T5 文档、门禁同步与最终验收

1. 更新 `scripts/verify_all.ps1`：第 2 步接入 `check_invariants.py --env all`（保持 8 步编号），并把全量 pytest 预期数量从 `477` 更新为实测总数。
2. 更新 `.github/workflows/ci.yml`：新增 `compose-build` job；bootstrap 后执行不变量检查；更新 backend job 名称与 grep 的 pytest 数量。
3. 文档与门禁 token：更新 `README.md`、`docs/03_架构设计说明书.md`、`docs/12_演示脚本.md`、`docs/13_面试材料.md`、`docs/14_简历项目条目与面试速记.md`、`scripts/check_docs_consistency.py`，写清 Compose 启动、`check_invariants.py`、`/metrics`、模型退避与并发测试真实结果；本计划文件在完成后补“实施结果”并改状态为已完成。
4. 验证顺序（完整实测，不省略）：
   - `python scripts/check_invariants.py --env all`
   - 定向测试：M17 新测试 + `test_m2_model_gateway.py` + M4/M6/M7/M12/M16 相关测试
   - `pnpm verify`（前端源码不变也跑）；`PLAYWRIGHT_CHANNEL=chrome pnpm test:e2e`
   - `D:\python3.13\python.exe scripts\seed_demo_in_transit.py --restore`
   - 全量 pytest，记录真实 passed 数
   - `pwsh -NoProfile -File scripts/verify_all.ps1`（8 步全过，结构指纹 `90/1/29`）
   - Compose 真实验证：`docker compose config -q`、`docker compose build`、`docker compose up -d`（必要时覆盖宿主端口）、curl `/ready` 与 `/metrics`、Web 可访问，然后 `docker compose down -v`
   - 更新数量 token 后再跑受影响门禁与最终 `verify_all.ps1`
5. 全部通过后提交并推送 `origin main`，用 `gh run watch` 确认 CI 所有 job（含新增 compose job）全绿；交付时如实列出实测数量、命令与边界。

## 4. 风险、恢复与回滚

- **Compose 端口冲突**：默认端口 8030/5174/8051 与本地开发一致；验证时若被占用，用环境变量覆盖宿主端口；MySQL/Neo4j 不暴露宿主端口，Compose 使用独立命名卷，`down -v` 只清理 Compose 自己的测试卷。
- **不变量误报**：先对 canonical dev/test 全量跑通，任何与现有合法历史数据冲突的检查都先核实，只保留真实不变量；不为了通过而放宽检查。
- **并发测试抖动**：使用 Barrier 与固定时间戳，避免依赖 sleep 竞速；失败时先查是否真实竞态再修复，不删除并发用例；篡改负向测试只动 test 库并保证 finally 恢复。
- **Metrics 鉴权与退避**：token 只从 env 读取、不写入日志；production 无 token 返回 503 而不是静默开放；退避等待可注入、默认上限 5s，测试不真实睡眠。
- **范围守卫**：若并发测试暴露需要改变业务状态机、表结构或权限模型的深层问题，先停下向用户汇报确认，不在 T3 内扩大改造成业务重构。

## 5. 最终验收口径

- 现有 477 测试全部保持通过，新增 M17 测试全部通过，无 skipped；具体新总数以实测为准并回填到 `verify_all.ps1`、CI 与文档 token。
- 结构指纹保持 `90 表 / 1 视图 / 29 触发器`；无新迁移；旧 v1–v4 策略、schema 1/2 快照、冻结数据集和历史评测结果不变。
- `check_invariants.py --env all` 通过且篡改测试可检出。
- Compose 配置、镜像构建和一次真实启动冒烟通过；CI 新增 `compose-build` 全绿。
- `/metrics` 可抓取、可选 Bearer 生效、生产无 token 返回 503；模型重试退避单测通过。
- 并发用例稳定通过，不出现重复外部写、重复事件或重复审计。
- `verify_all.ps1` 8 步全过；GitHub Actions 所有 job 全绿。

## 6. 实施结果（2026-12-30）

- **T1 Compose 演示栈**：新增 `Dockerfile`、`web/Dockerfile`、`web/nginx.conf`、`compose.yaml`、`scripts/compose_bootstrap.py`、`.dockerignore`、`web/.dockerignore` 与静态合同测试 `tests/unit/test_m17_delivery_stack.py`（5 passed）；CI 新增 `compose-build` job。实现与计划差异：`web/Dockerfile` 需一并 COPY `web/pnpm-workspace.yaml`（`allowBuilds: esbuild: true`，否则 pnpm 报 `ERR_PNPM_IGNORED_BUILDS`），并新增 `web/.dockerignore` 控制构建上下文；`compose_bootstrap.py` 需把仓库根 `ROOT` 加入 `sys.path`（容器内脚本目录是 `/app/scripts`，否则 `from app.graph.config ...` 报 `ModuleNotFoundError: No module named 'app'`）。实测 `docker compose build` 四个镜像（`asa-runtime`/`asa-bootstrap`/`asa-vendor-gateway`/`asa-web`）成功，以 `ASA_RUNTIME_PORT=18030`、`ASA_WEB_PORT=15174`、`ASA_VENDOR_PORT=18051` 运行 `docker compose up -d` 后六服务健康，`/ready` 200、`/metrics` 200 且含 READY 图投影 gauge、Web 页面 200 且含 SPA 根节点、经 Nginx 代理 `/ready` 200；随后 `docker compose down -v` 清理专属卷。
- **T2 不变量检查**：新增 `app/quality/invariants.py`、`scripts/check_invariants.py`（`--env dev|test|all`，8 类只读检查）、`tests/integration/test_m17_invariants.py`（6 passed：canonical 通过 + supply 快照篡改、graph_projection hash 篡改、mutation_receipt 坏行、analysis_task 终态坏行、删 execution 导致 `control_applied_missing_execution` + `cross_schema_receipt`，均恢复现场；graph 篡改用例在测试库缺少 canonical 快照/投影时先幂等 seed 并重建）。实际脚本输出 `OK: invariants clean (env=..., checks=8)`；已接入 `verify_all.ps1` 第 2 步与 CI bootstrap 后。
- **T3 并发与竞态修复**：新增 `tests/integration/test_m17_concurrency.py`（6 passed：同 session 并发 create_run、并发 decide_gate、并发 apply_change、不同用户并发 claim alert、同用户并发 claim 幂等、并发 close vs claim）。修复三处真实竞态：① `AlertService.claim/close` 事务 + `SELECT ... FOR UPDATE` + 条件更新/rowcount/审计原子提交（`autocommit` 参数）；② `ExecutionControl.create_run` 并发首次建 session 用 `INSERT ... ON DUPLICATE KEY UPDATE`，后续唯一活跃 run 冲突稳定映射 `RUN_ALREADY_ACTIVE`；③ `ExecutionService.apply_change` 并发重复调用看到 `EXECUTING` 时直接返回当前执行快照（`reused=True`），不再顺手调用 `poll_receipt` 把进行中的域写入误标 `UNKNOWN`（修复前定向压测 15 次出现 4 次双 UNKNOWN，修复后连续 10 次通过）。旧相关回归 13 passed。
- **T4 Metrics 与模型退避**：新增 `app/infrastructure/metrics.py`、`app/api/routes/observability.py`、`tests/contract/test_m17_metrics.py`（3 passed）与 `tests/unit/test_m17_model_backoff_metrics.py`（6 passed）；`app/api/main.py` 按路由模板记录 HTTP 指标并注册 `/metrics`；`ModelConfig.retry_backoff_s` / `ASA_LLM_RETRY_BACKOFF_S` 默认 0.5、指数上限 5s、可注入 `sleep_fn`；`.env.example` 增 `ASA_METRICS_TOKEN=`、`ASA_LLM_RETRY_BACKOFF_S=0.5`。
- **T5 文档与门禁**：README、`docs/03`、`docs/12`、`docs/13`、`docs/14`、`scripts/check_docs_consistency.py` 已同步 M17 内容与 tokens；`verify_all.ps1` 与 CI 计数从 `477 passed` 更新为实测 **503 passed**（477 + 新 26：交付栈 5 + 不变量 6 + 并发 6 + metrics 契约 3 + 模型退避 6）；结构指纹保持 90 表 / 1 视图 / 29 触发器，无新迁移/权限码/策略版本。测试适配说明：`test_m17_metrics.py` 的 DB 聚合 gauge 断言改为查询测试库实际 `graph_projections` 分组计数比对（避免依赖其他测试清理后的表状态），`test_m17_invariants.py` 的图投影篡改用例改为自建所需 canonical 快照/投影；并发 apply 断言排除 `resolved_from_unknown` 回执收敛路径并将 UNKNOWN 出现视为失败。
- **最终验证**：全量 pytest（见交付汇总）、`seed_demo_in_transit.py --restore`、`pnpm verify`、Playwright 7 条、`verify_all.ps1` 8 步、commit/push 与 GitHub Actions 全绿（结果以最终执行日志与 CI run 为准）。