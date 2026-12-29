# M14 补货工作台与 v2 补货策略（P0 + 精选 P1）

- 日期：2026-12-29
- 状态：已完成（M14-T1 ~ M14-T4 全部完成；未提交 git）
- 范围：用户确认的「P0 补货工作台 + P1 中的历史清洗、促销日历增强、断货日/最晚下单日、统计安全库存」。
- 基线：M12/M13 改动仍在工作区未提交；git HEAD `dd83680`。

## 目标

1. 把补货从“经营问答里的公式计算”升级为可读、可解释、可行动的「补货计划」工作台。
2. 新增版本化策略 `SP-2027-01-v2`，只通过新服务方法与新 API 暴露；**冻结现有 `SP-2026-12-v1` 的 `plan_replenishment` / A03 输出与全部历史金标测试**，避免破坏现有分析、评测和演示。
3. 无数据库迁移、无外部写操作、不改审批/执行链路；工作台为只读决策支持，审批入口仍指向现有 `/approvals`。

## 非目标

- 不接真实供应商、外部商城、支付或外部模型。
- 不引入机器学习黑盒模型；v2 保持确定性、可解释的规则 + 统计公式。
- 不做多仓调拨、供应商分组下单、自动创建采购单（后续迭代）。
- 不改 `seed_supply.py` 演示数据；`promo_calendar` 表结构不变。

## 行为合同

### M14-T1 v2 规则内核

新增 `app/rules/replenishment_v2.py`，策略默认 `SP-2027-01-v2`：

1. **历史清洗**（28 天不可缺日，缺失仍报 `DATA_INCOMPLETE`）：
   - 历史促销日：`sales_history.promo_flag=1` 或 `promo_calendar` 中落在回看窗口内的日期，从日均计算中剔除，记录 `excluded_promo_days`。
   - 疑似断货日：SKU 窗口内存在正销量时，把 `qty=0` 的日期从日均与需求波动计算中剔除，记录 `excluded_stockout_days`；全零 SKU（慢动/无销）不被判为断货，保留 28 个 0 样本。
   - 若清洗后无有效样本，退回使用全部非断货日并标记 `cleaning_fallback=true`。
2. **加权日均**：对清洗后 7/7/14 天三段分别求均值 `d1/d2/d3`（空段用有效样本整体均值兜底），`base_daily = round_half_up(0.5*d1 + 0.3*d2 + 0.2*d3, 2)`；同时返回 `raw_base_daily` 供对照。
3. **需求波动**：`demand_sigma` 为清洗后有效日销量的总体标准差（2 位）。
4. **促销预测**：
   - 未来窗口 `D0..D0+horizon-1` 内 `promo_calendar` 行数即 `promo_days`；超出 horizon 的促销不计入 14 天预测，但用于库存投影。
   - 历史促销样本 ≥3 天且非促销基线 >0 时：`promo_uplift_bps = clamp(round((avg_promo_qty/base - 1)*10000), 0, 20000)`，来源 `historical`；否则用策略兜底 2500 bps（25%），来源 `policy_fallback`。
   - `promo_extra_qty = promo_days * base_daily * promo_uplift_bps / 10000`；`forecast_14d = ceil(base_daily*horizon + promo_extra_qty)`。
5. **运输与安全库存**：
   - 覆盖天数 `coverage_days = effective_supply / base_daily`（`base_daily=0` 为 `INF`）；`coverage_days < sea_days(30)` 选空运，否则海运（与 v1 运输阈值一致）。
   - 对应交期参数：空运均值 7 天、交期波动 `σL=5` 天；海运均值 30 天、`σL=10` 天。
   - 服务水平 95%（`Z=1.65`），`safety_stock = ceil(Z * sqrt(L * demand_sigma^2 + base_daily^2 * sigma_L^2))`。
   - `target_qty = forecast_14d + safety_stock`；`gap_qty = target_qty - effective_supply`。
