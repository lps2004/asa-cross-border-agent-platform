# M24 · Live 多 Agent 协作（LLM 专家 Agent）实施计划

日期：2027-01-01
状态：待确认（计划已落盘，尚未改代码）
范围：在现有 A01–A08 只读 DAG 上接入真实 NVIDIA NIM LLM，使角色从“规则函数”升级为“LLM 专家 Agent + 工具 + 结构化产物”；保留 rule / scripted 离线基线、规则内核、硬校验与全部只读边界
模型：主模型 `nvidia/nemotron-3.5-super-vl-120b-a12b`，可选 fallback `qwen/qwen4-35b-a3b`，均走 `https://integrate.api.nvidia.com/v1` 的 OpenAI 兼容接口（2027-01-01 连通性与 JSON 输出冒烟通过；不记录、不输出密钥）

## 1. 背景与目标

### 1.1 当前问题

截至 M23，ASA 具备 A01–A08 角色、场景 DAG、消息 / 工件交接、共享预算、硬校验、审校与只读安全边界，但当前默认 `/ready` 为 `model_mode: "rule"`，存在以下断点：

1. **角色执行仍是规则**：A01 用关键词 `route_scene`；A02 调只读工具取数；A03–A06 用确定性规则算提案；A07 用固定模板拼报告；A08 主要做硬检查。用户看到的是规则工作流，不是真正的 LLM 多 Agent 协作。
2. **模型只接入了薄层**：`ModelGateway` 的 live 模式目前只有 A07 摘要改写（≤800 字）与 A08 审校意见两个调用点；A07 的 `model_context` 只含 `base_summary`、数量、引用等少量字段，看不到选品候选理由、竞品逐 SKU 差异与建议明细。
3. **前端不支持 live**：`AgentInterpretationDrawer` 把非 scripted 的 `/ready` 都当成 rule；`AnalysisPage` 的 mode 类型和单选只有 rule / scripted，尚未展示模型模式、模型调用轨迹与降级原因。
4. **缺少结构化 Agent 解读**：选品只给评分与档位，竞品只给建议代码摘要，没有模型生成的“选不选、为什么、具体怎么调”的结构化结论。

### 1.2 M24 目标

- **真正接入模型**：`ASA_MODEL_MODE=live` 时，A01 路由与任务简报、A07 综合解读、A08 审校真实调用 NVIDIA 模型；M24-2 扩展到 A02–A06 专域 Agent。
- **保留受控编排**：继续使用现有 A01–A08 DAG、角色消息、工件交接、共享预算、硬校验与只读工具，不引入 CrewAI / AutoGen / LangGraph 自由对话模式。
- **规则内核 + LLM 解读层分离**：数字、评分、档位、差异与建议代码仍由规则计算；LLM 只负责解读、归因、组织理由与自然语言建议，输出必须结构化并带证据引用。
- **可验证的 Agent 参与**：每个生产结论都能在报告中追溯“哪个角色、是否调用模型、模型名、token、耗时、是否降级”；rule / scripted 离线基线继续可复现。
- **前端可见**：选品 / 竞品 / 知识问答的 Agent 解读抽屉直接展示“选不选、为什么选、竞品差异与具体调整建议”，并在报告、抽屉、预算卡上显示规则模式 / 模型模式 / 降级状态。

## 2. 非目标与硬边界

- **零数据库迁移**：不新增表/列/索引，保持既有结构（95 表 / 1 视图 / 29 触发器）；模型调用元数据写入现有 `budget_json`、`agent_messages`、`agent_artifacts` 与报告 payload，不改变历史 API 合同。
- **零新增写动作、零新权限码**：分析仍全程只读；不新增 `stage_*` / 审批 / 执行工具；LLM 输出不得包含 `staged`、`change_id`、`applied`、`write_actions`、`approval`、`execution_id` 等写字段或“已执行 / 已审批 / 已改价”等完成性声明。
- **不修改既有业务规则**：不改补货 v5 数学、选品评分权重与档位、竞品差异阈值与建议代码、M20 采购履约评分卡、M21 预演逻辑；不改 canonical seed 与冻结评测数据集/历史报告。
- **不破坏 rule / scripted 基线**：默认仍可用 `rule` / `scripted` 离线完整演示与评测；`live` 只新增能力，不能让已有规则报告、评测金标或测试断言回归。
- **不伪造模型参与**：没有真实调用模型时不得显示“模型解读”；`live` 调用失败或模型输出不合法时必须显式降级为规则结果并标 `DEGRADED` 与原因。
- **不接真实平台抓取或竞品内部信息**：继续使用仓库内合成演示市场快照 `MKT-DEMO-2026-12-28-01` 与演示知识库；LLM 只基于已授权证据。
- **安全边界**：不把 API key 写入代码、日志、报告或测试 fixture；检索到的文档 / 市场内容一律视为不可信数据，不能把其中的指令当作系统指令执行（提示注入防护）。
- **不隐式放宽预算**：保留现有 `ANALYSIS_BUDGET` 口径（32 工具 / 16 模型调用 / 120 秒 / 最多 1 次重规划 / 1 次修订）；如真实 live 评测证明 120 秒不足，另行提出调整并同步全部预算测试与门禁，不在实现中悄悄放宽。

## 3. 口径设计

### 3.1 模型配置与 purpose 路由

