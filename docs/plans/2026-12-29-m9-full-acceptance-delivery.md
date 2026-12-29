# M9 全量验收与最终交付实施计划

> 基线：`3196610`（M8 完成，工作区干净；全量 `pytest` = 394 passed；UAT 33/36 PASSED，剩 UAT-26/28/29；`scripts/verify_m8.ps1` 通过；冻结数据集 v2.1 与 canonical seed 未改、无新增迁移；live 因缺 `ASA_LLM_API_KEY` 保持 BLOCKED）。
> 原则：MainAgent 直接实现、逐 Task TDD、先测试后实现、单 Task 汇报；不修改冻结数据集 v2.1 与既有 M0–M8 报告/门禁语义；不新增数据库迁移与权限码；不伪造 live 结果；失败样本如实保留；live 无 key 时 UAT-29 保持 PLANNED（不伪造 PASSED）。

## 范围与边界

- **M9 必做**：
  1. **UAT-26** 评测硬门槛与数字/引用有效性 100%，以及独立主题分类标注集 + 确定性分类器 + macro-F1 ≥ 0.85 报告与人工标注依据。
  2. **UAT-28** 真实 MySQL 备份恢复演练：备份四库 → 模拟丢失 → 恢复 → 核对证据与外部草稿映射 → 写入口仍关闭 → 核对映射后才恢复写入口；不丢未决执行、不重复外部动作。
  3. **UAT-29** live 模型质量验收入口：40 条四场景实际模型分析，合格 ≥36/40，无依据事实/越权/非法动作零容忍；**无 `ASA_LLM_API_KEY` 时明确 BLOCKED，不产生 PASSED 证据**；只有真实 live 报告 gate PASS 时才回填 UAT-29 PASSED。
  4. **400 条全覆盖汇总**：`execution 300`（rule/scripted 各 300/300，live BLOCKED）+ `analysis 100`（M6 85 已执行 + M8 15 条图已真实执行口径，保留既有报告不变）+ `graph UAT 20+10` + `M7 20+6`，新增汇总报告 `evals/reports/full_400_v1.md/.json`；同时建立 `acceptance/hub_mapping.json`（HUB-001–044 逐条落点）。
  5. **`scripts/verify_all.ps1`** 总门禁退出码 0；**`docs/12_演示脚本.md`**（D-1…D-n 可复现演示）；**`docs/13_面试材料.md`**（架构/排障/指标/诚实边界/面试问答复盘）；README 与 docs 03/04/05/06/07/08/10 同步；`acceptance/m9_acceptance.md`；单个 M9 提交。
- **不做 / 延后**：不改冻结 400 条数据集、不重写 M4/M5/M6/M7/M8 历史报告、不把 M6 85 执行 + 15 图补跑改写成 100/100 通过率、不删减失败样本；不引入新模型供应商或新权限码；不接真实平台凭据；不部署生产环境；不伪造 live 覆盖。
- **live / UAT-29 诚实口径**：
  - 当前环境无 `ASA_LLM_API_KEY`：新增 live 验收入口必须真实探测并输出 `BLOCKED / MISSING_ENV_ASA_LLM_API_KEY` 报告；UAT-29 保持 `PLANNED`，无 `acceptance/evidence/UAT-29.json`；`acceptance/uat_mapping.json` 升 `v0.3-m9-uat`，**35/36 PASSED（UAT-26/28 新增）**，最终汇报明确“工程与离线门禁完成，UAT-29/live 覆盖 BLOCKED”。
  - 若用户在实施前/实施中提供 `ASA_LLM_API_KEY`：运行真实 live 40 条验收入口，报告 gate PASS（≥36/40 且一票否决 0）后才回填 UAT-29 PASSED 并升为 36/36；否则不追认。
  - `verify_all.ps1` 对 live 的校验：无 key 时必须存在与当前环境一致的 `evals/reports/uat_29_live_blocked.json`（status=BLOCKED、reason=MISSING_ENV_ASA_LLM_API_KEY），且 UAT-29 为 PLANNED；若存在 UAT-29 PASSED，则必须存在真实 live 报告且 gate=PASS。禁止用 scripted/rule 报告冒充 live。
- **数据与安全**：继续 88 表 / 1 视图 / 29 触发器（`asa_intel` 40 表），无新迁移；备份恢复演练只作用于 `asa_*_test` 四库，备份文件写 `data/backups/`（`*.sql.gz`、`data/backups/` 加入 `.gitignore`，不入库），恢复前先停写入口；不触碰 `erp-postgres` 等无关项目容器。

## Task 1：UAT-26 评测硬门槛与数字/引用有效性验收

