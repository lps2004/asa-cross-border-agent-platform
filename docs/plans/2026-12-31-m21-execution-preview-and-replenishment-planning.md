# M21 执行前预演与 Agent 补货规划实施计划

日期：2026-12-31
状态：已完成（2026-12-31，Task 1–8 已实现并验证；实测验收结果见 §8）
范围：执行前只读预演 + 补货规划 Agent 只读分析（不新增迁移/写动作/权限码，不改 v5 补货数学）

## 1. 背景与目标

M0–M20 已完成补货 v5、人工审批门禁、受控执行与采购履约只读闭环。当前还存在两个断点：

1. **执行前不可预演**：审批人/执行员在批准或触发执行前，只能看到变更摘要和静态二次确认文案，无法直接看到“如果现在执行，会生成哪些采购单/头程单草稿、批准范围是否已经缩小、需求/执行窗口是否仍有效、快照与计划是否漂移、供应商有哪些未关闭的履约风险”。执行失败后才知道原因，体验和安全性都不够。
2. **补货规划缺少 Agent 解读**：补货工作台给出的是 v5 确定性规则结果，但业务还想知道“为什么这样规划、哪些 SKU 被阻断、供应商交期/质检风险如何影响判断、审批前应该注意什么”。现有经营问答里的 `REPLENISHMENT` 场景面向旧版 v1 补货分析（冻结评测依赖），不能直接升级；也不能让 LLM 随意改写补货数量。

M21 目标：

- 新增 **执行前预演（read-only）**：在审批/执行页打开只读预演，精确展示按当前批准范围将生成的草稿分组、金额、预算、时效、计划漂移与供应商风险，**不产生任何数据库写入**。
- 新增 **补货规划 Agent 场景 `REPLENISHMENT_PLAN`（只读）**：以 `SP-2027-04-v5` 基准计划为唯一数量口径，叠加 M20 采购履约事实与证据引用，输出可解释的补货规划报告、风险提示与审批前注意事项；**不生成新补货数量、不冻结变更、不审批、不执行**。

## 2. 非目标与硬边界

- 不新增数据库迁移，不新增表/列/索引；结构指纹保持 **95 表 / 1 视图 / 29 触发器**。
- 不新增写动作（仍为原 5 个），不新增权限码；沿用现有 `AuthContext`、变更角色校验、租户与仓库 scope。
- 不修改 `app/rules/replenishment_v*` 任何计算与 `SP-2027-04-v5` 响应口径；不改 `SupplyService.plan_replenishment` 旧版逻辑与冻结金标。
- 不修改既有 `REPLENISHMENT` 场景的路由、工具、DAG、报告与冻结评测输出；新增 `REPLENISHMENT_PLAN` 场景与只读工具，旧场景保持原样。
- Agent 工具仅新增 `READ` 工具，不暴露 `stage_*`、审批或执行工具给分析角色；规划报告不得出现 `staged`、`change_id`、`applied` 等写字段。
- 不让 Agent 自动裁剪/改写 v5 建议数量，不伪造预算优化、供应商评分或替代方案数字；不接真实外部平台/支付/物流。
- 不改 canonical seed、不写冻结数据集与历史报告；演示数据继续由 dev-only 脚本提供。

## 3. 口径设计

### 3.1 执行前预演（`GET /api/v1/changes/{change_id}/preview`）

**认证与范围**：沿用 `require_auth` 与 `GET /api/v1/changes/{change_id}` 的租户/角色校验（`MANAGER/EXECUTOR/AUDITOR/ADMIN`），越权返回 `FORBIDDEN`，跨租户或不存在的变更返回 `NOT_FOUND`，不泄漏对象是否存在。

**核心字段**：

