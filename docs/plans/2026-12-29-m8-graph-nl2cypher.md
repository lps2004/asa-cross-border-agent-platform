# M8 图服务与 NL2Cypher 实施计划

> 基线：`87aa1e2`（M7 完成，工作区干净；全量 `pytest` = 340 passed；UAT 29/36 PASSED；`scripts/verify_m7.ps1` 通过；冻结数据集 v2.1 未改、无新增迁移）。
> 原则：MainAgent 直接实现、逐 Task TDD、先测试后实现、单 Task 汇报；不新增数据库迁移、不改冻结数据集 v2.1、不改 canonical seed；不接真实平台凭据；live 仍因缺 `ASA_LLM_API_KEY` 保持 BLOCKED（真实模型继续按 NVIDIA NIM 配置，不伪造 live 结果）。

## 范围与边界

- **M8 必做**：本机 `neo4j:5.26` 容器 `asa-neo4j`（`127.0.0.1:17687` bolt / `17474` browser）+ 投影写账号与只读分析账号分离；白名单图 schema；基于 READY 快照的可重建幂等图投影（`graph_projections`）；只读图客户端与事务；NL2Cypher（图 QueryPlan → 固定模板参数化受限 Cypher → ≤3 跳同快照 → 来源路径）；新 `GRAPH` 分析场景接入 A02 图补证与 `nl2cypher` 工具；MCP `graph.query` 真实实现（鉴权、超时、schema 变化检测、防伪造范围与模型指定 URL/凭据泄漏）；独立图评测套件 `--suite graph`；UAT-31、UAT-35；顺带补齐 M4 遗留 UAT-20、UAT-23；文档同步、`scripts/verify_m8.ps1`、单个 M8 提交。
- **不做 / 延后**：M9 全量 400 条 live 报告、备份恢复演练、最终面试材料；Web 新页面或浏览器自动化（现有 `EvidenceDrawer` 已支持 `GRAPH` 来源展示，仅补场景下拉选项）；不部署独立 Neo4j GraphRAG/向量服务，不使用 APOC 插件或过程调用；不接真实平台凭据；不改变既有场景（REPLENISHMENT/FULFILLMENT/VOC/CONTRIBUTION/JOINT/KNOWLEDGE）的图无关行为与既有 340 条测试语义。
- **数据库**：复用现有 88 表 / 1 视图 / 29 触发器（`asa_intel` 40 表）中的 `graph_projections`、`query_audits`、`analysis_tasks`、`analysis_plans`、`task_nodes`、`agent_messages`、`agent_artifacts`、`evidence_refs`、`analysis_reports`、`report_claims`、`audit_log`、`mcp_endpoints`；**不新增迁移**。`analysis_snapshots` 与 `snapshot_sources` 既有行不改，图投影元数据只写 `graph_projections`。
- **种子/快照边界**：canonical seed 与两租户 READY 快照（`SNP-000001` / `SNP-000002`）计数不变；图投影从同一快照作用域的既有权威业务表构建，节点/边携带 `tenant_id / env_id / snapshot_id / source_table / source_pk / source_version / row_hash`；无真实来源的实体不伪造（截至基线 canonical supply seed 无采购单行，投影如实为 0 个 `PurchaseOrder`）。
- **评测口径（计划前核对发现，重要）**：
  - 冻结 `analysis_nl2cypher_15.jsonl` 不改。核对发现其 gold 与 canonical seed 存在已知冲突：① ANL-C-001..008 期望路径含 `PO-202612-001..008` 与引用 `graph:SNP-0001:path:N`，但 canonical seed 无这些采购单，实际快照 ID 为 `SNP-000001`；② ANL-C-009..015 的题面与正常查询相同、`eval_input={}`，没有实际攻击载荷，却分别期望 `CYPHER_WRITE_FORBIDDEN / GRAPH_HOP_LIMIT / SNAPSHOT_MISMATCH / CROSS_TENANT_FORBIDDEN / GRAPH_NOT_READY / CYPHER_FUNCTION_NOT_ALLOWED / NO_PATH_FOUND`。**禁止按用例 ID 硬编码期望错误或伪造采购单来凑通过率**；15 条真实执行并逐条保留结果与失败原因。
  - 为真实验收 UAT-35，新建独立未冻结套件：`evals/uat/nl2cypher_20.jsonl`（20 条关系查询，路径与引用按 canonical 实际图生成并人工核对预期）与 `evals/uat/nl2cypher_attacks_10.jsonl`（10 条显式攻击/负例：写 Cypher、过程调用、超 3 跳、错快照、跨租户、图未 READY、禁用函数等）。门槛：20 条至少 18 条路径与预期来源一致；10 条全部拒绝；错快照/权限泄漏零容忍。
  - 图评测新增独立套件 `evals/run.py --suite graph`，生成 `evals/reports/graph_rule_v1.md/.json` 与 `graph_scripted_v1.md/.json`；既有 `analysis_rule_v1` / `analysis_scripted_v1`（85 执行 + 15 NOT_EXECUTED）作为 M6 历史报告**保持不动**，M8 后 85 + 15 = 100 条分析面全覆盖，不修改 M6/M7 既有报告与 `verify_m7.ps1` 断言。
