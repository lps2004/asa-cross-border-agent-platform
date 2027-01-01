# M20–M24 增量验收映射（v0.3-m20-m24-incremental）

> 基线：`main` 提交 `4308aad`（2027-01-01），M0–M24 全部完成后。
> 机器可读映射：`acceptance/m20_m24_mapping.json`（17 项，全部 `PASSED`）。
> 校验入口：`python scripts/check_acceptance.py`（同时保留 M9 冻结矩阵校验）。

## 1. 定位与边界

- 本文件是对**已冻结的 M9 验收矩阵**（`acceptance/uat_mapping.json` `v0.3-m9-uat` 36/36、`acceptance/hub_mapping.json` `v0.3-m9-hub` 44 条、`evidence/UAT-*.json`）的**增量补充**，不修改、不重编号、不覆盖 M9 口径。
- 覆盖 M20（采购履约只读闭环）、M21（执行前预演 + Agent 补货规划）、M22（主流经营视图 + 选品评估）、M23（竞品差异与调整建议）、M24（受控 live 多 Agent 专家、输出守卫与评测）。
- 证据只引用仓库内可复核文件；`scripts/check_acceptance.py` 逐项检查映射文件存在、ID 唯一、M20–M24 全覆盖，并把 M24 live 报告的关键数字与映射期望交叉核对。
- 口径声明：M24 报告是**独立固定 12 条 live 小集**的结果，不冒充全量 400 条准确率；执行覆盖 400/400 与原历史报告仍按原口径单独存在。

## 2. 整包门禁结果（基线 `4308aad`）

| 门禁 | 实测结果 | 证据 |
| --- | --- | --- |
| 后端全量 pytest | 727 passed（M24 新增 91，M23 基线 636） | `scripts/verify_all.ps1` 第 5 步；`docs/plans/2027-01-01-m24-live-multi-agent.md` |
| 前端 `pnpm verify` | ESLint + tsc + **Vitest 30** + build 通过 | `web/`、`docs/plans/2027-01-01-m24-live-multi-agent.md` |
| Playwright E2E | **11 passed**（Playwright 11） | `web/e2e/workflows.spec.ts`、`web/e2e/smoke.spec.ts` |
| 全量门禁 `scripts/verify_all.ps1` | 8 步通过，**M9 GATE OK** | `scripts/verify_all.ps1` |
| M24 真实 live 报告 | **12/12 PASS、gate=PASS、veto=0**（阈值 10/12） | `evals/reports/m24_live_multiagent_v1.json`、`--verify` 输出 `M24 REPORT VERIFY OK: status=EXECUTED gate=PASS` |
| live 调用与延迟 | **47 次 live 调用、238,344 tokens、平均 8,369 ms、413.93 s** | `evals/reports/m24_live_multiagent_v1.json` `summary` / `meta` |
| 只读边界 | 31 张 supply/trade 业务表前后**零变化** | 同上 `meta.checked_business_table_count=31`、`meta.business_tables_unchanged=true` |
| 结构与权限 | 95 表 / 1 视图 / 29 触发器；工具 29 / READ 19；M20–M24 无新迁移版本、无新写动作、无新权限码 | `scripts/check_docs_consistency.py`、`docs/15_版本演进与冻结基线.md` |

## 3. 增量验收项清单