- 基础：`change_id`、`action`、`action_label`、`gate_id`、`change_status`、`gate_status`、`warehouse_id`、`amount_cents`、`preview_level`（`FULL` 仅补货；其他动作为 `BASIC`）、`generated_at`。
- 批准范围：`scope_basis`（`GATE_DECISION` 已批准 / `REQUESTED_ALL` 尚未批准按全量申请预演）、`approved_sku_ids`、`approved_amount_cents`。已批准时严格读取 gate `decision_json` 的批准范围（复用 `effective_payload` 口径），部分批准只预演被批准的 SKU。
- 可执行性：`execution_ready`（布尔）、`blocking_reasons`（结构化 `code/message` 列表）。按状态与时效映射既有错误码/原因：如待审批 `GATE_PENDING`、需求过期 `PROPOSAL_EXPIRED`、执行窗口过期 `APPROVAL_APPLY_EXPIRED`、计划漂移 `REPLAN_REQUIRED`、快照变化 `SNAPSHOT_CHANGED`、已执行/执行中不可重复执行等；不新增业务状态机。
- 时效：复用 `derive_validity_fields` 输出 `validity_state`、`expired_reason`、`demand_valid_until`、`expires_at`、`apply_expires_at`、`effective_deadline`、`remaining_seconds`（以服务端 now 计算，仅展示）。
- 计划对比（`FULL`）：复用 `build_replan_diff`，给出冻结节拍 vs 最新 v5 工作台的 `changed/reason/old/current/lines`，说明数量/运输/到货日/最晚下单日是否变化。
- **预计写入（仅预演投影，不产生真实单号、不写表）**：
  - `expected_writes.write_actions`：来自 `WRITE_ACTIONS_BY_CHANGE[action]`。
  - `purchase_orders`：按供应商分组（与 `execute_replenishment` 分组口径一致），每组包含 `supplier_id/supplier_name/warehouse_id/currency/total_amount_cents/expected_arrival_date/lines[]`。
  - `shipping_orders`：按 `(supplier_id, transport)` 分组，包含 `transport_mode/eta_date/lines[]`。
  - 明确声明 `writes_performed=0`、不生成 `PO-*/SHP-*` 真实单号；`BASIC` 动作只展示动作/金额/现有摘要，不伪造领域明细。
- 预算：`total_cost_cents`、`budget_cents`、`budget_ok`、`utilization_bps`（按批准范围重算，与 `execute_replenishment` 的金额校验口径一致）。
- 供应商风险叠加：从 `ProcurementFulfillmentService.overview(warehouse_id)` 只读读取供应商评分卡/采购单异常，按 `supplier_id` 关联到建议 SKU 所属供应商，输出 `supplier_risks[]`（`score_state`、`on_time_rate_bps`、`overdue_po_count`、`qc_exception_po_count`、`risk_notes`）；样本不足必须保持 `INSUFFICIENT_SAMPLE`，不填分数。
- 引用与口径：`citations`、`assumptions`；`assumptions` 必须说明“仅预演、不写库、不生成单号；实际执行仍以服务端幂等与时效校验为准”。

**实现位置**：`app/execution/preview.py`（纯规则/只读组装函数 + 数据加载）、`app/api/routes/execution.py` 注册路由。依赖 `SupplyService.replenishment_workbench`、`ProcurementFulfillmentService.overview`、`build_replan_diff`、`derive_validity_fields`、`effective_payload`，不调用任何写服务。

### 3.2 补货规划 Agent 场景（`REPLENISHMENT_PLAN`）

**场景定位**：在经营问答里新增只读场景「补货规划」，独立于冻结的 `REPLENISHMENT`。

- 路由：`SCENES` 追加 `REPLENISHMENT_PLAN`，`route_scene` 识别显式场景与“补货规划/补货方案/怎么补货/如何补货/规划补货”等关键词；原有问题（如“请为 WH-US-01 制定补货建议”“补货和履约风险一起看”）仍按原规则路由到 `REPLENISHMENT` / `JOINT`，不回归。
- DAG：`SCENE_ACTIVE_ROLES["REPLENISHMENT_PLAN"] = ("A01","A02","A03","A07","A08")`，与 `REPLENISHMENT` 相同角色集合但独立执行函数与报告口径。
- 只读工具（`READ`，角色 `SUPPLY_READ_ROLES`）：
  - `replenishment_workbench`：调用 `SupplyService.replenishment_workbench`（v5，含 schema 2 分桶/批次/收货质检事实）；
  - `procurement_overview`：调用 `ProcurementFulfillmentService.overview`（M20 供应商评分卡/采购单异常）。
- A03 规划节点输出 `PROPOSAL_BRIEF`（复用 `action="replenishment"` 与既有 schema，新增可选 `params.planning` 块，向后兼容）：
  - `suggestions`：严格取自 v5 工作台正建议行（`sku_id/classification/suggested_qty/transport/est_cost_cents`），不增不减；
  - `planning.policy_version = SP-2027-04-v5`、`base_summary`、`blocked_sku_ids`、`supplier_risks`、`risk_notes`、`recommended_actions`、`scope_basis`。
  - `recommended_actions` 只输出确定性建议（如处理阻断 SKU、核对供应商异常、按 v5 基线提交人工审批）；预算超限时明确输出“基准计划超预算，禁止直接提交，由人工处理”，不自动裁剪数量。
  - `evidence_refs` 合并两个工具的 citations；快照版本/哈希必须一致，跨工具不一致时阻断并明确失败。