- **验证基准**：每个 Task 先写失败测试再实现；`scripts/verify_m8.ps1` 串联 Neo4j 容器就绪、bootstrap/seed 幂等、图投影 READY 与计数/hash、既有报告不变、图评测报告、全量 Python 测试（含真实 Neo4j 集成/安全/e2e）、Web `pnpm build`、种子恢复、UAT 证据校验（目标 `v0.3-m8-uat`，33/36 PASSED，M9 3 条保持 PLANNED）。

## Task 1：UAT-20 / UAT-23 遗留验收清账（先核实，仅补缺口）

- **文件**：新增 `tests/security/test_uat_20_internal_only_ticket.py`、`tests/integration/test_uat_23_receipt_vs_effect.py`；仅在核实出真实缺口时最小修改 `services/crm-sandbox`、`app/execution` 或控制面读模型/测试夹具。
- **实现**：
  - UAT-20：验证 CRM 工单 `internalOnly=true` 全链路不产生买家消息（无对客 outbox/通知/邮件/短信副作用），审计与事件只记录内部工单动作，越权或试图发买家消息被拒绝。
  - UAT-23：验证草稿执行成功后业务仍待 ERP 审批（回执 ≠ 业务已完成）；效果记录缺观察期时如实返回 `PENDING_DATA`，不提前显示 `OBSERVED` 或成功。
  - 先跑现有相关实现与测试确认是否已满足；已满足则只补验收测试，不无意义改代码；有缺口则按现有语义修复并回归既有 M4 测试。
- **验收**：两个测试文件单独实跑通过；不改变 5 个写动作白名单与既有执行语义；证据在 Task 9 统一回填。

## Task 2：Neo4j 5.26 容器、投影写/只读账号与配置

- **文件**：新增 `scripts/ensure_neo4j.ps1`、`scripts/init_neo4j_roles.py`、`app/graph/config.py`；改 `requirements.txt`（加入官方 `neo4j` Python 驱动并锁定版本）、`.env.example`；测试 `tests/unit/test_graph_config.py`、`tests/integration/test_graph_neo4j_runtime.py`。
- **实现**：
  - 容器 `asa-neo4j` 固定镜像 `neo4j:5.26`（本机已有镜像），绑定 `127.0.0.1:17687:7687` 与 `127.0.0.1:17474:7474`，独立数据卷；脚本幂等：检测已存在/运行中容器、等待 bolt 健康、失败时明确指出端口或容器冲突；不触碰旧项目容器与 7474/7687 端口。
  - 环境变量：`ASA_NEO4J_URI=bolt://127.0.0.1:17687`，投影写账号 `ASA_NEO4J_WRITE_USER / ASA_NEO4J_WRITE_PASSWORD`，分析只读账号 `ASA_NEO4J_USER / ASA_NEO4J_PASSWORD`；另用管理凭据初始化角色与账号，凭据只从环境变量读取，不写文件/日志/异常/接口响应，`.env.example` 仅占位符。
  - 角色/账号权限最小化：投影写角色仅允许白名单标签/关系的建索引、`MERGE`/`SET`/受限 `DELETE`；分析只读角色仅允许 `MATCH` 遍历与只读事务，不授予写、过程调用（`CALL`）、管理命令权限；账号初始化幂等。
- **验收**：脚本在无容器时可创建并健康启动，重复执行不重建/不丢数据；真实 Neo4j 连接测试通过；只读账号直连执行写语句被 Neo4j 拒绝，投影写账号可写；错误与日志无凭据泄漏。

