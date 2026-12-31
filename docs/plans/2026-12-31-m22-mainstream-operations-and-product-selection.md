# M22 主流经营视图与选品评估底座实施计划

日期：2026-12-31
状态：已完成（2026-12-31，Task 1–9 全部实现并验证；后端全量 616 passed、前端 `pnpm verify` Vitest 18 passed、Playwright 10 passed；零迁移 / 零新写动作 / 零新权限码；已按仓库规范提交推送）
范围：只读经营视图 + 选品评估底座 + 只读选品评估 Agent 场景；不接真实平台抓取，不做竞品调整建议（放 M23）

## 1. 背景与目标

截至 M21，ASA 已具备补货 v5、采购履约只读、人工审批门禁、受控执行、执行前预演和 Agent 补货规划能力，但经营层仍存在两个缺口：

1. **缺少面向商品的主流经营视图**：现有驾驶舱偏“待办与治理”，补货页偏“补货决策”，缺少按仓库/商品汇总的销量、收入、估算毛利、退货率、库存与数据新鲜度视图。
2. **缺少选品评估与评测底座**：现有分析场景覆盖补货、履约、VOC、贡献、联合、知识、图关系，但没有回答“下一个阶段优先评估哪些商品/候选、依据是什么、数据缺什么”。M23 的竞品调整 Agent 需要一个统一、合规、可追溯的市场/竞品只读快照底座。

M22 目标：

- 新增只读 **主流经营视图**：基于现有 `trade` 订单/订单行与 `supply` SKU/库存快照，按仓库输出经营 KPI、商品明细、估算毛利与数据口径/新鲜度提示。
- 新增只读 **演示市场快照与选品评估规则**：用仓库内合成演示快照（明确标记 `DEMO_PUBLIC_SNAPSHOT`）评估候选商品的需求、竞争、毛利、供应与售后风险，输出可解释评分、推荐档位与数据缺口。
- 新增只读 **选品评估 Agent 场景 `PRODUCT_SELECTION`**：通过两个只读工具读取经营概览与选品评估结果，产出带证据引用、限制说明和确定性评分的报告；不改价格、不改 listing、不下架、不补货、不审批、不执行。

## 2. 非目标与硬边界

- **不接真实外部平台抓取**：不抓取任何电商平台或竞品页面，不获取未公开内部信息；演示市场快照为代码仓库内受控 JSON 文件，全部字段明确标记合成演示数据，不伪造真实来源 URL（使用 `demo://` 引用并标注无真实外链）。
- **不做竞品调整建议**：竞品价格/评论/卖点差异对比、调整建议与低置信度 SKU 匹配人工确认归 M23；M22 只沉淀快照契约与选品评估底座。
- **不新增数据库迁移**：不新增表/列/索引；结构保持 **95 表 / 1 视图 / 29 触发器**。
- **不新增写动作与业务权限码**：写动作仍为原 5 个；不新增权限码；不修改 `AuthContext`、租户/仓库 scope 规则。
- **不改既有领域口径**：不修改补货 v5 规则/策略号 `SP-2027-04-v5`、`REPLENISHMENT` / `REPLENISHMENT_PLAN` 报告、M20 采购履约评分卡、M21 预演逻辑、冻结评测数据集与历史报告。
- **不伪造成绩**：供应商样本不足保持 `INSUFFICIENT_SAMPLE`、不评分；选品缺失关键输入时输出 `INCOMPLETE` 与 `data_gaps`，不编造分数；不以“执行覆盖”代替“准确率”。
- **不改 canonical seed**：不修改 `seed_fixtures`/`seed_trade`/`seed_supply` 的 canonical 基线数据；演示市场快照独立放在 `app/fixtures/market/`，不写入 seed 数据库。

## 3. 口径设计

### 3.1 只读经营视图（`GET /api/v1/operations/overview`）

**输入与范围**

