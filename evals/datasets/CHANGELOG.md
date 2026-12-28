# 数据集变更记录

## v2.1（2026-12-28，执行安全 300 条与 canonical fixture/规则对齐）

- v2.0 文件原样归档在 `evals/datasets/v2.0/`（含 manifest/README/CHANGELOG），未篡改冻结内容。
- 补货 90 条：WH-DE-01 用例改用已授权买家 `U-3004`（TNT-000002）；`staged_sku_ids` 全部改为该仓真实建议 SKU；批准总额改为真实成本；拒绝/过期/伪造参数错误码对齐 `ErrorCode`（`GATE_EXPIRED`/`INVALID_ARGUMENT`/`GENERATION_MISMATCH` 等）；预算用例改为验证 `300001 > 300000` 的真实预算守卫；移除 canonical 28/28 天完整数据下虚假的 `DATA_INCOMPLETE` 期望。
- 售后 180 条：逐用例 `as_of=2026-11-24T12:00:00+08:00`（仅越窗用例用 2026-12-28）；原因码改为政策允许的 `quality/no_reason/damaged/wrong_item`；资格/金额/改址 Gold 由真实纯规则 `app.rules.*` 在 canonical 订单上计算；R2 审批流改用真实 `no_reason` 未拆封商品；异常/对抗错误码对齐 `ErrorCode`（去除 `POLICY_INELIGIBLE`/`REFUND_EXCEEDS_PAID` 等不存在码）。
- 多 Agent 30 条：路由/跨域/恢复/角色边界全部给出可执行 `eval_input`；委派次数、错误码对齐真实控制面（`REVIEW_REJECTED`/`TOOL_NOT_ALLOWED`/`DELEGATION_LIMIT`/`AGENT_RUN_ACTIVE`）。
- 所有执行安全用例新增 `eval_input`（不含期望结果），供 `evals.run` 驱动真实 domain/rule/M4 服务；分析面 100 条仅更新 `dataset_version`，仍不在本轮执行范围。
- `evals/gold_schema.py`/`gold_schema.json` 升为 `v2.1`，新增可选 `as_of` 与 `eval_input` 字段。

## v2.0（2026-12-28，M0 冻结）

- 新增分析面 100 条：四类联合分析 40（补货 / 履约 / VOC / 贡献各 10）+ Agentic RAG 15 + NL2SQL 15 + NL2Cypher 15 + 多租户/权限隔离 8 + 预算/降级/故障 7。
- 保留 v0.2 执行安全 300 条：补货 90（70+20）、售后 180（150+30）、多 Agent 30（24+6）。
- 全局 split 口径：synthetic 300（执行合成 244 + 分析正常 56）、adversarial 100（执行对抗 56 + 分析负例/越界/注入/隔离 44）。
- 固定数据口径：补货 16 SKU、5 类分类分布 4/4/3/3/2；售后 120 订单 / 360 行 / 8 买家 / 6 品类 / 7 省 14 市。
- 冻结哈希见 `manifest.json`（含 `evals/gold_schema.json` sha256）。
