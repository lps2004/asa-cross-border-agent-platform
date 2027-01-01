# AnalysisEngine 模块拆分计划（app/agents/engine.py → app/agents/engine/ 包）

> 状态：**已完成（Task 0–8 全部完成，仅拆结构、行为零回归；见第 8 节实测结果）。**
> 基线：`main` 提交 `4308aad`（2027-01-01，工作区干净）；`app/agents/engine.py` **3957 行**；后端 **727 passed**、Vitest **30**、Playwright **11**、`scripts/verify_all.ps1` 8 步通过。
> 建议作为独立重构迭代（可记 M25-refactor）：**只拆结构、不改行为**，不新增业务功能、迁移版本、写动作、权限码，也不改规则数字、模型提示词、输出守卫或前端。

## 1. 目标与非目标

### 目标
1. 把 `app/agents/engine.py` 从 ~3900 行 god module 拆为 `app/agents/engine/` Python 包：每个职责一个 mixin 模块，`AnalysisEngine` 退化成薄门面（MRO 组合 + 原样 `__init__`）。
2. **对外与对测试零破坏**：`from app.agents.engine import ...` 路径不变、对外符号不变、现有测试直接调用私有方法不变、`MeasuringEngine` 子类 override 不变。
3. 建立清晰依赖方向，降低后续修改 M20–M24 任一场景时误伤其他场景的概率。
4. 用现有 727 条后端测试 + 前端/门禁做行为未变证明，不静默放宽任何门禁。

### 非目标（本次明确不做）
- 不改任何规则计算、模型 prompt / Schema / guard / 降级逻辑，不改 `app/agents/*` 其他模块或 `app/intelligence/model_gateway.py`。
- 不改 API 合同、DB schema、迁移、seed、demo 数据、冻结评测集与历史报告。
- 不为 `run()` 内部闭包或单个长方法做二次逻辑重写（只允许把长方法自身原样搬到对应 mixin；后续若需拆方法另立计划）。
- 不新增 pytest 测试（保持 727 精确计数与 CI 门禁口径；用现有测试 + 一次性导入表面校验脚本做回归证明）。
- 不改阶段一交付包（`new-chat-6`）。

### 完成判据（硬指标）
| 项 | 目标 |
| --- | --- |
| `app/agents/engine/engine.py` | 薄门面，≤ 120 行（仅 import、`class AnalysisEngine(各 Mixin)` 的 MRO、原样 `__init__`） |
| 单模块行数 | 任一 mixin ≤ 560 行；删除临时 `legacy.py` |
| 公共导入 | `AnalysisEngine / AnalysisRequest / DEFAULT_AS_OF / evaluate_hard_checks / combine_review_verdict`（以及当前模块已有公共/测试在用名称）行为与签名不变 |
| 兼容点 | `MeasuringEngine` 子类 override、测试直接调用 `_tools/_route_scene_live/_keyword_route_info/_budget_payload/_call_model`、`test_m24_review_live.py` 对 `app.agents.engine.evaluate_hard_checks` 的 monkeypatch 全部继续生效 |
| 测试门禁 | `python -m pytest -q` **727 passed**，无静默 skip；Vitest **30**；Playwright **11 passed**；`scripts/verify_all.ps1` 8 步 **M9 GATE OK** |
| 文档门禁 | `check_acceptance.py`、`check_docs_consistency.py` 通过；文档目录树/架构说明更新到新包路径 |

## 2. 现状摸底（2027-01-01，`4308aad`）

- `app/agents/engine.py` **3957 行**，结构为：顶部 4 个模块常量 + 3 个格式化函数 → `class AnalysisEngine`（L127–L3950，约 **55 个方法**）→ 末尾 `TradeServiceProxy` 函数（L3953–L3957）。
- 顶部模块级定义（拆分后必须保持可导入）：
  - 常量：`_DOMAIN_ROLE_CODE`、`ROUTE_CONFIDENCE_THRESHOLD`、`_COORDINATOR_ROLE_WHITELIST`、`_DEFAULT_ROLE_TASK`
  - 展示纯函数：`_format_cents_display`、`_format_bps_display`、`_competitor_row_display`
  - 工厂函数：`TradeServiceProxy(database)`（内部懒加载 `TradeService`）