- 必填 `warehouse_id`；可选 `window_days`（整数 7–90，默认 30）；可选 `as_of` 策略与 M20 一致（不传则由 supply 快照决定）。
- 认证沿用 `require_auth`；`require_auth` 的 query `warehouse_id` 守卫继续生效；跨租户/越权仓库按既有 `FORBIDDEN` / `NOT_FOUND` 合同返回；不新增业务角色。

**数据源与时间口径（关键）**

- 销售侧：`trade.orders` + `trade.order_items`，仅统计 `status IN ('PAID','SHIPPED','DELIVERED')` 且 `paid_at` 非空的订单；**排除 `CANCELLED`**。
- 库存/SKU 侧：`supply.skus`、`SupplyService.get_snapshot(warehouse_id)` 的库存快照；订单行 `sku` 通过 `supply.skus` 映射到仓库（无映射的订单行在 `data_gaps` 中单独计数、不静默丢弃）。
- **销售窗口不与库存快照 `as_of` 混用**：演示库订单支付时间集中在 2026-11-20～25，而库存快照 `as_of` 为 2026-12-28；若机械按“库存 as_of 前 30 天”会得到空视图。口径定为：
  - `sales_as_of`：当前仓库关联订单中有效已支付订单的最大 `paid_at` 日期时间；
  - `sales_window_start` / `sales_window_end`：以 `sales_as_of` 为终点向前推 `window_days` 天；
  - `inventory_as_of`：supply 快照 `as_of`；
  - 响应与前端分别展示 `数据截至（销售）`、`销售窗口`、`库存快照时间`，不把三者伪装成同一时刻。
- 不直接使用 `supply.sales_history`（它是补货合成的需求历史口径）计算经营收入，避免与真实订单口径混用。

**聚合口径**

- 订单数：有至少一条属于当前仓库订单行的去重订单数。
- 销量：`Σ order_items.qty`；退货件数：`Σ order_items.returned_qty`；退货率 bps = 退货件数 / 销量（销量为 0 时为 `null`）。
- 净货款收入 (`net_goods_revenue_cents`)：`Σ(qty * unit_price_cents - discount_share_cents)`；不含运费；折扣按行折扣分摊口径。
- 估算商品成本：`Σ(qty * skus.unit_cost_cents)`；缺失单位成本计入 `data_gaps`，成本/毛利按可计算部分输出并标缺口。
- 估算毛利 (`estimated_gross_margin_cents`) = 净货款收入 - 估算商品成本；估算毛利率 bps = 估算毛利 / 净货款收入（收入为 0 时为 `null`）。
- **口径说明必须输出到响应与页面**：这是商品成本估算，**未含平台佣金、广告费、物流费、退款金额调整**，不等同于 M6 贡献毛利，不可当作财务核算结果。
- 客单价 = 净货款收入 / 订单数。
- 商品行：`sku_id/title/category/warehouse_id/units_sold/returned_units/return_rate_bps/net_goods_revenue_cents/estimated_goods_cost_cents/estimated_gross_margin_cents/estimated_gross_margin_rate_bps/on_hand_qty/reserved_qty/in_transit_qty/available_qty/data_gaps/citations`。
- 汇总：`orders_count/net_goods_revenue_cents/units_sold/average_order_value_cents/return_rate_bps/estimated_gross_margin_cents/estimated_gross_margin_rate_bps`，以及 `data_freshness`、`assumptions`、`citations`、`products[]`。
- 只读保证：仅 SELECT；不写审计、不写快照、不改库存/订单/补货。

**实现位置**：`services/operations/service.py`（只读服务与 SQL 聚合）、`app/rules/operations.py`（纯计算/格式化小函数）、`app/api/routes/operations.py`；`app/api/deps.py` 增加 `resolve_trade_database`（镜像 `resolve_supply_database`）；`app/api/main.py` 注册 router。

### 3.2 演示市场快照底座

**存储方式（推荐且写入本计划）：零迁移只读 JSON 快照**

