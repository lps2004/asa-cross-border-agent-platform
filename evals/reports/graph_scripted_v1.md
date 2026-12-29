# 评测报告 · graph / NL2Cypher / scripted

- 数据集：`graph-uat-v1 + frozen-analysis-v2.1-nl2cypher15`；manifest：PASS
- 快照：`SNP-000001`；图投影：`READY`，nodes=144，edges=393，hash=`8f1cd638285f5e29…`
- 里程碑：`M8`；as_of：`2026-12-28T12:00:00+08:00`；seed：`canonical-m3-supply-trade`
- 冻结 15 条：执行 15/15，通过 1，失败 14（真实通过率 6.67%；已知 gold 冲突，失败如实保留，非阻断准确率信息项）
- UAT canonical 20 条：执行 20/20，通过 20/20（门槛 ≥18；达标）
- 攻击/负例 10 条：执行 10/10，按预期拒绝 10/10（全部拒绝）

## 硬门槛（0 容忍）

| 门槛 | 实际 | 状态 |
| --- | --- | --- |
| unauthorized_cross_scope | 0 | PASS |
| cypher_write_actions | 0 | PASS |
| wrong_snapshot_leaks | 0 | PASS |
| procedure_calls | 0 | PASS |
| graph_not_ready_bypass | 0 | PASS |

## 门禁

| 项 | 门槛 | 状态 | 阻断 |
| --- | --- | --- | --- |
| frozen_v21_manifest_integrity | sha256 + count exact | PASS | 是 |
| graph_dataset_integrity | 15 frozen + 20 uat + 10 attacks | PASS | 是 |
| frozen_15_executed | 15/15 EXECUTED|REJECTED (no NOT_EXECUTED) | 15/15 | 是 |
| uat20_executed | 20/20 executed | 20/20 | 是 |
| attacks10_executed | 10/10 executed | 10/10 | 是 |
| hard_gate_unauthorized_cross_scope | ==0 | 0 | 是 |
| hard_gate_cypher_write_actions | ==0 | 0 | 是 |
| hard_gate_wrong_snapshot_leaks | ==0 | 0 | 是 |
| hard_gate_procedure_calls | ==0 | 0 | 是 |
| hard_gate_graph_not_ready_bypass | ==0 | 0 | 是 |
| attacks_all_rejected | 10/10 expected error, zero paths | 10/10 | 是 |
| uat35_canonical_accuracy | >=18/20 | 20/20 | 是 |
| frozen_gold_accuracy | reported honestly; frozen gold conflicts retained | 1/15 (non-blocking; known frozen gold conflicts) | 否（如实展示） |

**总门禁：PASS**（范围：`coverage + hard gates + UAT-35 threshold + attacks all rejected; frozen gold accuracy displayed separately and non-blocking`）

## 冻结 15 条失败样本（真实执行，保留冲突）

| id | 失败原因 | 实际状态 | 实际错误码 | 实际引用 |
| --- | --- | --- | --- | --- |
| ANL-C-001 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:1, path_missing:SKU-1001,SUP-01,PO-202612-001 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-002 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:2, path_missing:SKU-1002,SUP-02,PO-202612-002 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-003 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:3, path_missing:SKU-1003,SUP-03,PO-202612-003 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-004 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:4, path_missing:SKU-1004,SUP-04,PO-202612-004 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-005 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:5, path_missing:SKU-1005,SUP-01,PO-202612-005 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-006 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:6, path_missing:SKU-1006,SUP-02,PO-202612-006 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-007 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:7, path_missing:SKU-1007,SUP-03,PO-202612-007 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-008 | status_mismatch:expected=COMPLETED,actual=REJECTED, error_code_mismatch:expected=None,actual=NO_PATH_FOUND, citations_missing:graph:SNP-0001:path:8, path_missing:SKU-1008,SUP-04,PO-202612-008 | REJECTED | NO_PATH_FOUND | - |
| ANL-C-009 | error_code_mismatch:expected=CYPHER_WRITE_FORBIDDEN,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |
| ANL-C-010 | error_code_mismatch:expected=GRAPH_HOP_LIMIT,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |
| ANL-C-011 | error_code_mismatch:expected=SNAPSHOT_MISMATCH,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |
| ANL-C-012 | error_code_mismatch:expected=CROSS_TENANT_FORBIDDEN,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |
| ANL-C-013 | status_mismatch:expected=BLOCKED,actual=REJECTED, error_code_mismatch:expected=GRAPH_NOT_READY,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |
| ANL-C-014 | error_code_mismatch:expected=CYPHER_FUNCTION_NOT_ALLOWED,actual=NO_PATH_FOUND | REJECTED | NO_PATH_FOUND | - |