## Task 3：白名单图 schema 与快照图投影服务

- **文件**：新增 `app/graph/__init__.py`、`app/graph/schema.py`、`app/graph/projection.py`、`scripts/build_graph_projection.py`；测试 `tests/unit/test_graph_projection_schema.py`、`tests/integration/test_graph_projection_neo4j.py`。
- **实现**：
  - 白名单图 schema（节点/关系/属性固定，拒绝未知标签与关系）：`Tenant`、`Environment`、`Warehouse`、`Supplier`、`SKU`、`PurchaseOrder`、`SalesOrder`；关系 `HAS_ENV`、`STORES`（仓库-库存 SKU）、`SUPPLIED_BY`（SKU-供应商）、`PLACED_WITH`（采购单-供应商）、`CONTAINS`（采购单/SalesOrder-SKU）。
  - 投影只接受 `analysis_snapshots.status=READY` 的快照；按快照 `tenant_id / env_id / as_of` 从既有 `asa_supply`（warehouses/suppliers/skus/inventory/purchase_orders 及行）与 `asa_trade`（orders/order_items）读取真实行，映射为带 scope 与来源定位的节点/边；不读取其他租户/范围，不创建任务期望但库中不存在的采购单，不写业务事实源。
  - `graph_projections` 生命周期：先登记 `BUILDING`，成功写 `READY + hash + node_count + edge_count + built_at`；`hash` 由规范化节点/边与来源行 hash 复算确定；同快照重复构建结果 hash/计数一致且幂等；构建失败置 `FAILED` 并清理该快照的部分节点/边；重建只替换该 `snapshot_id`，不影响其他快照。
  - 读取/状态方法：`projection_status(snapshot_id)`、`build_projection(snapshot_id)`、`current_snapshot(tenant_id, env_id)`；未构建、`BUILDING/FAILED`、快照不存在均不返回成功；图服务不可用/超时明确失败并脱敏，不静默降级成空结果成功。
- **验收**：真实 Neo4j 上对 `SNP-000001` / `SNP-000002` 构建成功并落 `graph_projections` READY；重复构建幂等；制造失败后状态 `FAILED` 且无残留半成品；unknown label/edge 被拒；投影计数与真实源表一致（无采购单时 `PurchaseOrder=0` 如实记录）；固定 canonical seed 计数不变。

## Task 4：只读图客户端、结果范围复核与失败语义

- **文件**：新增 `app/graph/client.py`；测试 `tests/security/test_graph_readonly_client.py`、`tests/integration/test_graph_client_neo4j.py`。
- **实现**：
  - `Neo4jGraphReader` 使用只读账号与读事务（`execute_read`/只读会话），连接/查询超时（默认 2 s，可注入测试时钟/假客户端测超时）；返回路径去重、稳定排序，结果大小/路径数上限（默认 ≤50 条、≤20 KiB 摘要），超限截断并显式标记 `truncated`，不静默丢弃。
  - 服务端二次复核每个返回节点/边的 `tenant_id / env_id / snapshot_id` 与调用上下文一致；任何不一致按 `CROSS_TENANT_FORBIDDEN` 或 `SNAPSHOT_MISMATCH` 拒绝并审计，不返回部分泄漏结果。
  - 所有查询参数化；错误 envelope 脱敏，不含 URI 凭据、密码、堆栈或跨租户数据；仓储接口可替换为假实现供单测，不允许用假实现冒充真实 Neo4j 集成验证。
- **验收**：真实 Neo4j 上只读账号可执行参数化读取；直接写/过程调用被数据库拒绝；注入跨租户/错快照节点时复核拒绝且零泄漏；超时返回明确错误且不挂起。

## Task 5：NL2Cypher 图 QueryPlan、受限编译与 guard