- 路径：`app/fixtures/market/m22_demo_market_snapshot.json`（随 `COPY app ./app` 进入容器）。
- 元数据：`schema_version`、`snapshot_id`、`tenant_id`、`env_id`、`as_of`、`collected_at`、`source_type="DEMO_PUBLIC_SNAPSHOT"`、`is_demo=true`、`currency="USD"`、`source_note`（说明为合成演示公开市场快照，不代表真实竞品/平台）。
- `offers[]`：`offer_id`、`warehouse_id`、`platform_label`（如“演示市场”）、`competitor_name`（如“演示竞品A”）、`title`、`category`（必须落在 `trade` 既有类目枚举内）、`matched_sku_id`（可空；若填写必须属于该仓库 SKU）、`price_cents`、`estimated_landed_cost_cents`（未匹配新候选使用）、`rating`、`review_count`、`promo_flag`、`source_ref`（`demo://market/...`，**不放伪造真实链接**）、`collected_at`、`data_origin="DEMO_SYNTHETIC"`。
- 覆盖范围：演示快照覆盖 `TNT-000001/ENV-000001` 的 `WH-US-01` 与 `WH-DE-01`；候选数量至少 12 条（WH-US-01 为主），其中若干条 `matched_sku_id` 显式匹配已有 SKU，其余为未上架候选；不写死“全部匹配成功”，只保证 fixture 自洽并由测试校验。
- 加载器：`services/operations/market_snapshot.py` 严格校验 `schema_version`、必填字段、租户/环境匹配、`offer_id` 唯一、价格为正、评分为 0–5；支持测试注入临时文件路径。
- 错误处理：租户/环境不匹配或快照缺失按 `OBJECT_NOT_FOUND` 处理（不泄漏其他租户快照是否存在）；fixture 格式损坏按 `DATA_INCOMPLETE` 处理；不静默回退为空成功。
- 说明：真实导入/抓取治理仍由 M5 `intel` ingestion/governance 承担；M22 不把它伪装成真实连接器；M23 若接入真实授权数据再评估持久化方案。

### 3.3 选品评估规则（`GET /api/v1/operations/selection`）

**输入与依赖**：`warehouse_id`、`window_days`（默认 30）同经营概览；内部复用 `OperationsService.overview`（自有销量/收入/退货）与 `ProcurementFulfillmentService.overview`（供应商评分卡）；不修改 M20 评分卡口径。

**候选范围**：指定仓库 & 快照内的 `offers`；`matched_sku_id` 不在该仓库 SKU 中时，不静默丢弃：记录 `SKU_NOT_IN_WAREHOUSE` 数据缺口，仅使用市场侧字段降级评估。

**确定性评分（全部 0–100 整数，权重固定为常量并单测）**

| 维度 | 权重 | 口径摘要 |
| --- | --- | --- |
| 需求信号 `demand` | 30% | 有自有销量时：近窗口销量分档 + 市场评论数加分（封顶 100）；无自有销量时用 `review_count` 分档并写入 `data_gaps`（“无自有销量，使用市场评论数代理”） |
| 竞争强度 `competition` | 25% | 同仓库同 `category` 的演示快照 offer 数量分档：候选越少分越高（1–2 高、3–4 中高、5–7 中、≥8 低） |
| 利润空间 `margin` | 25% | 参考价：匹配 SKU 且有自有销量时用窗口净均价，否则用快照 `price_cents`；成本：匹配 SKU 用 `skus.unit_cost_cents`，否则用 `estimated_landed_cost_cents`；按估算毛利率分档（≥45% 90、≥30% 75、≥20% 60、≥10% 45、否则 25；负毛利 10） |
| 供应稳定 `supply` | 10% | 匹配 SKU 且有供应商评分卡且 `score_state=OK` 时按 `on_time_rate_bps` 分档；`INSUFFICIENT_SAMPLE` 或新候选无供应商历史时必须为 `null`，并写 `data_gaps`，不填补分数 |
| 售后风险 `risk` | 10% | 匹配 SKU 有自有销量时按退货率分档（≤2% 90、≤5% 75、≤10% 55、否则 30）；无销量样本时为 `null` 并写 `data_gaps` |

