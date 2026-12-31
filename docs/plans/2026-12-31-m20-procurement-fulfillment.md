# M20 采购履约闭环实施计划

日期：2026-12-31
状态：已完成（2026-12-31；后端 554 passed、前端 Vitest 14、Playwright 8 passed、文档门禁同步）
范围：只读履约读模型 + 采购履约工作台 + 供应商近 90 天履约评价

## 1. 背景与目标

M0–M19 已完成补货策略（SP-2027-04-v5）、审批门禁、受控执行与仓储只读事实接入。现有链路在“审批通过并生成采购单草稿”后缺少履约视角：业务看不到采购单是否到货、是否短收/质检异常、是否逾期，也没有供应商交期表现的回看依据。

M20 在不改 v5 补货数学、不新增数据库迁移、不新增写动作/权限码的前提下，把以下链路串起来：

`补货建议 → 人工审批 → 采购单草稿 → 在途/分批到货 → 收货质检事实 → 供应商履约评价`

## 2. 非目标（本阶段不做）

- 不新增数据库迁移，不新增采购单确认/发货/到货里程碑事件表（后续如需要单独评估只追加事件表）。
- 不新增第 6 个写动作；不提供采购单修改、取消、收货录入等写接口。
- 不做 WMS 作业台、Listing/广告/客服/电子面单、真实平台账号/支付/物流。
- 不改动 `SP-2027-01-v1` ~ `SP-2027-04-v5` 既有补货计算与响应口径。
- 不污染 canonical seed 与冻结评测数据；演示数据由独立脚本写入本地 dev 库。

## 3. 口径设计

### 3.1 到货状态（两维拆分）

- 到货状态 `arrival_status`：
  - `ORDERED`：尚无任何关联收货事实（received_qty = 0）。
  - `PARTIAL_RECEIVED`：0 < received_qty < ordered_qty。
  - `RECEIVED`：received_qty >= ordered_qty。
- 独立标记：
  - `is_overdue` / `overdue_days`：仅当 `arrival_status != RECEIVED` 且 `as_of` 晚于 `expected_arrival_date`；逾期天数 = 两者日期差（到期日当天不算逾期）。
  - `qc_exception`：任一关联收货事实 `inspection_status != PASSED` 或 `qualified_qty < received_qty`。
  - `has_qty_discrepancy`：任一关联收货事实 `received_qty != expected_qty`（短收/超收）。
- 收货事实按 `purchase_order_ref = po_no` 关联；无法关联到当前仓库采购单的收货事实单列在 `unlinked_receipts`，不静默丢弃。

### 3.2 供应商评分（近 90 天）

- 窗口：`as_of` 往前 90 天（含当天），按已完成采购单的完成日期落窗；完成日期取该单关联收货事实的最大 `source_updated_at`，缺失时退回 `expected_arrival_date`。
- 样本口径：窗口内到货状态为 `RECEIVED` 的采购单张数。
- 准时判定：仅当该单全部关联收货事实都有 `source_updated_at` 时才判定；最大 `source_updated_at` 日期 <= `expected_arrival_date` 为准时，否则为迟到；缺失时间戳记为 `timing_unknown`，不硬凑交期偏差。
- 评分门槛：已完成样本 < 3 张 → `INSUFFICIENT_SAMPLE`，`score = null`、`on_time_rate_bps = null`，仍返回原始计数；样本足够但无可用时间戳 → `INSUFFICIENT_TIMING`，同样不伪造分数。
- 有样本且可判定：`on_time_rate_bps = round_half_up(on_time / (on_time + late) * 10000)`，`score = on_time_rate_bps / 100`（0–100，仅作可解释的准时率分数）。

### 3.3 在途批次

- 读取当前选定快照的 `inventory_inbound_batches`（`warehouse_id` 过滤）。
- 批次没有采购单外键，仅按 SKU 归集到采购单明细sku；明细接口明确标注 `link_basis = "SKU"`，不伪造与具体 PO 的直接绑定关系。

### 3.4 时间线

- 仅由现有事实生成：采购单创建（`created_at`）、预计到货（`expected_arrival_date`）、收货事实（`source_updated_at`，缺失时 `at = null`）；不编造发货、报关、入库等不存在的事件。

## 4. 代码与接口边界

- 纯规则：`app/rules/procurement_fulfillment.py`（状态、差异、评分、时间线、汇总）。
- 只读服务：`services/supply/procurement.py`，复用 `SupplyService.get_snapshot` 做仓库校验与快照哈希校验。
- 只读 API：
  - `GET /api/v1/procurement/overview?warehouse_id=...&as_of=...`：汇总卡、采购单列表、供应商评价、未关联收货事实、口径说明与来源引用。
  - `GET /api/v1/procurement/orders/{po_no}?as_of=...`（可带 `warehouse_id`）：采购单明细、行、收货质检事实、同 SKU 在途批次、时间线、供应商评价。
- 认证与范围：沿用 `require_auth`、`resolve_supply_database` 与既有仓库 scope 守卫；不新增权限码。
- 前端：新增导航页“采购履约” `web/src/pages/ProcurementPage.tsx`，页面包含汇总卡、采购单表、采购单抽屉（行/收货质检/在途批次/供应商近 90 天表现）、空态与样本不足态；补货工作台叠加只读“供应商交期风险提示”，不改补货计算与响应字段。

## 5. 任务拆分（逐 Task TDD）

1. 计划文档落盘。
2. 纯规则 + 单测：到货状态、逾期、质检异常、数量差异、供应商样本不足/准时率、未关联事实。
3. 只读服务 + 集成测试：租户/仓库隔离、快照哈希校验、未关联事实单列、明细时间线。
4. 只读 API + 契约测试：overview/detail 正常、越权仓库 403、不存在 404、非法 as_of 400、无写入副作用。
5. 独立演示脚本：4 张不同状态采购单（正常到齐、部分到货、逾期未到、质检异常），幂等且仅写 dev 库。
6. 前端：类型/客户端、采购履约页、补货工作台交期提示、Vitest、Playwright E2E。
7. 文档与门禁：更新 README/相关文档口径与 `scripts/check_docs_consistency.py` 校验；跑后端全量、前端 verify、Playwright、文档一致性门禁。

## 6. 验收口径

- 后端新增单测/集成/契约测试全过，历史全量 `pytest` 不回归。
- 前端 `pnpm verify`（lint/typecheck/vitest/build）通过，Playwright E2E 通过。
- `python scripts/check_docs_consistency.py` 通过。
- 页面可展示 3–4 张不同状态采购单；供应商样本不足时显示“样本不足，暂不评分”，不出现伪造分数。
- 补货工作台原有 v5 指标、建议、有效期口径不变。
