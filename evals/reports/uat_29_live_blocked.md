# UAT-29 Live 模型质量验收（BLOCKED）

- 状态：**BLOCKED**
- 原因：`MISSING_ENV_ASA_LLM_API_KEY`
- 数据集：`evals/datasets/analysis_joint_40.jsonl`（v2.1，sha256 `b592f85cc044966e4510c589850d9a6e5483be50c62bba8aca49ab6c1fb567d1`）
- 用例：总计 40，已执行 0，通过 None
- 场景分布：{"REPLENISHMENT": 10, "FULFILLMENT": 10, "VOC": 10, "CONTRIBUTION": 10}
- 生成时间：2026-12-29T14:50:05+08:00

## 诚实边界

- 当前环境缺少 `ASA_LLM_API_KEY`，入口不发起网络调用，仅输出阻塞信封。
- UAT-29 保持 `PLANNED`；禁止用 rule/scripted 结果冒充 live，禁止生成 PASSED 证据。