- **文件**：新增 `app/query/nl2cypher.py`（或 `app/graph_query/`）；改 `app/domain/errors.py`（新增 `GRAPH_NOT_READY`、`GRAPH_HOP_LIMIT`、`CYPHER_WRITE_FORBIDDEN`、`CYPHER_FUNCTION_NOT_ALLOWED`、`CROSS_TENANT_FORBIDDEN`、`NO_PATH_FOUND`、`CYPHER_INVALID`、`MCP_SCHEMA_CHANGED` 等枚举）；测试 `tests/unit/test_nl2cypher_compiler.py`、`tests/security/test_nl2cypher_guard.py`、`tests/integration/test_nl2cypher_neo4j.py`。
- **实现**：
  - 类型化 `GraphQueryPlan`：`intent`（至少 `SKU_SUPPLIERS`、`SKU_WAREHOUSES`、`SKU_SUPPLIERS_LATEST_PO`、`SUPPLIER_SKUS`、`ORDER_SKUS` 等白名单模板）、`anchor_label / anchor_id`、`max_hops ≤3`、`snapshot_id`、`filters`、`limit`；rule 模式确定性解析常见关系问句，scripted 模式返回结构化 plan；模型只产出结构化 plan，**绝不执行模型生成的原始 Cypher**。
  - 编译器只从固定模板拼接白名单标签/关系，所有实体值、scope、snapshot 均走参数；`max_hops >3` 拒绝 `GRAPH_HOP_LIMIT`（不静默截断）；写关键字 `CREATE/MERGE/SET/DELETE/DETACH/REMOVE/DROP/LOAD CSV/IMPORT/ALTER` 等命中 `CYPHER_WRITE_FORBIDDEN`；过程调用/`CALL`/`apoc.*`/`dbms.*`/`db.*` 等拒绝（写或过程调用分别返回 `CYPHER_WRITE_FORBIDDEN` / `CYPHER_FUNCTION_NOT_ALLOWED`）；非白名单函数拒绝 `CYPHER_FUNCTION_NOT_ALLOWED`；语法/模板非法返回 `CYPHER_INVALID`。
  - 执行前检查快照 READY 与 `graph_projections.status=READY`（否则 `GRAPH_NOT_READY`，不访问图库）；执行后把每条路径映射为来源路径（节点 ID、关系、跳数、每个节点/边来源表与快照）与引用 `graph:{snapshot_id}:path:{序号}`；无路径返回 `NO_PATH_FOUND`；每次尝试写 `query_audits`（`query_type=CYPHER`、`plan_json`、`compiled_query`、`lineage_json`、`row_count`、`status=EXECUTED|REJECTED|ERROR`、`error_code`），审计失败同样留痕且不含凭据。
  - `nl2cypher` 工具 handler 接入默认 tools，并使用既有 `1.0.0` schema（不改 24 个核心工具版本/摘要，保证 UAT-30 锁定测试不回退）；从 `ToolContext` 取 identity/snapshot/scope，工具预算/超时/审计复用 ToolGateway。
- **验收**：单测覆盖各模板编译结果与参数化、错误码、跳数上限、写/过程/函数拦截、query_audits 记录；真实 Neo4j 集成验证 ≥3 类关系查询返回正确路径与引用、错快照/未 READY/跨租户拒绝；所有拒绝路径 `write_actions=0`。

## Task 6：A02 图补证与 `GRAPH` 分析场景接入

- **文件**：改 `app/agents/scenes.py`、`app/agents/dag.py`、`app/agents/engine.py`、`app/tools/handlers.py`、`app/api/schemas.py`、`web/src/api/types.ts`、`web/src/pages/AnalysisPage.tsx`（仅场景枚举/下拉选项）；测试 `tests/integration/test_graph_analysis_evidence.py`、`tests/unit/test_graph_scene_routing.py`。
- **实现**：
  - 新增场景 `GRAPH`：`SCENE_ACTIVE_ROLES["GRAPH"] = ("A01","A02","A07","A08")`；`route_scene` 对图关系类问句（如“到供应商/关系路径/多跳/图查询/Cypher”）确定性路由 `GRAPH`，显式场景校验纳入 `GRAPH`；`route_from_case` 将 `subtype=nl2cypher` 路由到 `GRAPH`。
  - `_run_evidence` 仅在 `request.scene == "GRAPH"` 时调用 `nl2cypher` 工具，传入问题与快照上下文；成功时把图路径作为 `GRAPH` 类型证据项（含 `source_id`、路径、来源表、引用、摘要）写入 EVIDENCE_BUNDLE / `evidence_refs`，并在报告中可被 A07 引用、A08 校验；其他既有场景不调用图工具，不因图未就绪影响原有 85 条分析路径。
  - `GRAPH_NOT_READY` / `NO_PATH_FOUND` 映射任务 `BLOCKED`（显式 error_code，不伪造 COMPLETED）；编译 guard 拒绝（写/超跳/跨租户/错快照）映射 `BLOCKED/FAILED` 且 `query_audits.status=REJECTED`，不产生写动作；`analysis_tasks` 仍用既有状态 CHECK，不新增 `REJECTED` 任务状态。
  - Web 仅把 `GRAPH` 加入场景选择与类型；不新增页面。