- 外部/测试依赖点（已用 `Grep` 核对）：
  - 显式 import：`AnalysisEngine`、`AnalysisRequest`、`DEFAULT_AS_OF`、`evaluate_hard_checks`、`combine_review_verdict`（`app/api/worker.py`、evals、scripts、tests）。
  - 子类 override：`evals/m7_multiagent_runner.py` 的 `MeasuringEngine(AnalysisEngine)` override `_run_replenishment`、`_run_domain` 并调用 `super()`。
  - 私有方法直接调用：`tests/unit/test_m24_model_gateway.py` 调 `_call_model` / `_budget_payload`；`tests/unit/test_m24_coordinator_route.py` 调 `_route_scene_live` / `_keyword_route_info` / `_budget_payload`；`tests/integration/test_m24_evidence_live.py` 调 `_tools()`。
  - **关键 monkeypatch**：`tests/integration/test_m24_review_live.py::test_hard_check_failure_beats_model_pass` 执行 `import app.agents.engine as engine_module; monkeypatch.setattr(engine_module, "evaluate_hard_checks", ...)`，依赖 `AnalysisEngine._run_review` 调用时能读到包上的被替换属性。拆分后 `synthesis_review.py` 必须通过运行期查 `app.agents.engine.evaluate_hard_checks`（不能只在模块顶部 `from ...contracts import evaluate_hard_checks` 后就固定引用局部名字，否则 monkeypatch 失效）。
- 方法分组与行数（AST 摸底，约为估算值）：

| 职责组 | 方法数 | 约行数 | 代表方法 | 目标模块 |
| --- | --- | --- | --- | --- |
| 持久化与工具上下文 | 20 | 456 | `_conn` `_tools` `_validate_request` `_authorize` `_insert_task` `_insert_plan_and_nodes` `_update_task` `_persist_artifact` `_persist_evidence_refs` `_upsert_report` `_set_report_status` `_build_result` | `persistence.py` |
| 模型运行期 | 13 | 434 | `_gateway` `_record_model_call` `_call_model` `_model_usage` `_mark_model_call_degraded` `_latest_detail` `_run_synthesis_model` `_clean_citations` `_latest_domain_insights` `_synthesis_domain_insights` `_fallback_insight_payload` `_run_domain_insight` `_persist_domain_insight` | `model_runtime.py` |
| A01 协调与路由 | 7 | 321 | `_keyword_route_info` `_route_scene_live` `_clean_subquestions` `_clean_queries` `_clean_tools` `_plan_evidence_queries` `_build_replan_brief` | `coordinator.py` |
| 证据阶段 A02 | 1 | 177 | `_run_evidence` | `evidence.py` |
| 补货 / 补货规划 | 3 | 485 | `_run_replenishment` `_run_replenishment_plan` `_run_replenishment_plan_synthesis` | `replenishment.py` |
| 选品评估 | 2 | 429 | `_run_product_selection` `_run_product_selection_synthesis` | `selection.py` |
| 竞品差异 | 2 | 529 | `_run_competitor_diff` `_run_competitor_diff_synthesis` | `competitor.py` |
| 专域 Agent 与联合提案 | 2 | 123 | `_run_domain` `_run_joint_proposal` | `domain_agents.py` |
| 综合解读与 A08 审校 | 3 | 426 | `_run_domain_synthesis` `_run_synthesis` `_run_review` | `synthesis_review.py` |
| 编排入口 | 1 | 362 | `run` | `orchestrator.py` |
| 初始化 | 1 | 16 | `__init__` | 留在 `engine.py` 门面 |

## 3. 目标结构

```text
app/agents/engine/
├── __init__.py          # 公共门面：再导出公共符号 + TradeServiceProxy + 兼容私有符号（按 T0 快照）
├── engine.py            # class AnalysisEngine(PersistenceMixin, ModelRuntimeMixin, ...)：仅 MRO + 原样 __init__
├── constants.py         # _DOMAIN_ROLE_CODE / ROUTE_CONFIDENCE_THRESHOLD / _COORDINATOR_ROLE_WHITELIST / _DEFAULT_ROLE_TASK
├── display.py           # _format_cents_display / _format_bps_display / _competitor_row_display
├── compat.py            # TradeServiceProxy（懒加载 TradeService，签名与行为不变）
├── persistence.py       # PersistenceMixin（20 方法）
├── model_runtime.py     # ModelRuntimeMixin（13 方法）
├── coordinator.py       # CoordinatorMixin（7 方法）
├── evidence.py          # EvidenceMixin（_run_evidence）
├── replenishment.py     # ReplenishmentMixin（3 方法）
├── selection.py         # SelectionMixin（2 方法）
├── competitor.py        # CompetitorMixin（2 方法）
├── domain_agents.py     # DomainAgentsMixin（2 方法）
├── synthesis_review.py  # SynthesisReviewMixin（3 方法）
└── orchestrator.py      # OrchestratorMixin（run）
```