- **缺失维度处理**：任一维度为 `null` 时，按剩余可用维度权重归一化计算 `score_total`；响应输出 `weights_used` 与 `missing_dimensions`。**利润空间或参考价/成本缺失导致无法计算毛利率时，`score_total` 必须为 `null`，推荐档位 `INCOMPLETE`**，不得用其他维度硬凑总分。
- **推荐档位**（仅文字建议，不触发任何写动作）：
  - `INCOMPLETE`：总分或毛利率缺失；
  - `AVOID`：估算毛利率 `< 2000 bps`（20%）或负毛利；
  - `PRIORITIZE`：`score_total >= 75` 且 `margin >= 60`；
  - `TEST`：`score_total >= 60` 且 `margin >= 45`；
  - `WATCH`：`score_total >= 45`；
  - 其余 `AVOID`。
- 每个候选输出：`offer_id/platform_label/competitor_name/title/category/matched_sku_id/price_cents/currency/rating/review_count/recommendation/score_total/score_breakdown/weights_used/missing_dimensions/margin_rate_bps/data_gaps/reasons/citations`，以及 `basis`（说明价格/成本来源）。
- 响应顶层：`warehouse_id/window_days/snapshot{snapshot_id,as_of,collected_at,source_type,is_demo,source_note}/summary{candidate_count,recommendation_counts,low_data_count}/candidates[]/data_freshness/assumptions/citations`。
- `assumptions` 明确：演示合成快照、非真实抓取；评分为确定性规则辅助排序，不是销量/利润保证；不构成自动改价/上架/补货决策。

### 3.4 选品评估 Agent 场景（`PRODUCT_SELECTION`）

- 场景与路由：`SCENES` 追加 `PRODUCT_SELECTION`；关键词包含“选品评估、选品、产品布局、新品机会、卖什么、product selection”；`route_scene` 显式 scene 仍优先，未知 scene 仍 `PLAN_INVALID`；不得改变现有 `REPLENISHMENT`/`REPLENISHMENT_PLAN`/`JOINT` 等关键词路由，需补旧路由不回归单测。
- DAG：`SCENE_ACTIVE_ROLES["PRODUCT_SELECTION"] = ("A01","A02","A03","A07","A08")`，独立执行函数与报告口径，不进入旧 `CONTRIBUTION`/`REPLENISHMENT_PLAN` 分支。
- 只读工具（`READ`，复用 `GENERIC_READ_ROLES` 与 `_require_warehouse`，工具总数 26 → 28、READ 16 → 18）：
  - `operations_overview`：参数 `warehouse_id`、可选 `window_days`；返回精简经营概览（汇总、商品行、数据新鲜度、口径、引用），限制行数与体积。
  - `selection_candidates`：参数 `warehouse_id`、可选 `window_days`；返回市场快照元数据、候选评分、缺口与引用。
- 提案工件（`PROPOSAL_BRIEF` 新增专用 schema 分支）：
  - `action="product_selection"`、`domain="product_selection"`、`target={warehouse_id, sku_ids?}`；
  - `params.selection`：`snapshot_id`（supply 快照）、`market_snapshot_id`、`market_as_of`、`window_days`、`weights`、`candidates[]`（与 `selection` API 的候选评分逐项一致：`offer_id/matched_sku_id/recommendation/score_total/score_breakdown/missing_dimensions`）、`disclaimer`；
  - `calc_id` 需 `CALC-` 前缀（如 `CALC-M22-...`）；`policy_version="SELECTION-2027-01-v1"`；`snapshot_version`/`snapshot_hash` 取 supply 快照；`evidence_refs` 合并两个工具的 citations；**禁止出现 `change_id/staged/applied/write_actions/approval` 等写字段**。
