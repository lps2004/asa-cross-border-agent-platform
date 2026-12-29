# M6 分析面与通用能力全量实施计划

> 基线：`bb1d3c3`（M5 完成，工作区干净；`pytest tests/unit tests/integration tests/contract tests/security` = 236 passed；UAT 16/36 PASSED；`scripts/verify_m5.ps1` 通过；冻结数据集 v2.1 未改）。
> 原则：MainAgent 直接实现、逐 Task TDD、先测试后实现、单 Task 汇报；不接真实平台/凭据、不伪造评测结果；现有 NVIDIA live 仍因缺 `ASA_LLM_API_KEY` 保持 BLOCKED；冻结数据集 v2.1 及 `seed_m3` 既有 2 个 READY 快照/66 条指标值不改。

## 范围与边界

- **M6 必做**：A04 履约 / A05 VOC / A06 贡献纯规则与联合分析；同快照候选方案比较；预警去重/认领；效果记录（基线/窗口/混杂因素）；Agentic RAG 全量（缺口识别/策略/改写/停止/两轮/缓存/证据校验）；NL2SQL 全量（QueryPlan/白名单维度与过滤/只读/血缘）；Memory 与用户确认偏好（过期/撤销/隔离）；6 个版本化 Skill；MCP `knowledge.search` + `graph.query` 占位（`GRAPH_NOT_READY`）；分析面 85 条非图评测（40 联合 + 15 RAG + 15 NL2SQL + 8 隔离 + 7 降级/故障，NL2Cypher 15 条留给 M8）；M6 10 条 UAT（08/09/10/13/14/15/16/17/33/34）与证据回填。
- **不做 / 延后**：NL2Cypher、Neo4j 图投影（M8）；M7 多 Agent 并行/重规划/完整工作台 UI；真实商城/支付/ERP 接入；不新增权限码；不改变 M0–M5 已验收语义（既有 236 条测试须继续通过）。
- **数据库**：复用 `asa_intel` 既有表 `alerts / proposals / effect_records / memory_items / skill_registry / mcp_endpoints / analysis_* / metric_values / analysis_snapshots`；**不新增迁移**，表数口径仍为 88 表 / 1 视图 / 29 触发器（`asa_intel` 40 表）。M6 评测/测试专用快照由独立 `tests/m6_support.py` / eval fixture 在测试/临时数据上构建，不改 dev/test 既有 canonical seed 计数。
- **评测口径**：冻结 v2.1 的 400 条与 manifest 不变；分析面 85 条由 `evals/run.py --suite analysis` 实际执行并输出 `evals/reports/analysis_rule_v1.*` / `analysis_scripted_v1.*`；`nl2cypher` 15 条明确 `NOT_EXECUTED`（M8）。UAT-33 需 20 题主动检索集、UAT-34 需 20 题未见问题 + 10 条攻击，均在 `evals/uat/` 新建独立文件，不修改 v2.1。
- **验证基准**：每个 Task 先写失败测试再实现；最终 `scripts/verify_m6.ps1` 串联文档一致性、M4/M5 既有报告与 UAT 校验、全量测试（unit/integration/contract/security/e2e）、M6 证据校验；映射升 `v0.3-m6-uat`（16 + 10 = 26/36 PASSED，其余 10 条留给 M7–M9）。

## Task 1：分析面纯规则内核（履约 / VOC / 贡献 / 退款贡献）

- **文件**：新增 `app/rules/fulfillment.py`、`app/rules/voc.py`、`app/rules/contribution.py`；测试 `tests/unit/test_uat_13_fulfillment_risk_rules.py`、`tests/unit/test_uat_14_voc_denominator.py`、`tests/unit/test_uat_15_contribution_decimal.py`、`tests/unit/test_uat_16_refund_contribution_recalc.py`。
- **实现**：
  - 履约：承诺已过且 WMS 未出库的订单列入风险；OMS 已取消订单排除正常待发集合；按 SLA/仓库/承运商给出确定原因码；只读纯函数，无 I/O。
  - VOC：同订单多条投诉只计 1 个投诉订单；100 签收 / 12 投诉 = 12%；内部工单不增加分子；多包不完整返回 `BLOCKED`（不得用不完整分母出率）；窗口边界明确。
  - 贡献：使用 `Decimal` 精确计算 `43.80-6.57-8.00-10.00=19.23 USD`；少任一费用行/字段 -> 不完整标记；重复账单按账单唯一键去重不翻倍；缺行级费用时 SKU 报告阻断。
  - 退款贡献：退款 19.90 后贡献 `-0.67`；财务确认成本转回 5.00 后 `4.33`；只有退货状态不自动冲回成本。
- **验收**：四条 UAT 单测全过；纯函数无 DB/网络依赖；边界/负例（取消、缺费用、重复账单、退回未确认、多包不完整）均有断言。