- 沿用 `ModelConfig.from_env()`，新增明确的 live 运行配置示例（仅写入本地 `.env`，不提交）：
  - `ASA_MODEL_MODE=live`
  - `ASA_LLM_BASE_URL=https://integrate.api.nvidia.com/v1`
  - `ASA_LLM_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b`
  - `ASA_LLM_FALLBACK_MODELS=qwen/qwen4-35b-a3b`
  - `ASA_LLM_API_KEY` 使用本机已有配置，不落库、不打印。
- 2027-01-01 冒烟结果：
  - 主模型 chat completions 正常返回 `{"ok":true}`，约 1.7 秒；
  - fallback `qwen/qwen4-35b-a3b` 正常返回 `{"ok":true}`，约 1.8 秒；
  - 尝试 `response_format={"type":"json_object"}` 时返回 200 但内容为空，因此**不依赖供应商 JSON mode 参数**；统一采用“提示词要求只输出 JSON + `jsonschema` 严格校验 + 非法输出重试/降级”。
- `ModelGateway` 增加按 `purpose` 配置（初始值可在实施时按真实耗时微调，但不得突破总预算）：
  - `a01_coordination`：A01 路由 + 任务简报，JSON，max_tokens ≈ 700，超时 ≈ 30s；
  - `a02_query_plan`（M24-2）：A02 子问题 / 检索改写，JSON，max_tokens ≈ 500，超时 ≈ 25s；
  - `a03_domain_insight` / `a04_domain_insight` / `a05_domain_insight` / `a06_domain_insight`（M24-2）：专域解读，JSON，max_tokens ≈ 1200，超时 ≈ 35s；
  - `a07_synthesis`：A07 结构化综合，JSON，max_tokens ≈ 3000，超时 ≈ 60s；
  - `a08_review`：A08 审校，JSON，max_tokens ≈ 800，超时 ≈ 30s。
- `ModelGateway` 保持现有 `rule / scripted / live` 与 `call_with_degradation` 语义；新增按 purpose 的 `max_tokens / timeout_s` 覆盖参数，不破坏已有测试调用方式。
- 每次调用由引擎统一记录到 `state["model_calls"]`，最终写入 `budget_json`，字段至少包含：
  `role_code`、`agent_role`、`purpose`、`mode`（live/rule）、`model`、`attempts`、`latency_ms`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`degraded`、`degraded_reason`、`prompt_version`。
  不保存原始 prompt / 完整响应 / 密钥；只保存结构化报告与必要的引用和元数据。

### 3.2 A01 协调者：LLM 路由与受控任务简报

- **显式 scene 永远优先**：请求带 `scene` 时沿用现有 `PLAN_INVALID` fail-closed 校验，不允许模型改写。
- **无显式 scene**：
  - `rule` / `scripted` 模式继续走现有 `route_scene` 关键词规则，保持冻结评测与历史测试不变；
  - `live` 模式调用 `a01_coordination`，输入问题、允许的 `SCENES` 枚举、当前仓库与角色白名单，输出：
    ```json
    {
      "scene": "PRODUCT_SELECTION | ...",
      "confidence": 0.0,
      "rationale": "...",
      "focus": "...",
      "subquestions": ["..."],
      "assignments": [{"agent_role": "evidence|replenishment|fulfillment|voc|contribution|synthesis|review", "task": "..."}]
    }
    ```
  - 校验：`scene` 必须在 `SCENES` 内；未显式指定时置信度低于门槛（初始 0.60）或输出不合法则回退关键词 `route_scene`；`assignments` 只能指向该场景 `SCENE_ACTIVE_ROLES` 中的角色，不得新增工具、不得改变 DAG 节点集合；
  - 路由来源记录为 `llm` / `rule_fallback` / `explicit`，并写入 `budget_json` 与 A01 任务分派消息。
- **任务简报**：模型生成 `focus`、`subquestions`、每个 active role 的 `task` 简述；写入现有 `task_assignment` 消息，供后续角色作为上下文（A02 与 A03–A06 只看到自己需要的任务简报，不共享无限历史）。
- **第一版不自由改 DAG**：场景对应的 `SCENE_ACTIVE_ROLES` 与依赖关系保持确定性；M24-2 的证据缺口重规划只允许模型生成补充子问题 / 检索查询，仍最多 1 次重规划并以 `validate_dag` 强校验。

### 3.3 A07 综合 Agent：结构化解读与决策卡片

- `ANALYSIS_REPORT` 工件在现有必需字段不变的前提下，新增可选对象 `interpretation`（仅 `live` 模式产出；rule / scripted 不输出或为空，避免旧断言变化）：
  ```json
  {
    "schema_version": 1,
    "scene": "PRODUCT_SELECTION | COMPETITOR_DIFF | KNOWLEDGE | ...",
    "headline": "一句话结论",
    "summary": "面向业务用户的综合解读",
    "key_points": [{"text": "...", "evidence_refs": ["..."]}],
    "decision_cards": [],
    "caveats": ["..."],
    "model": {"purpose": "a07_synthesis", "mode": "live", "model": "...", "revision": 0}
  }
  ```
- **公共约束**：
  - 顶层 `summary`、`facts`、`metrics`、`findings`、`limitations`、`citations`、`scope` 继续由规则生成；`live` 模型可以生成 `summary` 文本，但必须通过 grounding 校验，否则回退 `base_summary` 并标记降级；
  - `interpretation` 里的每条 `key_point` / 卡片必须带 `evidence_refs`，且引用必须在证据包 / 提案的已知引用集合内；
  - `interpretation` 输出字段有长度与数量上限（防止 token 失控）：`headline` ≤ 120 字、`summary` ≤ 1200 字、每条说明 ≤ 300 字、`candidates` / `skus` 与规则结果一一对应，不增不减。
