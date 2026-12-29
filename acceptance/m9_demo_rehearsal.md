# M9 · 演示排练记录与素材（#87）

> 排练时间：2026-12-29 16:45（UTC+8）；基于提交 `61822e5` 的生产构建 `web/dist` + 本地 Runtime `:8030` + 静态代理 `:5174`（Vite 开发服务器在本机后台任务被系统终止，改用构建产物实测，不宣称 Playwright 自动化）。
> 目的：在正式演示前实际走一遍 `docs/12_演示脚本.md` 的页面演示路线并保留可复用截图；排练**没有消费当前 PENDING gate**，留给现场演示。

## 1. 本次排练实际执行的命令与输出

```powershell
# 总门禁（8 步全过）
pwsh -NoProfile -File scripts\verify_all.ps1
# -> exit 0；409 passed, 3 warnings in 636.06s；末尾 M9 GATE OK

# 演示数据准备（dev-only，幂等）
D:\python3.13\python.exe scripts\seed_demo_workflow.py
# -> PRP-099dca142d4586f09527 v2 DRAFT / selected C2 / 3 candidates
# -> alerts: ALT-71b487cb599b733d OPEN、ALT-352086246db64b91 CLAIMED、ALT-0ecd4290f4933f74 CLOSED；effects: 2 条演示记录已存在（复用）
# -> 新建 PENDING gate: G-295177aecd93c461428a / CHG-361d1a7ea6ad9361a7f2（R2 replenishment，¥1,340.00，consumer_generation=2）

# 口径与运行状态复验
D:\python3.13\python.exe -m evals.acceptance_summary --check
# -> FULL 400 CHECK OK: gate=PASS coverage=400/400 gold=319/400 live_uat29=EXECUTED
D:\python3.13\python.exe scripts\check_acceptance.py
# -> ACCEPTANCE MATRIX OK: hubs=44 uat=36/36(v0.3-m9-uat) planned=[] full400=PASS live_uat29=PASS
Invoke-WebRequest http://127.0.0.1:8030/ready -UseBasicParsing
# -> {"status":"ready","database":"ok","reports":"readable","model_mode":"rule"}
```

## 2. 演示路线预演（6–8 分钟）

| 步骤 | 身份 / 页面 | 实际观察（已截图） | 素材 |
| --- | --- | --- | --- |
| 1 | `A-01` 驾驶舱 | API 就绪；OPEN 预警 1；数据健康阻断 0；评测摘要 M7 AVAILABLE、execution rule/scripted 300/300、analysis 18/85、live BLOCKED 如实展示；数据新鲜度 7 域“未登记”不误报红色 | `demo_assets/01_dashboard.png` |
| 2 | `U-2001` 预警与方案 → 预警列表 | 3 条预警：OPEN（PROPOSAL 关联）、CLAIMED（ORDER）、CLOSED（SKU）；可看到认领/关闭/查看方案入口与“认领/关闭需二次确认”说明 | `demo_assets/02_alerts.png` |
| 3 | `U-2001` 预警与方案 → 方案与候选比较 | 查询 `PRP-099dca142d4586f09527`：v2 DRAFT、SNP-000001、`selected_candidate_id=C2`；同快照 3 候选 C1 286000 / C2 248000 已选 / C3 196000（含 non_executable_reason“缺货风险超过策略容忍窗口”） | `demo_assets/03_proposal_candidates.png` |
| 4 | `A-01` 审批与执行 → 待审批队列（1） | 当前 PENDING `G-295177aecd93c461428a / CHG-361d1a7ea6ad9361a7f2` 可点“审批”；已决策行按钮“已决策 / 仅申请人或 EXECUTOR/ADMIN 可触发执行”均为禁用态；队列按租户 MANAGER 范围展示 | `demo_assets/04_approvals_queue.png` |
| 5 | `A-01` 评测看板 | execution rule/scripted 300/300 PASS 与 live BLOCKED（`MISSING_ENV_ASA_LLM_API_KEY`）同页如实展示，页面提示只读、不触发评测 | `demo_assets/05_evaluations_execution.png` |
| 6 | `A-01` 评测看板 → M7 卡片 | M7 多 Agent 评测报告 PASS；JOINT 20/20（rule 10/10 · scripted 10/10）；故障场景 6/6；失败 0；硬门槛全 0（6 项逐项 Tag 显示 0） | `demo_assets/06_evaluations_m7.png` |

**现场可继续的闭环（排练前已验证，现场按需执行）**：`A-01` 打开 PENDING gate 审批抽屉 → 读“审批范围说明”（replenishment 同意默认批准全部 staged SKU，部分批准走 API，拒绝不接受 decision_json）→ 同意 → 二次确认 → 行变 APPROVED 且 A-01 的“触发执行”禁用；切 `U-1005` 到「按变更 ID 查询」查 `CHG-361d1a7ea6ad9361a7f2` → 触发执行 → 二次确认 → 回执 SUCCEEDED / 核对 OK / 对账摘要通过；切 `U-2001` 可继续演示预警认领/关闭。排练前一次完整演练已写入 `acceptance/m9_acceptance.md` 第 6 节（commit `61822e5`）。

## 3. 截图素材清单（均在本目录 `demo_assets/`）

- `01_dashboard.png`：驾驶舱（A-01）
- `02_alerts.png`：预警列表（U-2001）
- `03_proposal_candidates.png`：候选方案比较（U-2001）
- `04_approvals_queue.png`：审批队列（A-01，含当前 PENDING gate）
- `05_evaluations_execution.png`：评测看板执行面（含 live BLOCKED）
- `06_evaluations_m7.png`：M7 多 Agent 评测卡片

> 截图说明：内置无头浏览器视口为 `829×885`，侧栏自动折叠，部分表格需横向滚动；截图为排练原始留证，未做拼接或伪造。演示前如重新运行 `scripts\verify_all.ps1`，请再次执行 `scripts\seed_demo_workflow.py` 并确认 `G-295177aecd93c461428a` 仍为 PENDING（或使用新生成的 gate ID）。

## 4. 现场演示口播要点（与 docs/12、docs/13 对齐）

- 核心链路一句话：看数据 → A01–A08 多 Agent 联合分析并产出证据 → 预警/候选方案 → 双人审批（禁自审、代际、24h 过期）→ X01 唯一执行者受控写 → 回执/回读核对/对账 → 效果观察。
- 数字诚实口径：`execution rule/scripted 300/300`；`analysis 18/85`（冻结 gold 冲突保留）；`graph 20/20 + 攻击 10/10`、冻结 15 条 1/15 保留；`full_400` 覆盖 400/400、历史 gold 319/400、81 条失败单列；`UAT 36/36`；`UAT-29 live 40 条`单列且 `execution_live 300` 仍为历史 BLOCKED；结构 88 表/1 视图/29 触发器。
- 安全边界：A01–A08 零写工具；审批抽屉固定 `decision_json: null` 默认全量批准（部分批准 API）；UI 与 API 双重校验角色、范围与租户；跨用户回执通过变更 ID 查询与对账摘要展示；UNKNOWN 橙色待确认，不自动重放。