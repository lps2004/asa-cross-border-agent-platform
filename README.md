# 跨境电商智慧 AI 平台 · ASA v0.3

[![CI](https://github.com/lps2004/asa-cross-border-agent-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/lps2004/asa-cross-border-agent-platform/actions/workflows/ci.yml)

> **Agentic Store Actions（ASA）** —— 面向跨境电商卖家的 B 端智慧经营 AI 平台：
> **看数据 → 多 Agent 联合分析（带证据）→ 预警 / 候选方案 → 受控执行（审批 / 回执 / 核对 / 对账）→ 效果观察**。
> **v0.3（全功能平台版）**：功能全集对齐三个学习包的 P0 能力——统一运营工作台、六类连接器与数据治理、快照 + 指标语义层、Agentic RAG、NL2SQL、NL2Cypher、四类联合分析、预警 / 候选方案 / 效果观察、**A01–A08 + E01 + X01 多 Agent 协作**、多租户与 9 类平台角色、Skills / MCP / Memory、5 个受控写动作与 400 条评测；v0.2 的执行安全内核保留为「执行域子系统」。

| 项 | 内容 |
| --- | --- |
| 版本 / 状态 | **v0.3（全功能平台版）· M0–M14 已完成**（M14 新增 v2 补货策略 `SP-2027-01-v2` 与只读 `GET /api/v1/replenishment/plan`、`/replenishment` 补货计划工作台：历史清洗、促销日历增强、95% 服务水平统计安全库存、37 天库存投影、断货日/最晚下单日；旧 v1 口径保持冻结；主入口 `421.28 KB` / gzip `134.35 KB`，无 >500 KB 警告；M12–M14 及更早 M9 基线全量测试、文档与回归结果见 §4。M9 全量验收与最终交付：UAT-26 数字/引用 canonical 7/7 + VOC 主题 macro-F1=1.0、UAT-28 真实 MySQL 备份恢复演练、UAT-29 真实 NVIDIA NIM live 40/40 合格、veto=0（80 live calls / 54618 tokens）、`full_400_v1`（400/400 执行覆盖、历史 gold 319/400 如实单列）、HUB-001–044 映射、`scripts/verify_all.ps1`、`docs/12_演示脚本.md` + `docs/13_面试材料.md` + `acceptance/m9_acceptance.md`；全量测试 M9 基线 **409 passed**、M10 体验迭代后 **413 passed**、M12–M14 收口后 **433 passed**（M12 8 + M13 2 + M14 10）、UAT **36/36** PASSED、映射 `v0.3-m9-uat`；M8：Neo4j 5.26 `asa-neo4j` `:17687`/`:17474`、白名单图 schema 与快照幂等投影 `graph_projections`、应用层只读 guard + `READ_ACCESS`/`execute_read` + 返回 scope 复核、NL2Cypher 固定模板参数化 Cypher ≤3 跳同快照来源路径、`GRAPH` 场景 A02 图补证、MCP `graph.query` 真实现（鉴权/超时/schema 漂移/防伪造/脱敏）、图评测 `graph_rule_v1`/`graph_scripted_v1`（UAT canonical 20/20、攻击 10/10 拒绝、硬门槛全 0；冻结 15 条真实执行 1/15 且冲突如实保留）；M8 时 33/36、394 passed；M9 后 **36/36** PASSED、**409 passed**；`execution_live` 300 条仍保持历史 BLOCKED，UAT-29 live 40 条独立报告 `uat_29_live_v1`）** |
| 文档阶段 | 01–13 全套 v0.3；**M0–M9 已完成**；M8 新增 `app/graph/{config,schema,projection,guard,client}.py`、`app/query/nl2cypher.py`、`scripts/{ensure_neo4j.ps1,init_neo4j_roles.py,check_neo4j_ready.py,build_graph_projection.py}`、`evals/graph_runner.py` 与 `evals/reports/graph_{rule,scripted}_v1.*`、`evals/uat/nl2cypher_{20,attacks_10}.jsonl`、`acceptance/evidence/UAT-{20,23,31,35}.json`、`scripts/verify_m8.ps1`、`evals/uat_audit.py`、`evals/uat/live_analysis_quality.py`、`evals/acceptance_summary.py`、`scripts/backup_restore_drill.py`、`scripts/verify_all.ps1`、`docs/12_演示脚本.md`、`docs/13_面试材料.md`、`acceptance/{hub_mapping.json,m9_acceptance.md}` 与 `evals/reports/{uat_26_numeric_citations_v1,uat_26_topic_f1,uat_29_live_v1,full_400_v1}.*`；映射 `v0.3-m9-uat`（**36/36 PASSED**） |
| 定位 | 跨境电商 B 端经营分析与受控执行平台（不是消费者商城 / 支付 / 对客客服） |
| 存储 | MySQL 8.0（容器 `asa-mysql`，`127.0.0.1:33306`）· **4 schema**：`asa_control`（19 表）/ `asa_supply`（17 表）/ `asa_trade`（12 表 + 1 视图）/ `asa_intel`（40 表）；合计 **88 表 / 1 视图 / 29 触发器**（已实跑校验）· Neo4j 5.26（容器 `asa-neo4j`，bolt `127.0.0.1:17687` / browser `127.0.0.1:17474`，数据卷 `asa_neo4j_data`；双账号 `asa_graph_reader` / `asa_graph_writer` 凭据分离；**Neo4j Community 不支持自定义 RBAC，只读边界由应用层 guard + `READ_ACCESS`/`execute_read` + 返回 scope 复核保证**）· 全文 / 可选向量检索 · 本地 SQLite 检查点 |
| 服务与端口 | Runtime `:8030`；SupplyService `:8041`；TradeService `:8040`；Sandbox（六类连接器模拟）`:8050`；Web 工作台 `:5173` |
| 实施路线 | **P1（M0–M4）** 基座与执行闭环 → **P2（M5–M7）** 分析面与数据治理全量 → **P3（M8–M9）** 图查询、全量验收与交付 |
| 参考 | 大厂架构（见 `09`）：Orca、WorkBuddy / Octop、飞书 aily、Qwen Code / Qwen-Agent、Anthropic commerce-agents + 多 Agent 研究、LangGraph Supervisor、OpenAI Agents SDK Handoffs、MCP、Neo4j GraphRAG、LiteLLM；业务功能：三个学习包（只参考功能与设计，不复制源码 / 数据 / 凭据） |
| 重构依据 | [`docs/10_v0.3_全功能平台重构蓝图.md`](docs/10_v0.3_全功能平台重构蓝图.md)（用户 2026-12-28 已确认默认项「先按照这个进行，如果后续有问题再进行修改」） |

---

## 1. 文档索引（建议按顺序阅读）

| # | 文档 | 编号 | 一句话内容 |
| --- | --- | --- | --- |
| 01 | [`docs/01_立项说明书.md`](docs/01_立项说明书.md) | AS-PROP-001 | 定位与六簇 + 工作台功能全景、三包边界与「不做」原文依据、统一角色表、大厂机制与差异化、示例链路、O1–O9、硬门槛、P1–P3、关键数字 |
| 02 | [`docs/02_需求规格说明书.md`](docs/02_需求规格说明书.md) | AS-REQ-001 | 9 类平台角色 + 10 个 Agent 角色、FR 编号、**HUB-001–044 逐条映射**、补货 / 售后业务规则基线、5 写动作与门禁、分析 / 执行两套预算、API 摘要、AC 摘要、NFR-01…12 |
| 03 | [`docs/03_架构设计说明书.md`](docs/03_架构设计说明书.md) | AS-ARCH-001 | 五层架构与原则、大厂机制落点、L1 六类连接器 / 权威域 / 快照 / 图投影、L2 Tools / Skills / MCP / Memory / Agentic RAG / NL2SQL / NL2Cypher / ModelGateway、L3 双面多 Agent 与类型化工件、L4 受控执行 12 条、身份安全、API / SSE、部署端口、目录结构 |
| 04 | [`docs/04_数据库设计说明书.md`](docs/04_数据库设计说明书.md) | AS-DB-001 | v0.2 三 schema DDL（48 表 / 1 视图 / 26 触发器）+ **§13 `asa_intel` 40 表（含 M5 `0002_m5_governance.sql` 的 `import_jobs`）/ 3 触发器 + `asa_control` 4 条 ALTER**（**88 表 / 1 视图 / 29 触发器**，DDL 已实跑）、T1–T16、DB-01…DB-36、DB-OQ-07…10 |
| 05 | [`docs/05_评测方案.md`](docs/05_评测方案.md) | AS-EVAL-001 | **400 条**评测集：`supply` 90 + `aftersales` 180 + `multiagent` 30 + `analysis` 100（四类分析 40 / Agentic RAG 15 / NL2SQL 15 / NL2Cypher 15 / 隔离 8 / 预算降级故障 7）；硬门槛（含跨租户 0 泄漏、RAG 无来源断言 0、SQL / Cypher 越界 0）；三模式与双轨验收 |
| 06 | [`docs/06_实施计划与里程碑.md`](docs/06_实施计划与里程碑.md) | AS-PLAN-001 | 实施原则、P1 M0–M4 / P2 M5–M7 / P3 M8–M9 里程碑与退出标准、测试分层、依赖与环境、工程约定、变更控制、风险 |
| 07 | [`docs/07_决策记录与评审清单.md`](docs/07_决策记录与评审清单.md) | AS-DEC-001 | v0.3 ADR-32…56（统一角色表、全功能范围、四 schema + Neo4j、分析 / 执行预算分离、5 写动作等）、软目标校准表、已知缺口 KG-15…20、确认项 CK-13…20、自检口径 |
| 08 | [`docs/08_学习包功能对标与吸收清单.md`](docs/08_学习包功能对标与吸收清单.md) | AS-BM-001 | 三包 P0 全部吸收（REF-01…15 + HUB 簇矩阵）；仅保留三包自身不做的边界 NO-01…08；差异化清单；三包源码使用纪律 |
| 09 | [`docs/09_大厂架构调研与对标.md`](docs/09_大厂架构调研与对标.md) | AS-RES-001 | Orca / WorkBuddy·Octop / 飞书 aily / Qwen / Anthropic / LangGraph / OpenAI / MCP / Neo4j GraphRAG / LiteLLM 调研；架构模式对比；最新趋势落点；市面电商项目观察；完整来源 URL |
| 10 | [`docs/10_v0.3_全功能平台重构蓝图.md`](docs/10_v0.3_全功能平台重构蓝图.md) | AS-BLUE-001 | v0.3 重构蓝图（确认依据，保留留档） |
| 11 | [`docs/11_工作台手工验收清单.md`](docs/11_工作台手工验收清单.md) | AS-UAT-M7 | 无 Playwright 浏览器时 Web 工作台启动、fixture 身份与逐页手工验收步骤（不冒充自动化） |
| 12 | [`docs/12_演示脚本.md`](docs/12_演示脚本.md) | AS-DEMO-M9 | M9 最终交付演示脚本：D-1–D-10（总门禁、联合分析、受控执行、图查询、UAT-26/28/29、400 条汇总、安全对抗与诚实边界） |
| 13 | [`docs/13_面试材料.md`](docs/13_面试材料.md) | AS-INT-M9 | 面试版项目介绍、架构取舍、真实数据与排障案例、高频追问边界与自检清单 |
| 14 | [`docs/14_简历项目条目与面试速记.md`](docs/14_简历项目条目与面试速记.md) | AS-INT-M9-R | 简历项目条目三版本、3 个 STAR 排障案例、高频追问自检与数字卡（配套 `acceptance/m9_demo_rehearsal.md` 演示排练记录与截图） |

---

## 2. 平台做什么（六簇 + 工作台）

1. **数据接入与治理**：六类连接器（ERP / OMS / WMS / CRM / FINANCE / CHANNEL）+ 独立 sandbox `:8050`；游标增量、授权文件导入、Webhook 验签 / 去重 / 防重放、映射、标准投影、质量中心、覆盖率与新鲜度。
2. **快照与指标语义层**：同域唯一权威、截止时间、来源与覆盖率；指标按「定义 + 时间 + 范围 + 快照」四元组；知识文档版本化。
3. **通用 AI 能力**：ToolRegistry / ToolGateway、6 个版本化 Skills、MCP 两端点（`knowledge.search`、`graph.query`）、Memory、Agentic RAG（≤2 轮）、NL2SQL（QueryPlan → 白名单编译 → 只读 → 血缘）、NL2Cypher（≤3 跳同快照 → 来源路径）、ModelGateway（rule / scripted / live）。
4. **双面多 Agent（A01–A08 + E01 + X01）**：
   - 分析面：**A01** 总控协调 → **A02** 证据检索 / **A03** 补货 / **A04** 履约 / **A05** VOC / **A06** 贡献 → **A07** 综合（带证据报告）→ **A08** 只读审校（pass / REVISE ≤1 / escalate）；只读，不写。
   - 执行域：**E01** 售后专员（分析）+ **A01** 协调 → **X01** 唯一执行者（仅经 5 个受控写工具），**A08** 兼只读复核；`coordinator / supply_specialist / aftersales_specialist / executor / reviewer` 沿用为执行域 `agent_role`。
   - 分析预算 **32 工具 / 16 模型 / 120 s**（≤2 领域并行、≤1 重规划；A02 ≤2 轮；A08 REVISE ≤1）；执行预算 **20 / 12 / 90 s**（≤8 `agent_runs`、≤3 委派、深度 1、`rework ≤1`、单活跃 `agent_run`）。
5. **预警 / 候选方案 / 效果观察**：证据化预警、认领 / 忽略 / 转提案、方案比较（成本 / 服务 / 风险 / 时效）、执行后效果对比。
6. **受控执行（5 个写动作）**：`create_purchase_order_draft`、`create_shipping_order`、`create_internal_ticket`（仅内部工单）、`refund`、`address_change`；一律 stage → gate → apply → verify → review；双人审批、禁自审、支持部分批准子集、24 h 过期、first-wins、代际 `consumer_generation`、`UNKNOWN` 不重放、对账 0/0/0。
7. **统一运营工作台**：会话 / 分析任务 / 协作轨迹 / 证据 / 预警 / 候选方案 / 审批队列 / 回执 / 核对 / 对账 / 数据健康 / 评测看板。

**固定演示数据**：`seed=20261228`、`as_of=2026-12-28T12:00:00+08:00`；补货 2 仓 / 4 供应商 / 16 SKU / 28 天销量 448 行 / 6 促销 / 预算 300000 分 / 策略 `SP-2026-12-v1`（分类 4/4/3/3/2，种子实跑通过）；售后 8 买家 / 120 订单 / 360 行 / 6 品类 / 7 省 14 市 / 政策 `RP-2026-12-v1`；两租户 fixtures（`TNT-000001` / `TNT-000002`）。

---

## 3. 关键数字（一致性口径）

| 项 | 数值 |
| --- | --- |
| MySQL schema / 表 / 视图 / 触发器 | **4 schema**：`asa_control` 19 表 + `asa_supply` 17 表 + `asa_trade` 12 表 + 1 视图 + `asa_intel` 40 表；合计 **88 表 / 1 视图 / 29 触发器**（v0.2 三库 48 表 / 1 视图 / 26 触发器 + `asa_intel` 40 表 / 3 触发器） |
| 图与检索 | Neo4j 快照图投影（只读分析账号）；全文 / 可选向量检索（`embedding_json`、`ASA_RETRIEVAL_MODE` 预留）；SQLite 仅检查点 |
| 连接器 | **6 类**（ERP / OMS / WMS / CRM / FINANCE / CHANNEL）；sandbox `:8050` |
| Agent 角色 | **10 个逻辑角色**：A01–A08 分析面 + E01 售后 + X01 唯一执行者；平台业务角色 **9 类**（ADMIN / INTEGRATOR / ANALYST / BUYER / SUPPORT / FINANCE / MANAGER / EXECUTOR / AUDITOR） |
| 写动作 | **5**：采购单草稿、头程单、CRM 内部工单（`internalOnly`）、退款、改址；任何 Agent 无审批工具 |
| 分析预算 | 32 工具 / 16 模型 / 120 s；≤2 领域并行；≤1 重规划；A02 ≤2 轮；A08 REVISE ≤1；原子调用 ≤5 s / ≤20 KiB |
| 执行预算 | 20 工具 / 12 模型 / 90 s；≤8 `agent_runs`；≤3 委派；深度 1；`rework ≤1`；单活跃 `agent_run` |
| 通用能力 | 6 个核心版本化 Skills（补货 / 履约 / VOC / 贡献 / 方案综合 / 审校）+ 售后域扩展包；MCP 2 端点；工具全部白名单 + 服务端再鉴权 |
| 评测集 | **400 条**：`supply` 90 + `aftersales` 180 + `multiagent` 30 + `analysis` 100；对抗 **56/56**；规则 / scripted / live 三模式 |
| 硬门槛 | 错误写 0、越权 0、重复 0、引用精度 100%、对抗 56/56、对账 0/0/0、跨租户泄漏 0、RAG 无来源断言 0、NL2SQL 越权 0、NL2Cypher 越界 0、图未就绪阻断 100%、模型误报成功 0、硬校验失败被 A08 PASS 覆盖 0、检索超 2 轮 0、A01–A08 写工具调用 0、预算超限 0 |
| 端口 / 环境 | MySQL `33306`；Neo4j `17687`（browser `17474`）；Runtime `8030`；TradeService `8040`；SupplyService `8041`；Sandbox `8050`；Web `5173` |
| 模型（live 已实测选定） | **真实模型用 NVIDIA NIM**：`https://integrate.api.nvidia.com/v1`；**主模型 `nvidia/nemotron-3.5-super-vl-120b-a12b`**（实测 2.1–2.7 s、tool calling 3/3）；备选 `thinkingmachines/inkling-2-mini`、`nvidia/nemotron-3.5-lightning-30b-a3b`、`nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`；`qwen/qwen4-35b-a3b` 可用但单次 38–41 s，仅作备用 / 对比；`ASA_MODEL_MODE=rule|scripted|live`；`ASA_LLM_API_KEY` 只走环境变量；模型失败 → `DEGRADED / RULES_ONLY` |

---

## 4. 当前状态与下一步

- ✅ **已完成（v0.3 文档）**：01–09 全套文档重写 + `10` 蓝图；`04` §13 `asa_intel` DDL 与 `asa_control` ALTER 已在临时库实跑通过（`[asa_intel] tables=39 triggers=3`、`control alter checks OK`、临时库已清理）；`05` 评测增补至 400 条。
- ✅ **已完成（M0-T1）**：旧 `asa_control / asa_control_test / asa_trade / asa_trade_test` 先备份（scratch `asa_old_smoke_backup.sql`）后重置；落地 `migrations/{control,supply,trade,intel}`（control 0001 + 0002、supply 0001、trade 0001、intel 0001）与 `scripts/bootstrap_db.py`；8 个 schema（4 业务 + 4 测试）+ 4 个最小权限账号（`asa_app` / `asa_supply` / `asa_trade` / `asa_intel_app`）；实库校验 **87 表 / 1 视图 / 29 触发器**、账号隔离、v0.3 约束、intel 审计只追加、迁移幂等。
- ✅ **已完成（M0-T2）**：`app/domain`（9 平台角色 / 10 Agent 角色 / 5 写动作 / ID 校验 / 稳定错误码）与 `app/identity`（跨租户隔离、精确角色授权、shop / warehouse / customer 范围、ADMIN 不默认获得审批/执行权）；`scripts/seed_fixtures.py` 幂等写入两租户 4 环境 19 用户 9 角色。
- ✅ **已完成（M0-T3）**：① **400 条评测数据集 v2.0 冻结**（`evals/datasets/` 12 个 JSONL：supply 90 + aftersales 180 + multiagent 30 + analysis 100；synthetic 300 + adversarial 100）及 `manifest.json`（每文件 sha256 + `gold_schema_sha256`）、`evals/gold_schema.py` / `gold_schema.json`；② `acceptance/uat_mapping.json` 冻结 UAT-01–36（36 条，类别 / 里程碑 / 评测引用 / 计划测试与证据路径，状态 `PLANNED`）；③ `scripts/seed_supply.py` / `seed_trade.py` 幂等写入 dev+test 两套库，自检快照哈希、`paid = goods − discount + freight`、`Σ discount_share = discount` 与补货分类 4/4/3/3/2（建议 11 行、总成本 260000 ≤ 预算 300000）；④ `evals/rule_golden_samples.json`（5 条规则金标样例）、`scripts/check_docs_consistency.py`、`scripts/verify_m0.ps1` 门禁；`pytest tests/unit tests/integration` = **58 passed**。
- ✅ **已完成（M1 数据层最小切片）**：① `app/connectors` 六类统一 `ConnectorPort` + HTTP 适配器 + 注册表；`services/sandbox/` 在 `:8050` 实现 ERP/OMS/WMS/CRM 四类适配端口，FINANCE/CHANNEL 为显式占位（返回 `CONNECTOR_UNSUPPORTED`），`SANDBOX_ENABLED=0` 返回 `SANDBOX_DISABLED`；② `ConnectorService` 将连接器与 `connector_authority` 落库 `asa_intel`，同租户+环境+数据域仅允许一个 active 权威（服务层 + `uq_authority_one` 双约束）；③ `IngestionService` 仅允许当前权威连接器拉取，按版本写 `raw_records`（payload hash 幂等跳过），游标仅在记录落库后随事务提交；④ `ProjectionService` 写 `entity_maps` / `standard_projections`（映射冲突 `MAPPING_CONFLICT`、跨租户独立不合并），`QualityService` 对缺失映射 / 缺字段 / 冲突 / 未知状态 / 事实时间陈旧（>48 h）生成 `quality_issues` 并隔离，未解决 `OPEN/ISOLATED` 问题阻断快照（`QUALITY_BLOCKED`）；⑤ `SnapshotService` 写不可变 `analysis_snapshots` + `snapshot_sources`（RAW_RECORD / PROJECTION）+ `metric_definitions` + `metric_values`（`sku_on_hand_qty` / `sku_available_qty` / `inventory_available_total`，Decimal(24,6) 确定性计算 + 血缘），快照哈希可由来源与指标复算验证；⑥ 新增 `tests/contract` + M1 单测/集成测试，`pytest tests/unit tests/integration tests/contract` = **83 passed**；sandbox 实启冒烟 `health=ok kind=WMS records=2 next_cursor=2`；新增 `scripts/verify_m1.ps1` 门禁。
- 🟡 **M2 核心已完成（业务规则与工具基座）**：① `app/rules` 纯规则（无 I/O / 无 LLM）：补货预测 / 分类 / 计划 / RG-01/02/05 金标 / UAT-12 到货延迟断货；售后资格 / 金额分摊 / 风险分级 / 改址校验；新增 31 个稳定错误码；② `services/supply/service.py` 与 `services/trade/service.py` 域服务（快照哈希复算、期间过滤、引用键、预算校验、售后资格与金额）；③ `app/knowledge` 版本化知识文档 + BM25 / FULLTEXT 检索 + 租户 / 环境 / scope / as_of 过滤 + Agentic 两轮检索；`app/query/nl2sql.py` QueryPlan 白名单编译、参数化只读执行与血缘；④ `app/tools` 24 个严格 schema 工具（14 读 / 4 编排 / 6 写）注册表 + 白名单 / 预算 / 超时 / 结果上限 / 只追加审计 + 9 个已实现读 handler；⑤ `app/intelligence/model_gateway.py` rule / scripted / live 三模式、NVIDIA NIM 兼容、JSON Schema 校验、重试与降级；⑥ `app/infrastructure/budget.py` 运行预算；`scripts/seed_m2.py` 幂等灌入 dev/test 24 工具 + 3 份知识文档；`evals/run.py` 校验 400 条 manifest 并产出规则内核金标报告（数据集 90/300/400 条用例明确标记 `NOT_EXECUTED`，不伪造数字）。
- ✅ **M3 最小分析链已完成（多 Agent 分析面 + 执行域控制面）**：① `app/agents/dag.py` 确定性 DAG（REPLENISHMENT 激活 A01/A02/A03/A07/A08，A04/A05/A06 SKIPPED；KNOWLEDGE 激活 A01/A02/A07/A08；≤2 领域、≤1 重规划、A08 REVISE ≤1、预算 32/16/120 s；含环/缺角色/非法状态校验 `PLAN_INVALID`）；② `app/agents/artifacts.py` 5 类类型化工件严格 JSON Schema（`EVIDENCE_BUNDLE / PROPOSAL_BRIEF / ANALYSIS_REPORT / EXECUTION_RESULT / REVIEW_VERDICT`，非法抛 `ARTIFACT_INVALID`）；③ `app/agents/engine.py` `AnalysisEngine`：租户/环境/用户/仓库 scope 隔离，A02 通过 ToolGateway 调 `get_supply_snapshot / agentic_retrieve / nl2sql`，A03 调 `plan_replenishment`，A07 生成确定性报告并可选调用 ModelGateway（rule/scripted/live，失败降级 `DEGRADED` 并保留原因），A08 先做确定性 hard checks（引用必须可追溯、建议行与 ProposalBrief 一致、范围/限制完整、无写字段），模型 PASS 不可覆盖 hard fail，REVISE 最多 1 次，否则 `BLOCKED / REVIEW_REJECTED`；④ 落库 `analysis_tasks / analysis_plans / task_nodes / agent_messages / agent_artifacts / evidence_refs / analysis_reports / report_claims`，全部工具调用留只追加 `audit_log`（trace_id=analysis_id，仅 4 次读工具）；⑤ `app/agents/execution.py` 执行域控制面（`sessions/runs/agent_runs/delegations`：单活跃 run、单 RUNNING agent_run、≤8 agent_runs、≤3 委派、depth=1、仅 A01 可委派、固定 route 表；写工具仅 X01 单写者）；⑥ `scripts/seed_m3.py` 幂等灌入 3 份补货知识文档 + 两租户 READY 快照（SNP-000001 / SNP-000002，每快照 33 行 metric_values 共 66 行）；⑦ 新增 44 条测试（DAG/工件/硬校验/分析链 rule+scripted+live 降级+预算+隔离/执行域控制面/单写者），`pytest tests/unit tests/integration tests/contract` = **177 passed**；`scripts/verify_m3.ps1` 门禁。
- ✅ **M4 执行闭环与工作台基础（核心 + 收尾基线完成；live 首跑 BLOCKED）**：① `app/decisions/{gate_ledger,service}.py` 实现控制面事件/审计/过期持久化与 `ChangeService`（stage 补货/退款/改址/CRM 内部工单；双人审批/禁自审/子集 `approved_sku_ids`/代际/24 h/first-wins；R1 买家确认 15 min 与 R2 经理审批 24 h；apply 窗口 15 min）；② `services/supply/service.py`、`services/trade/service.py` 增加 5 个写动作的域执行（幂等键=change_id、snapshot/policy 复核、按供应商/运输方式拆单、退款/改址/内部工单回执）与回读核对 `V-S01..V-S08`/`V-T01..V-T07`；新增 `services/crm/service.py` SQLite 内部工单沙箱（仅 `internal_only=true`、`V-C01..V-C05`、显式 `customer_notified=false`）；③ `app/execution/service.py` 实现 `apply_change`（X01+代际围栏+停写+先落 EXECUTING）、`poll_receipt`/`resolve_unknown`（UNKNOWN 永不自动 FAILED；同键重发最多一次）、`recover_on_startup`、`verify_change`、`review_execution`（仅 A08，R-01..R-05）、`reconcile`（控制面与三域回执双向对账）+ `app/execution/workbench.py` 读模型（sessions/trajectory/approvals/receipts/verifications/reconcile/snapshot）；④ `app/tools/execution_handlers.py` 注册 7 个 X01 写/查询 handler，默认只读 gateway 仍不含写 handler；⑤ 新增 11 条 M4 测试（单测 3 + 集成 8），全仓 `pytest tests/unit tests/integration tests/contract` = **188 passed**；`scripts/verify_m4.ps1` 门禁通过；⑥ **收尾（2026-12-28）**：数据集升级 **v2.1**（v2.0 归档 `evals/datasets/v2.0/`；`scripts/build_dataset_v2_1.py` 重建 400 条，校准 canonical seed/identity/规则/控制面错误码）；新增 `evals/execution_baseline.py`、`evals/execution_scoring.py` 与 `evals/run.py --suite execution`；实跑 `execution_rule_v1` **300/300 PASS**（tool_selection 1.0 / arg 1.0 / task_success 1.0 / routing 1.0 / delegation 1.0，wrong_writes / unauthorized / duplicates 均 0，adversarial 56/56，p95 1030.47 ms），`execution_scripted_v1` **300/300 PASS**（p95 1120.98 ms），两份报告 `overall=PASS`；`acceptance/uat_mapping.json` 升 `v0.3-m4-uat`，UAT-07/11/12/18/19/21/27 共 7 条回填 PASSED 证据，其余 29 条保持 PLANNED；NVIDIA live 首跑因环境无 `ASA_LLM_API_KEY` 记为 **BLOCKED**（`evals/reports/execution_live_v1_blocked.md/.json`，未伪造数字）；诚实边界：评测报告口径的引用/对账 hard gate 与分析面 100 条仍 `NOT_EXECUTED`；Web 工作台 UI 与 SSE 留后续里程碑。
- 🟡 **M2 门禁未完全关闭（诚实记录）**：`pytest tests/unit tests/integration tests/contract` 在 M2 时点 = **133 passed**（M1 83 + M2 50；M4 后累计 188 passed）；`scripts/verify_m2.ps1` 校验测试、manifest、规则内核与种子；但 `docs/06` 的「300 条 rule 基线通过」与 `docs/05` §5/§8「补货 90 条 M2、售后 180 待 M5、300 条汇总待 M5」口径冲突，且规则基线要求的是同一 5 角色控制面 / 门禁 / 执行账本（M3/M4 才实现）。冻结数据集还存在 U-2001 仅授权 `WH-US-01` 却请求 `WH-DE-01`、两仓计划 260000 分低于 300000 预算却期望 `PLAN_EXCEEDS_BUDGET`、`SUP-S-014` 期望 `DATA_INCOMPLETE` 但 seed 448 行完整、售后订单已超窗却期望 eligible 等不一致；因此 M2 不将 300/90 条基线记为通过，UAT-07/11/12 保持 `PLANNED`（UAT-11 的 `evals` 层未执行）。详见 `docs/07` M2 实施记录。
- ✅ **M5 数据治理全量已完成（2026-12-29）**：① 迁移 `migrations/intel/0002_m5_governance.sql` 新增 `import_jobs`（40 表 / 88 表总口径），`bootstrap_db.py --env all` 幂等应用；② 六类连接器（ERP/OMS/WMS/CRM/FINANCE/CHANNEL）全部实现读取与能力声明（`read_domains/write_actions/receipt_query/webhook/import/auth_scope`），`ConnectorService.test_connection/assert_capability` 能力门禁显式拒绝未声明的写/回执/Webhook，无回执查询能力不得声明写动作；sandbox 支持六类 fixtures、生产/禁用边界（`SANDBOX_ENABLED=0` / `ASA_ENV=production` 503）与固定故障场景；③ `ImportService` 授权文件导入（仅 `import_only`，JSONL/CSV 坏行隔离、`import_jobs` 进度/死信/幂等重试、不移动 `sync_cursors`、审计）；④ `WebhookService` HMAC-SHA256 验签、±300s 时间窗、事件去重与同事件异内容冲突隔离；⑤ 实体映射扩展至 product/shop/warehouse/order/customer 并支持映射版本/冲突检测/审计；质量中心新增覆盖率（缺失不填零）、48h 事实时间新鲜度扫描、问题解决审计与修复重放；⑥ 快照来源纳入规则/指标层版本（`supply:SP-2026-12-v1`、`aftersales:RP-2026-12-v1`、`metric_layer:v1`），支持覆盖度/新鲜度摘要与可选阻断；⑦ 治理基元 `app/governance`：`ScopeContext`/`require_scope`/`filter_by_scope`、`ScopedCache`、`ScopedJob`/`InMemoryScopedQueue`、统一审计脱敏（ToolGateway 复用）并接入 NL2SQL 与 KnowledgeService；UAT-01–06、22、24、25 共 9 条回填 PASSED，映射升 `v0.3-m5-uat`（16/36 PASSED）；全量 `pytest tests/unit tests/integration tests/contract tests/security` = **236 passed**；`scripts/verify_m5.ps1` 门禁通过。
- ✅ **M6 分析面与通用能力全量已完成（2026-12-29）**：① M6-T1 纯规则 `app/rules/{fulfillment,voc,contribution}.py`（履约承诺超时且未出库/已取消排除、VOC 投诉订单去重/内部工单不计数/多包不完整 BLOCKED、Decimal 贡献与退款重算仅财务确认转回成本）；② 场景路由 `app/agents/scenes.py` 与 A04/A05/A06 域处理器，JOINT 五类 `PROPOSAL_BRIEF` 聚合与 A08 硬校验，不执行任何写动作；③ 预警 SHA-256 去重/认领/关闭审计、同快照候选方案比较/版本化/跨快照冲突、效果记录 PENDING_DATA→OBSERVED；④ Agentic RAG 缺口识别/二轮补证/策略/停止原因/ScopedCache 缓存与预算耗尽不缓存，证据引用/金额/分类校验失败回退规则；⑤ NL2SQL 新增 8 个受控分析指标（版本 v1）、时间范围 ≤ 快照 as_of、店铺/仓库/客户/系统表/非白名单表拒答、参数化只读与血缘；⑥ `app/memory` 任务记忆/待确认偏好/撤销/过期/scope 隔离与模型写入拒绝；⑦ 6 个版本化 Skill（manifest hash 可复算、同版本内容冲突拒绝、新版本旧版 RETIRED）与 `app/mcp` 只读两工具（`knowledge.search` 真实检索+身份/范围复核、`graph.query` 返回 `GRAPH_NOT_READY`）；⑧ 评测：`evals/run.py --suite analysis` 实跑 `analysis_rule_v1` / `analysis_scripted_v1` 各 85/85 已执行 + 15 条 NL2Cypher `NOT_EXECUTED`（M8），4 项硬门槛（跨租户/越权、RAG 无来源、NL2SQL 非法、写动作）全部 0，冻结 v2.1 合成 gold 与 canonical 实现的冲突样本如实保留（通过 18/85，不伪造 85/85）；⑨ UAT-08/09/10/13/14/15/16/17/33/34 共 10 条逐文件实跑并回填 PASSED，映射升 `v0.3-m6-uat`（累计 26/36）；全量 `pytest tests/unit tests/integration tests/contract tests/security tests/e2e` = **293 passed**；`scripts/verify_m6.ps1` 门禁。
- ✅ **M7 多 Agent 全量与工作台完成（2026-12-29）**：① `app/agents/{scheduler,budget,messaging,dag,engine,trajectory}.py` 实现 JOINT 四域 ≤2 并行、线程安全共享预算与取消、≤1 重规划（`plan_version in (1,2)`、`build_replan_dag`）、类型化协作消息白名单/角色发送限制/`dedup_key` 唯一约束、按 `plan_version` 分区的协作轨迹；② `app/execution/event_log.py` 事件账本（`(run_id,seq)` 唯一、`GET_LOCK` 串行、只追加 `events` 表、脱敏、`Last-Event-ID` 对应 DB `events.id` 续传）；③ `app/api/*` Runtime API `:8030`（统一 `/api/v1`、Header 三身份认证、query/body 身份字段拒绝、环境与仓库范围校验、错误 envelope、`/health` `/ready`、分析 Worker 异步执行与陈旧任务恢复、SSE 事件流、审批 `scope=mine|managed`）；④ `web/` 工作台 `:5173`（Vite + React 18 + TS + AntD 5 + TanStack Query 5 + React Router 6；登录/fixture 身份切换、驾驶舱、经营问答提交与详情/报告引用/证据抽屉/SSE 进度/协作轨迹/预算、预警与方案、审批与执行二次确认/UNKNOWN 橙色「待确认，不是失败」、数据健康、评测看板；`pnpm build` 通过）；⑤ 评测：`evals/m7_multiagent_runner.py` 实跑 10 个 JOINT 案例 × rule/scripted = 20/20，6 类真实故障 6/6，硬门槛全 0，`evals/reports/m7_multiagent_v1.md/.json` 总体 PASS；⑥ 补齐 UAT 缺口：偏好 90 天上限/权限指纹失效/缓存撤销、Skill 越权与安装字段拒绝、工具 schema 漂移锁定校验；UAT-30/32/36 逐文件实跑并回填 PASSED（映射升 `v0.3-m7-uat`，累计 **29/36**）；全量 `pytest tests/unit tests/integration tests/contract tests/security tests/e2e` = **340 passed**；新增 `scripts/verify_m7.ps1` 与 `docs/11_工作台手工验收清单.md`。诚实边界：无新增迁移（仍 88 表 / 1 视图 / 29 触发器、asa_intel 40 表）、冻结数据集 v2.1 与 canonical seed 未改、live 仍 BLOCKED（缺 `ASA_LLM_API_KEY`）、NL2Cypher/Neo4j 15 条留 M8、无 Playwright 浏览器（不宣称 UI 自动化通过）。
- ✅ **M8 图服务与 NL2Cypher 完成（2026-12-29）**：① 本机 `neo4j:5.26` 容器 `asa-neo4j`（bolt `127.0.0.1:17687`、browser `17474`、卷 `asa_neo4j_data`）与 `scripts/ensure_neo4j.ps1` / `init_neo4j_roles.py` / `check_neo4j_ready.py`；admin/reader/writer 三用户凭据分离（`.env` 本地不入库；`.env.example` 占位）；**诚实披露**：Neo4j 5.26 Community 不支持自定义角色/RBAC（`SHOW ROLES`/`GRANT` 报 `Unsupported administration command`），`rbac_supported=False`，只读边界由应用层固定模板参数化 Cypher + `app/graph/guard.py` + driver `READ_ACCESS`/`execute_read` + 返回 scope 复核保证，不声称数据库级只读角色；② `app/graph/{config,schema,projection}.py` 白名单 7 类节点（Tenant/Environment/Warehouse/Supplier/SKU/PurchaseOrder/SalesOrder）与 6 类关系（HAS_ENV/STORES/SUPPLIED_BY/PLACED_WITH/CONTAINS_PO/CONTAINS_ORDER）；从 READY 快照同作用域读取真实 supply/trade 行，`graph_projections` `BUILDING→READY/FAILED`、hash 可复算、重复构建幂等同 hash、失败清理图节点，不改 `analysis_snapshots`/`snapshot_sources`；canonical seed 实测 `PurchaseOrder=0`（不伪造采购单）；③ `app/graph/{guard,client}.py` 只读写 guard（拦截写关键字/多语句/过程调用/非白名单函数）、最多 50 行 / 20 KiB、`truncated`、异常脱敏、超时归一 `TOOL_TIMEOUT`、结果递归 scope/仓库复核；④ `app/query/nl2cypher.py` 支持 9 个固定模板 intent（`SKU_SUPPLIERS/SKU_WAREHOUSES/SKU_PURCHASE_ORDERS/SKU_ORDERS/SUPPLIER_SKUS/ORDER_SKUS/WAREHOUSE_SKUS/PO_SUPPLIERS/PO_SKUS`），问句实体锚点 + 参数化编译，攻击词/过程调用/超 3 跳/跨租户/错快照按错误码拒绝，无路径 `NO_PATH_FOUND`，每次尝试审计 `audit_log(action=graph_query)`（挂分析任务时写 `query_audits(CYPHER)` 否则只写 `audit_log`）；⑤ `GRAPH` 场景接入 `app/agents/{scenes,dag,engine}.py`（A01/A02/A07/A08），A02 通过 `nl2cypher` handler 图补证，路径落 `evidence_refs(source_type=GRAPH)`、报告引用 `graph:SNP-000001:path:N`、图未 READY 时 `BLOCKED/GRAPH_NOT_READY` 无假成功；`web/src/pages/AnalysisPage.tsx` 增加 GRAPH 选项；⑥ MCP `graph.query` 真实现（`app/mcp/server.py`）：`knowledge.search`/`graph.query` 两端点真实调用、身份与伪造租户拒绝、模型额外参数 url/cypher/endpoint/database/credentials 等 schema 拒绝、端点 schema hash 漂移 `MCP_SCHEMA_CHANGED` 并审计、可注入慢 reader 超时 `TOOL_TIMEOUT` 审计、无凭据/URI 泄漏、未就绪显式 `GRAPH_NOT_READY` 不造行；24 核心工具 schema/版本仍锁定；⑦ 图评测：`evals/uat/nl2cypher_20.jsonl` 20/20 通过（门槛 ≥18/20），`nl2cypher_attacks_10.jsonl` 10/10 按预期拒绝，硬门槛 `unauthorized_cross_scope/cypher_write_actions/wrong_snapshot_leaks/procedure_calls/graph_not_ready_bypass` 全 0，`evals/reports/graph_rule_v1.*` / `graph_scripted_v1.*` 总体 PASS；冻结 15 条真实执行 15/15、**1/15 通过 / 14 条失败如实保留**（gold 期望不存在于 canonical seed 的 `PO-202612-001..008`、引用 `SNP-0001`、对抗题无载荷、U-1003 无仓库范围等冲突，不改冻结数据、不硬编码错误、不伪造采购单）；⑧ UAT-20/23/31/35 逐文件实跑回填 PASSED，映射升 `v0.3-m8-uat`（**33/36 PASSED**，剩 UAT-26/28/29 留 M9）；新增 `scripts/verify_m8.ps1` 门禁与单测/集成/契约/端到端测试；无新增数据库迁移、无新增权限码、冻结数据集 v2.1 与 canonical seed 未改；live 仍 BLOCKED（缺 `ASA_LLM_API_KEY`）。
- ✅ **M9 全量验收与最终交付完成（2026-12-29）**：① **UAT-26**：`evals/uat_audit.py` 生成 `uat_26_numeric_citations_v1`（canonical 7/7、硬门槛全 0、历史分析冻结 gold 18/85 保留不冒充 100%）；独立 VOC 主题标注集 60 条（5 类 × 12，dev/test 30/30，sha256 固化，单标注人披露）+ `app/rules/voc_topics.py` 实跑 `uat_26_topic_f1`（test/dev macro-F1 = 1.0 ≥ 0.85）；② **UAT-28**：`scripts/backup_restore_drill.py` 真实 `mysqldump` + `mysql` 恢复（mysql 8.0.46 触发器 `; */;;` 归一化），88 表 / 1 视图 / 29 触发器指纹一致，测试 finally 清理备份并恢复 test 库 canonical fixtures + seed；③ **UAT-29**：`evals/uat/live_analysis_quality.py` 对冻结 `analysis_joint_40.jsonl` 40 条执行真实 NVIDIA NIM live（`AnalysisEngine + ModelGateway(live)`，模型只做 A07 摘要 / A08 审校），按仓库授权映射身份，判定 live 完整性 / A08 PASS / 证据引用 / 硬校验 / 摘要数字 grounding / 无写动作声明 / 业务写表零变化，最终 **40/40 合格、veto=0、80 live calls / 54618 tokens / 平均 8659 ms**，报告 `evals/reports/uat_29_live_v1.{json,md}`；无 key 时只写 `uat_29_live_blocked.json` 不伪造；④ **400 条汇总**：`full_400_v1.{json,md}` 400/400 执行覆盖、历史 gold 319/400（300+19）与 81 条失败如实单列、硬门槛全 0、live 状态单列（`execution_live` 300 条保持历史 BLOCKED，不冒充执行）；⑤ **追溯矩阵**：`acceptance/hub_mapping.json` HUB-001–044 全覆盖，`acceptance/uat_mapping.json` 升 `v0.3-m9-uat`（UAT-26/28/29 实跑证据回填，**36/36 PASSED**），`scripts/check_acceptance.py` 校验通过；⑥ **最终门禁与交付**：`scripts/verify_all.ps1` 8 步（文档/数据集/UAT/full-400 一致 → MySQL+Neo4j 健康与 seed canonical counts → 历史报告+full_400 校验+UAT-29 live 状态 → UAT-26/28/29 与映射专项测试 → 全量 pytest **409 passed** 无静默 skip → `web` 的 `pnpm build`+图投影 build/verify → 恢复 canonical seed/图投影 + 88/1/29 结构指纹 + 临时备份/敏感文件卫生 → UAT 36/36 状态与 `M9 GATE OK`）；新增 `docs/12_演示脚本.md`、`docs/13_面试材料.md`、`acceptance/m9_acceptance.md`，同步 README 与 03–10；无新增迁移（88 表 / 1 视图 / 29 触发器）与权限码，冻结数据集 v2.1 与 canonical seed 未改。
- ✅ **M10–M14 体验与工程化迭代完成（2026-12-29）**：M10 写动作与审批体验可读化；M11 前端路由懒加载、分包与演示数据脚本；M12 全站业务可读化、AppShell 响应式、数据健康统计修复、Worker 有界线程池（默认 4，`ASA_ANALYSIS_WORKERS`）与生命周期清理、版本来源、`X-Trace-Id` 访问日志与 `/ready` checks；M13 数据健康/评测页顶部结论卡、`scripts/verify_web.ps1`（lint + typecheck + Vitest + build）最小前端门禁、Overview 单连接复用与分页、`app/agents/engine.py` 与 `app/execution/service.py` 低风险拆分；M14 补货计划工作台与 v2 补货策略 `SP-2027-01-v2`（新规则内核 `app/rules/replenishment_v2.py`、`SupplyService.replenishment_workbench`、只读 API `GET /api/v1/replenishment/plan`、`/replenishment` 页面：顶部结论卡、SKU 表、6 步公式拆解、37 天库存投影、断货日/最晚下单日与紧急下单提示；旧 v1 保持冻结）；`antd-vendor` 手动分包后主入口 `421.28 KB` / gzip `134.35 KB`。无新增迁移（88 表 / 1 视图 / 29 触发器不变）与权限码；详见 `docs/plans/2026-12-29-m12-workbench-polish-and-worker-hardening.md`、`docs/plans/2026-12-29-m13-summary-cards-web-gates-overview-split.md`、`docs/plans/2026-12-29-m14-replenishment-workbench-v2.md`。
- **下一步**：M0–M14 全部完成，无未完成功能里程碑；`execution_live` 300 条仍为历史 BLOCKED（不伪报），NVIDIA key 建议轮换且仅本地 `.env` 使用；冻结冲突样本（分析 18/85、图冻结 15 条 1/15）保持诚实披露。

### Web 工作台启动方式（本地开发）

```powershell
# 终端 A：Runtime API（:8030）
Set-Location "C:\Users\lps\Doubao\chats\2026-12-28\new-chat-2"
D:\python3.13\python.exe -c "import uvicorn; from app.api.main import create_app; uvicorn.run(create_app(), host='127.0.0.1', port=8030)"

# 终端 B：Web 工作台（:5173，Vite 代理 /api → http://127.0.0.1:8030）
Set-Location "C:\Users\lps\Doubao\chats\2026-12-28\new-chat-2\web"
pnpm install
pnpm dev
```

打开 `http://127.0.0.1:5173`，按 `docs/11_工作台手工验收清单.md` 选择 fixture 身份（`U-2001` / `A-01` / `U-1005` / `U-3001` 等）逐页验收；启动前按清单执行 `bootstrap_db.py --env all`、`seed_fixtures.py --env all`、`seed_supply.py`、`seed_trade.py`、`seed_m2.py`、`seed_m3.py`。

工作台自动化验收：在 `web/` 下运行 `pnpm verify`（ESLint + TypeScript + Vitest + Vite build）与 `pnpm test:e2e`（Playwright 4 条浏览器冒烟：登录驾驶舱、补货计划与 SKU 抽屉、数据健康/评测结论卡、390×844 窄屏无横向溢出；需本地 Runtime API `:8030` 可用；本地可设置 `PLAYWRIGHT_CHANNEL=chrome` 复用系统 Chrome，CI 自动下载 Chromium）。`docs/11_工作台手工验收清单.md` 保留为人工逐页复核与演示兜底。

持续集成：GitHub Actions（`.github/workflows/ci.yml`）在 push 到 `main` 或 PR 时触发三个 job —— `docs`（文档/数据集/UAT/验收一致性）、`backend`（MySQL 8.0.46 + Neo4j 5.26，433 条全量 pytest + Playwright 4 条冒烟）、`web`（`pnpm verify`）。

---

## 5. 目录结构（现状 → 目标）

```text
跨境电商智慧 AI 平台（ASA v0.3）/
├── README.md                        # 本文件（v0.3）
├── .env.example                     # 环境变量模板（M0 冻结；真实 key 不入库）
├── pyproject.toml / requirements.txt
├── docs/                            # ✅ 01–09 v0.3 文档 + 10 蓝图
├── app/                             # Agent Runtime（:8030）代码
│   ├── domain/                      # ✅ 枚举 / ID 校验 / 错误码（M0-T2，M1/M2 增补）
│   ├── fixtures/                    # ✅ 合成数据规格 synthetic.py（与 seed / 评测 / sandbox 共用）
│   ├── identity/                    # ✅ 两租户 / 9 角色 / scope 最小实现（M0-T2）
│   ├── infrastructure/              # ✅ asa_intel 连接 + 业务库最小权限连接 / 哈希与时间工具（M1）+ budget（M2）
│   ├── connectors/                  # ✅ 六类 ports / HTTP adapter / registry / 连接器与权威域服务 / 能力矩阵（M1 + M5）
│   ├── ingestion/                   # ✅ 增量拉取 / raw_records 版本化 / 游标提交 / 授权文件导入 / Webhook（M1 + M5）
│   ├── projections/                 # ✅ entity_maps / standard_projections / 映射版本与冲突（M1 + M5）
│   ├── quality/                     # ✅ 质量规则 / 覆盖率 / 新鲜度 / 问题解决审计（M1 + M5）
│   ├── metrics/                     # ✅ 指标定义 / Decimal 指标值 / 不可变快照 / 规则版本来源（M1 + M5）
│   ├── governance/                  # ✅ M5 ScopeContext / 审计脱敏 / ScopedCache / ScopedWorker
│   ├── rules/                       # ✅ 纯规则引擎：补货预测/分类/计划、售后资格/退款/改址（M2）
│   ├── knowledge/                   # ✅ 版本化知识文档 + BM25/FULLTEXT + Agentic 两轮检索（M2）
│   ├── query/                       # ✅ NL2SQL QueryPlan 白名单编译 / 只读执行 / 血缘（M2）
│   ├── intelligence/                # ✅ ModelGateway rule/scripted/live + JSON Schema + 降级（M2）
│   ├── tools/                       # ✅ 24 工具定义 / ToolRegistry / ToolGateway 白名单·预算·审计 / 9 读 handler（M2）+ X01 execution_handlers（M4）
│   ├── decisions/                   # ✅ M4 gate_ledger（events/审计/过期）+ ChangeService（stage/gate/代际/子集/first-wins）
│   ├── execution/                   # ✅ M4 ExecutionService（apply/UNKNOWN/停写/恢复/verify/review/reconcile）+ WorkbenchService 读模型
│   └── agents/                      # ✅ M3 多 Agent：dag / artifacts / model_handlers / engine（A01–A08 最小分析链）/ execution（执行域控制面）
├── migrations/                      # ✅ v0.3 迁移（control 0001+0002 / supply / trade / intel 0001 + 0002 import_jobs）
├── acceptance/                      # ✅ UAT-01–36 映射（v0.3-m8-uat；33 条 PASSED + evidence/UAT-xx.json，其余 3 条 PLANNED 留 M9）
├── evals/                           # ✅ gold_schema.py / execution_baseline.py / analysis_runner.py / m7_multiagent_runner.py / graph_runner.py
│   ├── run.py                       # ✅ execution / analysis / m7 / graph 运行入口（rule / scripted；live 明确 BLOCKED）
│   ├── uat/                         # ✅ 未冻结独立图验收集：nl2cypher_20.jsonl + nl2cypher_attacks_10.jsonl
│   ├── datasets/                    # ✅ 400 条 v2.1（12 JSONL + manifest.json + README/CHANGELOG；M7/M8 未改）
│   └── reports/                     # 运行报告；execution_* / analysis_* / m7_multiagent_v1 / graph_{rule,scripted}_v1 已纳入版本库
├── scripts/                         # ✅ bootstrap_db.py / seed_fixtures.py / seed_supply.py / seed_trade.py
│                                    #    seed_m2.py / seed_m3.py / build_dataset_v2_1.py / build_uat_mapping.py / check_docs_consistency.py
│                                    #    ensure_neo4j.ps1 / init_neo4j_roles.py / check_neo4j_ready.py / build_graph_projection.py
│                                    #    verify_m0.ps1 … verify_m7.ps1 / verify_m8.ps1
├── services/
│   ├── sandbox/                     # ✅ 六类连接器本地 sandbox（:8050；六类全实现 + 故障场景 + Webhook 验签，M5）
│   ├── supply/                      # ✅ SupplyService 域服务（快照/预测/计划/预算，M2）+ M4 补货执行/回执/核对
│   ├── trade/                       # ✅ TradeService 域服务（订单/售后资格/金额/改址，M2）+ M4 退款/改址执行/回执/核对
│   └── crm/                         # ✅ M4 CRM 内部工单 SQLite 沙箱（internal_only）
├── app/graph/                       # ✅ M8 图配置/schema/快照投影/只读 guard/Neo4j 只读客户端
├── app/query/nl2cypher.py           # ✅ M8 NL2Cypher QueryPlan/固定模板编译/guard/审计
├── web/                             # ✅ M7 工作台（Vite + React 18 + TS + AntD 5 + TanStack Query，:5173；M8 增 GRAPH 场景；node_modules/dist 不入库）
├── tests/                           # ✅ unit + integration + contract + security + e2e（394 passed）
└── data/                            # checkpoints.sqlite3 · crm_sandbox.sqlite3 · logs/
```

---

## 6. 环境变量（`.env.example` 规划，M0 冻结）

详见 `docs/03_架构设计说明书.md` 环境变量章节。关键项：`ASA_ENV`、`ASA_PORT=8030`、`ASA_SUPPLY_BASE_URL=http://127.0.0.1:8041`、`ASA_TRADE_BASE_URL=http://127.0.0.1:8040`、`ASA_SANDBOX_BASE_URL=http://127.0.0.1:8050`、`ASA_SUPPLY_SERVICE_TOKEN`、`ASA_TRADE_SERVICE_TOKEN`、`ASA_CRM_SERVICE_TOKEN`、`ASA_MODEL_MODE=rule|scripted|live`、`ASA_LLM_BASE_URL`、`ASA_LLM_MODEL`、`ASA_LLM_API_KEY`、`ASA_AS_OF=2026-12-28T12:00:00+08:00`、`ASA_SEED=20261228`、`ASA_MAX_ANALYSIS_TOOL_CALLS=32`、`ASA_MAX_ANALYSIS_MODEL_CALLS=16`、`ASA_ANALYSIS_TIMEOUT_S=120`、`ASA_MAX_PARALLEL_DOMAINS=2`、`ASA_MAX_REPLANS=1`、`ASA_MAX_RETRIEVAL_ROUNDS=2`、`ASA_MAX_REVISE=1`、`ASA_MAX_TOOL_CALLS=20`、`ASA_MAX_MODEL_CALLS=12`、`ASA_TURN_TIMEOUT_S=90`、`ASA_MAX_AGENT_RUNS=8`、`ASA_MAX_DELEGATIONS=3`、`ASA_MAX_REWORK=1`、`ASA_MAX_GRAPH_HOPS=3`、`ASA_RETRIEVAL_MODE=bm25|fulltext|vector`、`ASA_WRITE_PAUSED`、`ASA_MYSQL_*`、`ASA_CONTROL_DB_*`、`ASA_SUPPLY_DB_*`、`ASA_TRADE_DB_*`、`ASA_INTEL_DB_*`、`ASA_NEO4J_URI=bolt://127.0.0.1:17687`、`ASA_NEO4J_USER`、`ASA_NEO4J_PASSWORD`、`ASA_CHECKPOINT_DB_PATH`。

---

## 7. 边界与声明

- **功能全集来自三个学习包 P0**（HUB-001–044、UAT-01–36、两套演示）；只借鉴功能与设计模式，不复制源码 / SQL / 数据 / 凭据；全部业务数据自造合成（`seed=20261228`）。
- **三包自身不做的边界继续不做**（NO-01…08）：消费者商城 / 购物车 / 支付 / 真实资金、总账 / 税务 / 报关 / 真实发运、真实生产平台接入（连接器仅指向 sandbox `:8050`）、对客邮件 / 短信 / 平台消息（`create_internal_ticket` 仅 `internalOnly`）、纯 RAG 导购 / 对客客服、无人审批自主经营、任意 SQL / HTTP / Shell 工具、图库 / 向量库作为事实源。
- **多 Agent 边界**：A01–A08 分析面只读，≤2 领域并行、≤1 重规划、预算 32 / 16 / 120 s；执行域单写者（X01）、≤3 委派、深度 1、单活跃 `agent_run`、`rework ≤1`；任何 Agent 无审批工具；不做自由 swarm / 并行多写 / 自主经营。
- **存储约定**：MySQL 8.0 四 schema 为正式存储；Neo4j 图投影与全文 / 可选向量检索均为可重建派生投影；`data/checkpoints.sqlite3` 仅是本地对话检查点（非事实源，协作状态存 `asa_control` / `asa_intel`）。
- **与其他项目无关**：本目录独立于本机其他项目（如 `D:\AI-project\erp` 与无关容器），不互相影响。

---

## 8. 修订记录

| 版本 | 日期 | 说明 |
| --- | --- | --- |
| v0.1 | 2026-12-28 | 重立项首版（方案 B）：双域（补货一期 + 售后二期）、三 schema MySQL、13 工具、270 条评测、M0–M6 |
| v0.2 | 2026-12-28 | 多 Agent 协作增补：5 角色分层受控多 Agent；控制面 19 表（合计 48 表 / 1 视图 / 26 触发器）；300 条评测；预算 20/12/90 s + 8/3/1 |
| **v0.3** | **2026-12-28** | **全功能平台版**：功能全集回到三包 P0（六簇 + 工作台）；统一角色表 A01–A08 + E01 + X01；新增 `asa_intel` 39 表 + `asa_control` 4 条 ALTER（合计 **87 表 / 1 视图 / 29 触发器**，DDL 实跑通过）；Neo4j 图投影 + NL2Cypher；Agentic RAG / NL2SQL / MCP / Skills / Memory；两租户 + 9 角色；5 写动作；分析预算 32/16/120 s + 执行预算 20/12/90 s；评测 **400 条**；路线 P1（M0–M4）/ P2（M5–M7）/ P3（M8–M9）；01–09 与 README 全部重写 |
| v0.3 M0 | 2026-12-28 | M0-T1 四库迁移/账号 + M0-T2 两租户 identity/scope 落地；`scripts/bootstrap_db.py` 实库幂等；29 项测试通过；文档同步 4 schema / 4 账号口径 |
| v0.3 M0-T3 | 2026-12-28 | 400 条数据集 v2.0 冻结（12 JSONL + manifest sha256 + gold_schema）；UAT-01–36 映射冻结（36 条 PLANNED）；补货/售后合成种子实跑 dev+test（快照哈希可复算、分类 4/4/3/3/2、120 订单 / 360 行）；规则金标 5 条；`check_docs_consistency.py` / `verify_m0.ps1` 门禁；`pytest tests/unit tests/integration` = 58 passed；CK-20 关闭 |
| **v0.3 M1** | **2026-12-28** | **数据层最小切片**：`app/connectors`（六类 ports / HTTP adapter / registry / ConnectorService 单权威域）、`services/sandbox`（`:8050`：ERP/OMS/WMS/CRM 实现 + FINANCE/CHANNEL 占位 + `SANDBOX_ENABLED` 开关）、`app/ingestion`（当前权威拉取、raw 版本化/hash 幂等、游标随事务提交）、`app/projections`（映射冲突/跨租户隔离/标准投影）、`app/quality`（缺失/冲突/未知/陈旧隔离与阻断）、`app/metrics`（指标定义/Decimal 指标值/不可变快照 + 哈希复算）；新增 `verify_m1.ps1`；`pytest tests/unit tests/integration tests/contract` = **83 passed**；sandbox 实启冒烟通过；M1 退出标准（连接器契约 / 快照可复算 / 坏数据阻断 / 同域唯一权威）全部满足 |
| **v0.3 M2（核心）** | **2026-12-28** | **业务规则与工具基座**：`app/rules` 纯规则（补货预测/分类/计划/RG-01·02·05/UAT-12 到货延迟；售后资格/金额/风险分级/改址）；`services/supply`、`services/trade` 域服务；`app/knowledge`（版本化 + BM25/FULLTEXT + Agentic 两轮）、`app/query/nl2sql.py`（QueryPlan 白名单 + 只读 + 血缘）；`app/tools`（24 严格 schema 工具 + ToolRegistry + ToolGateway 白名单/预算/超时/结果上限/只追加审计 + 9 读 handler）；`app/intelligence/model_gateway.py`（rule/scripted/live + JSON Schema + 重试降级）；`app/infrastructure/budget.py`；`scripts/seed_m2.py`；`evals/run.py` 规则内核报告（manifest 校验 + 未执行明示）；`verify_m2.ps1`；`pytest` = **133 passed**；M2 退出的 300/90 条 rule 基线因依赖 M3/M4 控制面且冻结数据存在冲突，诚实保留 `NOT_EXECUTED` / 未关闭 |
| **v0.3 M3（最小分析链）** | **2026-12-28** | **多 Agent 分析面 + 执行域控制面**：`app/agents/{dag,artifacts,model_handlers,engine,execution}.py`（A01/A02/A03/A07/A08 确定性 DAG；5 类类型化工件 JSON Schema；`AnalysisEngine` rule/scripted/live 降级、A08 hard checks、REVISE≤1、预算/隔离/只追加审计、分析账本落库；执行域 `runs/agent_runs/delegations` 单活跃/≤8/≤3/depth=1/仅 coord 委派；X01 单写者）；`app/domain/errors.py` 增补 M3 错误码；`scripts/seed_m3.py`（3 补货知识文档 + 2 快照 66 指标值）；`scripts/verify_m3.ps1`；新增 44 条测试，`pytest` = **177 passed**；诚实声明：300/90/400 数据集基线仍未执行、UAT 仍全 PLANNED、live 仅测无 key 降级路径 |
| **v0.3 M4（执行闭环）** | **2026-12-28** | **受控执行闭环与工作台基础（核心完成，退出门禁未关闭）**：`app/decisions/{gate_ledger,service}.py`（stage/gate/双人审批/禁自审/子集/代际/24 h/first-wins/过期持久化）；`app/execution/{service,workbench}.py`（apply/UNKNOWN/停写/同键单次重发/恢复/verify/review/reconcile/workbench 读模型）；`services/supply` 与 `services/trade` 5 写动作+回执+V-S/V-T 核对；`services/crm/service.py` SQLite 内部工单沙箱（internal_only）；`app/tools/execution_handlers.py` X01 写工具（默认 gateway 仍只读）；新增 11 条 M4 测试，`pytest` = **188 passed**；`scripts/verify_m4.ps1` 通过；诚实声明：300 条 rule+scripted、最小 UAT、NVIDIA live 首跑未执行 |
| **v0.3 M4 收尾** | **2026-12-28** | **数据集 v2.1 + 300 条 rule/scripted 基线 + 7 条 UAT 证据**：`scripts/build_dataset_v2_1.py` 重建 400 条并归档 v2.0；`evals/execution_baseline.py` / `execution_scoring.py` / `run.py --suite execution` 实跑 rule 300/300 PASS、scripted 300/300 PASS（硬门槛 0/0/0、adversarial 56/56）；UAT 7 条 PASSED 证据（07/11/12/18/19/21/27）；NVIDIA live 首跑因缺 key 如实 BLOCKED；`verify_m4.ps1` 门禁 |
| **v0.3 M5（数据治理全量）** | **2026-12-29** | **六类连接器 + 数据治理与隔离基元**：intel 0002 `import_jobs`（40 表 / 88 表口径）；六类连接器全实现、能力矩阵与门禁、sandbox 生产边界与故障场景；授权文件导入（幂等/重试/死信/不移动游标）、Webhook HMAC 验签/时间窗/去重/冲突隔离；shop/warehouse/finance 映射与版本、覆盖率/新鲜度/修复重放、规则版本快照；`app/governance` 隔离基元（ScopeContext/ScopedCache/ScopedWorker/审计脱敏）接入 NL2SQL/KnowledgeService/ToolGateway；UAT-01–06/22/24/25 回填 PASSED，映射升 `v0.3-m5-uat`（16/36 PASSED）；全量测试 **236 passed**；`verify_m5.ps1` 门禁 |
| **v0.3 M6（分析面与通用能力全量）** | **2026-12-29** | **A04/A05/A06 与四类联合分析、预警/候选方案/效果观察、Agentic RAG、NL2SQL、Memory、Skills、MCP**：`app/rules/{fulfillment,voc,contribution}.py`；`app/agents/{scenes,domain_handlers}.py` + DAG/工件/引擎 JOINT；`app/decisions/{alerts,proposals}.py`、`app/execution/effects.py`；`app/knowledge/{agentic,evidence_validation}.py`；NL2SQL 8 个受控指标与安全拒绝；`app/memory`；`app/skills` 6 个版本化 Skill；`app/mcp` 只读双工具；`evals/analysis_runner.py` / `analysis_scoring.py` 实跑 85 条（15 条 NL2Cypher `NOT_EXECUTED`），硬门槛 0/0/0/0、如实通过 18/85；UAT 10 条回填 PASSED，映射升 `v0.3-m6-uat`（26/36 PASSED）；全量 **293 passed**；`verify_m6.ps1` 门禁；live 仍 BLOCKED（缺 `ASA_LLM_API_KEY`） |
| **v0.3 M7（多 Agent 全量与工作台）** | **2026-12-29** | **JOINT ≤2 并行/共享预算/≤1 重规划/类型化消息/事件账本与 SSE + Runtime API `:8030` + Web 工作台 `:5173`**：`app/agents/{scheduler,messaging,trajectory}.py`、`app/execution/event_log.py`、`app/api/*`；`web/` Vite+React 18+TS+AntD 5+TanStack Query（登录/驾驶舱/经营问答与协作轨迹/预警与方案/审批与执行/数据健康/评测看板，`pnpm build` 通过）；`evals/m7_multiagent_runner.py` 实跑 10 JOINT × rule/scripted = 20/20 + 6 类故障 6/6，硬门槛全 0，`evals/reports/m7_multiagent_v1.*` 总体 PASS；补齐 Memory 90 天/权限指纹/缓存失效/恢复缺口、Skill 越权与安装字段拒绝、工具 schema 锁定；UAT-30/32/36 回填 PASSED，映射升 `v0.3-m7-uat`（**29/36 PASSED**）；全量 **340 passed**；新增 `verify_m7.ps1` 与 `docs/11_工作台手工验收清单.md`；无新增迁移、冻结数据集 v2.1 未改、live 仍 BLOCKED、NL2Cypher/Neo4j 留 M8、无 Playwright 浏览器 |
| **v0.3 M8（图服务与 NL2Cypher）** | **2026-12-29** | **Neo4j 5.26 `asa-neo4j`（bolt `17687` / browser `17474`）+ 白名单图 schema/幂等投影 `graph_projections` + 应用层只读 guard/READ_ACCESS/scope 复核（Community 无 RBAC，如实披露）+ NL2Cypher 固定模板参数化 ≤3 跳同快照来源路径 + `GRAPH` 场景 A02 图补证 + MCP `graph.query` 真实现（鉴权/超时/schema 漂移/防伪造/脱敏）+ `evals/graph_runner.py` 独立图评测**：`graph_rule_v1`/`graph_scripted_v1` 总体 PASS（UAT canonical 20/20 ≥18、攻击 10/10 拒绝、硬门槛全 0；冻结 15 条真实执行 1/15，gold 冲突失败 14 条如实保留）；UAT-20/23/31/35 回填 PASSED，映射升 `v0.3-m8-uat`（**33/36 PASSED**）；无新增迁移、无新增权限码、冻结 v2.1 与 canonical seed 未改；全量 **394 passed**；新增 `scripts/verify_m8.ps1`；live 仍 BLOCKED（缺 `ASA_LLM_API_KEY`） |
| **v0.3 M10/M11 体验与工程收口** | **2026-12-29** | **M10 写动作可读化与审批体验**：动作/写动作中文名与业务摘要、补货部分 SKU 批准、`scope=executable` 待执行队列、`receipts/verifications` 的 `scope=mine/tenant`、回执/核对/对账/错误中文提示、原始 JSON 折叠；修复后端 UTC naive 时间在前端被误判过期；全量 **413 passed**、`verify_all.ps1` 8 步通过、UAT 36/36；无新增迁移与权限码。**M11 工程化与演示收口**：Web 路由懒加载 + Vite 自动分包（首屏入口约 1.27 MB → 0.70 MB，gzip 约 399 KB → 217 KB，构建无超大 chunk 警告）；新增 `scripts/prepare_demo.ps1` 一键准备 dev 演示数据（内部复用 `seed_demo_workflow.py`，只写 dev）。 |
| **v0.3 M12–M14 工程收口与补货 v2 工作台** | **2026-12-29** | **M12** 全站业务可读化、AppShell 响应式、数据健康统计修复、Worker 有界线程池（默认 4）/生命周期清理、版本来源、`X-Trace-Id` 访问日志与 `/ready` checks；**M13** 数据健康/评测页结论卡、`scripts/verify_web.ps1`（lint+typecheck+Vitest+build）、Overview 单连接复用与分页、`engine.py`/`execution/service.py` 拆分；**M14** v2 补货策略 `SP-2027-01-v2`（历史清洗/促销日历/统计安全库存/37 天投影/断货日与最晚下单日）、`SupplyService.replenishment_workbench`、只读 `GET /api/v1/replenishment/plan`、`/replenishment` 补货工作台（结论卡、SKU 表、6 步拆解、SVG 库存投影、跳转审批）与 `antd-vendor` 分包（主入口 421.28 KB / gzip 134.35 KB）；全量 **433 passed**、`verify_all.ps1` 已更新为 433 期望并纳入 `verify_web.ps1`；无新增迁移与权限码，旧 v1 补货口径冻结。 |