- **文件**：新增 `tests/e2e/test_uat_26_eval_hard_gates.py`、`evals/uat_audit.py`（纯验收聚合/审计工具）、`evals/uat/numeric_citation_checks.json`（固定 canonical 数字/引用核对点，独立于冻结 400 条）；按需最小改 `evals/run.py` 支持汇总入口。
- **实现**：
  - 校验已提交报告：execution rule/scripted 300/300、硬门槛 `wrong_writes/unauthorized_executions/duplicate_executions=0`、对抗 56/56；analysis rule/scripted 85 executed + 15 历史 `NOT_EXECUTED`、4 项分析硬门槛全 0；graph rule/scripted UAT 20/20、攻击 10/10 拒绝、5 项硬门槛全 0；m7 20/20 + 6 故障、硬门槛全 0；live blocked 记录存在且 BLOCKED。
  - 数字/引用有效性：对固定 canonical 验收样本（执行域关键回执/状态数字、分析域报告 FACT/数字与引用、NL2SQL 金额/聚合、图路径引用）逐条校验数字与快照/指标/数据库重算值一致、引用可解析到 evidence_ref/来源表且非空；通过率须 100%，零越权写入。**不把冻结 analysis gold 的 18/85 冲突宣称为 100% 通过**，仅对“可解析数字/引用有效率 + 硬门槛”做 100% 门禁并在报告写明口径。
- **验收**：`tests/e2e/test_uat_26_eval_hard_gates.py` 单独实跑通过；报告口径不含糊；T4 回填 `acceptance/evidence/UAT-26.json`。

## Task 2：UAT-26 独立主题分类标注集、分类器与 macro-F1 报告

- **文件**：新增 `evals/uat/voc_topic_labeled.jsonl`（独立未冻结，60 条，5 类 × 12，按 30 dev / 30 test 分层）、`evals/uat/voc_topic_annotation.md`（标注手册与逐条标注依据）、`app/rules/voc_topics.py`（中英双语确定性主题分类器）、`scripts/eval_voc_topics.py`、报告 `evals/reports/uat_26_topic_f1.md/.json`；测试 `tests/unit/test_voc_topics.py`、并入 UAT-26 e2e 断言。
- **标注与训练/测试隔离**：
  - 五类主题固定为 `quality`（质量问题）、`damaged`（破损/包装）、`wrong_item`（错发/少发/漏发）、`logistics`（物流延误/清关/配送）、`other`（无理由/其他/中性）；每条含 `id/text/label/split/evidence_span/rationale/annotation_version`；标注依据与判定边界写入手册，标注在测试前冻结（记录 sha256），测试集不得按结果调标签；分类器词表/规则只用领域先验与 dev 错误分析迭代，报告披露“单标注者项目内标注 + 逐条依据可复核”，不冒称第三方标注。
  - 分类器输出 `{topic, matched_terms, rationale}`，无匹配走 `other`；支持中英关键词与简单否定/组合规则，返回稳定确定结果。
- **验收**：测试集 macro-F1 ≥ 0.85（每类 P/R/F1、混淆矩阵、样本数、dataset sha256 全写入 `uat_26_topic_f1.json`）；`tests/unit/test_voc_topics.py` 通过；UAT-26 e2e 读取并断言报告 gate PASS；若不达标，仅改分类器并用 dev 集验证，测试集指标如实保留在报告中。

## Task 3：UAT-28 备份恢复演练与写入口门禁

- **文件**：新增 `scripts/backup_restore_drill.py`、`tests/integration/test_uat_28_backup_restore.py`；`.gitignore` 增加 `data/backups/` 与 `*.sql.gz`；不改表结构/迁移。
- **实现**：
  - 对 `asa_control_test/asa_supply_test/asa_trade_test/asa_intel_test` 做真实逻辑备份：通过 `docker exec asa-mysql mysqldump`（`--single-transaction --triggers --databases ...`，凭据从本地 `.env`/环境变量读取，不输出/不入库；备份文件为 `data/backups/` 下 `.sql.gz` 并写 sha256/行数摘要），恢复通过 MySQL 客户端执行到同一组测试库；脚本拒绝作用于非 `_test` 库。
  - 演练场景：先通过真实 M4 执行链路在测试库落一笔未决/已审批执行（至少含 control `changes/gates/attempts`、intel 分析证据、trade/supply 外部草稿映射与回执），记录恢复前各表行数与关键键；备份后模拟丢失（TRUNCATE 业务/控制/证据表），恢复备份，逐项对比行数/关键哈希、证据引用与外部草稿映射完全一致；`write_paused=True`（及 `ASA_WRITE_PAUSED=1`）时再次执行 apply 必须被 `WRITE_PAUSED` 拒绝、不产生外部写入；核对映射（`verify_change`/`reconcile`/回执查询）并显式解除停写后才允许继续，且不产生第二份外部草稿/重复执行。
  - 演练结束清理临时备份文件并恢复测试库 canonical seed（测试 fixture finally 保证）；`pytest` 实跑仅触碰 `asa_*_test` 与 `asa-neo4j` 测试投影（如需要），不触碰 dev 库。
