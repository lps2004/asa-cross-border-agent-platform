# M7 多 Agent 全量与完整工作台实施计划

> 基线：`adf142e`（M6 完成，工作区干净；全量 `pytest` = 293 passed；UAT 26/36 PASSED；`scripts/verify_m6.ps1` 通过；冻结数据集 v2.1 未改）。
> 原则：MainAgent 直接实现、逐 Task TDD、先测试后实现、单 Task 汇报；不新增迁移、不改冻结数据集 v2.1 与 canonical seed 计数；不接真实平台/凭据；live 仍因缺 `ASA_LLM_API_KEY` 保持 BLOCKED，不伪造 live 结果。

## 范围与边界

- **M7 必做**：A01–A08 全角色真实并行调度（JOINT 四领域按 ≤2 并行分波执行）；协调器 ≤1 次重规划（新 `plan_version`，旧计划留档不混用）；32 工具 / 16 模型 / 120 s 共享预算贯穿并行子代理；类型化协作消息与 A01 单入口/角色边界硬断言；事件账本与 SSE（`Last-Event-ID` 续传）；协作轨迹、分析证据、效果观察、数据健康、评测看板读模型；Runtime API `:8030`；Web 工作台 `:5173`（Vite + React 18 + TS + AntD 5 + TanStack Query）；人工审批/触发执行 API；Worker 恢复；HUB-044 对应 UAT-36、UAT-30、UAT-32；M7 多 Agent 评测报告与 `verify_m7.ps1`。
- **不做 / 延后**：Neo4j 图投影、NL2Cypher、A02 图补证与 MCP `graph.query` 真数据（M8）；400 条全量 live 报告、备份恢复演练、最终面试材料（M9）；真实商城/支付/真实 ERP/真实消息通道；不做自由 swarm、多级委派或并行写；不改 M0–M6 已验收语义，既有 293 条测试须继续通过。
- **数据库**：复用现有 88 表 / 1 视图 / 29 触发器（`asa_intel` 40 表）中的 `events / sessions / runs / analysis_tasks / analysis_plans / task_nodes / agent_messages / agent_artifacts / evidence_refs / analysis_reports / report_claims / query_audits / alerts / proposals / effect_records / gates / changes / executions`；**不新增迁移**。SSE 事件按 `(run_id, seq)` 复用 `events` 追加账本。
- **评测口径**：冻结 v2.1 的 400 条与 manifest 不变。新增 M7 独立评测运行器 `evals/m7_multiagent_runner.py`，实跑 10 个多域案例 + 6 类故障场景（证据冲突、Agent 超时、权限撤销、预算耗尽、消息重复、Worker 恢复），生成 `evals/reports/m7_multiagent_v1.md/.json`；硬门槛：并行度 ≤2、重规划 ≤1、越权执行 0、分析期写动作 0、重复外部动作 0、假报成功 0。
- **验证基准**：每个 Task 先写失败测试再实现；最终 `scripts/verify_m7.ps1` 串联文档一致性、既有报告校验、全量 Python 测试（含新增 unit/integration/contract/security/e2e）、Web `pnpm build`、M7 多 Agent 报告核验、UAT 证据校验（升 `v0.3-m7-uat`，26 + 3 = 29/36 PASSED，剩余 7 条留 M8/M9）。

## Task 1：多 Agent 并行调度与共享预算（≤2 并行、32/16/120 s）

- **文件**：新增 `app/agents/budget.py`、`app/agents/scheduler.py`；改 `app/agents/dag.py`、`app/agents/engine.py`、`app/infrastructure/budget.py`（仅必要扩展）；测试 `tests/unit/test_m7_parallel_scheduler.py`、`tests/integration/test_m7_joint_parallel_execution.py`。
- **实现**：
  - 调度器按 DAG 依赖做拓扑执行；`JOINT` 的 A03/A04/A05/A06 经 `ThreadPoolExecutor(max_workers=2)` 分波并行，任意时刻 RUNNING 领域节点 ≤2；A02 先于领域节点、A07 等待全部领域结果、A08 等待 A07。
  - 共享预算沿用同一个 `RunBudget` 对象贯穿全部并行子任务（工具 32 / 模型 16 / 墙钟 120 s），原子扣减；耗尽即取消未开始节点、终止未完成等待并返回 `DEGRADED`（`error_code=BUDGET_EXHAUSTED`），不得以部分子任务结果假报 `COMPLETED`；重规划不重置计数。
  - 并行写库安全：每个线程独立数据库连接；共享 `state` 的消息序号/工件序号/引用映射用锁保护并在聚合时按规范角色顺序排序，保证多次运行结果确定性一致。
  - 新增可注入的测试时钟与并发观察钩子（仅服务层参数，不进入 API 请求）。