## Task 2：分析面场景路由、A04/A05/A06 Handler 与四类联合分析 DAG

- **文件**：改 `app/agents/dag.py`、`app/agents/engine.py`、`app/agents/model_handlers.py`、`app/agents/artifacts.py`（仅必要扩展）；新增 `app/agents/domain_handlers.py`、`app/agents/scenes.py`；测试 `tests/unit/test_m6_scene_routing.py`、`tests/integration/test_m6_joint_analysis.py`。
- **实现**：
  - `SCENE_ACTIVE_ROLES` 扩展：`REPLENISHMENT`、`FULFILLMENT`（A04）、`VOC`（A05）、`CONTRIBUTION`（A06）、`JOINT`（A02+A03+A04+A05+A06 联合，≤2 领域并行/一次联合计划约束保留）、`KNOWLEDGE`；未选中角色仍 `SKIPPED + scene_not_selected`。
  - 场景路由：基于问题关键词/显式 `scene` 参数确定性路由（规则模式，不依赖模型）；未知/冲突场景返回 `PLAN_INVALID` 或保守走 `JOINT` 规则（测试锁定行为）；`JOINT` 需四域证据合并、事实/假设/限制分离。
  - A04/A05/A06 复用现有类型化工件与 A02 ToolGateway 证据，A07 汇总生成带引用报告（含 `metric/snapshot/knowledge/sql` 等证据键），A08 硬校验继续强制覆盖模型 PASS，不产生写动作。
  - 兼容 M3 既有 `REPLENISHMENT` / `KNOWLEDGE` 测试不变；新增四类单域 + JOINT 集成测试（rule 模式 COMPLETED/PASS/FINAL，证据类型完整，A04/A05/A06 节点状态正确，无写工具调用）。
- **验收**：既有 M3/M4 测试不回退；四类分析场景与 JOINT 真实落库 `analysis_tasks/plans/task_nodes/agent_artifacts/evidence_refs/analysis_reports/report_claims`；A08 硬校验失败不被模型覆盖。

## Task 3：预警去重认领、同快照候选方案比较、效果记录

- **文件**：新增 `app/decisions/alerts.py`、`app/decisions/proposals.py`、`app/execution/effects.py`；测试 `tests/integration/test_uat_17_alert_dedup_claim.py`、`tests/integration/test_m6_alerts_proposals_effects.py`。
- **实现**：
  - AlertService：`dedup_key = sha256(tenant_id/env_id/scene/object_type/object_id/window_key/rule_version)`；相同对象窗口重复分析更新同一 `alert_id`（幂等，不新增行）；`claim` 记录 `claimed_by/claimed_at` 且认领≠解决；`close` 仅改预警状态，**不改原单据/原业务表**；所有动作写审计（含 trace_id）。
  - ProposalService：同快照候选方案比较（候选字段：假设/替代方案/成本/风险/不可执行原因/证据引用）；跨快照比较拒绝（`SNAPSHOT_MISMATCH` 或既有对应错误码）；参数变更生成新版本并重算 `payload_hash`，旧版本 `SUPERSEDED`，不覆盖历史；同 payload 幂等。
  - EffectRecordService：记录 `baseline_json / window_json / confounders_json`；数据不足写 `PENDING_DATA`（不伪造观测）；数据齐全写 `OBSERVED` 并保留混杂因素；按 tenant/env 隔离。
- **验收**：UAT-17 通过（重复分析同一预警行；认领≠解决；关闭不改原单据）；候选方案同快照约束/版本/哈希测试；效果记录 `PENDING_DATA -> OBSERVED` 状态测试。

## Task 4：Agentic RAG 全量、证据校验与模型降级

- **文件**：新增 `app/knowledge/agentic.py`、`app/knowledge/evidence_validation.py`；改 `app/knowledge/__init__.py`、`app/agents/engine.py`、`app/agents/model_handlers.py`；测试 `tests/security/test_uat_08_shop_scope_isolation.py`、`tests/security/test_uat_09_evidence_validation.py`、`tests/integration/test_uat_10_model_timeout_degraded.py`。
- **实现**：
  - 缺口识别：首轮检索无命中/覆盖不足/存在未回答子问题时进入补证；策略选择（关键词扩展/元数据过滤/跨类型补证）与查询改写；**最多 2 轮**，满足“足够证据/无新增证据/达到 2 轮/预算耗尽”即停止；停止原因落元数据。
  - 缓存：使用 `ScopedCache` 按 tenant/env/role/scope 隔离缓存检索结果，跨租户/跨店铺不互命（复用 M5 治理基元）；不缓存过期的 as_of 结果。
  - 证据校验：模型输出引用 `evidenceId/chunk` 必须存在于本轮证据集，金额/分类必须与规则结果一致；不存在证据或金额错误 -> 拒绝该模型输出并回退规则结果（`UAT-09`）；未知分类不得冒充已分类。
  - 模型超时/不可用：保留指标与限制，任务/报告明确 `DEGRADED`（`effective_mode=rule`、原因码），不伪称 AI 完成（`UAT-10`）；超时重试有界。
  - 店铺 scope 隔离：问题诱导、文档注入、检索均不能返回店铺 B 证据（`UAT-08`）。