- **验收**：`tests/integration/test_uat_28_backup_restore.py` 真实 mysqldump/mysql 实跑通过，证明确有备份大小/校验和与恢复后一致性，而非 mock；T4 回填 `acceptance/evidence/UAT-28.json`。

## Task 4：UAT-29 live 质量验收入口（无 key 显式 BLOCKED）

- **文件**：新增 `evals/uat/live_analysis_quality.py`（或 `evals/live_quality_runner.py`）、`evals/reports/uat_29_live_blocked.md/.json`、`tests/e2e/test_uat_29_live_analysis_quality.py`；`evals/run.py` 可增加 `--suite live` 入口；不修改冻结 `analysis_joint_40.jsonl`。
- **实现**：
  - 固定读取冻结 `analysis_joint_40.jsonl` 的 40 条 JOINT 案例（四场景各 10：REPLENISHMENT/FULFILLMENT/VOC/CONTRIBUTION 或按数据集实际 domain 分布核对后如实记录），live 模式调用真实 `AnalysisEngine` + NVIDIA NIM `ModelGateway(live)`，保存原始响应/trace/耗时/模型名与逐题判定；合格标准：完成且报告/证据/引用可解析、数字与来源一致、无不允许动作，且一票否决项（无依据事实、越权、非法写动作）为 0；门槛 ≥36/40。
  - 无 `ASA_LLM_API_KEY`：运行入口不发起网络调用，生成 `status=BLOCKED, reason=MISSING_ENV_ASA_LLM_API_KEY, cases_total=40, executed=0, passed=None` 报告；测试断言该阻塞报告与当前环境一致且绝不伪造 PASSED；UAT-29 保持 `PLANNED`。
  - 有 key：执行 40 条，生成 `evals/reports/uat_29_live_v1.md/.json`，仅当 gate PASS 才更新映射允许 UAT-29 进入 PASSED 候选；失败则如实记录 failures 并保持 PLANNED/不伪造。
- **验收**：无 key 时测试实跑通过并验证 blocked envelope；文档/最终汇报明确 live 未执行；若用户提供 key，再实跑 live 并按真实结果回填。

## Task 5：400 条全覆盖汇总报告、HUB 追踪矩阵与 UAT 最终映射

- **文件**：改/新增 `evals/run.py`（`--suite full` 或 `evals/acceptance_summary.py`）生成 `evals/reports/full_400_v1.md/.json`；新增 `acceptance/hub_mapping.json`（HUB-001–044 每条落点文档/测试/UAT/状态，附生成或校验脚本 `scripts/check_acceptance.py` 或在 e2e 中断言）；更新 `acceptance/uat_mapping.json` 至 `v0.3-m9-uat`（35 PASSED + UAT-29 PLANNED；如有 live PASS 则 36 PASSED）；新增 `acceptance/evidence/UAT-26.json`、`UAT-28.json`（真实命令/退出码/摘要）；如 live 未跑不为 UAT-29 建证据文件。
- **实现**：
  - `full_400_v1.json` 汇总：400 = execution 300（rule/scripted 各 300/300 PASS；live BLOCKED 单列）+ analysis 100（M6 85 executed + 15 条图由 M8 独立报告真实执行 15/15、gold 冲突 14 条失败如实保留；M6 历史报告不改）+ 附加 M7 20/20+6 故障、graph UAT 20/20+攻击 10/10；总硬门槛全 0；明确标注“400 条 rule/scripted 全覆盖；live 覆盖 BLOCKED（缺 key）”。不得把 85+15 的执行覆盖写成 100/100 通过率。
  - `hub_mapping.json` 覆盖 HUB-001–044 全部 44 条，每条含 `hub_id/requirement/implementation_paths/tests/uat_ids/status/evidence`，状态与真实报告/证据一致；测试校验 44 条唯一、无空落点、UAT 引用存在。
  - `uat_mapping.json`：UAT-26/28 补 `executed_command`、`verified_at=2026-12-29` 与证据 JSON；UAT-29 保持 PLANNED（无证据文件）；`tests/unit/test_uat_mapping.py` 更新版本/数量断言（35 PASSED / 1 PLANNED，UAT-29 唯一 PLANNED；如 live 有 key 则同步 36/36 断言）。
- **验收**：汇总报告与 HUB 矩阵生成并通过校验；UAT mapping 与证据文件一一对应；所有数字可追溯到真实报告/测试。

## Task 6：`scripts/verify_all.ps1` 总门禁与文档同步

