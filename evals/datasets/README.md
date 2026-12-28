# 评测数据集 v2.1（执行安全对齐版）

- 版本：`v2.1`；冻结日期：2026-12-28；`seed=20261228`；补货 `as_of=2026-12-28T12:00:00+08:00`，售后 `as_of=2026-11-24T12:00:00+08:00`
- 总计 **400** 条 = `supply` 90 + `aftersales` 180 + `multiagent` 30 + `analysis` 100
- 切分：`synthetic` 300 + `adversarial` 100
- v2.0 原始冻结文件保留在 `evals/datasets/v2.0/`；变更见 `CHANGELOG.md`
- 执行安全 300 条均带结构化 `eval_input`，由 `python -m evals.run --suite execution --mode rule|scripted` 实跑
- 校验：`pytest -q tests/unit/test_dataset_v2.py`；schema 见 `evals/gold_schema.py` 与 `evals/gold_schema.json`