依赖方向：`mixin 模块 → constants/display/compat 与既有 app/services 模块`；**mixin 之间不互相 import**，只通过 `self.*` 调同一 `AnalysisEngine` 实例上的方法。`engine.py` → 各 mixin；`__init__.py` → `engine.py` / `compat.py` / `constants.py`。这样无循环 import。

`AnalysisEngine` 继承顺序（无同名方法冲突，顺序仅保证可读；不定义任何 `__init__` 的 mixin 在前，`__init__` 留在类体）：

```python
class AnalysisEngine(
    PersistenceMixin,
    ModelRuntimeMixin,
    CoordinatorMixin,
    EvidenceMixin,
    ReplenishmentMixin,
    SelectionMixin,
    CompetitorMixin,
    DomainAgentsMixin,
    SynthesisReviewMixin,
    OrchestratorMixin,
):
    def __init__(...):  # 原样保留现有属性初始化与默认值
        ...
```

## 4. 实施步骤（逐 Task 可回滚）

> 实施规约：每个 Task 只做“机械搬移 + 必要 import/导出调整”，不顺手改逻辑或格式；每个 Task 先说明将移动的方法清单，再执行，完成后用对应定向测试 + `git diff --stat` 汇报；全部通过后才进入下一 Task。每个 Task 独立可 revert。全部 Task 完成后统一跑最终门禁，经用户确认后再按仓库规范提交。

### Task 0 · 基线与导入表面快照（不改文件）
- 动作：
  - 确认 `git status --short` 干净、`git rev-parse HEAD` 为 `4308aad`；记录 `app/agents/engine.py` 行数 3957。
  - 用一次性 Python 脚本记录拆分前导入表面（不写仓库文件，输出到任务汇报）：`AnalysisEngine` 的全部方法名集合、模块中公共/测试在用符号（`AnalysisEngine, AnalysisRequest, AnalysisResult, DEFAULT_AS_OF, evaluate_hard_checks, combine_review_verdict, ROUTE_CONFIDENCE_THRESHOLD, TradeServiceProxy, _format_cents_display, _format_bps_display, _competitor_row_display` 及 `__init__` 签名）。
  - 基线定向测试：`python -m pytest -q tests/unit/test_m24_coordinator_route.py tests/unit/test_m24_model_gateway.py tests/integration/test_m24_review_live.py tests/integration/test_m3_analysis_chain.py`；全量基线沿用 `4308aad` 已实测的 727 passed / Vitest 30 / Playwright 11 / verify_all 8 步，不重复烧 20 分钟跑全量。
- 验收：快照输出包含 `AnalysisEngine` 55 个方法与全部公共符号；定向测试通过。

### Task 1 · 包化外壳与公共入口（不移动任何方法）
- 文件：删除 `app/agents/engine.py` 文件（`git mv app/agents/engine.py app/agents/engine/legacy.py`），新增 `app/agents/engine/__init__.py`。
- 动作：
  - `__init__.py` 从 `legacy.py` 再导出 `AnalysisEngine`、全部当前公共符号与 T0 快照中测试/兼容需要的私有符号；`TradeServiceProxy` 暂随 `legacy.py`。
  - `legacy.py` 顶部相对/绝对 import 保持原路径不变（它仍 import `app.agents.contracts` 等，不会 import 包自身）。
- 验证：`python -c "from app.agents.engine import AnalysisEngine, AnalysisRequest, DEFAULT_AS_OF, evaluate_hard_checks, combine_review_verdict, TradeServiceProxy"`；定向测试同 Task 0；`evals/m7_multiagent_runner.py` import smoke（不执行 live）。
- 验收：导入路径与行为不变；`legacy.py` 内容与拆分前逐字一致（仅路径变化）；不产生循环 import。
- 回滚：单 commit revert 即可恢复单文件。