- A07 报告（仅 `REPLENISHMENT_PLAN` 分支）：
  - 标题“`WH-US-01` 补货规划报告（v5 规则基准 + 履约风险）”；
  - `facts` 含基准摘要、建议行、阻断 SKU、供应商样本/准时率/逾期/质检异常提示、预算结论；
  - `findings` 与 `proposal.params.suggestions` 逐项一致（满足 A08 硬校验 `FINDINGS_MISMATCH` / `FINDING_CITATION_UNKNOWN`）；
  - `limitations` 明确“Agent 只做证据整合、风险提示与审批前解读，不改写 v5 数量，不冻结/审批/执行”；
  - 在 `rule` / `scripted` 模式无 key 也必须完整产出确定性报告；`live` 只允许润色摘要文本。
- A08 硬校验：复用 `evaluate_hard_checks`，并增加对 `planning` 块的禁止字段检查（不得含 `staged/change_id/applied` 等写字段）与供应商样本不足不得出现伪造分数的检查。
- 既有 `REPLENISHMENT` 场景、`plan_replenishment` 工具、旧报告与评测输出完全不动。

## 4. 前端设计

### 4.1 执行前预演

- `web/src/api/types.ts` 增加预演类型；`web/src/api/client.ts` 增加 `api.changePreview(changeId)`（只读 GET，不参与幂等写）。
- 新增 `web/src/components/ExecutionPreviewDrawer.tsx`（或独立面板组件）：展示预演状态、阻断原因、批准范围、有效期、预计生成的采购单/头程单草稿分组、预算、SKU 计划对比、供应商风险、口径与引用；所有状态有文字标签，不只靠颜色。
- `web/src/components/ApprovalDrawer.tsx`：增加「执行前预演」按钮打开预演抽屉；批准/拒绝操作不变。
- `web/src/pages/ApprovalsPage.tsx`：点击「触发执行」时先加载预演并展示关键结论（是否可执行、批准范围、预计金额/单据数、阻断原因/漂移）；若预演判定不可执行，禁用确认执行并引导处理（重新计算/查看明细）；后端仍为最终权威，预演失败不伪造成功。
- 样式沿用现有 Apple HIG / AntD 浅色工作台风格，桌面 1440 与 390px 无页面级横向溢出。

### 4.2 Agent 补货规划入口

- `web/src/pages/AnalysisPage.tsx`：场景下拉增加「补货规划」（`REPLENISHMENT_PLAN`）；支持从 URL query 预填 `scene`、`warehouse_id`；表单提示该场景只读、不改补货数量。
- `web/src/presentation.ts`：`sceneLabel` 增加「补货规划」、`SCENE_GUIDES` 增加场景摘要/占位符/2 条示例（注明基于 v5 基准与供应商履约风险）；兼容旧场景。
- `web/src/pages/ReplenishmentPage.tsx`：页面头部增加次按钮「Agent 补货规划」，跳转 `/analysis?scene=REPLENISHMENT_PLAN&warehouse_id=<当前仓库>`，不自动提交、不冻结变更。

## 5. 任务拆分（逐 Task TDD）

> 文档先行约定：本计划文档先落盘；实现阶段每个 Task 先补测试/验收断言再写代码，最后统一回写 README、docs/11、docs/12、docs/15 与门禁数字。