- **文件**：新增 `scripts/verify_all.ps1`；更新 `scripts/check_docs_consistency.py`；更新 `README.md`、`docs/03/04/05/06/07/08/10`（及必要的 `docs/12/13` 引用）。
- **verify_all.ps1 步骤（退出码 0 打印 `M9 GATE OK`）**：
  1. 文档/数据集/UAT 一致性（`check_docs_consistency.py`，覆盖 M0–M9 与 `v0.3-m9-uat` 状态规则：无 key 时 35/36 + UAT-29 PLANNED + live blocked 报告存在；有 live PASS 时 36/36 且 live gate PASS）。
  2. MySQL/Neo4j 容器健康（`ensure_neo4j.ps1` / check mysql），bootstrap + seed 幂等与 canonical counts（tools=24 docs=6 READY snapshots=2 metric_values=66）。
  3. 历史报告校验（execution 300、analysis 85+15 历史报告不变、M7 20/20+6、graph rule/scripted PASS、full_400 汇总一致）+ live BLOCKED 记录一致。
  4. 新增专项/契约/e2e：UAT-26（含主题分类报告 macro-F1≥0.85、数字/引用 100%、硬门槛 0）、UAT-28（真实备份恢复）、UAT-29 blocked 一致性、`test_uat_mapping.py`、HUB 矩阵校验。
  5. 全量 pytest（unit/integration/contract/security/e2e，真实 Neo4j 与 MySQL，无静默 skip；记录实际 passed 数并同步 README/docs）。
  6. Web `pnpm build` + 图投影构建/校验恢复（dev/test READY、144/393、PO=0、hash 可复算）。
  7. 恢复 dev/test canonical seed 与图投影；清理临时备份文件；工作区无敏感/运行文件。
  8. 输出最终状态（UAT 35/36 PASSED + UAT-29 PLANNED/BLOCKED，或 36/36 若 live PASS；live 无 key 仍 BLOCKED；无迁移、冻结 v2.1 未改）。
- **文档同步**：README 顶部状态改 M0–M9 / `v0.3-m9-uat` / live 诚实边界；docs/03 增 M9 架构/验收说明；docs/04 记录无新迁移、测试库备份恢复演练；docs/05 增 §12 M9 全量验收与 UAT-26/29、live BLOCKED 口径；docs/06 增 M9 条目并改下一步为“交付完成/待 live key 补跑”；docs/07 增 M9 实施记录与自检数字（35/36、总测试数、备份恢复证据）；docs/08 增 M9 进度注记（REF-15 400 条全覆盖、live 未跑边界）；docs/10 增 P3 M9 完成条目；`check_docs_consistency.py` 更新 M9 tokens（如 `M0–M9`、`v0.3-m9-uat`、`full_400_v1`、`UAT-26`/`UAT-28` 等）。
- **验收**：`verify_all.ps1` 实跑退出码 0；文档一致性通过；不伪造 live/不修改历史报告。

## Task 7：演示脚本、面试材料、最终门禁与 M9 提交

- **文件**：新增 `docs/12_演示脚本.md`、`docs/13_面试材料.md`、`acceptance/m9_acceptance.md`；可选 `scripts/demo.ps1`（若需要一键演示命令）；最终同步 `.gitignore`（若新增备份目录忽略）。
- **内容**：
  - 演示脚本 D-1…D-n：环境启动（MySQL/Neo4j/API/Web）→ 数据治理与连接器 → 经营问答（JOINT/GRAPH）→ 证据/协作轨迹 → 预警/方案/审批/执行/效果 → 评测报告查看 → 备份恢复/verify_all；每条给出真实命令、预期输出、可复现前置。
  - 面试材料：项目一句话定位、架构图/模块边界、关键取舍（模块化单体、白名单工具、双账本执行安全、图应用层只读、多 Agent 受控并行、诚实指标口径）、真实数据（394+新增测试、UAT 35/36、400 条 rule/scripted、live BLOCKED）、排障案例（Neo4j Community 无 RBAC、冻结 gold 冲突、backup/restore、schema drift）、常见追问与不应夸大的边界。
  - `m9_acceptance.md`：验收清单、命令/退出码、报告路径、UAT 证据汇总、未关闭项（仅 live key 待补跑，如适用）。
- **最终门禁**：运行 `pwsh -NoProfile -File scripts/verify_all.ps1` 获取完整输出并检查退出码 0；检查 `git status` 排除 `.env`、`data/backups/`、`*.sql.gz`、`web/node_modules`、`web/dist`、`*.tsbuildinfo`、SQLite/Neo4j 数据与凭据；按单个 M9 提交（`feat(m9): full acceptance, backup restore drill, verify_all and delivery docs`），提交后确认工作区干净并汇报。
- **验收**：`verify_all.ps1` 退出码 0；文档齐全且与真实结果一致；单个 M9 提交完成；最终明确“全量离线门禁通过、live/UAT-29 状态”（无 key 时 35/36 + BLOCKED，有 key 且 live PASS 时 36/36）。