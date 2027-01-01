# M23 · 竞品差异与调整建议（只读）实施计划

> 2027-01-01。目标：在 M22 主流经营视图与选品评估底座上，增加「竞品差异」只读页签与 `COMPETITOR_DIFF` 分析场景，覆盖竞品价格 / 评论 / 卖点差异、低置信度 SKU 匹配人工确认清单与可追溯调整建议。

## 边界

- **只读**：零数据库迁移、零新写动作、零新权限码、不改 seed_demo、不接入真实平台抓取或竞品内部信息。
- **演示数据**：继续使用仓库内合成市场快照 `MKT-DEMO-2026-12-28-01`，扩展 `selling_points`、`match_confidence` 两个字段，并新增合成自有商品卖点档案 `m23_demo_own_product_profiles.json`；所有来源均为 `demo://` 或演示档案标识。
- **人工确认**：匹配置信度 `< 0.75` 的 offer 进入待人工确认队列，不参与价格 / 评论 / 卖点结论；所有建议标记 `requires_manual_confirmation=true`，系统不自动改价、上架、下架、补货、审批或执行。
- **不伪造**：不把演示快照称为全网最低价或真实竞品数据；我方缺少同口径评分 / 评论数据时显式记为数据缺口，不判断我方口碑优劣。

## 规则与契约

- 策略版本：`COMPETITOR-2027-01-v1`；匹配阈值：`0.75`。
- 我方参考价：沿用经营概览近窗口净货款均价（`OWN_WINDOW_NET_AVG`）；毛利率为商品成本估算，不等于贡献毛利。
- 价格对比：仅用「已确认匹配」offer 计算最低 / 中位 / 最高价、价差 bps（相对最低价、中位价）与我方价格定位（`PREMIUM / PARITY / VALUE / UNKNOWN`，中位价 ±3% 为 `PARITY`）。
- 评论对比：展示已确认竞品最高评分、最高评论数、评论总数；我方无同口径评分数据 → `RATING_BASELINE_MISSING`。
- 卖点对比：我方档案与已确认竞品卖点按字符串精确匹配，输出共有卖点、我方独有、竞品侧重未覆盖、竞品卖点频次；不做语义近义推断。
- 建议代码：`CONFIRM_MATCH`、`PRICE_REVIEW`、`PRICE_ADVANTAGE`、`MARGIN_GUARD`、`PROMO_CHECK`、`REVIEW_BENCHMARK`、`SELLING_POINT_TEST`、`SELLING_POINT_AMPLIFY`；每条建议携带优先级、标题、详情、证据引用与人工确认标记。
- API：`GET /api/v1/operations/competitor-diff?warehouse_id=&window_days=`；工具 `competitor_diff`（READ），工具总数 29 / READ 19；新场景 `COMPETITOR_DIFF`，沿用 A01/A02/A03/A07/A08 只读 DAG。
- A08 硬校验：标题固定、结论行与 ProposalBrief 一致、市场快照 ID 在证据 / 提案 / 报告一致、引用可核验、限制说明覆盖「非真实抓取 / 人工确认 / 改价 / 上架 / 补货 / 审批 / 执行」、禁止写字段。

## 任务

1. 扩展演示市场快照字段（卖点 / 匹配置信度 / 标题与商品目录对齐）并新增自有卖点档案与严格加载器。
2. 新增 `app/rules/competitor_diff.py` 纯规则与单测：置信度分流、价格 / 评论 / 卖点对比、建议生成、Top-level summary、人工确认队列、异常快照校验。
3. 新增 API 路由、Service 方法、`competitor_diff` 只读工具；更新工具计数断言。
4. 扩展 Agent 工件 schema、A08 契约、证据包、A03 提案、A07 综合，新增 `COMPETITOR_DIFF` 场景与单测 / 契约测试 / 集成分析链测试。
5. 前端：`OperationsPage` 新增「竞品差异」页签（汇总、人工确认清单、未匹配新品观察、SKU 对比表与差异抽屉、来源 / 时间 / 置信度 / 人工确认提示）；`AnalysisPage` 支持 `COMPETITOR_DIFF` 场景与示例问题；展示辅助函数与 Vitest；Apple Design 浅色规范与 390px 响应式验证。
6. 文档同步（README、docs/01–06、11–15、一致性门禁 token）到 M0–M23；实现计划文档状态回写。
7. 验证：后端全量 pytest、前端 `pnpm verify`、Playwright E2E、`verify_all.ps1` 8 步、dev 清理 / canonical 恢复；完成后按仓库规范提交推送。

## 验收

- `GET /api/v1/operations/competitor-diff` 对 WH-US-01 / WH-DE-01 返回稳定 payload，租户 / 权限 / 参数错误与 M22 一致；无写库副作用。
- WH-US-01：8 个 SKU 参与对比；低置信度匹配进入人工确认队列（OFR-US-002、OFR-US-005）；未匹配 offer（OFR-US-011/012）仅作新品观察；建议带证据引用且全部需要人工确认。
- `COMPETITOR_DIFF` 分析在 rule 模式通过 A08 硬校验并产出固定标题报告；工具注册 29 / READ 19。
- 前端竞品差异页签可见差异、建议、置信度、来源与人工确认提示；无横向溢出；所有建议不触发写操作。

## 状态

- **实现与本地验证已完成（2027-01-01）**：后端全量 pytest `636 passed`、Vitest `20 passed`、Playwright `11 passed`、`verify_all.ps1` 8 步通过（`M9 GATE OK`，dev/test 图投影 `144/393`、`PurchaseOrder=0`、canonical 种子已恢复、UAT `36/36`）。自检修复后重新通过全量门禁与 Playwright E2E（测试计数不变），改动随本次提交入库并推送。

## 自检修复（2027-01-01）

- Agent 竞品摘要改用 API `high_priority_suggestion_count` 统计「高优先级建议」条数，不再按 `CONFIRM_MATCH / PRICE_REVIEW / MARGIN_GUARD` 三个代码推断 SKU 数；ProposalBrief 增加该字段并纳入 A08 边界校验。
- 匹配置信度统一按两位小数四舍五入后与 `0.75` 阈值比较，展示数值与分类口径一致；数据缺口按 gap code 去重，避免 `MISSING_OWN_SALES_PRICE` 重复。
- `COMPETITOR_DIFF` 证据包仅保留供应快照与演示市场快照，不再执行补货知识检索或库存 SQL，避免无关证据进入竞品分析与引用。
- 分析详情 API 返回 `scene`；竞品 / 选品场景将共用的 A03 角色展示为「竞品分析 / 选品分析」；竞品抽屉移除内部缺口代码文案。
- 回归：M23 规则 / 契约 / Agent / API 测试与前端 `pnpm verify` 通过；测试口径计数保持不变。