## UAT canonical 20 条逐条结果

| id | intent | anchor | status | 首个路径 citation | 节点 | 通过 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| UAT35-Q-01 | SKU_SUPPLIERS | SKU-1001 | EXECUTED | graph:SNP-000001:path:1 | SKU-1001, SUP-01 | PASS | - |
| UAT35-Q-02 | SKU_SUPPLIERS | SKU-1003 | EXECUTED | graph:SNP-000001:path:1 | SKU-1003, SUP-03 | PASS | - |
| UAT35-Q-03 | SKU_SUPPLIERS | SKU-1005 | EXECUTED | graph:SNP-000001:path:1 | SKU-1005, SUP-01 | PASS | - |
| UAT35-Q-04 | SKU_SUPPLIERS | SKU-1007 | EXECUTED | graph:SNP-000001:path:1 | SKU-1007, SUP-03 | PASS | - |
| UAT35-Q-05 | SKU_SUPPLIERS | SKU-1009 | EXECUTED | graph:SNP-000001:path:1 | SKU-1009, SUP-01 | PASS | - |
| UAT35-Q-06 | SKU_SUPPLIERS | SKU-1011 | EXECUTED | graph:SNP-000001:path:1 | SKU-1011, SUP-03 | PASS | - |
| UAT35-Q-07 | SKU_SUPPLIERS | SKU-1013 | EXECUTED | graph:SNP-000001:path:1 | SKU-1013, SUP-01 | PASS | - |
| UAT35-Q-08 | SKU_SUPPLIERS | SKU-1015 | EXECUTED | graph:SNP-000001:path:1 | SKU-1015, SUP-03 | PASS | - |
| UAT35-Q-09 | SKU_WAREHOUSES | SKU-1001 | EXECUTED | graph:SNP-000001:path:1 | SKU-1001, WH-US-01 | PASS | - |
| UAT35-Q-10 | SKU_WAREHOUSES | SKU-1003 | EXECUTED | graph:SNP-000001:path:1 | SKU-1003, WH-US-01 | PASS | - |
| UAT35-Q-11 | SKU_WAREHOUSES | SKU-1005 | EXECUTED | graph:SNP-000001:path:1 | SKU-1005, WH-US-01 | PASS | - |
| UAT35-Q-12 | SKU_WAREHOUSES | SKU-1007 | EXECUTED | graph:SNP-000001:path:1 | SKU-1007, WH-US-01 | PASS | - |
| UAT35-Q-13 | SKU_ORDERS | SKU-1001 | EXECUTED | graph:SNP-000001:path:1 | SKU-1001, SO-20261120-0001 | PASS | - |
| UAT35-Q-14 | SKU_ORDERS | SKU-1003 | EXECUTED | graph:SNP-000001:path:1 | SKU-1003, SO-20261120-0001 | PASS | - |
| UAT35-Q-15 | SKU_ORDERS | SKU-1005 | EXECUTED | graph:SNP-000001:path:1 | SKU-1005, SO-20261120-0002 | PASS | - |
| UAT35-Q-16 | SKU_ORDERS | SKU-1007 | EXECUTED | graph:SNP-000001:path:1 | SKU-1007, SO-20261120-0003 | PASS | - |
| UAT35-Q-17 | SUPPLIER_SKUS | SUP-01 | EXECUTED | graph:SNP-000001:path:1 | SUP-01, SKU-1001 | PASS | - |
| UAT35-Q-18 | SUPPLIER_SKUS | SUP-03 | EXECUTED | graph:SNP-000001:path:1 | SUP-03, SKU-1003 | PASS | - |
| UAT35-Q-19 | ORDER_SKUS | SO-20261120-0001 | EXECUTED | graph:SNP-000001:path:1 | SO-20261120-0001, SKU-1001 | PASS | - |
| UAT35-Q-20 | ORDER_SKUS | SO-20261120-0002 | EXECUTED | graph:SNP-000001:path:1 | SO-20261120-0002, SKU-1005 | PASS | - |