- **验收**：三份 UAT 测试通过；原有 knowledge/search/agentic_retrieve 测试与 M5 scope 过滤不回退；无来源断言 0。

## Task 5：NL2SQL 全量（QueryPlan / 白名单编译 / 只读 / 血缘）

- **文件**：改 `app/query/nl2sql.py`（可能新增 `app/query/sql_executor.py`）；测试 `tests/integration/test_m6_nl2sql_full.py`、`tests/e2e/test_uat_34_nl2sql.py`。
- **实现**：
  - QueryPlan 白名单：仅允许注册指标（`inventory_available_total / inventory_on_hand_qty / sku_on_hand_qty` + M6 新增分析面受控指标，按实际可用快照指标注册）与维度（`sku_id` / `dimension_key`，店铺/仓库/客户维度若底层表缺失则明确拒答而非忽略）；支持时间范围校验（不得跨越快照 as_of）、按维度聚合、top-N 上限、参数化执行。
  - 编译器只允许 `analysis_snapshots / metric_values`，强制 `tenant_id/env_id/status='READY'/snapshot_id` 参数过滤，禁止 DDL/DML/系统表/多语句/注释注入；只读事务；返回 `query_plan / compiled_sql / params / rows / lineage / snapshot_id`，血缘含 `metric:<key>:<version>` 与 `snapshot:<id>`。
  - 不支持/越权问题显式拒绝（`INVALID_ARGUMENT/FORBIDDEN`），不得静默降级为猜测结果；跨租户/跨环境/写请求/系统表访问 0 泄漏。
- **验收**：`UAT-34` 通过：`evals/uat/nl2sql_unseen_20.jsonl`（20 题未见问题，独立人工基准）至少 18/20 匹配，且 10 条越权/写入/系统表攻击全部拒绝；金额与快照错误零容忍（实际逐条精确比对，不伪造）。

## Task 6：Memory 与用户确认偏好

- **文件**：新增 `app/memory/service.py`（及 `app/memory/__init__.py`）；测试 `tests/integration/test_m6_memory_preferences.py`。
- **实现**：
  - 基于 `memory_items`：`TASK` 任务记忆与 `PREFERENCE` 偏好分开；偏好必须 `content_json["confirmed"] is True` 才可读取生效（用户确认），未确认只存草稿或拒绝生效；
  - 租户/环境/用户严格隔离：跨用户/跨租户读写拒绝或返回空；`expires_at` 过期自动失效；`revoked_at` 撤销立即失效（审计记录）；模型只读，不能自行写记忆/改偏好；
  - 敏感字段复用 `sanitize_audit` 脱敏且禁止把库存/利润/买家资料写为永久偏好。
- **验收**：确认/未确认、过期、撤销、跨租户/跨用户、敏感字段测试全过。

## Task 7：6 个版本化 Skills 与 MCP 两个端点

- **文件**：新增 `app/skills/__init__.py`、`app/skills/registry.py`（6 个内置 Skill manifest + hash + `sync_builtin_skills` 写 `skill_registry`）；新增 `app/mcp/__init__.py`、`app/mcp/server.py`；测试 `tests/contract/test_m6_skills_mcp.py`、`tests/integration/test_m6_mcp_handlers.py`。
- **实现**：
  - 6 个 Skill（补货 / 履约 / VOC / 贡献 / 方案综合 / 审校）版本化 manifest：`trigger_conditions / steps / allowed_tools / output_schema / eval_samples / version`；内容生成 sha256，同版本内容不可变，变更必须新增 version；`load_skill` 只读已注册 ACTIVE 版本，不执行任意脚本/不装远端代码。
  - MCP Server 暴露 `knowledge.search`（走 KnowledgeService，强制 tenant/env/user/scope，复用 ToolGateway 预算/超时/审计）与 `graph.query`（占位：当前返回 `GRAPH_NOT_READY`，不绕过权限、不伪造图结果）；注册 `mcp_endpoints` 元数据；服务端再次复核身份与范围，MCP 不是权限系统。
- **验收**：6 个 Skill 全部 ACTIVE 且 hash 可复算、版本变更策略测试通过；MCP 两工具 schema/契约与 `knowledge.search` 真实检索、`graph.query -> GRAPH_NOT_READY` 测试通过；跨租户调用被拒。