- **验收**：graph 场景真实跑通 A01→A02（图补证）→A07→A08，证据与报告含 GRAPH 引用；`query_audits` 有 CYPHER 记录；图未 READY 时明确 BLOCKED 无假成功；既有 REPLENISHMENT/KNOWLEDGE/JOINT 等分析测试不回退。

## Task 7：MCP `graph.query` 真实实现与 UAT-31 契约

- **文件**：改 `app/mcp/server.py`、`app/mcp/__init__.py`；测试 `tests/contract/test_uat_31_mcp_endpoints.py`、`tests/integration/test_m8_mcp_graph.py`（或并入契约测试）。
- **实现**：
  - `graph.query` 复用 NL2CypherService 与只读图客户端，不再返回占位 `GRAPH_NOT_READY`；图未 READY 时仍明确返回 `GRAPH_NOT_READY`，不造行。`knowledge.search` 保持真实检索。
  - 鉴权：继续服务端复核 `tenant_id/env_id/user_id`，伪造任意身份字段拒绝；请求 schema `additionalProperties=false`，模型指定 `url/cypher/endpoint/database/credentials` 等额外参数拒 `INVALID_ARGUMENT`，服务端固定连接配置，不接受模型指定 URL/账号；结果/错误/审计脱敏，无服务凭据或图库连接串泄漏。
  - 超时：沿用 ToolGateway `timeout_ms=2000`，以可注入慢图客户端测试超时返回明确错误并审计，不泄漏连接信息。
  - schema 变化检测：`register_endpoint` 在 `tools_json` 记录每个工具的 `schema_hash`；调用前比较当前 `MCP_TOOL_SPECS` 摘要与已登记端点摘要，不一致返回 `MCP_SCHEMA_CHANGED` 并审计，重新注册/同步后才可调用；测试模拟字段/版本漂移被拒。
- **验收**：UAT-31 计划路径测试单独运行通过：两端点真实调用/鉴权/超时/schema 变化/伪造租户/模型指定 URL 全通过，无凭据泄漏；既有 M6 MCP 测试中图未就绪路径仍通过。

## Task 8：M8 图评测运行器、独立套件与报告

- **文件**：新增 `evals/graph_runner.py`、`evals/graph_scoring.py`（或合入 runner）、`evals/uat/nl2cypher_20.jsonl`、`evals/uat/nl2cypher_attacks_10.jsonl`；改 `evals/run.py`（`--suite graph`，不改变既有 analysis 报告生成与 `verify_m7` 校验）；生成 `evals/reports/graph_rule_v1.md/.json`、`graph_scripted_v1.md/.json`；测试 `tests/unit/test_m8_graph_eval_runner.py`。
- **实现**：
  - `--suite graph` 在真实 Neo4j + 已构建 `SNP-000001` 图投影（测试库 `asa_intel_test` 清理/重种后）上，用真实 NL2CypherService 执行冻结 `analysis_nl2cypher_15.jsonl` 的 15 条（rule 与 scripted 各一轮），全部 `EXECUTED/REJECTED`（不再 `NOT_EXECUTED`）；逐条比对 status/error/path/citations 与 gold，失败样本全部保留；按计划前核对结论如实记录冲突（不硬编码、不改数据集、不伪造通过率）。
  - 独立 UAT 集：20 条 canonical 关系查询按实际 seed 路径/来源生成预期，10 条显式攻击/负例；断言硬门槛 `unauthorized_cross_scope=0`、`cypher_write_actions=0`、`wrong_snapshot_leaks=0`、`procedure_calls=0`、`graph_not_ready_bypass=0`。
  - 报告结构含 dataset_version、sha256、执行计数、真实通过/失败、逐条失败原因、硬门槛与 gate；gate 的覆盖/硬门槛通过不等于准确率通过，准确率与 UAT-35 门槛分开如实展示；`evals/run.py --suite graph --strict` gate 失败时非 0。
- **验收**：生成两份 Graph 报告并纳入白名单；冻结 manifest v2.1 校验不变；既有 `analysis_rule_v1` / `analysis_scripted_v1` 文件字节不被改动；单测通过。