6. **分类**：沿用 v1 优先级 `SLOW_MOVING → STOCKOUT_RISK(coverage<7) → PROMO_STOCK(promo_days>0 且 gap>0) → HEALTHY(coverage>60) → REGULAR`。
7. **建议数量与成本**：仅 `STOCKOUT_RISK / PROMO_STOCK / REGULAR` 且 `gap_qty>0` 才建议补货；`rounded = ceil_to_pack(gap)`，`moq_rounded = ceil_to_pack(moq)`，`suggested_qty = max(rounded, moq_rounded)`；`est_cost_cents = suggested_qty * unit_cost_cents`；不修改预算硬约束（汇总 `budget_ok`）。
8. **库存投影（37 天 = max(horizon, sea_days+7)）**：
   - 起始库存 = `max(0, on_hand_qty - reserved_qty) + in_transit_qty`；在途未拆分 ETA，统一按当前快照并入起始供给（明示限制）。
   - 每日需求 = `base_daily + (促销日 ? base_daily*uplift : 0)`。
   - `baseline_qty` 曲线 = 不补货逐日结存；`planned_qty` 曲线 = 在 `arrival_date = D0 + lead_time_days` 加入 `suggested_qty` 后的逐日结存。
   - `stockout_date`：不补货曲线首个 `< 0` 的日期；`stockout_after_plan_date`：计划曲线首个 `< 0` 的日期。
   - `latest_order_date = stockout_date - lead_time_days`（若存在断货日）；`order_urgent = latest_order_date <= D0`；`arrival_date = D0 + lead_time_days`。
9. **可解释字段**：返回 `d1/d2/d3`、清洗计数、`raw_base_daily`、`base_daily`、`promo_days`、`promo_uplift_bps/source`、`promo_extra_qty`、`forecast_14d`、`safety_stock`、`target_qty`、`effective_supply`、`gap_qty`、`coverage_days`、`classification`、`suggested_qty`、`transport`、`lead_time_days`、`lead_time_sigma_days`、`arrival_date`、`stockout_date`、`stockout_after_plan_date`、`latest_order_date`、`order_urgent`、`projection`、`basis`。

### M14-T2 服务与 API

- `SupplyService.replenishment_workbench(warehouse_id, as_of=None, sku_ids=None)`：
  - 复用 `get_snapshot` 读取快照、策略与商品/库存；
  - 只额外开 1 个连接执行 2 条批量查询（`sales_history`、`promo_calendar`），禁止 N+1；
  - 返回 `{policy, summary, lines, suggestions, budget_ok, budget_exceeded, plan_calc_id, snapshot_version, snapshot_hash, as_of, warehouse_id, generated_at, citations}`；`plan_calc_id` 对相同输入确定性一致。
- `GET /api/v1/replenishment/plan?warehouse_id=WH-US-01[&as_of=...]`：
  - `require_auth` + 现有仓库范围守卫（无权仓库返回 403 `FORBIDDEN`，缺身份 401，未知仓库 404）；
  - 通过 `resolve_supply_database` 把 intel 测试/开发库映射到对应 supply 测试/开发库；
  - 响应携带 `X-Trace-Id`。
- 旧 `GET/POST` 分析与 `SupplyService.plan_replenishment` 输出保持不变，相关旧测试全部不修改。

### M14-T3 前端补货工作台

- 导航新增「补货计划」，路由 `/replenishment` 懒加载。
- 顶部 4 张结论卡：建议补货 SKU（含总成本）、预计最早断货与立即下单 SKU 数、促销备货 SKU（未来 14 天促销日合计）、计划采购金额（预算占用/状态）。
- SKU 表格：按「有建议优先 → 断货/紧急优先 → SKU 编号」排序，展示分类、日均、促销日、14 天预测、安全库存、有效供给、缺口、建议补货、运输/到货、断货/最晚下单、成本；支持分类筛选（全部 / 需补货 / 断货风险 / 促销备货 / 健康 / 慢动 / 常规）与刷新。
- 行点击打开 SKU 抽屉：
  - 公式拆解：历史清洗（`d1/d2/d3`、原始与清洗后日均、剔除天数）、促销增量（来源与比例）、安全库存代入值、目标/缺口/MOQ/箱规取整、断货日/到货日/最晚下单日；
  - 库存投影 SVG 图：不补货基线与计划曲线、促销日高亮、到货点、零库存线，带 `role="img"` 与文字说明；
  - 只读提示与「前往审批与执行」链接（不伪造购买/审批动作）。
- 中文业务标签、加载/空/错误状态、`aria` 语义与 360px 窄屏下无横向溢出（表格内部可横向滚动）。
- Vitest 覆盖新增展示映射。

### M14-T4 验证与交付