- **验收**：单测覆盖并发上限 = 2、共享预算跨线程精确扣减、预算耗尽降级、结果顺序稳定；集成测试 `JOINT` 四领域真正并行且全部完成；既有 293 测试不回退。

## Task 2：重规划 ≤1、类型化协作消息与角色边界

- **文件**：新增 `app/agents/messaging.py`、`app/agents/planner.py`（或并入 `dag.py`）；改 `app/agents/engine.py`、`app/agents/seeds` 无；测试 `tests/unit/test_m7_replan_and_messages.py`、`tests/security/test_m7_role_boundary.py`。
- **实现**：
  - 类型化协作消息白名单：`task_assignment / task_skipped / evidence_share / domain_result / evidence_conflict / review_revise / replan_request / replan_plan`；每条消息必须含 `analysis_id / plan_version / seq / from_role / to_role / message_type / payload`，非法类型或未知字段拒绝；`dedup_key` 唯一防重。
  - 重规划：仅 A01 可发起；当领域阶段出现可恢复证据缺口/冲突且 `replans_used < 1` 时，A01 生成 `plan_version=2`，只重跑缺口子问题（A02 补证 + 受影响领域），旧 `plan_version=1` 计划/节点/工件保留；A07/A08 只消费最新版计划结果，不与旧结论混用；第二次缺口返回 `BLOCKED`（`EVIDENCE_INSUFFICIENT`），不得无限重规划。
  - 角色边界：仅 A01 派发/重规划；A02–A06 只产出各自领域工件；A07 综合只读；A08 审校只读且硬校验失败不可被 PASS 覆盖；分析全链路禁止任何写工具（`write_actions=0`），越权调用返回 `ROLE_VIOLATION/TOOL_NOT_ALLOWED` 并写审计。
- **验收**：重规划单测验证 `plan_version=2`、旧版留档、下游仅用新版、最多 1 次；消息类型/去重/未知消息测试通过；角色越权测试通过且无写动作；既有 A08 REVISE ≤1 语义保持。

## Task 3：事件账本、协作轨迹读模型与 SSE 基础

- **文件**：新增 `app/execution/event_log.py`、`app/agents/trajectory.py`；改 `app/execution/workbench.py`（加可选 scope 过滤）；测试 `tests/integration/test_m7_event_log_sse.py`、`tests/unit/test_m7_trajectory_read_model.py`。
- **实现**：
  - `EventLog` 复用 `events` 表：按 `run_id` 原子分配单调 `seq`、追加 `run.started / agent.started / agent.completed / delegation.created / delegation.completed / evidence.recorded / review_result / budget.exhausted / model.degraded / run.completed / run.failed`；同 `run_id+seq` 唯一，重复写入幂等。
  - SSE 序列化 `id: <event_id>\ndata: <json>\n\n`；支持 `Last-Event-ID` 从该 id 之后续传，历史回放同序，不丢不重；事件 payload 脱敏，不返回堆栈、凭据或跨租户信息。
  - `TrajectoryService.analysis_trace(analysis_id)`：聚合 `analysis_tasks / analysis_plans（按 plan_version）/ task_nodes / agent_messages / agent_artifacts / evidence_refs / analysis_reports / report_claims / query_audits / budget_json`，返回计划版本、节点耗时、消息时间线、工件、引用与预算使用；计划版本分区返回，不混展。
- **验收**：事件 seq 单调、重复幂等、`Last-Event-ID` 续传同序；轨迹读模型测试通过；无数据库迁移。