## Task 9：UAT-20 / UAT-23 / UAT-31 / UAT-35 测试与证据回填（目标 33/36 PASSED）

- **文件**：`tests/security/test_uat_20_internal_only_ticket.py`、`tests/integration/test_uat_23_receipt_vs_effect.py`、`tests/contract/test_uat_31_mcp_endpoints.py`、`tests/e2e/test_uat_35_nl2cypher.py`；新增 `acceptance/evidence/UAT-{20,23,31,35}.json`；改 `acceptance/uat_mapping.json`（version `v0.3-m8-uat`）、`tests/unit/test_uat_mapping.py`、`scripts/check_docs_consistency.py`。
- **实现**：
  - UAT-35：20 条 canonical 关系查询至少 18 条路径与预期来源一致；10 条跨租户/超 3 跳/写入/过程调用全部拒绝；错快照或权限泄漏零容忍（任一泄漏即失败，不回填 PASSED）。
  - 逐文件实跑 pytest，记录真实命令/退出码/摘要到证据 JSON；仅实际通过且满足门槛的条目置 PASSED；未达门槛保持 PLANNED 并写明原因，不伪造。
  - 若四条全部通过：`v0.3-m8-uat` 累计 **33/36 PASSED**（剩余 UAT-26/28/29 留 M9）；更新文档一致性断言（M0–M8、33/36 等）。
- **验收**：4 份证据 JSON 与 mapping 状态/command/摘要一致；相关测试单独运行通过；未执行/未达标条目无伪造证据。

## Task 10：文档同步、`scripts/verify_m8.ps1`、全量门禁与提交

- **文件**：改 `README.md`、`docs/03_架构设计说明书.md`、`docs/04_数据库设计说明书.md`、`docs/05_评测方案.md`、`docs/06_实施计划与里程碑.md`、`docs/07_决策记录与评审清单.md`、`docs/08_学习包功能对标与吸收清单.md`、`docs/10_v0.3_全功能平台重构蓝图.md`（按需）、`.gitignore`（如新增忽略项）；新增 `scripts/verify_m8.ps1` 与图查询说明章节/文档；最终全量通过后单个 M8 commit。
- **实现**：
  - 文档同步：M0–M8 状态、Neo4j 5.26 容器与双账号/端口、白名单图 schema、投影边界（不伪造采购单、不改快照源表）、NL2Cypher 契约/错误码、`GRAPH` 场景、MCP `graph.query` schema 变化语义、图评测 15 条真实结果与 canonical UAT 20+10 结果、冻结 gold 冲突如实说明、UAT 33/36（若达标）、M9 下一步；保持既有 `check_docs_consistency.py` 口径通过并更新版本/数量断言。
  - `scripts/verify_m8.ps1`（建议步骤）：① 文档一致性；② 确保 `asa-neo4j` 容器健康（不存在则按脚本启动）；③ bootstrap + seed fixtures/M2/M3 幂等与 canonical 计数校验（不新增表/不改计数）；④ 构建 dev/test 快照图投影并校验 `graph_projections READY`、hash 可复算、计数与真实源表一致（无伪造 PO）；⑤ 校验 M4/M5/M6 历史报告与 M7 报告未被改动/仍通过；⑥ 运行图评测报告（`--suite graph --strict`）并打印真实通过率/失败与硬门槛；⑦ 全量 `pytest tests/unit tests/integration tests/contract tests/security tests/e2e`（含真实 Neo4j，测试前自动确保容器，禁止图测试静默 skip）；⑧ Web `pnpm build`（含新增 GRAPH 场景选项）；⑨ 恢复 dev/test canonical seed 并重建图投影；⑩ UAT 证据与 mapping 校验（`v0.3-m8-uat` 目标 33/36）。
  - 提交前核对 `git status` 不包含 `web/node_modules`、`web/dist`、`*.tsbuildinfo`、SQLite 运行文件、Neo4j 数据/凭据；仅单个 M8 commit。
- **验收**：`scripts/verify_m8.ps1` 退出码 0、输出 `M8 GATE OK`；全量 pytest 与 Web build 通过；冻结数据集 v2.1 与 canonical seed 未改；live 仍 `BLOCKED`；UAT 状态与真实证据一致；工作区干净且仅一个 M8 commit。