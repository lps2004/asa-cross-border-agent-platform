# 功能验收映射（M9 冻结矩阵 + M20–M24 增量）

- **M9 冻结矩阵（不修改）**
  - `uat_mapping.json`：36 条 UAT（当前版本 `v0.3-m9-uat`，36/36 PASSED；字段口径在 M0 冻结，后续里程碑只回填证据，不改映射口径）。
  - `hub_mapping.json`：HUB-001–044 覆盖映射（`v0.3-m9-hub`）；2027-01-01 AnalysisEngine 模块拆分后仅将 7 处 `implementation_paths` 中的 `app/agents/engine.py` 更新为 `app/agents/engine/engine.py`（保持文件可追溯；ID、需求、状态、测试与证据口径不变）。
  - `m9_acceptance.md` / `m9_demo_rehearsal.md`：M9 全量验收与演示排练记录。
  - 证据格式：每条 UAT 在 `acceptance/evidence/UAT-XX.json` 记录 `uat_id / status / verified_at / command / result / scenario / test_file` 等字段；未执行保持 `PLANNED`，不预填通过。该目录只允许 `.gitkeep` 与已 PASSED 的 UAT JSON。
- **M20–M24 增量映射（不改 UAT-36 / HUB-44 冻结口径）**
  - 机器可读：`m20_m24_mapping.json`（17 项，版本 `v0.3-m20-m24-incremental`，全部 `PASSED`，基线提交 `4308aad`）。
  - 阅读版：`m20_m24_incremental_acceptance.md`（逐项能力、验收要点、自动化证据、整包门禁与复核命令）。
  - 覆盖 M20 采购履约闭环、M21 执行前预演 + Agent 补货规划、M22 经营视图 + 选品评估、M23 竞品差异与调整建议、M24 受控 live 多 Agent 专家 / 输出守卫 / 独立 12 条 live 评测与页内 Agent 解读。
- **校验入口**
  - `python scripts/check_acceptance.py`：校验 M9 冻结矩阵、full_400 摘要，并校验 M20–M24 映射文件存在、ID 唯一、M20–M24 全覆盖、M24 live 报告数字与固定集 sha256 绑定、文档包含全部增量 ID 与关键实测口径。
  - `python scripts/check_docs_consistency.py`：校验文档口径与本增量映射一致。