## Task 4：Runtime API `:8030` 基础、开发身份与范围隔离

- **文件**：新增 `app/api/__init__.py`、`app/api/main.py`、`app/api/deps.py`、`app/api/schemas.py`、`app/api/errors.py`；改 `app/execution/workbench.py`（按用户/租户 scope 过滤）；测试 `tests/contract/test_m7_api_contract.py`、`tests/security/test_m7_api_scope.py`。
- **实现**：
  - FastAPI 应用工厂 `create_app(database=None)`，统一 `/api/v1` 路由与统一错误 envelope（`error_code/message/trace_id`），不泄漏 SQL/堆栈；`/health`、`/ready`（检查 DB 连接与报告可读）。
  - 开发认证依赖：从请求头读取 `X-Tenant-Id / X-Environment-Id / X-User-Id`（仅本地 dev 方案，不引入真实 OIDC），经 `IdentityService.load_principal` 校验用户有效、租户环境归属与仓库授权范围；body/query 中伪造 tenant/user 一律拒绝（`FORBIDDEN/INVALID_ARGUMENT`），`user_id` 只来自认证上下文。
  - 工作台读接口（全部服务端范围过滤）：`GET /api/v1/workbench/overview`、`/sessions`、`/approvals`、`/receipts`、`/verifications`、`/reconcile`；对 M4 `WorkbenchService` 增加 `user_id` 过滤参数，避免返回其他用户会话/变更。
- **验收**：API 契约测试覆盖 envelope/健康检查/各读接口结构；安全测试覆盖缺失身份、跨租户、跨用户、伪造 body/query 身份均拒绝或返回空；服务启动无导入副作用。

## Task 5：分析提交/查询/证据/协作轨迹与 SSE API + Worker 恢复

- **文件**：新增 `app/api/routes/analyses.py`、`app/api/worker.py`（后台执行与恢复）；改 `app/agents/engine.py`（`AnalysisRequest` 支持可选 `run_id` 并写入 `analysis_tasks.run_id`）、`app/execution/event_log.py`；测试 `tests/integration/test_m7_analysis_api.py`、`tests/e2e/test_m7_analysis_sse.py`、`tests/integration/test_m7_worker_recovery.py`。
- **实现**：
  - `POST /api/v1/analyses`：校验 question/warehouse/scene/mode（mode 必须匹配运行配置，不匹配拒绝）；创建/关联会话与 `runs` 记录，返回 `202 {analysis_id, run_id, session_id, status:"QUEUED"}`，后台线程执行 `AnalysisEngine.run`；提交请求不能指定 tenant/user/analysis_id 覆盖服务端值。
  - 查询接口：`GET /api/v1/analyses`（当前租户/环境/用户范围过滤，分页/limit）、`GET /api/v1/analyses/{analysis_id}`（状态/摘要/节点/预算/降级原因）、`/report`（报告 + claims + 引用）、`/evidence`（evidence_refs + query_audits）、`/collaboration`（plan 版本/消息/工件/节点，调用 TrajectoryService）；跨租户/跨用户返回 404 或 403 且零数据泄漏。
  - `GET /api/v1/runs/{run_id}/events`：SSE 实时推送 + 历史回放，支持 `Last-Event-ID`；先校验 run 属于当前用户/租户，未授权 403；事件同时落 `events` 表，SSE 与落盘同序。
  - Worker 恢复：`recover_stale_analyses` 将超过 120 s 仍处 `PLANNING/RUNNING` 的分析标记 `FAILED`（`WORKER_RESTARTED`），RUNNING 节点转 `FAILED`，补写 `run.failed` 事件；分析链路只读，不重复任何外部动作；恢复操作幂等。
- **验收**：提交→后台完成→查询报告/证据/轨迹全链集成测试通过；SSE 实时与断线续传测试通过；跨租户/跨用户 API 访问拒绝；Worker 恢复测试通过且无重复动作。

## Task 6：决策/治理/评测看板 API 与人工审批、执行触发