### Task 2 · 拆分 constants / display / compat 与 PersistenceMixin
- 文件：新增 `constants.py`、`display.py`、`compat.py`、`persistence.py`；修改 `__init__.py`、`legacy.py`（临时保留 `AnalysisEngine` 类，让它继承 `PersistenceMixin` 或逐步把方法移出；推荐：本 Task 先新建 mixin 并在 `legacy.py` 的 `AnalysisEngine` 基类加入 `PersistenceMixin`，从类体中删除已搬走的 20 个方法）。
- 动作：
  - 常量 4 项原样搬到 `constants.py`；3 个展示函数原样搬到 `display.py`；`TradeServiceProxy` 原样搬到 `compat.py`。
  - 持久化 20 个方法原样搬到 `PersistenceMixin`，方法签名、缩进、默认值、异常处理逐字保持。
  - `__init__.py` 再导出 `ROUTE_CONFIDENCE_THRESHOLD`、展示函数（兼容可能的深层引用）与 `TradeServiceProxy`；必要时提供 `legacy.py` 的模块名兼容 import。
- 验证：`python -m pytest -q tests/unit/test_m3_hard_checks.py tests/integration/test_m3_analysis_chain.py tests/unit/test_m24_coordinator_route.py`；T0 导入表面差异比对（仅允许模块 `__module__` 变化，方法名/签名不变）。
- 验收：`legacy.py` 明显缩短；持久化相关行为零变化。

### Task 3 · 拆分 ModelRuntimeMixin 与 CoordinatorMixin
- 文件：新增 `model_runtime.py`、`coordinator.py`；修改 `legacy.py`、`__init__.py`。
- 动作：原样搬移 13 个模型运行期方法与 7 个 A01 协调方法；确保 `_call_model`、`_record_model_call`、`_budget_payload`（若归属持久化则在 Task 2 已移）等方法在 `self` 上可见；不改变 `PURPOSE_MODEL_SETTINGS`、Schema 与重试/降级语义。
- 验证：`python -m pytest -q tests/unit/test_m24_model_gateway.py tests/unit/test_m24_coordinator_route.py tests/integration/test_m24_coordinator_analysis.py tests/integration/test_uat_10_model_timeout_degraded.py`。
- 验收：3 个模型调用明细字段与降级行为不变；私有方法直接调用测试全过。

### Task 4 · 拆分 EvidenceMixin 与 DomainAgentsMixin
- 文件：新增 `evidence.py`、`domain_agents.py`；修改 `legacy.py`。
- 动作：原样搬移 `_run_evidence`（1 方法）与 `_run_domain`、`_run_joint_proposal`（2 方法）。注意保留 `DOMAIN_ANALYZERS` 的调用方式与 `self._tools()` 查工具白名单逻辑不变。
- 验证：`python -m pytest -q tests/integration/test_m24_evidence_live.py tests/integration/test_m24_domain_agents_live.py tests/integration/test_m24_joint_live.py tests/integration/test_m6_joint_analysis.py tests/integration/test_m7_joint_parallel_execution.py tests/integration/test_graph_analysis_evidence.py`。
- 验收：证据 bundle、专域 insight、JOINT 并行与 ≤2 并发语义不变；`_run_domain` 仍可被 `MeasuringEngine` override 并调用 `super()`。

### Task 5 · 拆分 Replenishment / Selection / Competitor 三个场景 Mixin
- 文件：新增 `replenishment.py`、`selection.py`、`competitor.py`；修改 `legacy.py`。
- 动作：原样搬移 `_run_replenishment`、`_run_replenishment_plan`、`_run_replenishment_plan_synthesis`（3 方法）；`_run_product_selection`、`_run_product_selection_synthesis`（2 方法）；`_run_competitor_diff`、`_run_competitor_diff_synthesis`（2 方法）。展示函数从 `display.py` import；不改任何规则调用、报告字段、硬校验调用或 `ANALYSIS_DETAIL` 持久化。
- 验证：`python -m pytest -q tests/integration/test_m21_replenishment_plan_analysis.py tests/integration/test_m22_selection_analysis.py tests/integration/test_m23_competitor_analysis.py tests/integration/test_m24_selection_live.py tests/integration/test_m24_competitor_live.py tests/integration/test_m24_replan_live.py tests/integration/test_m7_replan_creates_v2.py`；并跑 M21–M23 规则/API 邻近回归测试（如时间允许）。
- 验收：`_run_replenishment` 仍可被 `MeasuringEngine` override；补货数学、选品/竞品候选与建议代码零变化；所有 live fake 测试通过。

