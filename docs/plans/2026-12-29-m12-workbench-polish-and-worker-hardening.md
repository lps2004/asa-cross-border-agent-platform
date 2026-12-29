# M12 · 前端可读性与后端运行时工程化优化计划

> 基线：`dd83680`（M11 完成后工作区干净，`413 passed`）。
> 目标：不新增数据库迁移、不新增权限码、不新增业务能力、不接真实外部系统；只做求职演示与工程化收益最高的前后端优化。
> 验证口径：定向 pytest + 前端 `pnpm build` + 内置浏览器生产构建走查（桌面/窄屏）+ 最终按影响范围回归。

## Task M12-T1 计划与行为合同

- 范围：前端全站业务可读化、AppShell 响应式、驾驶舱可访问性与刷新状态、数据健康统计修复、评测看板结论层；后端 Worker 有界并发与生命周期清理、版本来源、请求结构化日志、`/ready` 依赖明细。
- 非目标：不重构 `engine.py` / `execution/service.py` 大文件；不改审批/回执/执行语义；不改评测报告数字与口径；不做真实 live 模型调用；不改既有 API 路径与字段含义。

## Task M12-T2 前端全站业务可读化与布局视觉优化

行为合同：
1. `DashboardPage`：KPI 卡片可通过键盘 Tab 聚焦并用 Enter 进入对应页面；点击“刷新全部”时按钮 loading 覆盖五个查询请求，全部结束后恢复可操作；待审批表、最近分析、评测摘要、数据健康摘要使用中文业务标签与格式化金额（如 `¥1,340.00`），不显示 `金额(分)`、`action/risk_tier` 原始值与 `scripted/rule` 原始评价口径。
2. `AppShell`：浏览器宽度低于 `lg` 断点时侧栏折叠为 64px 且只显示品牌圆点，不出现品牌文字溢出；Header 保持单行，在窄屏隐藏探测时间、身份元信息与角色标签，保留 API 状态、头像/用户名与“切换身份”按钮。
3. `QualityPage`：底部统计卡为响应式；第二张卡展示“有效数据域”与真实分母而非 `N / N`；阻断项/导入任务状态、严重度、问题类型与数据域以中文展示（未知值回退原值）；原始明细 JSON 折叠在“查看明细”中，不默认铺开。
4. `EvaluationsPage`：顶部提供 4 个结论型摘要卡（执行规则、执行脚本、分析面真实通过、M7 JOINT）；报告状态、硬门槛、子类型以中文标签展示并保留原始值可追溯；硬门槛与按子类型明细可折叠查看；`live BLOCKED` 仍如实展示，不伪报任何评测数字。
5. `AlertsPage` / `AnalysisPage`：状态、场景、模式、预警/效果观察筛选项使用中文业务文案；效果观察 JSON 明细折叠展示；观察状态口径与确认弹窗/动作不变。
6. 所有页面查询 key 统一带当前身份（tenant/env/user）维度，保留现有登出清缓存行为，避免未来同页切身份出现缓存串用。

## Task M12-T3 后端 Worker 有界生命周期与可观测性优化

行为合同：
1. `AnalysisWorker` 使用有界线程池执行后台分析（默认并发 4，可用 `ASA_ANALYSIS_WORKERS` 配置，最小 1）；并发提交超过上限时排队而非无限新建线程；任务完成或抛错后从活跃映射清理，`pending_count` 回到 0；`shutdown()` 后应用关闭时可释放线程池；`start_background=False` 的同步测试路径不变。
2. FastAPI `create_app` 版本从 `pyproject.toml` 读取（回退 `0.3.0`），替换过期硬编码 `0.3-m7`；应用 lifespan 关闭时调用 worker `shutdown(wait=False)`。
3. HTTP 中间件保留 `X-Trace-Id` 响应头，并输出一条结构化访问日志：`trace_id`、method、path、status、latency_ms；未处理异常记录 error 日志后继续抛出，不改变现有错误 envelope。
4. `/ready` 保留现有字段 `status/database/reports/model_mode`，新增 `checks` 字段（`intel`、`control`、`analysis_reports` 均为 `ok`）；数据库不可用时仍返回原 503 envelope，不伪装就绪。

证明方式：
- 新增 `tests/unit/test_m12_worker_lifecycle.py`：并发上限、排队完成、完成后清理、异常清理、shutdown 行为，先失败后通过。
- 新增 `tests/contract/test_m12_observability.py`：版本来源、Trace/访问日志字段、`/ready` checks 字段与失败路径兼容。
- 前端无现成单测框架：以 `pnpm build` + 内置浏览器 5174 生产构建走查区分旧/新行为，记录观察结果。

## Task M12-T4 回归验证、浏览器走查与交付

- 定向测试：M7 API 契约、Worker 恢复、M10 读模型/UX、M12 新增测试。
- 前端：`pnpm build` 通过，检查首屏包体无明显回退。
- 浏览器：5174 生产构建走查驾驶舱、数据健康、评测看板、预警与方案、经营问答，另验证窄屏布局。
- 收尾：记录实际结果；本轮不主动 commit（如用户要求再提交）。

## 实施结果（2026-12-29）

- 后端（M12-T3）：`AnalysisWorker` 改为 `ThreadPoolExecutor` 有界并发（默认 4，`ASA_ANALYSIS_WORKERS` 可配置，最小 1），Future 完成后清理活跃映射，`pending_count` 可观测，`shutdown()` 拒绝新任务；`main.py` 从 `pyproject.toml` 读取版本、lifespan 关闭 worker、记录含 `trace_id/method/path/status/latency_ms` 的访问日志，`/ready` 新增 `checks`（`intel/control/analysis_reports`）并保留原字段与 503 行为。
- 后端测试：新增 `tests/unit/test_m12_worker_lifecycle.py`（5 项）与 `tests/contract/test_m12_observability.py`（3 项），先失败后 8 passed；连同 M7 API 契约、M7 分析 API/Worker 恢复/范围隔离、M10 展示与 UX 测试共 `19 passed`。
- 前端（M12-T2）：全站业务标签中文化（`presentation.ts` helper）、AppShell 受控折叠与窄屏 Header、驾驶舱 KPI 键盘可达与刷新全部 loading、数据健康“已登记数据域 0 / 7”真实分母与 JSON 折叠、评测看板 4 张结论型摘要卡、预警/效果观察/分析详情中文状态与折叠明细；修复 `READY` 未映射与 M7 摘要 footer 动态显示 `规则 10/10 · 脚本 10/10`。
- 前端构建：`pnpm build` 成功；入口 `index-Buuz9QwU.js 499.86 KB (gzip 162.38 KB)`，路由懒加载分包，无 >500KB 警告。
- 浏览器走查（5174 生产构建，829×885 窄屏；U-1005 与切至 U-2001 复核分析详情）：评测看板、驾驶舱、数据健康、预警与方案（含效果观察 Tab/JSON 折叠）、经营问答列表与已完成分析详情均正常渲染，状态/金额/风险/角色/跳过原因中文化正确；Header 单行无溢出，侧栏折叠仅留品牌圆点；未进行真实写操作/审批提交。
- 未执行项：全量 `verify_all.ps1`（会重置 seed，本轮按影响范围回归）；未提交 git。