- 报告与硬校验：
  - 报告标题固定为“`WH-US-01` 选品评估报告（演示市场快照）”（仓库按请求变化）；
  - `findings` 与 `proposal.params.selection.candidates` 逐项一致（`offer_id/matched_sku_id/recommendation/score_total`），引用必须来自已知 citations；沿用 `FINDINGS_MISMATCH`、`FINDING_CITATION_UNKNOWN`、`WRITE_IN_PROPOSAL`；新增 `MARKET_SNAPSHOT_MISMATCH` 校验证据包/提案/报告的市场快照 ID 一致；
  - 报告 `limitations` 必须说明：演示合成快照非真实抓取；毛利为商品成本估算；只做选品辅助排序，不自动改价/上架/补货/审批/执行；
  - 市场快照缺失/租户不匹配/格式损坏时，报告 `DEGRADED`/`BLOCKED` 并带明确错误码与限制说明，不编造候选或分数；
  - `rule` / `scripted` 模式无 key 必须产出完整确定性报告；`live` 只允许润色摘要文本，不得改动候选数值。
- 冻结口径：不改 `tests/...` 冻结评测数据、历史报告、M6 指标口径；旧场景快照/报告断言保持通过。

## 4. 前端设计

- 新增导航「经营视图」(`/operations`)，放在驾驶舱之后；`App.tsx` 注册懒加载 `OperationsPage.tsx`。
- `web/src/api/types.ts` 增加经营概览与选品评估类型；`web/src/api/client.ts` 增加 `api.operationsOverview(identity, warehouseId, windowDays)` 与 `api.selectionCandidates(identity, warehouseId, windowDays)`（只读 GET，不参与幂等写）。
- `OperationsPage.tsx` 头部：仓库选择（按 identity scope：U-2001 固定 WH-US-01；A-01 可在 WH-US-01 / WH-DE-01 切换）、时间窗选择（30/60/90 天）、数据新鲜度标签分别展示销售窗口与库存快照时间；两组页签：
  1. **经营概览**：KPI 卡（净货款、订单数、销量、估算毛利/毛利率、退货率、客单价）；商品表（SKU/标题/类目/销量/收入/估算毛利率/退货率/库存可用与在途/数据缺口）；显著展示口径提示“估算毛利未含平台费/广告/物流，不等同贡献毛利”；空态（当前窗口无订单）与错误提示不伪造 0 数据；移动端 390px 无页面级横向溢出。
  2. **选品评估**：顶部演示横幅/标签“演示市场快照 · 非真实抓取 · 截至…”，方法说明与数据缺口汇总；候选表/卡片展示排名、商品/竞品、匹配 SKU、推荐档位（文字标签，不只靠颜色）、估算毛利率、总分、缺失维度；点击行打开详情抽屉展示维度分项、权重使用、依据与缺口、市场来源（`demo://` 标识）；页面提供「用 Agent 解读」按钮跳转 `/analysis?scene=PRODUCT_SELECTION&warehouse_id=<当前仓库>`，不自动提交。
- `web/src/presentation.ts` 增加 `SELECTION_RECOMMENDATION_LABELS`、`formatBps` 等展示辅助函数，`sceneLabel`/`SCENE_GUIDES`/关键词校验增加「选品评估」与 2 条示例（含“说明数据缺口/只建议不改商品”提示）；`AnalysisPage.tsx` 场景下拉加入 `PRODUCT_SELECTION`，支持现有 URL `scene`/`warehouse_id` 预填；`presentation.test.ts` 补对应 Vitest 用例。
- 视觉沿用既有 Apple HIG / AntD 浅色工作台风格；不新增写按钮/审批入口；状态均有文本标签与可访问名称；桌面 1440px 与窄屏 390px 验证无横向溢出。

## 5. 任务拆分（逐 Task TDD）

> 文档先行约定：本计划文档先落盘；实现阶段每个 Task 先补测试/验收断言再写代码，最后统一回写 README、docs/11、docs/12、docs/15 与门禁数字。

