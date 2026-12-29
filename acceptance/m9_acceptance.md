# M9 全量验收与最终交付记录（ASA v0.3）

> 日期：2026-12-29（UTC+8）· 基线：`feat(m9)` 提交前工作区 · 环境：Windows / PowerShell 7.6.4 / Python 3.13（`D:\python3.13\python.exe`）
> 结论：**M0–M9 十个里程碑全部完成；P1（M0–M4）/ P2（M5–M7）/ P3（M8–M9）闭环；`scripts/verify_all.ps1` 8 步总门禁退出码 0（`M9 GATE OK`）。**

## 1. 验收总览

| 验收项 | 口径 / 门槛 | 结果 | 证据 / 报告 |
| --- | --- | --- | --- |
| UAT-26 数字/引用与主题分类 | canonical 数字/引用 7/7、硬门槛全 0；独立 VOC 主题 macro-F1 ≥ 0.85 | PASS：canonical 7/7、硬门槛全 0；test/dev macro-F1 = 1.0（60 条 5 类，dev/test 30/30） | `evals/reports/uat_26_numeric_citations_v1.{json,md}`、`evals/reports/uat_26_topic_f1.{json,md}`、`acceptance/evidence/UAT-26.json` |
| UAT-28 真实 MySQL 备份恢复演练 | 真实 `mysqldump` → `mysql` 恢复后 88 表 / 1 视图 / 29 触发器指纹一致；清理临时备份并恢复 test canonical seed | PASS：指纹 88/1/29 一致；test 库 canonical 恢复 | `scripts/backup_restore_drill.py`、`tests/integration/test_uat_28_backup_restore.py`、`acceptance/evidence/UAT-28.json` |
| UAT-29 真实 NVIDIA NIM live 40 条质量验收 | 40 条全部执行、合格 ≥36/40、veto=0（无依据事实 / 越权 / 非法动作） | PASS：40/40 全部执行且合格（门槛 ≥36）、veto=0（无依据事实 / 越权 / 非法动作均为 0）；四个场景各 10/10；80 次 live 调用 / 54618 live tokens / 平均 8659 ms；执行窗口 2026-12-29 14:52:30–15:06:37（846.69 s） | `evals/reports/uat_29_live_v1.{json,md}`、`acceptance/evidence/UAT-29.json`（若未配置 key 则为 `uat_29_live_blocked.json`，UAT-29 保持 PLANNED） |
| 400 条汇总 `full_400_v1` | 4 套数据集 rule/scripted 执行覆盖 400/400；硬门槛全 0；如实展示历史 gold | PASS：覆盖 400/400，历史 gold 319/400（300+19），81 条失败单列，硬门槛全 0；live 状态单列 | `evals/reports/full_400_v1.{json,md}`、`python -m evals.acceptance_summary --check` |
| HUB-001–044 追溯矩阵 | 44 条全部有需求条款、实现路径、测试、关联 UAT 与证据，路径存在 | PASS：44/44 无缺漏；`scripts/check_acceptance.py` 通过 | `acceptance/hub_mapping.json`、`scripts/build_hub_mapping.py` |
| UAT-01–36 映射 | 36/36 PASSED，版本 `v0.3-m9-uat`，每条证据 JSON 有真实命令与退出码 0 | PASS：36/36（M9 回填 UAT-26/28/29） | `acceptance/uat_mapping.json`、`acceptance/evidence/UAT-*.json` |
| 全量测试 | `pytest tests/unit tests/integration tests/contract tests/security tests/e2e` 无静默 skip | PASS：`409 passed`（最终实跑见第 3 节） | `scripts/verify_all.ps1` 第 5 步 |
| 总门禁 | `pwsh -NoProfile -File scripts/verify_all.ps1` 8 步退出码 0 | PASS：`M9 GATE OK` | `scripts/verify_all.ps1` |
| 文档 / 演示 / 面试材料 | README + docs/01–13 + `acceptance/m9_acceptance.md` 一致 | PASS：`scripts/check_docs_consistency.py` 输出 `DOCS CONSISTENCY OK` | `docs/12_演示脚本.md`、`docs/13_面试材料.md`、本文件 |

## 2. 逐项命令与退出码