1. **Task 1 · 预演纯规则与只读服务**：`app/execution/preview.py`（批准范围解析、阻断原因、预计 PO/SO 分组、预算、供应商风险关联、预演摘要；复用 `build_replan_diff` / `derive_validity_fields` / `effective_payload`）；`tests/unit/test_m21_execution_preview.py`。
2. **Task 2 · 预演只读 API**：`app/api/routes/execution.py` 注册 `GET /api/v1/changes/{change_id}/preview`；`tests/integration/test_m21_execution_preview.py`（待审批/已批准全量与部分批准/执行窗口过期/需求过期/计划漂移/非补货 BASIC/跨租户与角色边界/无写入副作用：变更、审计、执行、采购单行数前后一致）；`tests/contract/test_m21_preview_contract.py`。
3. **Task 3 · Agent 场景骨架与只读工具**：`app/agents/scenes.py`、`app/agents/dag.py` 增加 `REPLENISHMENT_PLAN`；`app/tools/definitions.py`、`app/tools/handlers.py` 增加 `replenishment_workbench` 与 `procurement_overview` 只读工具；`tests/unit/test_m21_agent_planning.py` 覆盖路由不回归、DAG、工具白名单角色限制与 schema。
4. **Task 4 · Agent 规划节点与报告**：`app/agents/engine.py` 增加 `_run_replenishment_plan` 与 `REPLENISHMENT_PLAN` 报告分支；`app/agents/artifacts.py` 扩展可选 `params.planning`；`app/agents/contracts.py` 增加规划写字段/伪造分数硬校验；`tests/integration/test_m21_replenishment_plan_analysis.py` 覆盖 rule/scripted 完整产出、v5 数量一致、供应商样本不足不评分、无写动作/变更冻结、旧 `REPLENISHMENT` 场景原断言不变；`tests/contract/test_m21_analysis_contract.py` 覆盖 API 提交 `REPLENISHMENT_PLAN`。
5. **Task 5 · 前端预演能力**：`web/src/api/types.ts`、`web/src/api/client.ts`、`web/src/components/ExecutionPreviewDrawer.tsx`、`ApprovalDrawer.tsx`、`ApprovalsPage.tsx`、`web/src/styles.css`；`web/src/presentation.ts` + `presentation.test.ts` 补预演展示辅助函数测试；运行 `pnpm verify`。
6. **Task 6 · 前端 Agent 补货规划入口与场景**：`AnalysisPage.tsx`、`ReplenishmentPage.tsx`、`presentation.ts`（sceneLabel/Guide）；Vitest 补场景标签/示例测试；运行 `pnpm verify`。
7. **Task 7 · Playwright E2E**：扩展 `web/e2e/workflows.spec.ts`（审批页打开执行前预演并验证批准范围/预计单据/无写操作；补货页点击 Agent 补货规划 → 场景预填 → 提交 → 报告与引用；必要时调整 `web/e2e/demo-seed.ts` 以复用既有 workflow/canonical 及组合演示数据）；E2E 由 8 条增至 9 条，窄屏覆盖不回归。
8. **Task 8 · 文档与门禁收口**：回写 README、docs/11（人工验收清单新增预演与补货规划）、docs/12（演示脚本新增 D-5B 执行前预演 + D-5C Agent 补货规划）、docs/15（M21 演进与结构不变）、`docs/plans/2026-12-31-m21-execution-preview-and-replenishment-planning.md` 状态；更新 `scripts/check_docs_consistency.py`（保留历史 token，新增 M21 token）、`scripts/verify_all.ps1` 与 `.github/workflows/ci.yml` 的后端测试总数；跑文档一致性、全量 pytest、`pnpm verify`、Playwright 全量并汇报可复现数字。未获明确要求不自动 commit/push。

## 6. 验收口径

- **后端**：新增 M21 单测/集成/契约测试全部通过，历史 554 条全量 pytest 零回归（最终总数以实测为准并同步 README/docs/门禁）。
- **预演**：`GET /api/v1/changes/{change_id}/preview` 对已批准补货变更返回 `scope_basis=GATE_DECISION`，预计生成分组/金额/预算与批准范围一致；部分批准只包含被批准 SKU；待审批/过期/漂移/非补货动作返回正确的 `execution_ready=false` 或 `BASIC`；请求前后 control/supply 表行数与审计记录完全不变；越权/跨租户按既有错误合同返回。
- **Agent 规划**：`REPLENISHMENT_PLAN` 在 `rule`、`scripted` 模式均产出 `COMPLETED` 报告与引用；`suggestions` 与 v5 工作台正建议逐项一致；阻断 SKU、预算、供应商样本不足/逾期/质检异常均有事实说明；报告无写字段，变更/执行/审批表无新增行；旧 `REPLENISHMENT` 场景测试与冻结评测不变。
- **前端**：审批页预演抽屉与触发确认预演正常展示，不可执行时禁用确认并给出原因；补货页可跳转预填「补货规划」场景；`pnpm verify`（lint/typecheck/Vitest/build）通过；Playwright 9 条通过；1440px 与 390px 无横向溢出。
- **门禁与文档**：`python scripts/check_docs_consistency.py` 通过；README/docs 口径与代码、测试数一致；不新增迁移（结构 95/1/29）、不新增写动作与权限码。

## 7. 风险与回滚

- **旧场景回归风险**：新场景独立命名，不改 `REPLENISHMENT` 工具/报告；通过旧 M3/M6/M7 测试与冻结数据集验证。
- **预演与实际执行口径漂移**：预演分组逻辑直接复用 `WRITE_ACTIONS_BY_CHANGE`、`effective_payload`、`build_replan_diff` 和 `derive_validity_fields`，并在集成测试断言预演分组与执行回执分组一致；实际执行仍以服务端幂等/时效/快照校验为准。
- **无数据库迁移**：全部为代码与只读查询；若需要回滚，仅回退代码与文档即可，无 schema 回滚风险。