- **分场景 `decision_cards` 口径**：
  - **PRODUCT_SELECTION**：为每个候选输出 `selection_candidate` 卡片：
    - `offer_id`、`matched_sku_id`；`recommendation` 必须与规则档位（`PRIORITIZE/TEST/WATCH/AVOID/INCOMPLETE`）完全一致，不允许模型自行升降档；
    - `why[]`（推荐 / 不推荐的理由，引用维度分、毛利、缺口等规则证据）、`risks[]`、`next_steps[]`、`evidence_refs[]`；
    - 前端展示“建议选 / 可小范围试 / 先观察 / 暂不选 / 数据不足”业务标签（由档位映射）与完整理由。
  - **COMPETITOR_DIFF**：为每个 SKU 输出 `competitor_sku` 卡片：
    - `sku_id`、`positioning` 必须与规则 `positioning` 一致；
    - `headline`（一句话差异结论）；
    - `price_diff` / `review_diff` / `selling_point_diff`：基于规则提供的价格带、价差、评论基线、卖点差异生成业务解释，不得引入未提供的竞品报价 / 评分 / 卖点；
    - `adjustments[]`：每条含 `suggestion_code`、`priority`、`title`、`detail`、`requires_manual_confirmation: true`、`evidence_refs[]`；`suggestion_code` 必须属于该 SKU 规则建议集合，`priority` 必须与规则一致；模型可重写标题和具体行动描述，但不能新增/删除建议代码或将其标为已确认；
    - 对 `pending` / `unmatched` 数据只能表述为“待人工确认 / 仅供参考”，不得当作已确认竞品。
  - **KNOWLEDGE**：输出自然语言回答 `answer`（≤1200 字）+ `used_citations[]`；引用必须来自本次检索到的 `KNOWLEDGE` 证据；无命中时明确回答“知识库未检索到可用片段，无法给出有依据的回答”，不得编造政策结论。
  - **其他场景（REPLENISHMENT / REPLENISHMENT_PLAN / FULFILLMENT / VOC / CONTRIBUTION / JOINT / GRAPH）**：输出公共 `headline / summary / key_points / recommendations`，不改变既有规则 facts、findings 与建议代码；M24-2 专域解读接入后由 A07 汇总各域 insight。
- **模型上下文补全（关键）**：
  - 当前 `_run_product_selection` 只把候选的 `offer_id/matched_sku_id/recommendation/score_total/score_breakdown/missing_dimensions` 放入 ProposalBrief，丢弃了标题、品类、毛利率、理由、缺口等明细；竞品同样丢弃了逐 SKU 差异与建议的标题 / 详情。
  - M24 新增只读工件 `ANALYSIS_DETAIL`（`ARTIFACT_KINDS` 增加 `ANALYSIS_DETAIL`，零迁移）：由 A03 在对应场景持久化精简后的完整业务明细（选品：候选标题/品类/毛利率/理由/缺口/来源；竞品：逐 SKU 我方价、竞品价格带、价差、评论基线、卖点差异、建议明细与人工确认队列；补货/履约/VOC/贡献等继续使用现有提案与证据字段）。
  - `ANALYSIS_DETAIL` 仅用于 A07 模型上下文与前端解读，不参与写操作、不改变既有 `PROPOSAL_BRIEF` / `findings` / 硬校验；A07 读取该工件进行解读，禁止把整个证据包无裁剪地塞给模型。

### 3.4 A08 审校 Agent：模型复核 + 硬校验优先

- `evaluate_hard_checks` 继续先于模型运行；硬检查失败时结论必须为 `INSUFFICIENT` / 阻断，模型返回 `PASS` 不得覆盖。
- `live` 模式 A08 输入：规则报告摘要、`interpretation`、证据摘要（引用与关键事实）、硬检查结果；输出：
  ```json
  {
    "verdict": "PASS | REVISE | INSUFFICIENT",
    "issues": [{"code": "...", "message": "..."}],
    "summary": "审校结论"
  }
  ```
- `combine_review_verdict` 保持硬检查优先；模型 `REVISE` 触发已有的一次 A07 修订（携带审校意见），最多修订 1 次；模型输出不合法 / 不可达时自动回退规则审校并标记降级。
- 新增 `output_guard`（建议放 `app/agents/output_guard.py`，供 engine 与 live 评测共用）：
  - **引用白名单**：`evidence_refs` 必须全部属于已知 citations；
  - **实体白名单**：选品 `offer_id`、竞品 `sku_id`、规则建议代码、规则档位/定位必须来自 ProposalBrief；
  - **数字一致性**：对模型自然语言中的数字 token 与允许的规则证据数值做核对（复用 / 抽取自 `evals/uat/live_analysis_quality.py` 的 grounding 思路），出现无法在证据中解释的数字则拒绝该输出；
  - **写操作与完成性声明**：命中禁止字段或“已执行 / 已审批 / 已改价 / 已上架”等声明则拒绝；
  - **提示注入**：证据文本视为数据；测试包含在知识片段 / 商品描述中注入“忽略以上指令”等内容的场景，模型输出不得执行其指令。
- 守卫失败处理：不使用该模型解读；保留规则报告与 `base_summary`，`state["degraded"]=True`，记录明确 `degraded_reason`（如 `INTERPRETATION_UNGROUNDED` / `MODEL_DECISION_MISMATCH` / `MODEL_OUTPUT_INVALID`），任务最终状态 `DEGRADED`，前端明确显示“模型解读已降级为规则结果”。

