# 功能验收映射（UAT-01–36，M0 冻结）

- 映射表：`uat_mapping.json`（36 条，版本 `v0.3-m0-frozen`，冻结日期 2026-12-28）。
- 来源：三个学习包大文档 `UAT-01–36`（`docs/08` 对标吸收）；类别、里程碑、评测引用与
  计划测试路径在 M0 冻结，后续里程碑只回填证据，不改映射口径。
- 证据格式：每条 UAT 在 `acceptance/evidence/UAT-XX.json` 记录
  `{uat_id, status, executed_at, commands, results, report_paths, commit}`；
  未执行保持 `PLANNED`，不预填通过。