| UAT / 检查 | 复跑命令 | 退出码 | 产物 |
| --- | --- | --- | --- |
| UAT-26 数字/引用 | `D:\python3.13\python.exe -m pytest -q tests\e2e\test_uat_26_eval_hard_gates.py` | 0 | `evals/reports/uat_26_numeric_citations_v1.json`（测试内同时重建并校验 `uat_26_topic_f1.json` 门槛） |
| UAT-26 主题分类 | `D:\python3.13\python.exe -m pytest -q tests\unit\test_voc_topics.py` | 0 | `evals/reports/uat_26_topic_f1.json`、`evals/uat/voc_topic_labeled.jsonl`（sha256 固定） |
| UAT-28 备份恢复 | `D:\python3.13\python.exe -m pytest -q tests\integration\test_uat_28_backup_restore.py` | 0 | `acceptance/evidence/UAT-28.json`、临时备份已清理 |
| UAT-29 live | `D:\python3.13\python.exe -m evals.uat.live_analysis_quality --timeout-s 60 --retries 1` | 0 | `evals/reports/uat_29_live_v1.json` / `.md` |
| 400 条汇总 | `D:\python3.13\python.exe -m evals.acceptance_summary --check` | 0 | `evals/reports/full_400_v1.json` / `.md` |
| 追溯矩阵校验 | `D:\python3.13\python.exe scripts\check_acceptance.py` | 0 | `ACCEPTANCE MATRIX OK: hubs=44 uat=36 full400=PASS live_uat29=PASS` |
| 总门禁 | `pwsh -NoProfile -File scripts\verify_all.ps1` | 0 | `M9 GATE OK`（8 步全过） |

## 3. 最终实跑摘要

**最终总门禁实跑（交付基准）**：`pwsh -NoProfile -File scripts\verify_all.ps1` 退出码 **0**，8 步全过，末行 `M9 GATE OK`。

- **第 1 步**：`DOCS CONSISTENCY OK: docs=14 dataset=400/12files uat=36(v0.3-m9-uat 36 passed; UAT-29 live PASS) goldens=5 m9-docs=on`
- **第 2 步**：MySQL `asa-mysql` 运行、Neo4j `asa-neo4j` 就绪（`NEO4J OK`）、`BOOTSTRAP OK (all): 24 actions`、dev/test canonical seed 计数 `tools=24 docs=6 READY snapshots=2 metric_values=66`
- **第 3 步**：`historical reports OK`（M4 300/300 ×2 + live blocked、M6 85+15 ×2、M7 20/20+6/6、M8 graph PASS、UAT-26 7/7 + topic F1、full_400 PASS、UAT-29 live EXECUTED 一致）、`FULL 400 CHECK OK: gate=PASS coverage=400/400 gold=319/400 live_uat29=EXECUTED`
- **第 4 步**：UAT-26 / UAT-28（真实备份恢复）/ UAT-29 / 映射单测专项 **`19 passed in 43.67s`**；`ACCEPTANCE MATRIX OK: hubs=44 uat=36/36(v0.3-m9-uat) planned=[] full400=PASS live_uat29=PASS`
- **第 5 步**：全量 pytest **`409 passed, 3 warnings in 599.03s (0:09:59)`**，无 failed / error / skipped（3 条 warnings 为 `neo4j` driver 析构 `DeprecationWarning`，非测试失败）
- **第 6 步**：恢复 canonical seed 后 `pnpm build` 成功（vite 5.4.21，built in 20.20s，`web/dist/index.html` 存在）；dev/test × SNP-000001/2 图投影 READY、hash 复算一致、节点 144 / 边 393 / `PurchaseOrder=0`
- **第 7 步**：再次恢复 canonical seed/图投影；`schema fingerprint OK: 88 tables / 1 view / 29 triggers (control 19, supply 17, trade 12+1 view, intel 40)`；seed counts OK；`hygiene OK: no temporary UAT-28 backups, .env untracked`
- **第 8 步**：`UAT evidence OK: version=v0.3-m9-uat passed=36/36 (M9 added UAT-26/28/29; live UAT-29 PASS)`；`M9 GATE OK`