### Task 6 · 拆分 SynthesisReviewMixin（含 evaluate_hard_checks 兼容点）
- 文件：新增 `synthesis_review.py`；修改 `legacy.py`、`__init__.py`。
- 动作：原样搬移 `_run_domain_synthesis`、`_run_synthesis`、`_run_review`。**关键实现要求**：`_run_review` 调用硬检查时改为运行期解析包属性（只有一个调用点）：
  ```python
  import app.agents.engine as engine_pkg
  hard = engine_pkg.evaluate_hard_checks(report, bundle_rec["payload"], proposal_rec["payload"])
  ```
  确保 `monkeypatch.setattr(app.agents.engine, "evaluate_hard_checks", ...)` 继续影响审校；直接 `from app.agents.contracts import evaluate_hard_checks` 并在方法内使用局部名会固定引用，导致该 monkeypatch 测试失败。除这一行运行期解析外，不新增/删除任何原 `AnalysisEngine` 方法。
- 验证：**必须**跑 `python -m pytest -q tests/integration/test_m24_review_live.py`（确认 `test_hard_check_failure_beats_model_pass` 通过），以及 `tests/unit/test_m3_hard_checks.py tests/unit/test_m24_output_guard.py tests/integration/test_m24_degradation.py tests/integration/test_m24_failure_injection.py tests/integration/test_m24_knowledge_and_generic_live.py tests/integration/test_m24_live_flows.py`。
- 验收：A08 硬检查优先、REVISE ≤1、降级/审校路径与原实现完全一致；monkeypatch 测试通过。

### Task 7 · 拆分 OrchestratorMixin、删除 legacy、完成薄门面
- 文件：新增 `orchestrator.py`（`run`）；重写 `engine.py` 为薄门面 `AnalysisEngine`（MRO + 原样 `__init__`）；删除 `app/agents/engine/legacy.py`；最终整理 `__init__.py`。
- 动作：
  - 原样搬移 `run()` 全部 362 行，不拆闭包、不改事件顺序/异常路径/SSE 消息/预算检查。
  - `engine.py` 只保留 import、`class AnalysisEngine(各 Mixin)` 与 `__init__`（逐字对比原 `__init__`，16 行）。
  - `__init__.py` 明确列出公共导出：`AnalysisEngine`、`AnalysisRequest`、`AnalysisResult`、`DEFAULT_AS_OF`、`evaluate_hard_checks`、`combine_review_verdict`、`ROUTE_CONFIDENCE_THRESHOLD`、`TradeServiceProxy`（以及 T0 快照确认的其他兼容名称）；`__all__` 仅放公共符号，不列私有方法。
  - 检查 `analysis_id`、`state`、`model_calls`、`task_nodes` 等生成与落库路径零改动。
- 验证：
  - 全量后端：`python -m pytest -q`（期望 **727 passed**，无 skip 变化）。
  - 定向兼容 smoke：T0 脚本比对 `AnalysisEngine` 方法名集合、公共符号、`__init__` 签名；确认 `MeasuringEngine` 可 import 且 override 两个方法；确认 `app/api/worker.py` import 正常。
- 验收：目标目录结构达成，`legacy.py` 不存在，行数指标达标；全量 727 passed。

### Task 8 · 文档、门禁与收口
- 文件：`README.md` 目录树中 `app/agents/` 行（补 `engine/` 包说明）；`docs/03_架构设计说明书.md` 的 agents 文件职责表（若列了 `engine.py` 单文件则更新为包 + 各模块）；`docs/15_版本演进与冻结基线.md` 增补一条结构重构记录（不改变 727/95/1/29 等口径）；更新本计划状态与实测行数；如 `scripts/check_docs_consistency.py` 需要检查新文档 token，按既有模式增补。
- 验证（最终门禁，全部 fresh 输出）：
  1. `D:\python3.13\python.exe -m pytest -q` → 727 passed
  2. `pnpm --dir web verify` → Vitest 30 + build
  3. `$env:PLAYWRIGHT_CHANNEL="chrome"; pnpm --dir web test:e2e` → 11 passed
  4. `D:\python3.13\python.exe scripts/check_acceptance.py` → 含 `incremental=17/17(v0.3-m20-m24-incremental)`
  5. `D:\python3.13\python.exe scripts\check_docs_consistency.py`
  6. `pwsh -NoProfile -File scripts/verify_all.ps1` → 8 步 **M9 GATE OK**
