# M15 补货 v3：在途批次 ETA 与双缺口补货实施记录

日期：2026-12-30
状态：已实施并通过最终门禁（2026-12-30）

## 1. 背景与目标

v1（`SP-2026-12-v1`）与 v2（`SP-2027-01-v2`）把 `inventory_items.in_transit_qty` 总数直接并入起始供给。未入库在途不能销售；如果批次到货很晚，把总数算作供给会掩盖断货风险并推迟下单时间。

目标：按用户批准的「新策略版本 + 保留旧版本冻结」方式，新增 `SP-2027-02-v3`：

- 保留 v1/v2 规则与历史金标不变；`plan_replenishment` / A03 旧路径不改。
- 新增批次级在途事实表，按 ETA 逐日模拟库存投影。
- 工作台仍走只读 `GET /api/v1/replenishment/plan`，默认切 v3；不新增权限码、不新增写动作。

## 2. 数据库与演示数据

- 迁移 `migrations/supply/0002_inbound_batches.sql`：新增 `asa_supply.inventory_inbound_batches`
  - 主键 `(snapshot_version, batch_id)`，索引 `(snapshot_version, sku_id, eta_date)`，FK snapshot/sku/warehouse；
  - `qty > 0`，`transport_mode ∈ {sea, air}`（可空），`status = 'IN_TRANSIT'`；无触发器。
  - 已注册 `scripts/bootstrap_db.py`，`seed_supply.py` canonical 计数新增该表（0 行）。
- 结构指纹：`asa_control` 19 / `asa_supply` 18 / `asa_trade` 12 + 1 视图 / `asa_intel` 40，合计 **89 表 / 1 视图 / 29 触发器**。
- `scripts/seed_demo_in_transit.py`：仅 dev 库写入 snapshot_version=2 演示快照（canonical snapshot v1 不动）：
  - `SKU-1001` 迟到 40 件 `B-1001-LATE` ETA 2027-01-20 sea `ASN-DEMO-1001`；
  - `SKU-1005` 及时 10 件 `B-1005-ON` ETA 2027-01-02 air `ASN-DEMO-1005`；
  - `SKU-1003` 逾期 20 件 `B-1003-OLD` ETA 2026-12-25 sea `ASN-DEMO-1003`；
  - `SKU-1007` 在途汇总 5 件但无批次行（未分批）。
  - `--restore` 删除 snapshot v2 及批次并校验 snapshot v1 存在。
  - E2E/演示顺序：先 `seed_demo_workflow.py`，再 `seed_demo_in_transit.py`（反之 legacy v1 计划会漏掉 SKU-1001 待审批 gate）。

## 3. v3 规则内核 `app/rules/replenishment_v3.py`

- 复用 v2：`forecast_demand_v2`、策略参数、历史清洗/促销预测、95% 服务水平统计安全库存、37 天投影、运输交期基线。
- 供给口径：
  - `available_now = max(0, on_hand - reserved)`；
  - 读取 `inbound_batches`：`eta < d0` 且未到货视为逾期未到（`OVERDUE`，保守不计入供给并 warning）；`eta <= d0 + horizon_days - 1`（T14 内）为有效目标期批次，其中 `eta <= d0` 为 `ON_TIME`，否则 `LATE`；计划期外在途仅进入投影不抵扣目标缺口（`AFTER_HORIZON` 并 warning）；投影窗外的有效批次标 `BEYOND_PROJECTION`；
  - `in_transit_qty` 与有效批次合计（不含逾期/计划期外）不一致时 `in_transit_mismatch=True` / `IN_TRANSIT_MISMATCH`；无任何批次行却有在途汇总时 `UNBATCHED_IN_TRANSIT`；
  - `counted_in_transit_qty = on_time + late`（有效目标期批次，迟到在途仍算可计入但单独告警）；`effective_supply = available_now + counted_in_transit_qty`；
  - `target_qty = forecast_14d + safety_stock`；`gap_qty = target_qty - effective_supply`。
- 逐日模拟：基线（不补货）按可用在库起算，在途批次在 ETA 当天计入库存（投影点新增 `inbound_arrival_qty`）；订单建议到货量仍用 `arrival_qty`，两者分离。
- 双缺口：
  - 目标缺口 `gap_qty`（T14 目标维度）；
  - 过渡缺口 `bridge_gap_qty = max_{t=lead..T14}(cumD_t - available_now - cumR_t)`，即订单到货前需要补的缺口；
  - `required_qty_raw = max(max(0, gap_qty), max(0, bridge_gap_qty), 0)`，按箱规向上取整并与 MOQ 取大。
