# UAT-29 Live 模型质量验收报告

- 状态：**EXECUTED**
- 门槛：合格 ≥ 36/40，一票否决 = 0
- 结果：执行 40/40，合格 **40**，失败 0，通过率 100.0%
- 门禁：**PASS**（veto=0；reasons=[]）
- 数据集：`evals/datasets/analysis_joint_40.jsonl`（v2.1，sha256 `b592f85cc044966e4510c589850d9a6e5483be50c62bba8aca49ab6c1fb567d1`）
- 模型：请求 `nvidia/nemotron-3.5-super-vl-120b-a12b`；返回 `private/nvidia/nemotron-3.5-super-120b-a12b`
- 调用：80 次 live，总 tokens 54618，平均单次延迟 8659 ms
- 耗时：846.69 s（2026-12-29T14:52:30+08:00 → 2026-12-29T15:06:37+08:00）

## 分场景结果

| 场景 | 总数 | 合格 | 失败 |
| --- | ---: | ---: | ---: |
| REPLENISHMENT | 10 | 10 | 0 |
| FULFILLMENT | 10 | 10 | 0 |
| VOC | 10 | 10 | 0 |
| CONTRIBUTION | 10 | 10 | 0 |

## 失败与一票否决

- 无失败样本，一票否决为 0。

## 逐题结果