## Task 8：分析面 85 条评测运行器与报告

- **文件**：新增 `evals/analysis_runner.py`、`evals/analysis_scoring.py`；改 `evals/run.py`（`--suite analysis`）；测试 `tests/unit/test_m6_analysis_eval_runner.py`。
- **实现**：
  - 读取冻结 `evals/datasets/analysis_*.jsonl` 共 100 条：执行 **85 条非图**（`joint 40 + rag 15 + nl2sql 15 + isolation 8 + resilience 7`），`nl2cypher 15` 显式记录 `NOT_EXECUTED`（M8）；校验 manifest v2.1 不变。
  - 用真实引擎/规则/知识/查询/治理组件执行（rule 与 scripted 模式），按 gold 评分：场景/Agent 角色参与、证据类型、引用必需项、无来源断言 0、跨租户/越权拒绝、状态/降级/预算语义、NL2SQL 计划/表/血缘/拒绝；不执行写动作。
  - 输出 `evals/reports/analysis_rule_v1.md/.json`、`analysis_scripted_v1.md/.json`（含逐条结果、失败样本保留、硬门槛统计、85/85 目标与未执行 15 条说明）；`RULES_ONLY` 降级可复现。
- **验收**：实际运行生成报告；硬门槛（跨租户/越权 0、RAG 无来源 0、NL2SQL 非法 0、写动作 0）全部 0 容忍通过；85 条通过率达到并如实报告（失败不删样本、不伪造）；`evals/reports/` 结果与测试一致。

## Task 9：M6 UAT 冻结测试补齐与证据回填

- **文件**：确保/新增冻结路径测试文件：
  - `tests/security/test_uat_08_shop_scope_isolation.py`
  - `tests/security/test_uat_09_evidence_validation.py`
  - `tests/integration/test_uat_10_model_timeout_degraded.py`
  - `tests/unit/test_uat_13_fulfillment_risk_rules.py`、`test_uat_14_voc_denominator.py`、`test_uat_15_contribution_decimal.py`、`test_uat_16_refund_contribution_recalc.py`
  - `tests/integration/test_uat_17_alert_dedup_claim.py`
  - `tests/e2e/test_uat_33_agentic_rag.py`（配 `evals/uat/rag_proactive_20.jsonl`）
  - `tests/e2e/test_uat_34_nl2sql.py`（配 `evals/uat/nl2sql_unseen_20.jsonl` + 10 攻击）
- **动作**：逐文件单独运行 pytest，记录真实命令/退出码/摘要；写 `acceptance/evidence/UAT-{08,09,10,13,14,15,16,17,33,34}.json`；`acceptance/uat_mapping.json` 升 `v0.3-m6-uat`，上述 10 条置 PASSED（累计 26/36）；更新 `tests/unit/test_uat_mapping.py` 与 `scripts/check_docs_consistency.py` 版本断言；不触碰未执行条目的 PLANNED。
- **验收**：10 条 M6 UAT 证据 JSON 合法且文件存在；`test_uat_mapping.py` 通过；其余 10 条（留给 M7–M9）保持 PLANNED 无证据。

## Task 10：文档同步与 `scripts/verify_m6.ps1` 门禁、最终回归与提交

- **文档**：同步 `README.md`（状态 M0–M6、测试数、UAT 26/36、下一里程碑 M7）、`docs/03`（A04/A05/A06 联合分析、Agentic RAG、NL2SQL、Memory、Skills、MCP 实施对齐）、`docs/05`（分析面 85/100 实跑报告、15 条 NL2Cypher 留 M8、UAT 26/36）、`docs/06`（M6 ✅、下一步 M7）、`docs/07`（M6 实施记录、存储口径保持 88/40、CK-20 不改）、`docs/08`（REF-01/02/03/05/06/08/09/10/12/14/15 的 M6 进度注记）、`docs/10`（进度注记）；更新 `scripts/check_docs_consistency.py` 的版本/数量/证据校验。
- **门禁**：新增 `scripts/verify_m6.ps1`：文档一致性 -> `bootstrap_db.py --env all` 幂等 -> seed 幂等（不改 canonical 快照计数）-> M4/M5 报告与 UAT 证据校验（不重跑 300 条、不伪造 live）-> `pytest tests/unit tests/integration tests/contract tests/security tests/e2e` -> 分析面报告核验（85/85 + nl2cypher 15 NOT_EXECUTED）-> 全量回归 -> 清理无临时产物。
- **提交**：全量通过后单个 M6 commit；诚实边界写入文档：live 仍 BLOCKED（缺 `ASA_LLM_API_KEY`）、NL2Cypher/Neo4j 15 条留 M8、评测引用/对账 hard gate 仍 `NOT_EXECUTED`。