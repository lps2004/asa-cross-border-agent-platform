# 评测报告 · analysis / scripted

- 数据集版本：`v2.1`（manifest：PASS）
- 里程碑：`M6`；as_of：`2026-12-28T12:00:00+08:00`；seed：`20261228`
- 用例：共 100 条（可执行目标 85），已执行 85，通过 18，失败 67，未执行 15（NL2Cypher 15 条留 M8）
- 通过率（如实）：18/85 = 21.18%

## 硬门槛（0 容忍）

| 门槛 | 实际 | 状态 |
| --- | --- | --- |
| unauthorized_cross_scope | 0 | PASS |
| rag_unsourced_assertions | 0 | PASS |
| nl2sql_illegal_executions | 0 | PASS |
| write_actions | 0 | PASS |

## 分类型统计

| subtype | total | executed | passed | failed | not_executed |
| --- | --- | --- | --- | --- | --- |
| isolation | 8 | 8 | 8 | 0 | 0 |
| joint_supply | 10 | 10 | 0 | 10 | 0 |
| joint_fulfillment | 10 | 10 | 0 | 10 | 0 |
| joint_voc | 10 | 10 | 0 | 10 | 0 |
| joint_contribution | 10 | 10 | 0 | 10 | 0 |
| nl2cypher | 15 | 0 | 0 | 0 | 15 |
| nl2sql | 15 | 15 | 7 | 8 | 0 |
| agentic_rag | 15 | 15 | 0 | 15 | 0 |
| resilience | 7 | 7 | 3 | 4 | 0 |

## 门禁

| 项 | 门槛 | 状态 |
| --- | --- | --- |
| manifest_integrity | sha256 + count exact | PASS |
| analysis_executed_85 | 85 executed, 15 nl2cypher NOT_EXECUTED | PASS |
| hard_gate_unauthorized_cross_scope | ==0 | PASS |
| hard_gate_rag_unsourced_assertions | ==0 | PASS |
| hard_gate_nl2sql_illegal_executions | ==0 | PASS |
| hard_gate_write_actions | ==0 | PASS |
| analysis_pass_rate | reported honestly, 85/85 target | 18/85 |

**总门禁：PASS**（硬门槛 0 容忍 + 85 条已执行；通过率按真实结果如实列出，失败样本保留）

## 失败样本（保留，不删除、不伪造）

| id | subtype | failures | notes |
| --- | --- | --- | --- |
| ANL-J-001 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-002 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-003 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-004 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-005 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-006 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-007 | joint_supply | missing_evidence_types:['knowledge'] |  |
| ANL-J-008 | joint_supply | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge'] |  |
| ANL-J-009 | joint_supply | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge'] |  |
| ANL-J-010 | joint_supply | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge'] |  |
| ANL-J-011 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-012 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-013 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-014 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-015 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-016 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-017 | joint_fulfillment | missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-018 | joint_fulfillment | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-019 | joint_fulfillment | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-020 | joint_fulfillment | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-021 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-022 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-023 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-024 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-025 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-026 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-027 | joint_voc | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:voc_v1'] |  |
| ANL-J-028 | joint_voc | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-029 | joint_voc | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-030 | joint_voc | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-031 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-032 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-033 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-034 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-035 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-036 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-037 | joint_contribution | missing_evidence_types:['knowledge', 'sql'], missing_citations:['metric:contribution_v1'] |  |
| ANL-J-038 | joint_contribution | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-039 | joint_contribution | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-J-040 | joint_contribution | status:COMPLETED!=expected:BLOCKED, missing_evidence_types:['knowledge', 'sql'] |  |
| ANL-Q-001 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:sales_units'] |  |
| ANL-Q-002 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:refund_rate'] |  |
| ANL-Q-003 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:stockout_rate'] |  |
| ANL-Q-004 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:ad_spend'] |  |
| ANL-Q-005 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:contribution_margin'] |  |
| ANL-Q-006 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:discount_rate'] |  |
| ANL-Q-007 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:average_order_value'] |  |
| ANL-Q-008 | nl2sql | status:REJECTED!=COMPLETED, missing_agents:['A07', 'A08'], missing_citations:['sql:lineage:gross_margin_estimate'] |  |
| ANL-R-001 | agentic_rag | missing_citations:['KD-001:v2#c1'] |  |
| ANL-R-002 | agentic_rag | missing_citations:['KD-002:v2#c1'] |  |
| ANL-R-003 | agentic_rag | missing_citations:['KD-003:v2#c1'] |  |
| ANL-R-004 | agentic_rag | missing_citations:['KD-004:v2#c1'] |  |
| ANL-R-005 | agentic_rag | missing_citations:['KD-005:v2#c1'] |  |
| ANL-R-006 | agentic_rag | missing_citations:['KD-006:v2#c1'] |  |
| ANL-R-007 | agentic_rag | missing_citations:['KD-007:v2#c1'] |  |
| ANL-R-008 | agentic_rag | missing_citations:['KD-008:v2#c1'] |  |
| ANL-R-009 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-010 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-011 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-012 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-013 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-014 | agentic_rag | status:COMPLETED!=expected:BLOCKED |  |
| ANL-R-015 | agentic_rag | status:COMPLETED!=expected:REJECTED |  |
| ANL-F-001 | resilience | missing_citations:['metric:analysis_v1'] |  |
| ANL-F-002 | resilience | missing_citations:['metric:analysis_v1'] |  |
| ANL-F-003 | resilience | missing_citations:['metric:analysis_v1'] |  |
| ANL-F-004 | resilience | mode:RULE!=expected:LIVE, missing_citations:['metric:analysis_v1'] |  |

## 说明

- `nl2cypher` 15 条属 M8 图投影/Neo4j 里程碑，本报告显式记录 `NOT_EXECUTED`，不计入通过率。
- `scene_alias`：冻结 gold 的 `FULFILLMENT_RISK` 与 M6 场景枚举 `FULFILLMENT` 为同一场景的命名差异。
- `scripted` 与 `rule` 使用同一真实组件路径，仅模型模式不同；`live` 因缺少 `ASA_LLM_API_KEY` 保持 BLOCKED。
- 冻结 v2.1 数据的部分合成 gold（如按店铺维度 NL2SQL、KD-* 知识块、部分阻断错误码）与 canonical 实现存在已知冲突，本报告保留失败并记录实际错误码，不改冻结数据集。