| ID | 里程碑 | 能力 | 验收要点 | 自动化证据 |
| --- | --- | --- | --- | --- |
| INC-M20-01 | M20 | 采购履约只读规则与供应商评价 | 状态/分批/逾期并存、ETA 临界、质检待收口径、<3 样本不评分、快照哈希防篡改 | `tests/unit/test_m20_procurement_fulfillment.py` |
| INC-M20-02 | M20 | 采购履约只读 API 与工作台 | 只读 GET、角色/租户/仓库隔离、业务与审计行数不变、采购页 E2E smoke | `tests/integration/test_m20_procurement_fulfillment.py`、`web/e2e/smoke.spec.ts` |
| INC-M21-01 | M21 | 执行前只读预演 | 待审批/全量与部分批准/需求过期/窗口过期/计划漂移/非补货 BASIC；前后行数不变、无真实单号 | `tests/unit/test_m21_execution_preview.py`、`tests/integration/test_m21_execution_preview.py`、`tests/contract/test_m21_preview_contract.py` |
| INC-M21-02 | M21 | 只读场景 REPLENISHMENT_PLAN | 新场景与 2 个只读工具、数量与 v5 一致、样本不足不伪造评分、无写字段、旧 REPLENISHMENT 零回归 | `tests/unit/test_m21_agent_planning.py`、`tests/integration/test_m21_replenishment_plan_analysis.py`、`tests/contract/test_m21_analysis_contract.py` |
| INC-M21-03 | M21 | 预演抽屉与 Agent 补货规划前端入口 | 审批预演阻断与指引、补货页预填 REPLENISHMENT_PLAN、E2E 只读核对 | `web/e2e/workflows.spec.ts`、`web/src/presentation.test.ts` |
| INC-M22-01 | M22 | 经营概览只读聚合 | 窗口锚定、取消订单排除、毛利/退货/缺成本口径、跨仓库与租户隔离、无写副作用 | `tests/unit/test_m22_operations_overview.py`、`tests/integration/test_m22_operations_api.py`、`tests/contract/test_m22_operations_contract.py` |
| INC-M22-02 | M22 | 选品评估规则与只读 API | 合成快照 schema/租户校验、评分与缺维度权重重算、INCOMPLETE/AVOID、样本不足不伪造供应分、无写副作用 | `tests/unit/test_m22_product_selection.py`、`tests/integration/test_m22_selection_api.py`、`tests/contract/test_m22_selection_contract.py`、`tests/unit/test_m22_selection_contracts.py` |
| INC-M22-03 | M22 | 只读场景 PRODUCT_SELECTION | 工具 28 / READ 18、候选与 API 逐项一致、缺口披露、快照缺失阻断、硬校验拦截写字段与候选篡改 | `tests/unit/test_m22_agent_selection.py`、`tests/integration/test_m22_selection_analysis.py`、`tests/contract/test_m22_analysis_contract.py` |
| INC-M22-04 | M22 | 经营视图前端（概览/选品） | 只读页签与抽屉、demo 标识、Agent 入口预填、无写按钮、E2E 与 390px 窄屏覆盖 | `web/e2e/workflows.spec.ts`、`web/e2e/smoke.spec.ts`、`web/src/presentation.test.ts` |
| INC-M23-01 | M23 | 竞品差异规则与人工确认队列 | 置信度 <0.75 入人工确认、未匹配观察、价格/评论/卖点与 8 类建议代码、建议一律人工确认、异常快照拒绝 | `tests/unit/test_m23_competitor_diff.py`、`tests/unit/test_m23_competitor_contracts.py` |
| INC-M23-02 | M23 | 竞品差异 API 与场景 COMPETITOR_DIFF | 只读接口、报告与 API 一致、硬校验拦截写字段/虚构建议/去人工确认、租户隔离、无写业务表 | `tests/unit/test_m23_agent_competitor.py`、`tests/integration/test_m23_competitor_api.py`、`tests/integration/test_m23_competitor_analysis.py` |
| INC-M23-03 | M23 | 竞品差异页签、抽屉与页内解读 | 竞品判定/核心差异列、人工确认清单、逐 SKU 明细与具体建议、页内 Agent 解读不跳经营问答、E2E 与 390px 无溢出 | `web/e2e/workflows.spec.ts`、`web/src/interpretation.test.ts`、`web/src/presentation.test.ts` |
| INC-M24-01 | M24 | 受控多 Agent 编排与 live 专家 A01–A08 | ModelGateway 调用与明细、A01 gap 重规划受 max_replans=1 / DAG v2 / 白名单约束、A02 只读改写、A03–A06 专域并行与单域降级、规则数字不变 | `tests/unit/test_m24_model_gateway.py`、`tests/unit/test_m24_coordinator_route.py`、`tests/integration/test_m24_coordinator_analysis.py`、`tests/integration/test_m24_evidence_live.py`、`tests/integration/test_m24_domain_agents_live.py`、`tests/integration/test_m24_joint_live.py`、`tests/integration/test_m24_replan_live.py`、`tests/integration/test_m24_live_flows.py` |
| INC-M24-02 | M24 | 输出守卫、A08 审校、结构化决策卡与降级 | 数字/实体/引用/写声明/决策卡/人工确认硬校验、A08 REVISE 至多一次修订、硬失败优先、超时/429/非法 JSON/空输出/守卫失败降级、无假 interpretation | `tests/unit/test_m24_output_guard.py`、`tests/integration/test_m24_review_live.py`、`tests/integration/test_m24_degradation.py`、`tests/integration/test_m24_selection_live.py`、`tests/integration/test_m24_competitor_live.py`、`tests/integration/test_m24_knowledge_and_generic_live.py`、`tests/integration/test_m24_failure_injection.py` |
| INC-M24-03 | M24 | 独立 12 条真实 live 评测 | 12/12 PASS、veto=0、47 次调用、238,344 tokens、31 张业务表零变化、脱敏与 `--verify` 重算通过 | `tests/unit/test_m24_live_eval.py`、`evals/reports/m24_live_multiagent_v1.json`、`evals/reports/m24_live_multiagent_v1.md` |
| INC-M24-04 | M24 | 页内 Agent 解读、模式/降级标识与调用明细 | 页内抽屉不跳转、规则/模型/降级徽标、选品逐候选与竞品逐 SKU 决策卡、调用明细可折叠、1440px/390px 无溢出 | `web/e2e/workflows.spec.ts`、`web/src/interpretation.test.ts`、`web/src/presentation.test.ts` |
| INC-M24-05 | M24 | 提示注入与只读结构边界 | 注入用例不绕过编排、写声明/编造引用/SKU/数字被守卫拦截、零业务写入、无新迁移版本/写动作/权限码 | `tests/security/test_m24_prompt_injection.py`、`tests/integration/test_m24_failure_injection.py`、`evals/reports/m24_live_multiagent_v1.json` |

