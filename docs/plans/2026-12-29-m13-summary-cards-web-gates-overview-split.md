# M13 · 健康页结论卡、前端最小质量门禁、Overview 查询优化与大文件拆分

> 基线：M12 工作区改动（未提交；上一轮已验证 19 passed、前端构建通过）。
> 目标：补齐上一轮清单中未完成的四项：① 数据健康页顶部结论卡；② 最小 lint/typecheck/Vitest 本地门禁；③ Overview 连接复用与分页；④ 大文件低风险拆分。
> 非目标：不改业务规则、权限、数据范围、审批/执行语义、评测报告数字与既有 API 必填字段；不新增迁移；不接真实外部系统。

## Task M13-T1 健康页顶部结论卡

行为合同：
1. `QualityPage` 在页面顶部展示 4 张结论卡：质量门禁（正常/存在阻断 + 阻断项待处理/已隔离计数）、已登记数据域（`已登记 / 总数据域`，仅 `expected_count > 0` 计入）、最新快照（版本、状态中文、数据截止时间；无快照显示“无”）、最近导入任务（任务总数、最近任务状态中文）。
2. 顶部卡片数值全部来自 `/api/v1/quality/health` 真实字段；缺失快照不显示版本 0，覆盖率缺失不伪报 100%。
3. 移除底部重复的三张 Statistic 统计卡，保留底部只读数据源说明；响应式沿用 `.kpi-grid.evaluation-summary-grid` 与 `.summary-card`。

## Task M13-T2 前端最小 lint / typecheck / Vitest 门禁

- `web/package.json` 增加 `lint`（ESLint 10 flat config + typescript-eslint + react-hooks）、`typecheck`（`tsc -b`）、`test`（`vitest run`）、`verify`（lint + typecheck + test + build）。
- 新增 `web/src/presentation.test.ts` 覆盖展示 helper（金额、状态中文、角色/跳过原因、质量摘要计算）。
- 新增 `scripts/verify_web.ps1` 本地质量门禁脚本；不引入 GitHub Actions（仓库无 remote）。

## Task M13-T3 Overview 连接复用与分页（TDD）

行为合同：
1. `WorkbenchService.snapshot()` 通过同一控制面连接执行 sessions/trajectory/approvals/receipts/verifications 五个读查询（连接数从 5 降为 1），返回结构既有键保持不变。
2. `sessions`/`trajectory`/`approvals`/`receipts`/`verifications` 支持 `offset`（默认 0）与 `limit`；`snapshot` 支持 `offset` 并保持 `limit` 语义。
3. `/api/v1/workbench/overview` 新增 `pagination` 元数据（各列表 `limit/offset/count/total/has_more`），原顶层字段与范围过滤不变；`/sessions`、`/approvals`、`/receipts`、`/verifications` 响应新增 `total/limit/offset/has_more`，保留 `items/count`；`limit` 范围校验保持，新增 `offset >= 0` 校验。
4. 越权/跨租户/跨环境路径仍拒绝；分页不能泄漏范围外记录。

证明方式：
- 新增/扩展测试先证明旧连接次数 >1（通过可计数的连接工厂或 spy），后验证 snapshot 仅建立 1 次连接；验证分页与范围过滤、非法 offset 400。
- 回归 `tests/contract/test_m7_api_contract.py`、`tests/security/test_m7_api_scope.py`、`tests/contract/test_m7_workbench_contract.py`、`tests/contract/test_m10_actions_ux.py`。

## Task M13-T4 大文件拆分

- `app/agents/engine.py`：拆出纯数据模型与硬检查/评审合并函数到 `app/agents/contracts.py`，`engine.py` 保留原导入名（re-export），不改变 `AnalysisEngine` 运行逻辑。
- `app/execution/service.py`：拆出纯常量与结果辅助（`WRITE_ACTIONS`、`ACTION_KIND`、`TRANSIENT_CODES`、`_payment_error`、`_effective_payload` 等）到 `app/execution/contracts.py`，`service.py` 保留外部导入名，不改变执行/审批/UNKNOWN 语义。
- 验证：相关单测、M4 执行闭环集成、M7 e2e、M10 契约与安全测试全通过。

## Task M13-T5 回归与交付

- 前端：`pwsh -NoProfile -File scripts/verify_web.ps1`（lint/typecheck/test/build）通过；5174 浏览器走查健康页顶部卡片与窄屏布局。
- 后端：M13 新测试 + M4/M7/M10 相关测试；必要时运行 `verify_all.ps1` 的替代范围回归（全量门禁会重置 seed，按影响范围执行并说明）。
- 文档：`check_docs_consistency.py`、`check_acceptance.py` 通过；更新本计划实施结果；不主动 commit。

## 实施结果（2026-12-29）

- M13-T1：`presentation.ts` 新增 `qualitySummary()`；`QualityPage.tsx` 顶部 4 张结论卡展示质量门禁、已登记数据域（0/7 为当前环境真实值，不伪造）、最新快照（v1/就绪/数据截止）与最近导入任务（0），底部重复统计卡已移除。5174 浏览器走查通过。
- M13-T2：安装 ESLint 10 + typescript-eslint 8 + react-hooks 7 + Vitest 2.1.9（与 Vite 5 兼容）；新增 `web/eslint.config.js`、`presentation.test.ts`（3 passed）与 `scripts/verify_web.ps1`。`verify_web.ps1` 全通过：lint 0 error、tsc -b 通过、3 tests passed、build 成功（入口 499.84 KB / gzip 162.38 KB）。
- M13-T3：`WorkbenchService.snapshot()` 单连接执行 5 组查询，列表新增稳定 tie-breaker 与 offset 分页；overview 返回 `pagination`，列表端点返回 `total/limit/offset/has_more`；新增 `test_m13_workbench_pagination.py`，与 M7/M10 相关测试共 8 passed。前端 `types.ts`/`client.ts` 补充分页类型与 offset 参数（兼容旧调用）。
- M13-T4：`app/agents/engine.py` 拆出 `app/agents/contracts.py`（engine 1401 行）；`app/execution/service.py` 拆出 `contracts.py` 与 `lifecycle.py`（verify_change/review_execution/recover_on_startup/reconcile，service 缩减至 767 行），保留 `ExecutionService` 方法与既有导入名。回归：`test_m4_execution_units`、`test_m3_hard_checks`、`test_m4_execution_loop`、`test_m7_analysis_to_execution`、`test_m10_actions_ux`、`test_m3_analysis_chain`、`test_m6_joint_analysis` 共 31 passed；M12 worker/observability 8 passed。
- M13-T5：文档一致性 `DOCS CONSISTENCY OK`、验收矩阵 `ACCEPTANCE MATRIX OK`；未提交 git。全量 `verify_all.ps1` 未运行（会重置 seed）。运行中 8030 后端需重启后加载 M12/M13 后端改动。