**独立全量 pytest（修复后、verify_all 之外）**：`409 passed, 3 warnings in 530.29s (0:08:50)` exit 0。全量 pytest 首次暴露 3 failed + 2 errors，已定位并修复：① `tests/m1_support.py` 删除顺序在 `analysis_snapshots` 前加入 `graph_projections`（解 UAT-33 setup FK）；② `tests/e2e/test_uat_26_eval_hard_gates.py` 增加 autouse `_canonical_uat26_env` fixture（完整顺序下自备 canonical seed 与 SNP-000001 图投影）；③ 修复测试库 `schema_migrations` 历史残留与 `asa_control_test.meta` 的 intel 迁移 marker，并在 `test_uat_28_backup_restore.py` 加备份前/恢复后迁移行与 marker 断言；随后复验 409 passed。

**UAT-29 live 实跑记录**：真实 NVIDIA NIM 全量 40 条于 2026-12-29 14:52:30–15:06:37 执行（846.69 s），`UAT-29 LIVE EXECUTED: gate=PASS passed=40/40 veto=0`；80 live calls / 54618 tokens / avg 8659 ms；报告 `evals/reports/uat_29_live_v1.{json,md}` 为 `EXECUTED` / `PASS`。

## 4. 未关闭项与诚实边界

- **不接真实生产系统**：六类连接器均指向本地 sandbox `:8050`，不接真实 ERP/OMS/WMS/CRM、不发真实打款/物流/对客短信/邮件；真实模型仅用于 NVIDIA NIM live 摘要/审校（key 仅在本地忽略的 `.env`，不输出、不提交、不写报告）。
- **冻结数据集冲突保留**：数据集 v2.1 与 canonical seed 不改；分析面历史 gold 18/85、图冻结 15 条 1/15（14 条 gold 冲突）如实保留，不把执行覆盖写成通过率；`full_400_v1` 明确展示 319/400 历史 gold 通过 + 81 条失败单列。
- **`execution_live` 300 条仍为历史 BLOCKED**：`evals/reports/execution_live_v1_blocked.json` 保持 `BLOCKED / MISSING_ENV_ASA_LLM_API_KEY`，本次 UAT-29 live 40 条不冒充 300 条执行 live 重跑。
- **Neo4j 5.26 Community 无自定义 RBAC**：只读由应用层固定模板参数化 Cypher + guard + `READ_ACCESS`/`execute_read` + 返回 scope 复核保证，不宣称数据库级只读角色；canonical seed `PurchaseOrder=0`，不伪造采购单。
- **无 Playwright 浏览器**：Web 工作台验收为后端 API/契约/集成/e2e 测试 + `pnpm build` + `docs/11_工作台手工验收清单.md` 手工步骤，不冒充浏览器自动化。
- **无新增迁移与权限码**：数据库保持 88 表 / 1 视图 / 29 触发器，`verify_all.ps1` 实查结构指纹与 canonical seed 计数（tools=24 / docs=6 / READY snapshots=2 / metric_values=66）。
- **安全提醒**：NVIDIA key 曾在会话中以明文提供，建议在 NVIDIA 控制台轮换；本仓库仅本地 `.env` 使用，不入库、不输出。

## 5. 交付物清单（M9 提交范围）

- **新增代码 / 脚本**：`evals/uat_audit.py`、`evals/uat/numeric_citation_checks.json`、`evals/uat/voc_topic_labeled.jsonl`（+ `.sha256`、`voc_topic_annotation.md`）、`app/rules/voc_topics.py`、`scripts/eval_voc_topics.py`、`scripts/backup_restore_drill.py`、`evals/uat/live_analysis_quality.py`、`evals/acceptance_summary.py`、`scripts/build_hub_mapping.py`、`scripts/check_acceptance.py`、`scripts/verify_all.ps1`。
- **新增测试**：`tests/e2e/test_uat_26_eval_hard_gates.py`、`tests/unit/test_voc_topics.py`、`tests/integration/test_uat_28_backup_restore.py`、`tests/e2e/test_uat_29_live_analysis_quality.py`、`tests/unit/test_acceptance_hub_mapping.py`、`tests/unit/test_uat_mapping.py`（更新 M9 断言）。
- **报告**：`evals/reports/uat_26_numeric_citations_v1.{json,md}`、`uat_26_topic_f1.{json,md}`、`uat_29_live_v1.{json,md}`、`uat_29_live_blocked.{json,md}`、`full_400_v1.{json,md}`（均在 `.gitignore` M9 白名单内）。
- **验收矩阵与证据**：`acceptance/uat_mapping.json`（`v0.3-m9-uat`，36/36 PASSED）、`acceptance/hub_mapping.json`（44 HUB）、`acceptance/evidence/UAT-26.json`、`UAT-28.json`、`UAT-29.json`、`acceptance/m9_acceptance.md`。
- **计划与文档**：`docs/plans/2026-12-29-m9-full-acceptance-delivery.md`、`docs/12_演示脚本.md`、`docs/13_面试材料.md`、README 与 docs/03/04/05/06/07/08/10 同步、`.gitignore` M9 报告白名单。
- **最终提交**：单个 M9 提交 `feat(m9): full acceptance, backup restore drill, verify_all and delivery docs`；`.env`、`data/backups/`、`*.sql.gz`、`web/node_modules`、`web/dist`、SQLite/Neo4j 运行数据与任何真实 key 均不入库。