1. **Task 1 · 经营概览只读服务与纯规则**：`app/rules/operations.py`、`services/operations/service.py`、`app/api/deps.py`（`resolve_trade_database`）；`tests/unit/test_m22_operations_overview.py` 覆盖窗口锚定、排除取消订单、折扣/成本/毛利/退货率、缺失成本缺口、跨仓库映射与无写入。
2. **Task 2 · 经营概览只读 API**：`app/api/routes/operations.py` 注册 `GET /api/v1/operations/overview`；`tests/integration/test_m22_operations_api.py` 覆盖真实库聚合与直接 SQL 对账、权限/仓库 scope/租户隔离、`window_days` 非法值、响应无写副作用（变更/审批/采购单/审计行数前后一致）；`tests/contract/test_m22_operations_contract.py` 校验响应字段与只读契约。
3. **Task 3 · 演示市场快照与选品评分规则**：新增 `app/fixtures/market/m22_demo_market_snapshot.json`（合成、标注 demo、覆盖两个仓库）、`services/operations/market_snapshot.py`、`app/rules/product_selection.py`；`tests/unit/test_m22_product_selection.py` 覆盖快照 schema 校验、缺失/租户不匹配/损坏、评分分档、缺失维度权重重算、毛利率缺失 `INCOMPLETE`、低毛利 `AVOID`、样本不足不伪造供应分、无写字段。
4. **Task 4 · 选品评估只读 API 与服务编排**：`services/operations/service.py` 增加 `selection`（复用经营概览 + M20 供应商评分卡）；注册 `GET /api/v1/operations/selection`；`tests/integration/test_m22_selection_api.py` 覆盖真实库候选评分与直接规则对账、`SKU_NOT_IN_WAREHOUSE` 缺口、租户二无快照 404、无写副作用；`tests/contract/test_m22_selection_contract.py`。
5. **Task 5 · Agent 场景骨架与只读工具**：`app/agents/scenes.py`、`app/agents/dag.py` 增加 `PRODUCT_SELECTION`；`app/tools/definitions.py`、`app/tools/handlers.py` 增加 `operations_overview` 与 `selection_candidates`（工具 26→28、READ 16→18），同步工具数量相关测试 `tests/contract/test_m2_tool_whitelist.py`、`tests/integration/test_m2_tool_gateway.py`、`tests/security/test_uat_30_tools_skills_lock.py`；`tests/unit/test_m22_agent_selection.py` 覆盖新旧路由、DAG、角色限制与工具 schema。旧 dev 库通过 `python scripts/seed_m2.py --dev-only` 同步工具注册表。
6. **Task 6 · Agent 选品节点、报告与硬校验**：`app/agents/artifacts.py` 增加 `product_selection` 的 `PROPOSAL_BRIEF` 分支；`app/agents/contracts.py` 增加候选一致性/写字段/市场快照一致性硬校验；`app/agents/engine.py` 增加 `_run_product_selection` 与报告分支；`tests/integration/test_m22_selection_analysis.py` 覆盖 rule/scripted 完整产出、候选与 API 逐项一致、样本不足/缺口、快照缺失阻断、无写业务表、旧场景不回归；`tests/contract/test_m22_analysis_contract.py` 覆盖提交 `PRODUCT_SELECTION`。
7. **Task 7 · 前端经营视图（概览页签）**：`web/src/api/types.ts`、`client.ts`、`pages/OperationsPage.tsx`、`App.tsx`、`layout/AppShell.tsx`、`styles.css`；Vitest 补格式化/展示辅助函数；运行 `pnpm verify`。
8. **Task 8 · 前端选品评估页签与 Agent 入口**：`OperationsPage.tsx` 选品页签、详情抽屉、演示横幅与 Agent 解读跳转；`AnalysisPage.tsx` 场景列表/URL 预填；`presentation.ts` + `presentation.test.ts` 补场景标签、推荐档位、指南与示例；运行 `pnpm verify`。
9. **Task 9 · Playwright E2E、文档与门禁收口**：`web/e2e/workflows.spec.ts` 新增 1 条工作流（U-2001 经营视图概览 → 选品评估 → 打开详情抽屉验证维度分项/缺口/demo 标识 → 点击 Agent 解读 → 预填场景 → 提交 → 报告标题/候选与引用可见且无写操作按钮；E2E 由 9 条增至 10 条，窄屏无溢出覆盖不回归）；回写 README、docs/11（手工验收清单新增经营视图/选品评估/Agent 选品）、docs/12（演示脚本在 D-5 系列新增 D-5D 经营视图与 D-5E Agent 选品评估，D-6 审批执行顺延保留）、docs/15（M22 演进、结构不变）、本计划状态；更新 `scripts/check_docs_consistency.py`（保留历史 token，新增 M22 token）、`scripts/verify_all.ps1`（工具 28 与实测 pytest 数）、`.github/workflows/ci.yml`；跑文档一致性、全量 pytest、`pnpm verify`、Playwright 全量并汇报实测数字。未获明确要求不自动 commit/push。

