# M16 仓储只读事实增强（库存分桶 / WMS 只读快照 / 收货差异校验）实施计划

日期：2026-12-30
状态：已完成（2026-12-30）
范围决定：只做 ASA 内轻量只读增强，不新建独立仓储模块或 WMS 操作台；不新增 WMS 写动作、不改 v1/v2/v3 冻结规则。

## 1. 目标与边界

1. 库存分桶对齐：快照新增 `frozen_qty`、`unusable_qty`，新口径
   `available_now = max(0, on_hand_qty - reserved_qty - frozen_qty - unusable_qty)`。
   旧快照（schema 1）与旧策略 `SP-2026-12-v1` / `SP-2027-01-v2` / `SP-2027-02-v3` 保持冻结。
2. WMS 只读导入生成新补货快照：WMS connector 只读领域增加
   `inbound_batches`、`receipts`；从 WMS 库存/仓库/在途批次/收货质检事实生成
   schema 2 冻结快照，记录来源与哈希；保持只读、无 WMS 写动作。
3. 最小收货差异校验：快照保存收货事实（`expected_qty / received_qty / qualified_qty / inspection_status`）；
   新策略 `SP-2027-03-v4` 对短收/超收、待检、不合格批次给出阻断（`supply_blocked=true`，
   不出补货建议），并解释原因；不静默把未收/待检数量算作供给。
4. 展示：扩展现有补货页抽屉与数据健康页，只读展示分桶、收货差异、阻断原因；不新增仓储模块页面或操作按钮。

不做：
- 不做 WMS 收货、质检、上架、拣货、盘点、调拨写操作或库存流水；
- 不修改旧快照、旧策略规则和旧分析/评测输出；
- 不接真实生产平台/凭据；WMS 数据来自模拟沙箱或 vendor-rest 协议参考网关。

## 2. 数据库变更

迁移 `migrations/supply/0003_warehouse_read_facts.sql`：
- `inventory_snapshots` 增加 `snapshot_schema TINYINT NOT NULL DEFAULT 1`、`source_system VARCHAR(16) NULL`、`source_ref VARCHAR(160) NULL`，`snapshot_schema IN (1,2)`。
- `inventory_items` 增加 `frozen_qty INT NOT NULL DEFAULT 0`、`unusable_qty INT NOT NULL DEFAULT 0`，
  约束 `frozen_qty>=0`、`unusable_qty>=0`、`reserved_qty+frozen_qty+unusable_qty <= on_hand_qty`。
- 新增 `inventory_receipt_facts`：
  `(snapshot_version, receipt_id)` 主键，字段 `sku_id / warehouse_id / purchase_order_ref / expected_qty /
  received_qty / qualified_qty / inspection_status / source_ref / source_updated_at`，FK snapshot/sku/warehouse，
  `inspection_status IN ('PENDING','PASSED','PARTIAL','FAILED')`，`qualified_qty <= received_qty`。
- 注册到 `scripts/bootstrap_db.py` 与测试清理表；结构指纹 90 表 / 1 视图 / 29 触发器。

## 3. 快照哈希与兼容

- schema 1 快照继续按旧 payload（3 个数量字段 + `as_of_frozen`）校验哈希，旧快照不改写。
- schema 2 快照哈希覆盖 `snapshot_schema`、`items`（含 frozen/unusable）、`inbound_batches`、`receipt_facts`；
  `get_snapshot` 按 schema 分别复算，哈希不一致继续抛 `SNAPSHOT_CONFLICT`。
- `get_snapshot` 返回新增 `snapshot_schema / source_system / source_ref / frozen_qty / unusable_qty /
  sellable_qty`；保留旧 `available_qty` 字段口径以兼容 v1 指标/分析消费方。

## 4. 规则与导入

- 新增 `app/rules/replenishment_v4.py`：
  - `ReplenishmentPolicyV4.version = "SP-2027-03-v4"`，继承 v3 参数；
  - `evaluate_sku_v4` 校验分桶约束，以 `on_hand - frozen - unusable` 作为 v3 在库输入复用 v3 全部逻辑；
  - 收货事实产生 `RECEIVING_DISCREPANCY / PENDING_INSPECTION / QUALITY_DISCREPANCY` 警告；
    存在异常时 `supply_blocked=True`、`suggested_qty=0`、清空补货到货计划字段并更新投影；正常收货不阻断；
  - `build_workbench_v4` 在 v3 输出上增加 `supply_blocked_sku_count / receiving_discrepancy_sku_count /
    pending_inspection_sku_count / blocked_reason_counts` 和分桶字段，重算 `plan_calc_id`。
- 新增 `services/supply/wms_snapshot.py`：
  - 读取已配置 WMS connector（或测试注入 adapter）的四个只读域；
  - 校验仓库/SKU/分桶/收货字段与覆盖完整性，异常整体失败 `QUALITY_BLOCKED`，不产生半成品快照；
  - 事务内写入新版本 snapshot（schema 2）、items、inbound_batches、receipt_facts；不修改历史快照；
  - 新增 `scripts/import_wms_snapshot.py` CLI（只读导入，参数控制 connector/tenant/env/as_of）。
- `SupplyService.replenishment_workbench` 默认切 v4，2 个连接内批量读取 sales/promos/batches/receipt_facts；
  v1 `plan_replenishment`、v2/v3 规则模块和旧测试保持不变（集成测试更新工作台策略版本断言）。

## 5. 连接器与质量

- WMS capabilities 只读域扩为 `inventory / warehouses / inbound_batches / receipts`；sandbox 与 vendor-rest 参考网关同步；
  仍无 `write_actions`、`receipt_query=false`。