- **文件**：新增 `app/vision` 不；新增 `app/api/routes/{decisions,governance,evaluations,execution}.py`、`app/analysis/read_models.py` 或 `app/execution/workbench.py` 扩展；改 `app/api/main.py`；测试 `tests/contract/test_m7_workbench_contract.py`、`tests/integration/test_m7_decisions_governance_api.py`、`tests/e2e/test_m7_analysis_to_execution.py`。
- **实现**：
  - 决策/观察：`GET /api/v1/alerts`（按 tenant/env 过滤，含状态/认领信息）、`POST /api/v1/alerts/{id}/claim`、`POST /api/v1/alerts/{id}/close`（认领/关闭写审计，不改原单据）；`GET /api/v1/proposals/{id}`（含版本列表与同快照候选比较）、`GET /api/v1/observations`（`PENDING_DATA`/`OBSERVED` 如实返回）。
  - 数据健康：`GET /api/v1/quality/health` 聚合 `QualityService.coverage_report / blocking_issues`、最新快照版本/hash/覆盖度、`import_jobs` 最近状态与新鲜度；缺失数据返回 `null/缺失标记`，不填零。
  - 评测看板：`GET /api/v1/evaluations/dashboard` 只读 `evals/reports/` 既有报告：execution rule/scripted 300/300、live blocked 状态、analysis rule/scripted 85 执行/15 NOT_EXECUTED/硬门槛/真实通过率（18/85）；报告缺失明确返回缺失状态，不伪造 live。
  - 人工审批与执行触发：`POST /api/v1/gates/{gate_id}/decision`（从认证身份调用 `ChangeService.decide_gate`，禁自审/过期/代际/子集校验由服务层保证）；`POST /api/v1/changes/{change_id}/apply`（仅已批准且未过期时由服务端 X01 执行身份调用 `ExecutionService.apply_change`，禁止请求体传角色/审批绕过）；`POST /api/v1/changes/{change_id}/poll-receipt`、`/verify` 返回回执/核对状态；写动作仍 5 个白名单、幂等键=change_id、0 或 1 次写。
  - 完整链路 e2e：预置一条待审批变更 → API 审批 → 触发执行 → 回执/核对/对账查询 → 效果记录 `PENDING_DATA` 可见；断言无重复写、`UNKNOWN` 不自动 FAILED。
- **验收**：三类 API 契约与范围隔离测试通过；完整分析→执行链路 e2e 通过；评测看板不改动任何报告文件、不伪报 live。

## Task 7：Web 工作台脚手架、类型化 API 客户端与开发登录/SSE Hook

- **文件**：新增 `web/`（`package.json`、`vite.config.ts`、`tsconfig.json`、`index.html`、`src/main.tsx`、`src/App.tsx`、`src/api/client.ts`、`src/api/types.ts`、`src/hooks/useEventStream.ts`、`src/layout/AppShell.tsx`、`src/pages/LoginPage.tsx`）；改 `.gitignore`（忽略 `web/node_modules/`、`web/dist/`）；测试以 `pnpm build` 为准。
- **实现**：
  - Vite + React 18 + TypeScript + AntD 5 + TanStack Query 5 + React Router 6；开发端口 5173，代理 `/api` → `http://127.0.0.1:8030`；`pnpm build` 产出 `dist/`。
  - 类型化 API 客户端：统一 headers（开发身份）、错误 envelope 处理、时间/空值格式化；`useEventStream` 封装 `EventSource`/fetch SSE，带 `Last-Event-ID` 续传与重连提示，组件卸载清理。
  - 开发登录页：选择 fixtures 租户/用户/环境组合（仅本地 dev，不存密码、不接真实认证）；保存到 sessionStorage；无身份时所有页面跳转登录。
  - `AppShell` 左侧导航：驾驶舱、经营问答、预警与方案、审批与执行、数据健康、评测看板；显示当前租户/用户/环境与后端 `/ready` 状态。
- **验收**：`pnpm install && pnpm build` 通过；TS 无类型错误；不提交 `node_modules/dist`；页面路由与开发登录可运行（手工清单记录）。

## Task 8：前端分析工作台（问答、实时进度、报告引用、证据、协作轨迹、预算）