- 后端：新单测/集成/API 测试 + 原 M2/M3 `/supply`、M4 执行、M7/M10/M12/M13 回归。
- 前端：`scripts/verify_web.ps1`（lint + typecheck + Vitest + build）。
- 文档：`check_docs_consistency.py`、`check_acceptance.py`；更新本计划实施结果。
- 如可安全识别本机 8030 后端进程，则重启以加载新路由；5174 浏览器走查宽屏/窄屏、抽屉、图表与错误路径。
- 不主动 commit。

## 实施结果（2026-12-29）

### 交付清单

- **规则内核**：新增 `app/rules/replenishment_v2.py`，实现 `SP-2027-01-v2` 历史清洗、促销日历增强、统计安全库存、37 天库存投影与最晚下单日；旧 v1 规则与 `plan_replenishment` 未改动。
- **服务与 API**：`services/supply/service.py` 新增 `replenishment_workbench`（复用快照查询 + 仅 1 个额外连接批量查 `sales_history`/`promo_calendar`）；`app/api/deps.py` 新增 `resolve_supply_database`；新增只读路由 `app/api/routes/replenishment.py`（`GET /api/v1/replenishment/plan`），已在 `app/api/main.py` 注册。
- **前端**：新增 `/replenishment` 补货计划页并懒加载，导航新增「补货计划」；4 张结论卡（窄屏 2×2）、SKU 表（分类筛选、紧急行高亮、固定首尾列）、SKU 抽屉（6 步公式拆解、37 天自绘 SVG 库存投影、口径/引用/只读说明、前往审批与执行按钮）；`web/src/styles.css` 补充专用样式；`web/vite.config.ts` 增加 `antd-vendor` 手动分包，主入口体积降回 500 KB 以下。
- **未新增**：无数据库迁移、未改 `seed_supply.py`/`seed_demo`、无新权限码、无写操作。

### 验证结果

- **后端门禁**：`tests/unit/test_m14_replenishment_v2.py` 8 passed；M14 集成/API + M2 供应回归 + 旧补货金标 + M12/M13/M7/M10 契约回归合计 **45 passed in 64.90s**；收口阶段全量 pytest（unit + integration + contract + security + e2e）**433 passed, 3 warnings in 578.97s**（3 warnings 为 neo4j driver `DeprecationWarning`，无 failed/error/skipped）。
  - `pytest tests/unit/test_m14_replenishment_v2.py tests/integration/test_m14_replenishment_workbench.py tests/integration/test_m2_domain_services.py tests/unit/test_uat_11_replenishment_golden.py tests/unit/test_rule_golden_samples.py tests/contract/test_m12_observability.py tests/unit/test_m12_worker_lifecycle.py tests/integration/test_m13_workbench_pagination.py tests/contract/test_m7_api_contract.py tests/contract/test_m7_workbench_contract.py tests/contract/test_m10_actions_ux.py -q`
- **文档门禁**：`check_docs_consistency.py` → `DOCS CONSISTENCY OK`；`check_acceptance.py` → `ACCEPTANCE MATRIX OK`。
- **前端门禁**：`scripts/verify_web.ps1` 通过（eslint + tsc + Vitest 4 passed + build）；构建主入口 `421.28 KB / gzip 134.35 KB`、`antd-vendor 93.39 KB`、`ReplenishmentPage` 懒加载 chunk `14.96 KB`。
- **接口复验**：重启 8030 后端后，`GET /api/v1/replenishment/plan?warehouse_id=WH-US-01`（U-2001）返回 200 并携带 `X-Trace-Id`；演示汇总：8 SKU、建议 6、断货风险 2、促销备货 2、立即下单 2、最早断货 2027-01-03、计划金额 ¥1,920.00/预算 ¥3,000.00。
- **浏览器走查**：5174 新构建 + 8030 新路由下检查 `/replenishment`（829×885 视口）：侧栏折叠终态、2×2 结论卡、表格滚动与固定列、SKU-1001 抽屉 6 步拆解、37 天投影图与图例、口径/引用/只读说明、点击「前往审批与执行」成功跳转 `/approvals`。说明：内置浏览器环境 rAF 被节流，AntD 过渡动画会停在起始帧，走查时仅向页面注入临时终态样式用于截图检查，未改动应用代码；正常浏览器由 AntD/CSS 过渡动画播放。