- Sandbox/vendor fixture 增加分桶、批次、收货事实（Mock 仿真）：
  - SKU-1001 在库 12、冻结 2、不可售 1，并有收货差异 `RCV-1001`（计划 10 / 实收 8 / 合格 7 / PARTIAL）→ 阻断；
  - SKU-1005 在库 40、预留 2、冻结 3，收货 `RCV-1005` 全部合格 → 不阻断；
  - SKU-1015 在途 8 与批次 `B-1015-ETA` 对齐；
  - vendor-rest WMS inventory 补齐 `reserved_qty / frozen_qty / unusable_qty / in_transit_qty` 标准字段。
- `validate_entity` 增加分桶一致性校验与 `inbound_batch / receipt` 校验；连接器契约测试同步。

## 6. API / 前端

- 复用 `GET /api/v1/replenishment/plan`（无新权限码、无新写接口）：响应新增 schema/source、分桶、收货事实、阻断字段与摘要。
- `web/src/pages/ReplenishmentPage.tsx`：
  - 页面提示 v4 口径与阻断摘要；
  - 表格展示可用在库拆解与“已阻断”标记；
  - 抽屉新增库存分桶拆解（在库/预留/冻结/不可售/可售）和收货质检事实表；
  - 保留原有在途/投影/公式拆解，只读边界不变。
- `web/src/pages/QualityPage.tsx`：增加只读“补货库存口径”卡片，展示快照 schema/来源、分桶合计、阻断 SKU 与收货差异数。
- 更新 `types.ts`、`presentation.ts` 辅助映射、Vitest、Playwright 冒烟断言。

## 7. 任务拆分与验收

- T1 迁移与快照存储：写迁移、bootstrap/清理表注册、迁移测试；新增 schema2 哈希/get_snapshot 兼容集成测试。
- T2 v4 规则：先写单测（分桶可售、收货差异/待检阻断、正常收货不阻断、v1/v2/v3 冻结兼容），再实现 `replenishment_v4.py`。
- T3 WMS 只读导入与工作台：连接器四域、fixture、质量规则、快照导入（成功/质量阻断/旧快照不动）、工作台 v4 集成测试与 v4 CLI。
- T4 前端与门禁：补货页/数据健康页/类型/单测/E2E；更新 README、docs/03/04/06/12/13/14 与验收/指纹；跑 `pnpm verify`、后端定向+全量 pytest、Playwright、`verify_all.ps1`，恢复 dev canonical snapshot。

最终验收口径：既有 454+ 测试全绿（新增用例计入总数）；v1/v2/v3 冻结回归通过；WMS 连接器仍无写能力；schema2 快照可复算哈希；页面只读展示分桶与阻断，无仓储操作按钮。

## 8. 实施结果（2026-12-30）

- **T1–T3**：完成迁移 `0003_warehouse_read_facts.sql`（已应用 dev/test）、`snapshot_hashes.py` 分 schema 哈希、`services/supply/service.py` 分桶/receipt/v4 工作台、v4 规则 `app/rules/replenishment_v4.py`、WMS 四只读域与 sandbox/vendor-rest 夹具、`services/supply/wms_snapshot.py` + `scripts/import_wms_snapshot.py`、M16 单元/集成/契约测试。
- **T4 前端**：`ReplenishmentPage.tsx` 展示 v4 口径、schema/来源、可售分桶拆解、阻断摘要/行标签/筛选、收货质检阻断提示与“收货与质检事实”表；`QualityPage.tsx` 新增只读“补货库存口径（只读仓储事实）”卡片；`types.ts`、`presentation.ts`、Vitest 与 `web/e2e/smoke.spec.ts` 断言同步；`scripts/seed_demo_in_transit.py` 升级 schema2 演示快照（含分桶、批次、`RCV-1001` 阻断与 `RCV-1005` 合格）并保持 `--restore` 清理 receipts/批次/items/snapshot v2。
- **门禁实测**：
  - `pnpm verify`：lint/typecheck/Vitest 4/build 通过（入口 `421.28 KB` / gzip `134.35 KB`）。
  - `PLAYWRIGHT_CHANNEL=chrome pnpm test:e2e`：**7 passed**（48.1s；workflows 3 + smoke 4，smoke 断言 v4 策略/schema2/阻断/fact 表/数据健康卡片/窄屏无溢出）。
  - 全量 pytest（`verify_all.ps1` 第 5 步）：**477 passed, 3 warnings in 608.11s**（3 条为既有 neo4j driver DeprecationWarning，无 failed/error/skipped）。
  - `pwsh -NoProfile -File scripts/verify_all.ps1`：8 步全过，退出码 0，末行 `M9 GATE OK ... 90/1/29 + 477 passed ... UAT 36/36 PASSED`；结构指纹 **90 表 / 1 视图 / 29 触发器**（control 19 / supply 19 / trade 12+1 视图 / intel 40），graph 144 节点 / 393 边 / PO=0，seeds canonical 收敛（dev snapshot 仅 v1，无演示 v2）。
  - 文档/门禁同步：`README.md`、`docs/03/04/11/12/13/14`、`docs/plans/2026-12-30-m16-warehouse-read-facts.md`、`scripts/check_docs_consistency.py`、`scripts/verify_all.ps1`、`.github/workflows/ci.yml`。
- **边界**：未接真实生产 WMS/凭据；不新增 WMS 写动作、不新建独立仓储模块页面；旧 v1/v2/v3 策略、schema1 旧快照和旧金标兼容通过；`wms_snapshot` 对 vendor gateway 若远端包含 canonical 未登记的仓库（如 `WH-EU-01`）会按预期 `QUALITY_BLOCKED` 整体回滚，不会生成半成品快照。