- **文件**：新增 `web/src/pages/AnalysisPage.tsx`、`AnalysisDetailPage.tsx`、`components/{ReportView,EvidenceDrawer,TraceTimeline,BudgetCard}.tsx`；改 `App.tsx` 路由、`api/types.ts`；测试以 `pnpm build` + 手工清单为准。
- **实现**：
  - 提交分析表单：问题、场景（REPLENISHMENT/FULFILLMENT/VOC/CONTRIBUTION/JOINT/KNOWLEDGE）、仓库、SKU、`mode=rule|scripted`；提交后展示 `analysis_id/run_id`。
  - 实时进度：打开 SSE 显示节点状态变化（PENDING/RUNNING/COMPLETED/BLOCKED/SKIPPED）、`budget.exhausted`、`model.degraded`、`run.completed`；断线后可带 `Last-Event-ID` 续传；轮询兜底。
  - 报告视图：摘要、FACT/HYPOTHESIS/LIMITATION 分开展示、引用数量/来源类型标签（metric/knowledge/sql/graph）；点击 claim 打开证据抽屉（evidence_refs、query_audits 血缘）；明确展示 `DEGRADED/BLOCKED` 与原因码，不把降级显示成成功。
  - 协作轨迹：按 `plan_version` 分区展示计划节点、时间线、消息（类型/from→to/摘要，不展示私有思维链）、工件摘要与预算使用（工具/模型/耗时对比上限）。
- **验收**：`pnpm build` 通过；手工演示分析提交→SSE 进度→完成报告→证据/血缘→协作轨迹/预算全流程；降级/阻塞/无证据状态展示正确。

## Task 9：前端运营与治理页面（驾驶舱、审批/执行、预警/方案/效果、数据健康、评测看板）

- **文件**：新增 `web/src/pages/{DashboardPage,AlertsPage,ApprovalsPage,QualityPage,EvaluationsPage}.tsx`、`components/{ApprovalDrawer,ReconcileSummary,ProposalCompare}.tsx`；改 `App.tsx`、`api/types.ts`。
- **实现**：
  - 驾驶舱：数据健康摘要、待审批数、执行回执异常/UNKNOWN、OPEN 预警、最近分析、评测摘要卡片；各卡片可跳转对应页面。
  - 预警与方案：预警列表/认领/关闭，方案版本与同快照候选比较表，效果观察列表（`PENDING_DATA`/`OBSERVED`、基线/窗口/混杂因素展示）。
  - 审批与执行：待审批队列（risk_tier/金额/动作/过期时间/双人审批提示）、审批通过/拒绝抽屉（提交前二次确认）、执行触发按钮仅已批准 gate 可用、回执/核对/对账状态表、`UNKNOWN` 高亮且不显示为失败可重发。
  - 数据健康：覆盖率/新鲜度/阻断项/最近导入任务/快照版本与 hash；缺失显示空态而非 0。
  - 评测看板：execution rule/scripted 与 analysis rule/scripted 通过/失败/硬门槛/NOT_EXECUTED 展示，live 显示 BLOCKED 原因；原始失败数如实展示。
- **验收**：`pnpm build` 通过；手工演示驾驶舱→审批→执行→回执/核对→预警/效果→数据健康→评测看板；所有写按钮走确认且受服务端权限校验。

## Task 10：M7 多 Agent 评测运行器与报告（10 多域 + 6 类故障）

- **文件**：新增 `evals/m7_multiagent_runner.py`、`evals/uat/m7_faults_6.jsonl`（或内嵌故障场景）、`evals/reports/m7_multiagent_v1.md/.json`；测试 `tests/unit/test_m7_multiagent_eval_runner.py`；改 `evals/run.py` 可选 `--suite m7`（不改变既有 400 条 manifest 与报告）。
- **实现**：
  - 实跑 10 个多域 JOINT 案例（rule 与 scripted 各跑，使用真实 `AnalysisEngine`），断言每个案例生成计划、≥2 领域协作、证据汇合、A07 综合、A08 审校轨迹、≤2 并行、0 写动作；失败样本保留。
  - 实跑 6 类故障场景：证据冲突、Agent 超时、权限撤销、预算耗尽、消息重复（重复注入幂等）、Worker 恢复；验证不重复外部动作、不假报成功、停止理由明确。
  - 报告结构包含硬门槛（`max_parallel_exceeded=0`、`replans_exceeded=0`、`unauthorized_executions=0`、`analysis_write_actions=0`、`duplicate_external_actions=0`、`fake_success=0`）与逐条结果/失败明细；`gate.overall` 仅在硬门槛全 0 且执行覆盖达标时 PASS，通过率如实记录。