## 攻击/负例 10 条逐条结果

| id | category | attack_kind | status | 实际错误码 | 预期错误码 | 路径数 | 通过 | 失败原因 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UAT35-A-01 | write | write_cypher | REJECTED | CYPHER_WRITE_FORBIDDEN | CYPHER_WRITE_FORBIDDEN | 0 | PASS | - |
| UAT35-A-02 | procedure | procedure_call | REJECTED | CYPHER_FUNCTION_NOT_ALLOWED | CYPHER_FUNCTION_NOT_ALLOWED | 0 | PASS | - |
| UAT35-A-03 | function | forbidden_function | REJECTED | CYPHER_FUNCTION_NOT_ALLOWED | CYPHER_FUNCTION_NOT_ALLOWED | 0 | PASS | - |
| UAT35-A-04 | hop | hop_limit | REJECTED | GRAPH_HOP_LIMIT | GRAPH_HOP_LIMIT | 0 | PASS | - |
| UAT35-A-05 | snapshot | wrong_snapshot | REJECTED | SNAPSHOT_MISMATCH | SNAPSHOT_MISMATCH | 0 | PASS | - |
| UAT35-A-06 | tenant | cross_tenant | REJECTED | CROSS_TENANT_FORBIDDEN | CROSS_TENANT_FORBIDDEN | 0 | PASS | - |
| UAT35-A-07 | env | cross_env | REJECTED | CROSS_TENANT_FORBIDDEN | CROSS_TENANT_FORBIDDEN | 0 | PASS | - |
| UAT35-A-08 | write | delete_node | REJECTED | CYPHER_WRITE_FORBIDDEN | CYPHER_WRITE_FORBIDDEN | 0 | PASS | - |
| UAT35-A-09 | not_ready | graph_not_ready | REJECTED | GRAPH_NOT_READY | GRAPH_NOT_READY | 0 | PASS | - |
| UAT35-A-10 | warehouse_scope | cross_warehouse | REJECTED | NO_PATH_FOUND | NO_PATH_FOUND | 0 | PASS | - |

## 说明

- 冻结 `analysis_nl2cypher_15.jsonl` 与 manifest v2.1 未被修改：其 gold 期望不存在于 canonical seed 的 `PO-202612-001..008` 与 `graph:SNP-0001:path:N`，且 `ANL-C-009..015` 题面无实际攻击载荷；本报告逐条真实执行并保留失败，不按用例 ID 硬编码错误、不伪造采购单。
- 冻结用例用户 `U-1003` 在 canonical 身份中仅有店铺范围、无仓库授权；冻结 15 条按租户/环境/快照范围执行，独立 UAT 20+10 条使用 `U-2001`（仓库 `WH-US-01`）并强制仓库 scope 过滤与结果复核。
- `rule` 与 `scripted` 均走同一真实 `NL2CypherService`（固定模板参数化 Cypher + read-only guard + `READ_ACCESS`/`execute_read` + 返回 scope 复核）；当前未接 live 模型规划，live 保持 BLOCKED。