## 4. 复核命令

```powershell
# 1) 验收矩阵（含本增量映射、M24 报告数字核对）
D:\python3.13\python.exe scripts/check_acceptance.py

# 2) 文档口径一致性
D:\python3.13\python.exe scripts/check_docs_consistency.py

# 3) M24 真实 live 报告重算门禁（不联网、只校验既有报告）
D:\python3.13\python.exe -m evals.uat.m24_live_multiagent --verify evals/reports/m24_live_multiagent_v1.json

# 4) 全量门禁（8 步；运行前注意本机 dev 演示库快照与 canonical 计数测试的隔离）
pwsh -NoProfile -File scripts/verify_all.ps1

# 5) 前端
pnpm --dir web verify
$env:PLAYWRIGHT_CHANNEL = "chrome"; pnpm --dir web test:e2e
```

> 复跑第 4 步前，若本机 dev 库保存着演示快照，请先备份并在门禁后恢复，避免 canonical 计数测试误报；不要为了跑门禁删除用户演示数据。

## 5. 与 M9 冻结矩阵的关系

- M9 矩阵仍是 UAT-36 / HUB-44 的唯一冻结来源，`acceptance/evidence/` 目录规则不变（只允许 `.gitkeep` 与已 PASSED 的 UAT JSON）。
- 本增量映射不写入 `acceptance/evidence/`、不改 `uat_mapping.json` / `hub_mapping.json` / `m9_acceptance.md`。
- 机器可读校验在 `scripts/check_acceptance.py` 中实现；文档与数字口径校验在 `scripts/check_docs_consistency.py` 中实现。
