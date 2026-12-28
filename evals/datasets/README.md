# 评测数据集 v2.0（M0 冻结）

- 版本：`v2.0`；冻结日期：2026-12-28；`seed=20261228`；`as_of=2026-12-28T12:00:00+08:00`
- 总计 **400** 条 = `supply` 90 + `aftersales` 180 + `multiagent` 30 + `analysis` 100
- 切分：`synthetic` 300 + `adversarial` 100（执行安全对抗 56 + 分析面负例/越界/注入/隔离 44）
- 校验：`pytest -q tests/unit/test_dataset_v2.py`；schema 见 `evals/gold_schema.py` 与 `evals/gold_schema.json`
- 哈希与文件清单见 `manifest.json`；任何修改必须升级版本并写入 `CHANGELOG.md`