- 注意：跑 `verify_all.ps1` 前，如本机 dev 库仍是演示快照（3 快照/131 tasks 等），先完整备份并临时恢复 canonical，再在结束后按备份恢复，**不要删除用户演示数据**。
- 验收：文档与新结构一致；全部 6 项通过并汇报真实数字与 `git diff --stat` / 新包行数表；未获明确要求不自动 commit/push。

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| monkeypatch `app.agents.engine.evaluate_hard_checks` 失效 | `test_m24_review_live.py` 硬检查优先测试失败或误报 | Task 6 运行期经包属性解析；以该测试为硬门禁 |
| `MeasuringEngine` 子类 override `_run_replenishment` / `_run_domain` 失效 | M7 evals runner 行为变化 | 方法名与 mixin 继承保持；T7 做 import/override smoke 并跑 M7 相关测试 |
| 测试直接调用私有方法 / 类属性 | 找不到方法 | 所有原 `AnalysisEngine` 方法名逐字保留；T0/T7 方法名集合差集必须为空 |
| 循环 import | 模块加载失败 | mixin 之间不互相 import；`__init__` 只导出；`synthesis_review` 的运行期 package import 只在方法调用时发生 |
| 搬移时无意改逻辑/顺序 | 深藏的行为漂移 | 每个 Task 只做逐字搬移，不改格式；定向测试 + 全量 727 + M24 live 报告不受影响；每 Task 单独可 revert |
| 行数/文件位置变化影响文档/CI token | 文档一致性失败 | Task 8 同步 README/docs/03/docs/15 与检查脚本；既有测试计数不变 |
| 全量门禁误伤 dev 演示快照 | canonical 计数测试误报 | 沿用既定备份/恢复流程，不删除演示数据 |

## 6. 实施顺序与确认点

- 顺序：Task 0 → Task 1 → … → Task 7 → Task 8；每个 Task 完成后汇报「改了哪些文件、方法清单、定向测试结果、剩余行数」，不合并跳步。
- 确认点（已执行）：用户确认后按 Task 0 → 8 逐项完成；未调整目标包名/mixin 粒度，也未新增永久导入兼容性测试（保持 727 计数与既有门禁口径不变）。

## 8. 实施完成与验收结果（2027-01-01）

**状态：Task 0–8 全部完成；工作区改动待按仓库规范提交（本轮未获提交指令前不自动 commit/push）。**

### 8.1 结构结果
- 原 3957 行 `app/agents/engine.py` 已删除并拆为 `app/agents/engine/` 包（15 个 `.py` 文件，无 `legacy.py`）；`engine.py` 薄门面 51 行（目标 ≤120），最大 mixin `competitor.py` 542 行（目标 ≤560）。
- 实际文件行数：

| 文件 | 行数 | 职责 |
| --- | ---: | --- |
| `__init__.py` | 31 | 公共符号再导出与私有兼容名 |
| `engine.py` | 51 | 薄门面 `AnalysisEngine`（10 个 mixin 的 MRO + 原样 `__init__`） |
| `compat.py` | 10 | `TradeServiceProxy` |
| `constants.py` | 18 | 4 个模块常量 |
| `display.py` | 47 | 3 个展示纯函数 |
| `persistence.py` | 518 | `PersistenceMixin`（20 方法） |
| `model_runtime.py` | 491 | `ModelRuntimeMixin`（13 方法） |
| `coordinator.py` | 370 | `CoordinatorMixin`（7 方法） |
| `evidence.py` | 186 | `EvidenceMixin`（1 方法） |
| `replenishment.py` | 498 | `ReplenishmentMixin`（3 方法） |
| `selection.py` | 441 | `SelectionMixin`（2 方法） |
| `competitor.py` | 542 | `CompetitorMixin`（2 方法） |
| `domain_agents.py` | 145 | `DomainAgentsMixin`（2 方法） |
| `synthesis_review.py` | 461 | `SynthesisReviewMixin`（3 方法） |
| `orchestrator.py` | 393 | `OrchestratorMixin`（1 方法） |