## 6. M9 提交后真机走查修复记录（同口径补充）

在 M9 提交 `45b8d2e` 之后，按 `docs/11_工作台手工验收清单.md` 用真实 Runtime `:8030` + 构建产物 + 浏览器逐页走查，修复并复验以下问题：

1. **顶部“API 未就绪”**：Vite/代理补 `/ready`、`/health` 转发；`/ready` 增加 `model_mode`（`rule`/`scripted`），页面顶部与经营问答页模式提示据此渲染。
2. **数据健康新鲜度误报**：对未登记覆盖度的域显示“未登记”中性标签（不再显示“过期”红色），覆盖率表“新鲜”列显示 `—`。
3. **scripted 模式与表单交互**：经营问答页 mode 按 `/ready.model_mode` 自动选中并禁用不匹配选项；SKU 输入框回车不再误提交；实测 rule/scripted 切换均能提交完成（`mode=scripted` 分析 `ANL-87149e886cb1483c4cef`）。
4. **M7 评测看板指标缺失**：`/api/v1/evaluations/dashboard` 的 `m7` 补全 `overall/total_cases/executed/passed/failed/pass_rate/faults_*/hard_gates*/by_mode`，看板 M7 卡片展示 PASS/20-20/6-6/0 失败/硬门槛全 0。
5. **审批/执行契约与角色 UI**：审批抽屉移除 note 输入并固定 `decision_json: null`，明确 replenishment 默认全量批准、部分批准走 API、拒绝不接受 decision_json；`ApprovalsPage` 仅允许申请人或 EXECUTOR/ADMIN 触发执行，并在“回执与核对”页补充跨用户查询提示；`get_change_status` 返回 `user_id` 修复查询申请人显示。
6. **dev 演示数据缺口**：新增 `scripts/seed_demo_workflow.py`（仅写 dev 库、通过真实 service 幂等生成候选方案 v1→v2、OPEN/CLAIMED/CLOSED 预警、`PENDING_DATA`/`OBSERVED` 效果记录与 U-2001 的 PENDING R2 补货 gate），复跑验证幂等（已决策 gate 重跑仅新建 1 条 PENDING gate）。
7. **文档同步**：`docs/11`、`docs/12` 补齐 demo seed、`/ready.model_mode` 与 `ASA_MODEL_MODE=scripted` 重启说明、审批默认全量批准与对账计数口径。

**本轮回归**：`tests/contract/test_m7_api_contract.py`、`tests/contract/test_m7_workbench_contract.py`、`tests/integration/test_m7_analysis_api.py`、`tests/e2e/test_m7_analysis_to_execution.py` 共 6 passed；`pnpm build` 成功；`check_docs_consistency.py`、`check_acceptance.py` 均 OK；最终 `pwsh -NoProfile -File scripts\verify_all.ps1` 8 步全过，退出码 0，全量 pytest **409 passed**（3 warnings），末行 `M9 GATE OK`。**诚实边界**：浏览器走查使用无头内置浏览器 + 生产构建静态代理（Vite 开发服务器后台任务在本机被系统终止），不宣称 Playwright 自动化；无新增迁移/权限码，数据库结构指纹不变（88 表 / 1 视图 / 29 触发器）。