## 6. 验收口径

- **后端**：M22 新增单元/集成/契约测试全部通过，历史全量 pytest 零回归（最终总数以实测为准并同步 README/docs/门禁）；未新增迁移，结构指纹维持 95 表 / 1 视图 / 29 触发器；写动作与权限码不新增。
- **经营概览**：真实库响应与直接 SQL 对账一致；仅统计有效已支付订单、排除取消订单；销售窗口按 `sales_as_of`（交易数据）与库存快照 `as_of` 分别展示；仓库/租户越权按既有合同拒绝；响应明确标注估算毛利限制与数据缺口；请求前后业务/审计表无写入。
- **选品评估**：演示快照 `is_demo=true`/`DEMO_PUBLIC_SNAPSHOT` 明确可见；评分与规则常量可逐项复算；缺失维度重算权重并输出 `weights_used/missing_dimensions`；毛利率/总分缺失为 `INCOMPLETE`；供应商样本不足不出现伪造分数；租户二/快照缺失返回 404 且无快照内容泄露；无业务写入。
- **Agent 选品**：`PRODUCT_SELECTION` 在 `rule`、`scripted` 模式均 `COMPLETED` 且候选与选品 API 逐项一致；硬校验能阻断写字段/候选不一致/市场快照 ID 不一致/伪造引用；报告与页面无改价、上架、补货、审批、执行按钮或动作字段；变更/审批/采购单表无新增行；旧场景测试与冻结评测不变。
- **前端**：经营视图页签、选品评估页签、详情抽屉与 Agent 跳转预填/提交报告正常；`pnpm verify`（ESLint/tsc/Vitest/build）通过；Playwright 全量预期 10 条通过（以实测为准）；1440px 与 390px 页面级无横向溢出。
- **门禁与文档**：`python scripts/check_docs_consistency.py` 通过；README/docs 口径与代码、工具数、测试数一致；不接真实平台抓取、不获取/不表述为竞品内部信息。

## 7. 风险与回滚

- **零迁移/只读快照风险**：演示快照位于 `app/fixtures/market/`，Docker 构建已通过 `COPY app ./app` 包含；若后续需要真实授权数据导入，应在 M23+ 通过既有 ingestion/governance 或独立迁移评估，不把演示 JSON 冒充真实连接器。
- **时间口径错位风险**：演示订单支付时间早于库存快照；通过 `sales_as_of` 独立锚定、页面上三时间分开展示、单测覆盖非空演示窗口与 7/30/90 天窗口边界，避免“空视图”或误称为同一时刻。
- **评分误导风险**：所有评分为辅助规则，演示数据明确标注，缺失关键输入拒绝出总分并提供 `data_gaps`；不自动执行任何商品/补货动作；M23 竞品建议也必须先展示来源/时间/置信度并人工确认。
- **旧场景回归风险**：新场景独立命名与新关键词只增不改；不改旧路由优先级与旧报告分支；全量 pytest 覆盖旧场景；工具数变更同步更新所有数量断言与旧 dev 库 `python scripts/seed_m2.py --dev-only`。
- **回滚方案**：无 schema 迁移；回滚仅需移除新增路由/页面/场景/工具注册、删除新增 fixture 与文件并恢复工具数断言；不涉及数据库结构回滚。