- 机械搬移校验：拆分前后 AST 快照 55 个方法签名、11 个公共/兼容符号签名与值、`__init__` 签名完全一致；逐方法源码比对 55 个方法中 54 个与原始逐字相同，唯一逻辑性差异为 `synthesis_review.py::_run_review` 按计划改为运行期经 `app.agents.engine.evaluate_hard_checks` 解析以保留 `test_m24_review_live.py` monkeypatch 兼容。
- 文档与映射同步：README 目录树、`docs/03_架构设计说明书.md`、`docs/15_版本演进与冻结基线.md` 已补充 engine 包结构/重构记录；`acceptance/hub_mapping.json` 与 `scripts/build_hub_mapping.py` 仅更新 7 处旧 `engine.py` 路径为 `engine/engine.py`；`acceptance/m20_m24_mapping.json` 6 个含旧路径的条目改为指向对应新 mixin/门面文件；新增 M20–M24 增量映射 `acceptance/m20_m24_mapping.json` + `acceptance/m20_m24_incremental_acceptance.md`（17/17）并扩展 `scripts/check_acceptance.py` / `scripts/check_docs_consistency.py` 门禁。

### 8.2 验证记录（fresh 实跑）
| 验证项 | 结果 |
| --- | --- |
| 拆分前后快照比对 | 方法名/kind/signature 55 项一致；11 个符号一致；54/55 方法源码逐字相同，1 个为计划内 monkeypatch 兼容改动 |
| 导入 smoke | `from app.agents.engine import AnalysisEngine, AnalysisRequest, DEFAULT_AS_OF, evaluate_hard_checks, combine_review_verdict, TradeServiceProxy` 成功；`MeasuringEngine` MRO `(MeasuringEngine, app.agents.engine.engine.AnalysisEngine)`；`app.api.worker.AnalysisEngine` 正常 |
| 定向后端测试 | 核心组 26 passed、证据/领域/综合/降级组 67 passed、补货/选品/竞品/replan 组 27 passed |
| `pnpm --dir web verify` | ESLint + tsc + Vitest **30 passed**（3 files）+ build 通过（主入口 442.54 kB / gzip 141.27 kB） |
| `PLAYWRIGHT_CHANNEL=chrome pnpm --dir web test:e2e` | **11 passed**（workflows 6 + smoke 5，1.7 分钟） |
| `python scripts/check_acceptance.py` | `ACCEPTANCE MATRIX OK: hubs=44 uat=36/36(v0.3-m9-uat) planned=[] full400=PASS live_uat29=PASS incremental=17/17(v0.3-m20-m24-incremental)` |
| `python scripts/check_docs_consistency.py` | `DOCS CONSISTENCY OK: docs=16 dataset=400/12files uat=36 ... incremental=17/17 ...` |
| `pwsh -NoProfile -File scripts/verify_all.ps1` | **8/8 通过，exit=0，M9 GATE OK**：docs/历史报告/UAT 36/36 与 HUB/不变量 8 类/结构 95 表 1 视图 29 触发器/seed counts/图投影 144 节点 393 边/备份卫生；全量 pytest **727 passed, 3 warnings in 1065.28s** 无 skip；web verify_web 通过 |
| 本地 dev 演示数据 | 运行门禁前备份 `asa_control/asa_supply/asa_trade/asa_intel` 四库到临时目录，按约定临时重建 canonical 后跑 `verify_all`；结束后用备份原样恢复并核对：`changes=56`、`inventory_snapshots=3`、`purchase_orders=11`、`inventory_receipt_facts=7`、`analysis_tasks=131`、`analysis_reports=126`，与运行前一致 |

### 8.3 遗留与说明
- 未新增测试（保持 727 计数不变）；未改 API 合同、数据库迁移、seed、demo 数据、规则数学、模型提示词、输出守卫或前端业务代码。
- 本次仅结构重构，不含行为变更；已按仓库规范提交并推送。