- 运输选择：用基线模拟断货日；无断货或距断货 ≥ 海运交期 → sea，否则 air。
- 警告：`LATE_IN_TRANSIT / INBOUND_AFTER_HORIZON / OVERDUE_IN_TRANSIT / UNBATCHED_IN_TRANSIT / IN_TRANSIT_MISMATCH / INBOUND_BEYOND_PROJECTION / ARRIVAL_AFTER_STOCKOUT`；若最快空运仍晚于断货日，提示 `ARRIVAL_AFTER_STOCKOUT`（不计入 `in_transit_warning_sku_count`）。
- 输出字段：在 v2 字段上追加 `available_now / counted_in_transit_qty / on_time_in_transit_qty / late_in_transit_qty / after_horizon_in_transit_qty / overdue_in_transit_qty / unallocated_in_transit_qty / beyond_projection_in_transit_qty / in_transit_batch_total_qty / in_transit_mismatch / bridge_gap_qty / required_qty_raw / arrival_after_stockout / pre_arrival_stockout_days / in_transit_batches / supply_warnings`。
- 汇总新增：`in_transit_warning_sku_count / late_in_transit_sku_count / late_in_transit_qty_total / on_time_in_transit_qty_total / overdue_in_transit_sku_count / unallocated_in_transit_sku_count / arrival_after_stockout_count`。

## 4. 服务、API 与前端

- `services/supply/service.py` `replenishment_workbench`：仍共 2 个连接；第 2 个连接批量查询 sales、promos、`inventory_inbound_batches` 三条 SQL；响应 `policy_version=SP-2027-02-v3`，assumptions/citations 增加批次口径；legacy `plan_replenishment` 未改。
- 前端 `web/src/pages/ReplenishmentPage.tsx`：
  - 表格供给列拆分可用在库 / 及时/迟到在途 / 目标缺口/过渡缺口；
  - 新增“在途批次风险提示”告警与抽屉“在途批次（ETA 排期）”表；
  - 7 步公式拆解，新增“在途按 ETA 排期”；
  - SVG 投影：起始库存=可用在库，在途到货橙色 `在途到货 +qty`，建议到货蓝色 `建议到货 +qty`。
- 类型与显示：`web/src/api/types.ts`、`presentation.ts`（批次状态中文映射）、`presentation.test.ts`、`web/e2e/smoke.spec.ts` 同步。

## 5. 测试与验证

- 新增 `tests/unit/test_m15_replenishment_v3.py`（10 条）：canonical 与 v2 核心字段一致、迟到超 T14、迟到 T14 内过渡缺口、及时批次推迟断货、逾期/未分批/不一致/超投影排除与 warning、计划期外在途、运输选择受促销/批次影响、workbench 输出、输入校验等。
- 新增 `tests/integration/test_m15_replenishment_batches.py`（2 条）：批次快照 API 与工作台汇总/字段断言。
- 更新 `tests/integration/test_m14_replenishment_workbench.py`、`tests/unit/test_migrations_files.py`、`tests/integration/test_m0_bootstrap.py`、`tests/integration/test_uat_28_backup_restore.py`、`tests/m4_support.py`。
- 前端 `pnpm verify`（lint、typecheck、Vitest 4、build）通过。
- 全量实测：`454 passed, 3 warnings in 604.56s`（3 warnings 为既有 neo4j driver DeprecationWarning，无 failed/error/skipped；全量前已恢复 dev canonical snapshot v1）。
- Playwright 实测：**7 passed (42.6s)**。过程中发现演示 snapshot v2 成为最新库存快照后，在 snapshot v1 上 staged 的审批变更执行会按设计触发 `SNAPSHOT_CHANGED`，且直接先 seed snapshot v2 再跑旧 `seed_demo_workflow.py` 会让 legacy v1 计划漏掉 SKU-1001。修复：`web/playwright.config.ts` 拆 `workflows`（先）与 `smoke`（依赖 workflows）两个 project；`web/e2e/demo-seed.ts` 在 `workflows.spec.ts` `beforeAll` 先 `--restore` 再 `seed_demo_workflow.py`，在 `smoke.spec.ts` `beforeAll` 写入 snapshot v2，确保审批执行与 v3 在途展示都在各自正确的快照上验证，不弱化 `SNAPSHOT_CHANGED` 安全校验。
- 最终门禁：`pwsh -NoProfile -File scripts\verify_all.ps1` 8 步全过，末行 `M9 GATE OK`（454 passed / web verify / graph 144 节点 393 边 PO=0 / 89 表 1 视图 29 触发器 / UAT 36/36）。

## 6. 演示与文档同步

- `README.md`、`docs/04_数据库设计说明书.md`、`docs/11_工作台手工验收清单.md`、`docs/12_演示脚本.md`、`docs/13_面试材料.md`、`docs/14_简历项目条目与面试速记.md` 更新到 `SP-2027-02-v3` / 89 表 / 454 passed 口径。
- `scripts/verify_all.ps1`、`.github/workflows/ci.yml`、`scripts/check_docs_consistency.py`、`scripts/prepare_demo.ps1` 同步结构指纹、测试计数与演示 seed 顺序。
- 诚实边界：不接真实生产平台/凭据；演示快照 v2 是 dev-only 可重置数据；canonical snapshot v1 与旧 v1/v2 规则冻结；v3 默认仅工作台服务/页面使用，A03 分析链仍用冻结 v1。