## 8. 实施结果（2026-12-31）

### 8.1 Task 完成情况

- **Task 1–2（预演）**：新增 `app/execution/preview.py` 与 `GET /api/v1/changes/{change_id}/preview`；只读不写库、不写审计、不产生真实单号；支持待审批 / 已批准（全量 / 部分 SKU）/ 已过期 / 需重算 / 执行窗口过期、非补货 BASIC、预算、草稿分组、计划对比（跨策略仅参考不阻断）、供应商风险（样本不足不评分）。
- **Task 3–4（Agent 补货规划）**：新增独立只读场景 `REPLENISHMENT_PLAN` 与两个 READ 工具 `replenishment_workbench` / `procurement_overview`（工具总数 24 → 26、READ 14 → 16）；`_run_replenishment_plan` 与报告分支严格沿用 v5 正建议、不改数量、不冻结 / 审批 / 执行；硬校验新增 `WRITE_IN_PROPOSAL` / `SUPPLIER_SCORE_FABRICATED` / `SNAPSHOT_MISMATCH`；旧 `REPLENISHMENT` 场景、旧工具、旧报告与冻结评测未改。
- **Task 5–6（前端）**：新增 `ExecutionPreviewDrawer`、审批抽屉「执行前预演」入口、触发执行前受控二次确认与预演加载 / 不可执行拦截 / 可重算引导；经营问答新增「补货规划」场景、只读提示、场景指南与 2 个示例、URL `scene` / `warehouse_id` 预填；补货工作台新增「Agent 补货规划」入口（不自动提交）；`pnpm verify` 通过。
- **Task 7（Playwright E2E）**：`web/e2e/workflows.spec.ts` 新增 1 条工作流（审批页预演只读核对 + Agent 补货规划场景预填 → 提交 → v5 报告与引用），原执行确认用例适配受控 `.ant-modal` 与预演加载；E2E 由 8 条增至 9 条，窄屏用例不回归。
- **Task 8（文档与门禁）**：同步 README、docs/11、docs/12（D-5B / D-5C）、docs/15、本计划状态；`check_docs_consistency.py` 新增 M21 token 并保留历史 token；`verify_all.ps1` 与 CI 同步 26 工具 / 573 passed；全量验证通过。未 commit / push（本轮未获明确要求）。

### 8.2 实测验收数字

- 新增 M21 后端测试 19 条：预演 11 条（单元 7 + 集成 3 + 契约 1），Agent 规划 8 条（单元 5 + 集成 2 + 契约 1）；同步更新既有工具数量测试（24 → 26、READ 14 → 16）。
- 全量后端 pytest：`573 passed, 3 warnings in 820.59s (0:13:40)`，退出码 0（M20 基线 554 + M21 19）。
- 前端 `pnpm verify`：ESLint、`tsc -b` 通过；Vitest 2 个测试文件 **16 passed**；`vite build` 成功。
- Playwright 全量：`9 passed (1.4m)`（workflows 4 + smoke 5，使用系统 Chrome：`PLAYWRIGHT_CHANNEL=chrome`）。
- 文档一致性：`DOCS CONSISTENCY OK: docs=16 dataset=400/12files uat=36(v0.3-m9-uat 36 passed; UAT-29 live PASS) m18-redteam=16(blocked envelope verified) goldens=5 m9-docs=on`。
- 范围内零数据库迁移（结构维持 95 表 / 1 视图 / 29 触发器）、零新写动作、零新权限码；未接真实生产平台 / 支付 / 物流。

### 8.3 与计划文字的实现口径差异（如实记录）

- 预演 `preview_level` 实际取值为 `FULL`（补货）/ `BASIC`（非补货），计划草案中曾写作 `REPLENISHMENT`，以实际契约为准。
- 预演阻断 / 过期错误码采用既有合同实际值 `GATE_NOT_APPROVED`、`PLAN_EXPIRED`、`REPLAN_REQUIRED`、`APPROVAL_APPLY_EXPIRED` 等（计划草案中的 `GATE_PENDING` / `PROPOSAL_EXPIRED` 为早先命名）。
- 触发执行确认弹窗使用受控 AntD `Modal`（`.ant-modal`）并等待预演查询完成，原 `.ant-modal-confirm` 断言已相应适配。
- 本地 dev 库若由旧版本升级需运行 `python scripts/seed_m2.py --dev-only` 同步新增只读工具；否则 Agent 补货规划会如实返回 `TOOL_NOT_ALLOWED`。CI 全量重建库时已自动同步。已在 docs/11、docs/12 写明该前置。