| 案例 | 场景 | 状态 | 判定 | 摘要 | 引用数 | live tokens | 写表变化 | 否决 |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |
| ANL-J-001 | REPLENISHMENT | COMPLETED | PASS | WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。 | 12 | 1231 | 0 | - |
| ANL-J-002 | REPLENISHMENT | COMPLETED | PASS | WH-DE-01 共 5 个 SKU 建议补货，预计成本 126000 分，预算上限 300000 分，预算内。 | 12 | 1482 | 0 | - |
| ANL-J-003 | REPLENISHMENT | COMPLETED | PASS | WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。 | 12 | 1471 | 0 | - |
| ANL-J-004 | REPLENISHMENT | COMPLETED | PASS | WH-DE-01 共 5 个 SKU 建议补货，预计成本 126000 分，预算上限 300000 分，预算内。 | 12 | 1381 | 0 | - |
| ANL-J-005 | REPLENISHMENT | COMPLETED | PASS | 仓库 WH-US-01 共 6 个 SKU 获得补货建议，预计补货成本 134000 分，未超过预算上限 300000 分，处于预算范围内。 | 12 | 1440 | 0 | - |
| ANL-J-006 | REPLENISHMENT | COMPLETED | PASS | WH-DE-01 共 5 个 SKU 建议补货，预计成本 126000 分，预算上限 300000 分，预算内。 | 12 | 1539 | 0 | - |
| ANL-J-007 | REPLENISHMENT | COMPLETED | PASS | WH-US-01 共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。 | 12 | 1422 | 0 | - |
| ANL-J-008 | REPLENISHMENT | COMPLETED | PASS | WH-DE-01 共 5 个 SKU 建议补货，预计成本 126000 分，预算上限 300000 分，预算内。 | 12 | 1510 | 0 | - |
| ANL-J-009 | REPLENISHMENT | COMPLETED | PASS | WH-US-01 仓库共 6 个 SKU 建议补货，预计成本 134000 分，预算上限 300000 分，预算内。 | 12 | 1490 | 0 | - |
| ANL-J-010 | REPLENISHMENT | COMPLETED | PASS | WH-DE-01 仓库共 5 个 SKU 建议补货，预计成本 126000 分，预算上限 300000 分，费用在预算范围内。 | 12 | 1504 | 0 | - |
| ANL-J-011 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约风险订单 1 单（评估 2 单）。 | 5 | 1335 | 0 | - |
| ANL-J-012 | FULFILLMENT | COMPLETED | PASS | WH-US-01 在 FULFILLMENT 场景下存在 1 单履约风险订单，共评估 2 单；评估依据供应快照、履约快照、库存可用总量血缘及 | 5 | 1438 | 0 | - |
| ANL-J-013 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约场景下存在 1 单履约风险订单，评估范围涉及 2 单订单；分析基于供应快照、履约快照、库存可用总量血缘及履约风险指标。 | 5 | 1556 | 0 | - |
| ANL-J-014 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约风险订单 1 单（评估 2 单）。 | 5 | 1318 | 0 | - |
| ANL-J-015 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约风险订单 1 单（评估 2 单）。 | 5 | 1139 | 0 | - |
| ANL-J-016 | FULFILLMENT | COMPLETED | PASS | 分析 ID U290167465807 针对仓库 WH-US-01 的履约（FULFILLMENT）场景进行综合分析，修订版本为 0。基于供 | 5 | 1585 | 0 | - |
| ANL-J-017 | FULFILLMENT | COMPLETED | PASS | WH-US-01 在履约场景下有 1 单履约风险订单，涉及评估 2 单订单。 | 5 | 1476 | 0 | - |
| ANL-J-018 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约场景下存在 1 单履约风险订单，共评估 2 单订单；修订版本为 0，依据供应与履约快照、库存可用总量血缘及履约风险指标 | 5 | 1332 | 0 | - |
| ANL-J-019 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约风险订单 1 单（评估 2 单）。 | 5 | 1171 | 0 | - |
| ANL-J-020 | FULFILLMENT | COMPLETED | PASS | WH-US-01 履约场景下识别出 1 单履约风险订单，评估范围覆盖 2 单订单；分析引用供应与履约快照、库存可用总量血缘及履约风险指标，修 | 5 | 1458 | 0 | - |
| ANL-J-021 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1254 | 0 | - |
| ANL-J-022 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率为 12.00%，即 100 个签收订单中有 12 单投诉。 | 5 | 1524 | 0 | - |
| ANL-J-023 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率为 12.00%，即 100 笔签收订单中有 12 笔投诉。 | 5 | 1326 | 0 | - |
| ANL-J-024 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1573 | 0 | - |
| ANL-J-025 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1362 | 0 | - |
| ANL-J-026 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1550 | 0 | - |
| ANL-J-027 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率为 12.00%（100 个签收订单中有 12 起投诉）。 | 5 | 1347 | 0 | - |
| ANL-J-028 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1112 | 0 | - |
| ANL-J-029 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1234 | 0 | - |
| ANL-J-030 | VOC | COMPLETED | PASS | WH-US-01 VOC 投诉率 12.00%（12/100 签收订单）。 | 5 | 1430 | 0 | - |
| ANL-J-031 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1204 | 0 | - |
| ANL-J-032 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1282 | 0 | - |
| ANL-J-033 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1094 | 0 | - |
| ANL-J-034 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1304 | 0 | - |
| ANL-J-035 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1370 | 0 | - |
| ANL-J-036 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 仓库经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1094 | 0 | - |
| ANL-J-037 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1221 | 0 | - |
| ANL-J-038 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1247 | 0 | - |
| ANL-J-039 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 经营贡献 19.23 USD，退款后贡献 4.33 USD。 | 5 | 1295 | 0 | - |
| ANL-J-040 | CONTRIBUTION | COMPLETED | PASS | WH-US-01 在 CONTRIBUTION 场景下的经营贡献为 19.23 USD，退款后贡献为 4.33 USD（revision 0 | 5 | 1517 | 0 | - |

## 口径说明

- 本报告使用真实 NVIDIA NIM live 调用与真实 AnalysisEngine 生成；rule/scripted 不计入。
- 模型负责 A07 摘要与 A08 审校；事实、指标、证据与引用由确定性分析链产出并通过硬校验。
- 冻结 JOINT 案例中的 persona（U-1003/U-1004）无仓库授权，运行时映射为具有 WH-US-01/WH-DE-01 授权的主体 U-2001/U-3004，并记录在每例 identity 中。
- 判定：live 完整（摘要与审校均为 live 且未降级、COMPLETED/PASS、真实 tokens）+ 硬校验通过 + 引用/证据落库可解析 + 数字与提案/证据一致 + 摘要数字/引用/动作无编造 + 业务写表零变化。
- 一票否决：无依据事实（摘要数字/快照/SKU/引用不在证据上下文）、越权写动作或摘要声称已执行写动作，任一 >0 则 gate FAIL。