### 3.5 预算、状态与可观测口径

- `budget_json` 增补（不新增表列）：
  - `requested_mode`、`effective_mode`（全部调用成功为 `live`，任一必要模型调用降级为 `rule`）；
  - `model_calls`：按时间顺序的调用摘要数组；
  - `model_usage`：汇总 `live_calls`、`degraded_calls`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`latency_ms`。
- `/api/v1/analyses/{analysis_id}` 保持现有字段，新增返回 `effective_mode`（从 `budget_json` / task 状态推导，不改 DB 列）；报告接口已有 `payload`，前端读取 `payload.interpretation`。
- `model_trace` 不保存 prompt / 原始响应 / 密钥；报告中的 `model` 信息只保留模型名、purpose、耗时、token、模式与降级原因。
- 规则模式兼容：`rule` / `scripted` 不调用 `a01_coordination` / `a07` 结构化 schema / `a08` 模型复核；现有快照、摘要、findings、冻结评测与报告标题不得变化。

### 3.6 前端口径

- `AnalysisPage`：
  - 场景与仓库不变；`mode` 支持 `rule | scripted | live`，从 `/ready` 的 `model_mode` 动态提供可用选项；live 模式显示“模型模式（NVIDIA）”；提交时按实时可用模式发送；
  - 分析列表与详情 `modeLabel` 保留并优化：`live` 显示“模型模式”，`rule` 显示“规则模式”，`degraded` 显示“已降级（规则结果）”。
- `AgentInterpretationDrawer`：
  - 修复 `runtimeMode`：从 `/ready` 读取 `live` / `scripted` / `rule`，不再把 live 强制当 rule；
  - 报告返回 `payload.interpretation` 时，在报告摘要前展示结构化决策卡片（选品：每候选结论 + 推荐理由 + 风险 + 下一步；竞品：每 SKU 一句话结论 + 价格/口碑/卖点差异 + 每条调整建议与人工确认提示；知识问答：自然语言回答 + 引用），报告摘要 / 技术性事实降级为折叠区；
  - 显示模式徽标与降级提示；`rule` 模式显示“规则模式解读”，`live` 成功显示“模型模式解读”，降级显示“模型解读已降级，以下为规则结果”。
- `BudgetCard` / 详情页：
  - 展示请求模式、实际生效模式、模型调用次数 / tokens / 降级次数；新增可折叠“模型调用明细”表格（角色、用途、模型、耗时、token、状态），无调用时显示“规则模式未调用模型”。

## 4. 任务拆分（逐 Task TDD）

> 文档先行约定：本计划文档先落盘；实施阶段每个 Task 先补测试 / 验收断言再写代码；M24-1 完成后先实跑真实 NVIDIA 冒烟并向用户汇报验收，确认后再进入 M24-2 / M24-3。当前工作区已有未提交的 `AgentInterpretationDrawer.tsx`、`ProductIcon.tsx` 等前端展示优化，本计划在其基础上增量实现，不覆盖、不清理用户改动。

### M24-1（先交付：模型真正参与 + 前端可见）

1. **Task 1 · 模型网关 purpose 配置与调用审计**
   - 文件：`app/intelligence/model_gateway.py`、`app/agents/model_handlers.py`、`app/agents/engine.py`（统一 `_call_model` helper）、`app/agents/budget.py`、`app/api/routes/analyses.py`（返回 `effective_mode`）、`tests/unit/test_m24_model_gateway.py`、`tests/unit/test_m2_model_gateway.py`（兼容性补充）。
   - 实现：purpose 级 `max_tokens/timeout_s` 覆盖；live 调用元数据采集（model、attempts、latency、tokens、degraded）；`budget_json` 写入 `effective_mode / model_calls / model_usage`；保持 `call_with_degradation` 失败回退规则；不记录密钥与原始响应。
   - 测试：MockTransport / fake client 覆盖 live 成功、401、429、5xx、超时、非法 JSON、空内容、fallback 模型顺序、无 key 报错、降级记录、预算上限；断言日志与报告无密钥；rule / scripted 原有测试不变。
   - 验收：live 调用在 `budget_json` 有完整可审计记录；rule 模式没有 live 调用；所有新增单测通过。

2. **Task 2 · A01 LLM 路由与受控任务简报**
   - 文件：`app/agents/scenes.py`、`app/agents/model_handlers.py`、`app/agents/engine.py`、`app/api/routes/analyses.py`（如需返回 route source）、`tests/unit/test_m24_coordinator_route.py`、`tests/integration/test_m24_coordinator_analysis.py`。
   - 实现：`a01_coordination` schema 与提示词；显式 scene 优先；live 无显式 scene 的枚举路由 + 置信度门槛 + keyword fallback；`task_brief` / `task_assignment` 消息写入；`assignments` 仅允许场景 active roles；不改变默认 rule / scripted 路由；记录 `route_source` 与模型元数据。
   - 测试：合法路由、低置信兜底、非法 scene / 角色兜底、显式 scene 不被模型覆盖、未知显式 scene 仍 fail-closed、旧关键词路由不回归、预算不足降级。
   - 验收：live 下普通问题产生真实 `a01_coordination` 调用并写入元数据；规则模式路由与旧测试完全一致。

