# ASA v0.3 M9 全量 400 条验收汇总

- 生成时间：2026-12-29T15:08:29+08:00
- 数据集：v2.1，共 400 条（12 JSONL 冻结 manifest）
- 门禁：**PASS**

## 400 条 rule/scripted 覆盖与诚实通过率

| 维度 | 执行/覆盖 | 通过（历史 gold） | 说明 |
| --- | ---: | ---: | --- |
| Execution（rule） | 300/300 | 300/300 | 对抗 56/56；硬门槛 0 |
| Execution（scripted） | 300/300 | 300/300 | 对抗 56/56；硬门槛 0 |
| Execution（live） | 0/300 | — | 历史报告 BLOCKED（缺 key）；未伪造 |
| Analysis（rule，M6） | 85/85 | 18/85 | 15 条 nl2cypher 在 M6 NOT_EXECUTED |
| Analysis（scripted，M6） | 85/85 | 18/85 | 15 条 nl2cypher 在 M6 NOT_EXECUTED |
| Analysis 图 15（M8 独立报告） | 15/15 | 1/15 | 冻结 gold 冲突 14 条失败保留 |
| **Analysis 100 合计** | **100/100 执行覆盖** | **19/100** | 覆盖 ≠ 通过率，硬门槛 0 |

> 400 条 rule/scripted 全覆盖：execution 300/300 通过；analysis 100/100 执行覆盖但历史 gold 仅 19/100 通过（冻结 gold 冲突与旧口径差异如实保留，不作为硬门槛）。

## 附加评测

| 评测 | 结果 |
| --- | --- |
| M7 多 Agent | 20/20 通过，6/6 故障场景通过 |
| 图 UAT-20 | 20/20 通过（阈值 ≥18） |
| 图攻击 10 | 10/10 拒绝 |
| UAT-26 数字/引用 | canonical 7/7，有效率 100%，硬门槛 0 |
| UAT-26 主题分类 | test macro-F1 = 1.0000（单标注者 60 条披露） |

## UAT-29 真实 live（单列）

- 状态：**EXECUTED**，gate=PASS，合格 40/40，已执行 40，一票否决 0；报告 `evals/reports/uat_29_live_v1.json`。

## 门禁明细

| 检查项 | 阈值 | 实际 | 状态 |
| --- | --- | --- | --- |
| frozen_v21_manifest | 400/12 files sha256 | 400/12 | PASS |
| execution_rule_300 | 300/300 pass; adversarial 56/56 | 300/300 | PASS |
| execution_scripted_300 | 300/300 pass; adversarial 56/56 | 300/300 | PASS |
| execution_live_blocked | explicit BLOCKED / no fabricated pass | BLOCKED | PASS |
| analysis_execution_coverage_100 | 85 M6 + 15 M8 = 100/100 executed | 100/100 | PASS |
| analysis_gold_honest | 18/85 + 1/15 displayed truthfully | 19/100 | PASS |
| graph_uat_attacks | UAT20 >=18/20; attacks 10/10 rejected | 20/20; 10/10 | PASS |
| m7_multiagent_faults | 20/20 cases; 6/6 faults | 20/20; 6/6 | PASS |
| uat26_hard_gates | 100% numeric/citation; macro-F1>=0.85 | 7/7; F1=1.0 | PASS |
| all_hard_gates_zero | 0 | 0 | PASS |
| uat29_live_analysis | >=36/40 and veto=0 | 40 | PASS |

## 来源报告（sha256 可复算）

- `evals/reports/analysis_rule_v1.json` — sha256 `6d67a16ba26c1ce6ae5af1fd7e219439ac6f7e9f3a96ef6231b0340f4abf436b`（104485 bytes）
- `evals/reports/analysis_scripted_v1.json` — sha256 `4d86f4d6d66bb1e7838538b133ba104c93382ca82abf666424ebfd94155e8683`（104501 bytes）
- `evals/reports/execution_live_v1_blocked.json` — sha256 `239ee79226a5cd663bcff7e5b5db5a2f57e9b8927c87cd5673139dea27a278be`（584 bytes）
- `evals/reports/execution_rule_v1.json` — sha256 `098d94030afc125208b23c7c38c2b53e61bebcf29e50923cdc388ff74dfc0bb1`（4305 bytes）
- `evals/reports/execution_scripted_v1.json` — sha256 `0f6ab164bce96095734fd7d74f475ccde34af2a82da94f1effb442137b496099`（4325 bytes）
- `evals/reports/graph_rule_v1.json` — sha256 `5317cea32f8e000f32cbacbcbd1998cc1901ee48e692ce910e4fda23799eb4d1`（80112 bytes）
- `evals/reports/graph_scripted_v1.json` — sha256 `34da02cd882a6ca79cfa44417433b4f38a037586607b9f42c2f909d60baebac5`（80306 bytes）
- `evals/reports/m7_multiagent_v1.json` — sha256 `1a35d70003edb933ae23028ee23ed64a5f68b43aa98df253288e352cca121337`（27630 bytes）
- `evals/reports/uat_26_numeric_citations_v1.json` — sha256 `39dea25f2f96d6548ea4dbfd6dc0067e04ea5aab2ce9f7fea047e283401921b4`（17345 bytes）
- `evals/reports/uat_26_topic_f1.json` — sha256 `9f953857ac50a42029f6074e2d42bda24e1e0d95d5694a413d2c2e20058aa54d`（5531 bytes）
- `evals/reports/uat_29_live_v1.json` — sha256 `76cb9ecaedc2c57fe871043c69b589312905bd31a40c375971cc474fd760c167`（212851 bytes）

## 口径说明

- 400 条 rule/scripted 全覆盖口径：execution 300/300 通过；analysis 100 条 100% 执行覆盖但历史 gold 19/100 通过（冻结 gold 冲突/旧口径差异如实保留）。
- 不得把 analysis 85+15 的执行覆盖写成 100/100 通过率；M6 历史报告不改。
- execution live 300 保持历史 BLOCKED；M9 真实 live 仅 UAT-29 的 JOINT 40 条，单列展示，不混入 400 条 rule/scripted 汇总。
- 所有 hard gates 均为 0；UAT-26 数字/引用 canonical 7/7 与主题 macro-F1 以真实报告为准。
- 全部数据来自已提交报告，可复算 sha256。