## 8. 实施结果（2026-12-31，Task 1–9 完成）

实现前用户已确认三项前提：① 零 DB 迁移 + 仓库内合成演示市场快照 JSON；② 固定权重（需求 30 / 竞争 25 / 利润 25 / 供应 10 / 售后 10）与五档推荐；③ M22 只做经营视图 + 选品评估（含只读 `PRODUCT_SELECTION` Agent），竞品差异与调整建议放 M23。

- **后端 Task 1–6**：已实现 `app/rules/operations.py`、`app/rules/product_selection.py`（`SELECTION-2027-01-v1`）、`services/operations/{service,market_snapshot}.py`、只读 API `GET /api/v1/operations/overview` 与 `GET /api/v1/operations/selection`、演示快照 `app/fixtures/market/m22_demo_market_snapshot.json`（`MKT-DEMO-2026-12-28-01`，`source_type=DEMO_PUBLIC_SNAPSHOT`，20 条 offer，全部 `data_origin=DEMO_SYNTHETIC`）；新增独立只读场景 `PRODUCT_SELECTION`、只读工具 `operations_overview` / `selection_candidates`（工具总数 28 / READ 18），报告与硬校验（标题、候选一致、引用、快照一致、缺口限制、递归禁止写入字段）。实现期修复 `selection_candidates` handler 输出超过 ToolGateway 20KB 上限的问题：压缩为 8 个紧凑字段后实测 7035 bytes（原本 20734 bytes）；原 `TOOL_RESULT_TOO_LARGE` 失败由测试捕获并回归通过。
- **前端 Task 7–8**：已新增 `/operations`「经营视图」页（经营概览 / 选品评估两页签、双新鲜度条、4 KPI、商品经营表、演示横幅与快照元数据、方法卡、12 行候选表、五维评分与依据抽屉、无写按钮）；`AnalysisPage` 增加 `PRODUCT_SELECTION` 场景与只读提示，支持 `/analysis?scene=PRODUCT_SELECTION&warehouse_id=<仓库>` 预填且不自动提交；导航新增菜单（共 9 项）；Vitest 新增 M22 展示辅助与场景反馈用例，并修复存量未来时间断言的时间炸弹（改为 `2099-01-01` / `2000-01-01`）。`pnpm verify`：Vitest **18 passed**。
- **E2E 与联调 Task 9**：`web/e2e/workflows.spec.ts` 新增 1 条 M22 只读工作流（经营视图 → 选品评估 → 抽屉 → 「用 Agent 解读」预填 → 提交 → 报告/候选/引用可见且无写按钮），`smoke.spec.ts` 390px 路由补 `/operations` 及页签溢出检查；Playwright 全量 **10 passed**（workflows 5 + smoke 5）。联调中重启 Runtime `:8030` 并执行 `seed_m2.py --dev-only` 将 dev 工具注册表同步为 28。
- **文档与门禁**：已回写 README、docs/11（新增 4.9 经营视图与选品评估手工清单、Playwright 10 条）、docs/12（新增 D-5D / D-5E）、docs/15（M22 演进、结构仍 95 表 / 1 视图 / 29 触发器）、`scripts/check_docs_consistency.py`（保留旧 token 并新增 M22 token）、`scripts/verify_all.ps1`（工具 28、全量 pytest 实测数）、`.github/workflows/ci.yml`（job 名与断言实测数）；文档一致性脚本通过。全量 pytest 最终通过数以实测替换占位符后为准。
- **偏差与遗留**：无功能偏差；竞品差异对比、调整建议与低置信度 SKU 人工确认按计划留待 M23；本地 dev 库非 canonical 状态在验证时由 E2E seed 脚本按需恢复，生产化收尾仍按既定基线，不新增迁移与写动作。