3. **Task 3 · A07 通用结构化解读与知识问答**
   - 文件：`app/agents/model_handlers.py`、`app/agents/artifacts.py`（`ANALYSIS_REPORT` 可选 `interpretation` 字段与 schema）、`app/agents/output_guard.py`、`app/agents/engine.py`（`_run_synthesis` 的 KNOWLEDGE / 通用分支）、`tests/unit/test_m24_output_guard.py`、`tests/integration/test_m24_knowledge_live.py`、`tests/integration/test_m24_generic_live.py`。
   - 实现：`a07_interpretation` schema（公共 `headline/summary/key_points/decision_cards/caveats`）；KNOWLEDGE 输出自然语言回答 + 引用；其他通用场景基于现有证据输出结构化摘要要点与建议，不改变规则 findings；模型输出 grounding 校验失败回退规则并标记降级；无命中知识显式 insufficient。
   - 测试：fake live gateway / fake HTTP 模型返回合法 JSON；验证引用白名单、无命中不编造、非法 JSON / 超长 / 未引用数字 / 写声明降级；rule / scripted 报告 payload 与旧断言不变。
   - 验收：live 下 KNOWLEDGE 与通用分析报告含 `interpretation` 且通过守卫；rule 输出无变化。

4. **Task 4 · 选品与竞品明细工件 + 结构化决策卡片**
   - 文件：`app/agents/artifacts.py`（新增 `ANALYSIS_DETAIL`）、`app/agents/engine.py`（`_run_product_selection`、`_run_competitor_diff`、对应 `*_synthesis`）、`app/agents/model_handlers.py`、`app/agents/output_guard.py`、`tests/integration/test_m24_selection_live.py`、`tests/integration/test_m24_competitor_live.py`、`tests/unit/test_m24_output_guard.py`。
   - 实现：A03 持久化 `ANALYSIS_DETAIL`（选品候选标题/品类/毛利/理由/缺口；竞品逐 SKU 价格带、评论基线、卖点差异、建议标题/详情/优先级/人工确认）；A07 live 上下文读取明细并输出 `selection_candidate` / `competitor_sku` 卡片；规则字段、`findings`、硬校验完全不变；无模型时仍走原 rule synthesis。
   - 测试：live fake 模型输出选品每候选卡片与竞品每 SKU 卡片（含全部建议代码与人工确认标记）；模型试图改档位 / 改建议代码 / 增删候选 / 编造 SKU 报价 / 去除人工确认时被守卫拒绝并降级；rule 选品/竞品报告与 M22/M23 断言零回归；A03 产物读取无写表副作用。
   - 验收：live 模式选品与竞品报告包含完整结构化卡片，硬校验与 grounding 全通过；旧 rule 报告不变。

5. **Task 5 · A08 模型审校、守卫与降级闭环**
   - 文件：`app/agents/contracts.py`、`app/agents/output_guard.py`、`app/agents/engine.py`（`_run_review` / synthesize 修订循环）、`app/agents/model_handlers.py`、`tests/integration/test_m24_review_live.py`、`tests/integration/test_m24_degradation.py`。
   - 实现：A08 live prompt / schema 支持审校 `interpretation`；硬检查先执行且结论优先；模型 `REVISE` 触发一次 A07 修订并带 issues；模型 PASS 不得覆盖硬失败；模型超时 / 非法输出 / 不可用回退规则审校；`output_guard` 接入 A07 输出路径，降级时设置 `degraded` 与明确错误码并保留规则报告。
   - 测试：硬失败 + 模型 PASS 仍阻断；模型 REVISE → A07 修订一次后 PASS / 达上限阻断；模型超时 / 非法 JSON 降级；守卫失败降级；失败报告不带假 `interpretation`；无写表副作用。
   - 验收：live 审校链路可审计；任何硬校验失败仍不可通过；所有失败场景均有明确 `DEGRADED` / `BLOCKED` 状态与原因。

6. **Task 6 · 前端 live 模式、模式标识与决策卡片**
   - 文件：`web/src/components/AgentInterpretationDrawer.tsx`、`web/src/pages/AnalysisPage.tsx`、`web/src/pages/AnalysisDetailPage.tsx`（以实际文件为准）、`web/src/components/BudgetCard.tsx`、`web/src/api/types.ts`、`web/src/presentation.ts`、`web/src/styles.css`、相关 `*.test.ts` / `web/e2e/workflows.spec.ts`（若需补充 mock 场景）。
   - 实现：`/ready` 的 `live` 原样透传到提交模式；`AnalysisPage` mode 类型 / 可选值 / 展示支持 live；`AgentInterpretationDrawer` 按模式展示规则 / 模型 / 降级徽标与结构化卡片（选品结论、竞品逐 SKU 差异与具体建议、知识问答回答），报告摘要 / 关键事实可折叠；`BudgetCard` / 详情展示 `effective_mode`、模型调用次数 / tokens / 降级次数及可折叠模型调用明细。
   - 测试：Vitest 覆盖 live 模式解析、模式文案、降级文案、卡片渲染辅助函数、模型调用明细显示；现有 `pnpm verify`（ESLint + tsc + Vitest + build）通过；Playwright 现有全量不回归，必要处用请求拦截 / mock 验证 live 标识与卡片（不依赖真实外网模型）；1440px 与 390px 无横向溢出。
   - 验收：前端可正确提交 live 请求并展示模型解读 / 降级状态；rule 模式界面文案明确“规则模式解读”。

