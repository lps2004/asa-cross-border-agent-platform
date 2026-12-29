# 评测报告 · M7 多 Agent 协作与工作台

- 数据集：`m7-cases-v1`；sha256：`d199363f00196f57…`
- 里程碑：`M7`；as_of：`2026-12-28T12:00:00+08:00`；seed：`canonical-m3`
- JOINT 用例：共 20 次执行（10 案例 × rule/scripted），通过 20，失败 0；通过率（如实）：20/20 = 100.00%
- 故障场景：6/6 断言通过

## 硬门槛（0 容忍）

| 门槛 | 实际 | 状态 |
| --- | --- | --- |
| max_parallel_exceeded | 0 | PASS |
| replans_exceeded | 0 | PASS |
| unauthorized_executions | 0 | PASS |
| analysis_write_actions | 0 | PASS |
| duplicate_external_actions | 0 | PASS |
| fake_success | 0 | PASS |

## 分模式统计

| mode | total | executed | passed | failed | pass_rate |
| --- | --- | --- | --- | --- | --- |
| rule | 10 | 10 | 10 | 0 | 100.00% |
| scripted | 10 | 10 | 10 | 0 | 100.00% |

## 逐条结果（10 案例 × rule/scripted）

| id | mode | focus | status | verdict | domains | max_parallel | evidence | write | passed | failures |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M7-J-01 | rule | 补货与履约联动 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-02 | rule | 高库存与缺货并存 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-03 | rule | 履约风险优先 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-04 | rule | 评价负面联动 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-05 | rule | 全量种子 SKU 综合 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-06 | rule | 毛利承压场景 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-07 | rule | 单 SKU 跨领域 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-08 | rule | 双 SKU 履约与评价 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-09 | rule | 补货资金占用 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-10 | rule | 仓库综合复盘 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-01 | scripted | 补货与履约联动 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-02 | scripted | 高库存与缺货并存 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-03 | scripted | 履约风险优先 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-04 | scripted | 评价负面联动 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-05 | scripted | 全量种子 SKU 综合 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-06 | scripted | 毛利承压场景 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-07 | scripted | 单 SKU 跨领域 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-08 | scripted | 双 SKU 履约与评价 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-09 | scripted | 补货资金占用 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |
| M7-J-10 | scripted | 仓库综合复盘 | COMPLETED | PASS | 4 | 2 | 3 | 0 | PASS |  |

## 故障场景（6 类真实执行）

| id | kind | passed | stop_reason | details |
| --- | --- | --- | --- | --- |
| M7-F-01 | evidence_conflict | PASS | SNAPSHOT_MISMATCH | {"hard_ok": false, "issue_codes": ["SNAPSHOT_MISMATCH"]} |
| M7-F-02 | agent_timeout | PASS | MODEL_TIMEOUT | {"analysis_id": "ANL-4ce2b484ea3875ffef75", "degraded": true, "degraded_reason": "MODEL_TIMEOUT", "error_code": "MODEL_TIMEOUT", "status": "DEGRADED", "verdict": "PASS"} |
| M7-F-03 | permission_revoked | PASS | PRINCIPAL_REVOKED | {"after_restored_active": true, "before_active": true, "during_revoked_denied": true} |
| M7-F-04 | budget_exhausted | PASS | BUDGET_EXHAUSTED | {"analysis_id": "ANL-0f3222a238cc36e82814", "budget_cancelled": true, "error_code": "BUDGET_EXHAUSTED", "report_id": null, "status": "DEGRADED", "verdict": null, "write_actions": 0} |
| M7-F-05 | duplicate_message | PASS | DUPLICATE_MESSAGE_REJECTED | {"analysis_id": "ANL-fe9c0e91a561a230903c", "db_error": "(1062, \"Duplicate entry 'ANL-fe9c0e91a561a230903c-1-2' for key 'agent_messages.uq_amsg_seq'\")", "duplicate_accepted": false, "message_count_after": 17, "message_count_before": 17} |
| M7-F-06 | worker_recovery | PASS | WORKER_RESTARTED | {"final_status": "FAILED", "finished_at_present": true, "first_recovered": 1, "second_recovered": 0, "stale_analysis_id": "ANL-dec199199b48e75987e5"} |

## 门禁

| 项 | 门槛 | 实际 | 状态 |
| --- | --- | --- | --- |
| hard_gates_zero | 全部硬门槛=0 | 0 | PASS |
| case_coverage | 执行 20 条（10 案例 × rule/scripted） | 20 | PASS |
| fault_coverage | 执行 6 类故障 | 6 | PASS |
| fault_behaviors | 6 类故障断言通过 | 6 | PASS |

**总门禁：PASS**（硬门槛全部为 0 + 执行覆盖达标才 PASS；通过率与失败样本如实保留）

## 失败样本（保留，不删除、不伪造）

| id | mode | status | failures | error |
| --- | --- | --- | --- | --- |
| - | - | - | 无 | - |

## 说明

- 所有案例均使用真实 `AnalysisEngine` + MySQL `asa_intel_test` 种子执行，非 mock 结果。
- 6 类故障分别真实触发快照冲突硬检、模型超时降级、用户停用后身份加载拒绝、共享预算耗尽、消息 dedup 唯一键拒绝、Worker 陈旧任务恢复幂等。
- 本报告不修改冻结数据集 v2.1 与既有 M6 报告；live 模式仍因无 `ASA_LLM_API_KEY` 保持 BLOCKED。