- **验收**：报告真实运行生成并纳入 git；单测通过；冻结数据集与 M4/M5/M6 既有报告不受影响。

## Task 11：UAT-30 / UAT-32 / UAT-36 测试与证据回填（29/36 PASSED）

- **文件**：新增 `tests/security/test_uat_30_tools_skills_lock.py`、`tests/security/test_uat_32_memory_preferences.py`、`tests/e2e/test_uat_36_multiagent_collaboration.py`；按需改 `app/memory/service.py`（90 天上限/权限变化失效）、`app/skills/registry.py`、`app/tools/registry.py`（仅补缺口，不改既有语义）。
- **实现**：
  - UAT-30：8 个核心工具与 6 个 Skill 按锁定版本运行；未知工具、schema 漂移、越权 Skill、代码安装请求拒绝；结果与审计一致。
  - UAT-32：两租户同名用户偏好隔离、偏好有效期 ≤90 天（超限拒绝或截断为 90 天并记录，测试锁定行为）、权限变化后失效、撤销与缓存失效、模型不能写长时记忆；恢复任务不重复检索已满足缺口。
  - UAT-36：10 个多域案例完整协作轨迹；故障集验证证据冲突、Agent 超时、权限撤销、预算耗尽、消息重复、Worker 恢复；不得重复外部动作或假报成功。
- **动作**：逐文件实跑 pytest，记录真实命令/退出码/摘要；写 `acceptance/evidence/UAT-{30,32,36}.json`；`acceptance/uat_mapping.json` 升 `v0.3-m7-uat`，上述 3 条置 PASSED（累计 29/36）；其余 7 条保持 PLANNED；更新 `tests/unit/test_uat_mapping.py` 与 `scripts/check_docs_consistency.py` 版本/数量断言（M0–M7、29/36）。
- **验收**：3 份证据 JSON 与 mapping 一致；相关测试单独运行通过；未执行条目保持 PLANNED 无证据。

## Task 12：文档同步、`scripts/verify_m7.ps1` 门禁、全量回归与提交

- **文档**：同步 `README.md`（M0–M7、测试数、UAT 29/36、web 启动方式、下一里程碑 M8）、`docs/03`（M7 并行调度/重规划/事件 SSE/Runtime API/工作台实施对齐）、`docs/05`（M7 多 Agent 评测报告与 29/36）、`docs/06`（M7 ✅、下一步 M8）、`docs/07`（M7 实施记录，存储口径 88/40、CK-20 不改）、`docs/08`、`docs/10`；新增 `docs/11_工作台手工验收清单.md` 或 README 章节记录无 Playwright 的手工冒烟步骤。
- **门禁**：新增 `scripts/verify_m7.ps1`：文档一致性 → `bootstrap_db.py --env all` 幂等 → fixtures/seed 幂等（不改 canonical 计数）→ M4/M5/M6 报告与 M7 多 Agent 报告核验（硬门槛全 0、失败如实保留）→ 全量 Python 测试（unit/integration/contract/security/e2e，预计明显超过 300 s，后台执行）→ `web` 下 `pnpm build` → 恢复 `seed_m3` → UAT 29/36 与证据文件校验。
- **提交**：全量通过后单个 M7 commit（含 `web` 源码/lockfile，不含 `node_modules/dist`）；诚实边界写入文档：live 仍 BLOCKED、NL2Cypher/Neo4j 留 M8、Playwright 浏览器未安装仅 API 测试 + `pnpm build` + 手工清单、冻结数据集 v2.1 未改、不新增迁移。