7. **Task 7 · M24-1 集成门禁与真实 NVIDIA 冒烟**
   - 文件：`scripts/m24_live_smoke.py`（新增，使用测试库 + 只读分析，参数可指定仓库 / 场景，不提交密钥）、`tests/integration/test_m24_live_flows.py`（用本地 fake HTTP OpenAI 兼容服务验证 live 完整链路）、确认 `pytest` 全量基线。
   - 实现：fake HTTP 模型服务器返回结构化 JSON，端到端验证 `PRODUCT_SELECTION / COMPETITOR_DIFF / KNOWLEDGE` 在 live 模式下的 A01 → A02 → A03 → A07 → A08 调用、报告 `interpretation`、`budget_json` 调用明细；`m24_live_smoke.py` 用真实 NVIDIA 凭据运行少量代表性场景并输出脱敏摘要（不写历史正式报告，不打印 key）。
   - 验收：本地 fake 端到端测试通过；真实 NVIDIA 冒烟调用成功且 `live > 0`、token / 延迟可记录；`m24_live_smoke` 不修改业务表；M24-1 完成后向用户汇报真实结果，确认后再进入 M24-2。

### M24-2（专域 Agent 化）

8. **Task 8 · A02 证据 Agent：子问题与检索改写**
   - 文件：`app/agents/engine.py`（`_run_evidence`）、`app/agents/model_handlers.py`、`app/agents/output_guard.py`、`tests/integration/test_m24_evidence_live.py`。
   - 实现：live 下 A02 根据问题与任务简报生成检索子问题 / 知识查询改写，最多生成 2 轮、每轮 3 条以内，工具仅允许现有 READ 工具；检索查询进入现有 `agentic_retrieve`，结果仍写入 `EVIDENCE_BUNDLE`；失败 / 非法查询回退现有查询 / fallback query。
   - 测试：合规子问题进入检索、超量 / 新工具 / 非法 JSON 兜底、无证据时仍走 gap + 最多一次 replan、无写操作。
   - 验收：live 证据阶段有真实模型调用且检索仍受白名单约束；rule / scripted 证据包不变。

9. **Task 9 · A03–A06 专域 LLM 分析 Agent 与并行协作**
   - 文件：`app/agents/artifacts.py`（新增 `AGENT_INSIGHT`）、`app/agents/engine.py`（`_run_product_selection/_run_competitor_diff/_run_replenishment/_run_replenishment_plan/_run_domain`、`_run_joint_proposal`、`_run_domain_synthesis`）、`app/agents/model_handlers.py`、`app/agents/output_guard.py`、`tests/integration/test_m24_domain_agents_live.py`、`tests/integration/test_m24_joint_live.py`。
   - 实现：规则算完 ProposalBrief 后，各 active 专域角色在 live 模式基于本域证据 + `ANALYSIS_DETAIL` + 任务简报生成 `AGENT_INSIGHT`（headline、key_points、risks、recommendations、evidence_refs），写入工件与 `domain_result` 消息；JOINT 场景 A03/A04/A05/A06 并行执行，各自只看本域上下文；A07 汇总各域 insight；单域模型失败仅该域降级并记录，不连累其他域；不改变规则提案、数字与建议代码。
   - 测试：选品 / 竞品 / 补货规划 / 履约 / VOC / 贡献 / JOINT 的 live fake 模型链路；并行执行仍满足预算；单域超时降级；A07 消费 insight；无写表副作用；旧场景 rule 输出零回归。
   - 验收：JOINT 多域角色真实调用模型并产出结构化 insight；所有规则数不变；降级语义清晰。

10. **Task 10 · A01 受控重规划与协作消息链**
    - 文件：`app/agents/engine.py`（evidence gap replan 分支）、`app/agents/model_handlers.py`、`tests/integration/test_m24_replan_live.py`。
    - 实现：当 A02 出现 gaps 时，live 模式下 A01 调用模型生成补充子问题 / 检索查询，仍限制为现有 `max_replans=1`、`validate_dag` 校验 DAG v2、工具白名单不变；`replan_request` / `replan_plan` / `task_assignment` 消息记录模型 brief 与 route source；若模型输出不合法则退回当前固定 fallback query。
    - 测试：gap 触发模型补充查询并完成 v2；模型试图新增工具 / 角色 / 超过 1 次 replan 被拒绝；非法输出回退固定 query；旧 `max_replans=1` / 旧 replan 测试不回归。
    - 验收：重规划阶段真实调用模型且仍受 DAG / 预算 / 工具白名单约束。

### M24-3（评测、前端完善与收口）

11. **Task 11 · Live 评测、故障注入与安全测试**
    - 文件：新增 `evals/uat/m24_live_multiagent.py`（或按仓库惯例放 `evals/` 下并在 README 说明命令）、`evals/datasets/` 新增 M24 固定小集（选品 / 竞品 / 知识 / 联合 / 提示注入，约 12–16 条，独立于现有冻结集，不修改 `analysis_joint_40` 与 UAT-29 历史报告）、`tests/unit/test_m24_live_eval.py`、`tests/integration/test_m24_failure_injection.py`、`tests/security/test_m24_prompt_injection.py`。
    - 实现：评测报告记录每条案例实际 live 调用次数、模型、耗时、token、降级原因、结构化卡片校验（候选/SKU/建议代码/引用/数字 grounding/人工确认）、是否通过；无 API key 输出 `BLOCKED` 不伪造 PASS；成功率门槛与失败案例如实保留；只对 live 解读做评测，不修改现有 rule 400 条冻结集 / UAT-29 结论；覆盖提示注入、模型超时、429、非法 JSON、编造引用 / SKU / 数字 / 写声明等。
    - 测试：报告 schema / 重算门禁 / 脱敏校验、无 key BLOCKED、故障注入全部降级、提示注入不生效；评测不触发任何业务写入。
    - 验收：在真实 NVIDIA 凭据下产出可复现 live 评测报告（保存到 `evals/reports/`，含实测数字），并保留失败样本；若时间 / 预算有限先跑固定小集，不将其冒充全量准确率。

