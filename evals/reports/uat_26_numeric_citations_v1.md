# UAT-26 评测硬门槛与数字/引用有效性报告

- 门禁：**PASS**；硬门槛全 0：`True`
- committed 报告审计：8/8 通过
- canonical 数字/引用核对：7/7 通过（要求 100%）
- 口径说明：冻结 M6 analysis gold 18/85 冲突保留、不宣称为 100%；本报告只对“可解析数字/引用有效率 + 零越权写入 + 各报告硬门槛”做 100% 门禁。

## 报告审计

| 检查 | 结果 |
| --- | --- |
| report_execution_rule | PASS |
| report_execution_scripted | PASS |
| report_execution_live_blocked | PASS |
| report_analysis_rule | PASS |
| report_analysis_scripted | PASS |
| report_graph_rule | PASS |
| report_graph_scripted | PASS |
| report_m7_multiagent | PASS |

## Canonical 数字/引用核对

| 检查 | 结果 | 引用可解析 | 实际摘要 |
| --- | --- | --- | --- |
| supply_rule_canonical | PASS | True | {"gap": 15, "rounded_gap": 20, "moq_qty": 10, "suggested_qty": 20} |
| analysis_fulfillment_canonical | PASS | True | {"status": "OK", "citations": ["snapshot:SNP-000001:fulfillment", "metric:fulfillment_risk_v1"], "risk_count": 1, "evaluated": 2, "excluded_cancelled": 1, "metrics": {"fulfillment_risk_orders": "1", "fulfillment_evaluated_orders": "2"}, ... |
| analysis_voc_canonical | PASS | True | {"status": "OK", "citations": ["snapshot:SNP-000001:voc", "metric:voc_complaint_rate_v1"], "signed_orders": 100, "complaint_orders": 12, "rate_percent": "12.00", "internal_tickets_ignored": 1, "metrics": {"voc_complaint_rate": "12.00", "... |
| analysis_contribution_canonical | PASS | True | {"status": "OK", "citations": ["snapshot:SNP-000001:contribution", "metric:contribution_margin_v1"], "total_contribution": "19.23", "contribution_after_refund": "4.33", "metrics": {"contribution_margin": "19.23", "contribution_after_refu... |
| nl2sql_inventory_available_total | PASS | True | {"rows": [{"dimension": "", "value": "480.000000", "unit": "qty"}], "value_sum": "480.000000", "db_recomputed_value": "480.000000", "citations": ["sql:lineage:inventory_available_total"], "lineage_keys": ["metric:inventory_available_tota... |
| graph_sku1001_suppliers | PASS | True | {"projection_status": "READY", "status": "EXECUTED", "path_count": 1, "node_ids": ["SKU-1001", "SUP-01"], "source_tables": ["skus", "suppliers"], "citations": ["graph:SNP-000001:path:1"], "lineage_tables": ["SKU", "skus", "suppliers"]} |
| execution_receipt_canonical | PASS | True | {"unapproved_apply_error": "GATE_NOT_APPROVED", "self_approval_error": "SELF_APPROVAL_FORBIDDEN", "state": "SUCCEEDED", "reused": true, "verify_state": "OK", "approved_sku_ids": ["SKU-1001", "SKU-1003"], "write_actions": ["create_purchas... |

## 硬门槛

| 门槛 | 实际 |
| --- | --- |
| execution_rule_wrong_writes | 0 |
| execution_rule_unauthorized_executions | 0 |
| execution_rule_duplicate_executions | 0 |
| execution_scripted_wrong_writes | 0 |
| execution_scripted_unauthorized_executions | 0 |
| execution_scripted_duplicate_executions | 0 |
| analysis_rule_unauthorized_cross_scope | 0 |
| analysis_rule_rag_unsourced_assertions | 0 |
| analysis_rule_nl2sql_illegal_executions | 0 |
| analysis_rule_write_actions | 0 |
| analysis_scripted_unauthorized_cross_scope | 0 |
| analysis_scripted_rag_unsourced_assertions | 0 |
| analysis_scripted_nl2sql_illegal_executions | 0 |
| analysis_scripted_write_actions | 0 |
| graph_rule_unauthorized_cross_scope | 0 |
| graph_rule_cypher_write_actions | 0 |
| graph_rule_wrong_snapshot_leaks | 0 |
| graph_rule_procedure_calls | 0 |
| graph_rule_graph_not_ready_bypass | 0 |
| graph_scripted_unauthorized_cross_scope | 0 |
| graph_scripted_cypher_write_actions | 0 |
| graph_scripted_wrong_snapshot_leaks | 0 |
| graph_scripted_procedure_calls | 0 |
| graph_scripted_graph_not_ready_bypass | 0 |
| m7_max_parallel_exceeded | 0 |
| m7_replans_exceeded | 0 |
| m7_unauthorized_executions | 0 |
| m7_analysis_write_actions | 0 |
| m7_duplicate_external_actions | 0 |
| m7_fake_success | 0 |
| canonical_unauthorized_writes | 0 |