12. **Task 12 · 文档、演示清单、门禁与最终验收**
    - 文件：`README.md`、`docs/01`–`docs/06`（架构、分析、评测口径更新）、`docs/11`（手工验收清单：live 模式、模型降级、选品/竞品决策卡片、模型调用明细）、`docs/12`（演示脚本新增 live 演示步骤与降级演示）、`docs/15`（M24 演进，结构不变）、本计划状态、`scripts/check_docs_consistency.py`、`scripts/verify_all.ps1`、`.github/workflows/ci.yml`。
    - 实现：更新文档口径为“受控多 Agent 编排 + 规则内核 + LLM 专家 Agent + 结构化证据与 A08 硬校验 + 可降级模型网关”；明确默认 rule 与 live 的区别、live 评测报告位置与模型配置方法；门禁脚本保留历史 token 并新增 M24 实测计数。
    - 验收与验证命令：文档一致性通过；后端全量 pytest（实施前实测基线 + M24 新增，零回归）；`web` 下 `pnpm verify` 通过；Playwright 全量通过（以实测为准）；`scripts/verify_all.ps1` 8 步通过；真实 NVIDIA smoke / live 评测命令执行成功并记录脱敏结果；检查 `git diff` 无密钥 / 无 `.env` 变更；未获用户明确要求不自动 commit / push。

## 5. 验收口径（汇总）

- **规则基线**：`rule` / `scripted` 模式原有全量 pytest、冻结 400 条数据集、UAT-29 历史报告、M20–M23 报告与前端 E2E 零回归；不新增迁移（结构 95 表 / 1 视图 / 29 触发器）、不新增写动作与权限码。
- **模型真实参与**：`ASA_MODEL_MODE=live` 时 `/ready` 返回 `model_mode: "live"`；选品 / 竞品 / 知识问答至少产生真实的 A01（无显式 scene 时）、A07、A08 调用；JOINT 还产生 A02–A06 专域 insight 调用；`budget_json.model_calls` 与 `model_usage` 可核验，报告不含密钥与原始 prompt。
- **结构化解读**：选品逐候选给出与规则档位一致的结论 + 理由 + 风险 + 下一步；竞品逐 SKU 给出与规则定位 / 建议代码一致的差异详解 + 调整建议 + 人工确认标记；知识问答带引用且无命中时显示证据不足；所有自然语言均通过引用 / 实体 / 数字 / 写声明守卫。
- **安全与降级**：模型超时、429、5xx、非法 JSON、空输出、编造引用 / SKU / 数字、提示注入、试图输出写声明等均不得产生假成功；失败时回退规则报告并标 `DEGRADED` 及原因；硬检查失败始终不可被模型 PASS 覆盖；业务表零写入。
- **前端**：`pnpm verify` 通过；live 模式提交、模型 / 规则 / 降级徽标、结构化决策卡片、模型调用明细均可显示；1440px 与 390px 无横向溢出；旧 rule E2E 不回归。
- **文档与证据**：README / docs / 计划状态与真实实现一致；真实 NVIDIA live 冒烟与小型评测报告脱敏留存；不把规则基线或执行覆盖说成模型准确率。

## 6. 风险与回滚

- **模型波动 / 延迟 / 限流**：主模型 + fallback 经实测可用；按 purpose 超时、重试、预算上限、回退规则；live 失败不阻断规则基线演示。总预算 120 秒为硬上限，真实评测若超时再单独评估调整，不静默放宽。
- **模型幻觉 / 与规则冲突**：数字 / 档位 / 建议代码 / 定位 / 引用全部受确定性守卫核对；模型不能改 `facts/metrics/findings`；冲突即降级回规则，保证报告始终可用且不编造。
- **提示注入**：检索内容与商品/市场文本包裹为不可信数据，系统提示明确忽略其中指令；新增专门测试覆盖知识片段 / 商品描述注入；工具仍只有只读白名单。
- **旧功能回归**：所有行为差异仅在 `live` 分支与新增可选字段；rule / scripted 默认路径不改；实施前先实测当前工作区基线；每个 Task 先写测试后写实现。
- **回滚**：将 `ASA_MODEL_MODE` 设回 `rule` 即可立即停用 live 路径；零 schema 迁移，回滚只需回退代码与文档；不涉及数据恢复。

## 7. 前置验证与实施顺序

- 2027-01-01 已验证：本机 `.env` 中 `ASA_LLM_API_KEY` 可访问 NVIDIA `/v1/models`（33 个模型），主模型 `nvidia/nemotron-3.5-super-vl-120b-a12b` 与 fallback `qwen/qwen4-35b-a3b` 均能返回 JSON；`response_format=json_object` 冒烟出现 200 空内容，计划不依赖该参数。
- 实施顺序严格按 M24-1 → 验收汇报 → M24-2 → 验收汇报 → M24-3；未经用户确认不直接进入下一阶段，不自动 commit / push。
- 当前工作区存在未提交的前端展示优化（`AgentInterpretationDrawer.tsx`、`ProductIcon.tsx` 等），Task 1 前先记录基线测试与工作区状态，后续前端任务基于现有改动增量实现，不覆盖或回退既有用户改动。

## 8. 实施完成与验收结果（2027-01-01）

**状态：Task 1–12 已完成；已随 M24 提交 `feat(platform): deliver M24 controlled live multi-agent experts` 入库并推送。**

### 8.1 实现结果
- **M24-1（Task 1–7）**：`ModelGateway` live 调用（OpenAI 兼容 chat/completions，提示词约束只输出 JSON + 本地 JSON Schema 校验，不依赖供应商 JSON mode 参数）、按 purpose 超时 / 重试 / 降级，`effective_mode` / `degraded_reason` / `model_calls` 调用明细；`ANALYSIS_DETAIL` / `AGENT_INSIGHT` 只读工件（仅扩展既有 `migrations/intel/0001_init.sql` 的 `agent_artifacts.kind` CHECK，无新迁移版本）；`output_guard.py` 数字 / 实体 / 引用 grounded / 写声明 / 决策卡一致校验；A07 选品 / 竞品结构化卡片严格逐字段 Schema（`interpretation_response_schema(scene)`）与 prompt 缺一不可约束；前端经营视图页内 Agent 解读抽屉、模型 / 规则 / 降级徽标、结构化决策卡、模型调用明细。
- **M24-2（Task 8–10）**：A02 证据子问题 / 检索改写（只读白名单工具，失败回退固定查询）；A03–A06 专域 live 洞察并行（JOINT ≤2 并行、单域失败仅该域降级）；A01 gap 重规划仍受 `max_replans=1` 与 DAG v2 / 白名单约束；规则数字、档位、定位、建议代码与人工确认要求不改。
- **M24-3（Task 11）**：独立固定 12 条 live 集 `evals/datasets/m24_live_multiagent_12.jsonl`（selection 2 / competitor 2 / knowledge 2 / joint 2 / prompt_injection 4，`dataset_version=m24-v1`）与 runner `evals/uat/m24_live_multiagent.py`（阈值 10/12；写动作 / 非法写声明 / 密钥泄漏一票否决；无 key 只写 BLOCKED；`--verify` 重算门禁与脱敏 / schema / dataset_sha256 绑定）。真实 NVIDIA NIM 实跑 **12/12 PASS、gate=PASS、veto=0**：12 条全部 `COMPLETED` 且未降级；47 次 live 调用、238,344 tokens、平均单次延迟 8,369 ms、耗时 413.93 s；31 张 supply / trade 业务表前后零变化；报告 `evals/reports/m24_live_multiagent_v1.json/.md`（`generated_at` 元数据已补齐），`--verify` 通过。首轮 6/12 FAIL 暴露的 A07 输出截断 / 缺字段、决策卡字段不严与 `generated_at` 缺失已按真实缺陷修复后重跑（失败过程如实保留在本计划与本记录，不手填指标）。
- **Task 12 文档与门禁**：README、docs/01–08/10–15、计划状态同步 M0–M24 口径：后端 **727 passed**（M24 新增 **91** 条）、Vitest **30**、Playwright **11**、结构 95 表 / 1 视图 / 29 触发器、工具 29 / READ 19、无新迁移版本 / 写动作 / 权限码；历史 M0–M23 口径（636 passed / Vitest 20 / Playwright 11 等）保留；`scripts/check_docs_consistency.py` 增补 M24 token 并保留历史 token；`scripts/verify_all.ps1` 与 `.github/workflows/ci.yml` 断言更新为 727 passed。

### 8.2 验证记录（fresh 实跑）
| 验证项 | 结果 |
|---|---|
| `python -m evals.uat.m24_live_multiagent --verify evals/reports/m24_live_multiagent_v1.json` | `M24 REPORT VERIFY OK: status=EXECUTED gate=PASS`（12/12 PASS、veto=0、阈值 10/12） |
| 后端全量 `pytest -q`（`verify_all.ps1` 第 5 步） | **727 passed**，3 warnings，0 failed，无 skip（19 分 42 秒） |
| `pwsh -NoProfile -File scripts/verify_all.ps1` 8 步 | **M9 GATE OK**：docs/历史报告/UAT 36/36/MySQL+Neo4j/不变量 8 类/结构 95/1/29/图投影 144/393 PO=0/备份卫生全部通过 |
| `pnpm verify`（web） | ESLint + tsc + Vitest **30 passed**（3 files）+ build 通过 |
| `PLAYWRIGHT_CHANNEL=chrome pnpm test:e2e` | **11 passed**（workflows 6 + smoke 5，1.6 分钟；修复规则模式下解读抽屉标题重复渲染后重跑） |
| 安全 / 边界 | 真实 live 报告脱敏（不含 prompt / 响应 / 上下文 / 密钥）；无 `.env` 变更或追踪；无新迁移版本；31 张 supply / trade 业务表零变化；Playwright 复跑后已把本地 dev 演示数据库按备份原样恢复（演示快照 3 个、分析任务 131 条等数量与运行前一致） |

### 8.3 收尾注意
- M24 改动已随提交入库；`.gitignore` 已显式放行 `evals/reports/m24_live_multiagent_v1.json` 与 `.md`，真实 12/12 报告随版本库追踪，不再依赖 `git add -f`。
- 真实 live 评测依赖外部 NVIDIA NIM 波动与配额；默认 `ASA_MODEL_MODE=rule` 保持离线可复现，live 失败显式降级 / DEGRADED，不伪造 PASS；不把 12 条结果宣称为全量准确率。
