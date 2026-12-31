# 补货需求时效与超时重算设计（v5）

日期：2026-12-31
状态：已确认并已实现（2026-12-31，见 §12）
目标策略版本：`SP-2027-04-v5`（继承 v4；v1 / v2 / v3 / v4 规则保持冻结）

## 1. 背景与问题

当前补货链路已有 4 层时效/一致性保护：

| 约束 | 当前规则 | 缺口 |
| --- | --- | --- |
| 审批 Gate | 补货 R2 默认 24h 过期（`approval_ttl_minutes=1440`） | 24h 内都算有效，哪怕需求已经算出来很久 |
| 批准后执行窗口 | 批准后默认 15min（`apply_window_minutes=15`） | 只约束“批准 → 执行”，不约束“需求本身是否仍成立” |
| 数据版本 | 快照 `version/hash` 变化报 `SNAPSHOT_CHANGED`；SKU/单价/数量/运输方式漂移报 `APPROVAL_MISMATCH` | 能拒绝执行，但提交后没有“需求有效期”概念，过期后也不会给出重算指引 |
| 数据新鲜度 | 源数据超过 48h 判 `STALE`，阻断新快照构建 | 门槛在“数据源”，不覆盖“已提交补货需求”的寿命 |

结果：一条补货需求在 23:59 提交并审批，只要快照哈希没变，仍然可以按提交时的 `as_of` 计算到货日并执行；需求是否还值得补、补多少，没有独立的时效判断。

v5 要补上的核心语义：

> **补货需求从提交那一刻起只在有限时间内成立。超过有效期，必须按最新快照重新计算补货需求；旧需求不能继续审批或执行。**

## 2. 目标与非目标

### 2.1 目标

1. 为补货需求新增独立的有效期 `demand_valid_until`，与“审批有效期”“批准后执行窗口”分开建模。
2. 明确三只时钟的关系，提交、审批、执行三个入口统一按最严截止时间校验。
3. 超时或数据漂移时：旧需求失效并落库，返回明确错误码，给出只读重算结果与差异，引导重新提交。
4. 补货工作台、审批队列、执行回执展示对应截止时间、过期状态与重算入口。
5. 保留 v1–v4 冻结规则与历史数据语义，采用新策略版本 `SP-2027-04-v5` 渐进升级。
6. 保持人工审批边界：重算只能产生新建议，**不能自动批准、不能自动执行**。

### 2.2 非目标

- 不改退款、改址、工单等其他动作的时效规则。
- 不接真实采购平台/ERP 写操作，不自动下采购单。
- 不改 v1–v4 规则文件与既有快照数据；不回填历史 change 的有效期。
- 不改变“审批有效期 24h / 执行窗口 15min”的既有含义。
- 不在本阶段用真实系统时间硬比较冻结演示快照的 `latest_order_date`（原因见 §4.3）。

## 3. 三只时钟与有效期模型

### 3.1 三只时钟

| 时钟 | 起点 | 时长 | 字段/来源 | 过期结果 |
| --- | --- | --- | --- | --- |
| 需求有效期（v5 新增） | 补货需求**提交**（stage）时刻 | `proposal_ttl_minutes`（紧急场景 `urgent_proposal_ttl_minutes`） | `changes.demand_valid_until`，同时写入 change payload | change/gate `EXPIRED`；task `BLOCKED / PROPOSAL_EXPIRED`；错误码 `PLAN_EXPIRED` |
| 审批有效期（不变） | Gate 创建时刻 | `approval_ttl_minutes=1440` | `gates.expires_at` | 既有 `GATE_EXPIRED` |
| 批准后执行窗口（不变） | 审批通过（decide）时刻 | `apply_window_minutes=15` | `gates.apply_expires_at` | 既有 `APPROVAL_APPLY_EXPIRED` |

> 为什么需求有效期从“提交”开始，而不是从“补货工作台刷新”开始？
> 工作台是只读实时计算，没有形成待审批需求；只有 stage 生成 change + gate 后，才存在“人准备审批的这条补货需求”。从提交起计时，避免反复刷新页面获得无限续期。

### 3.2 v5 策略参数

`ReplenishmentPolicyV5 extends ReplenishmentPolicyV4`，仅新增时效参数，补货数量/运输方式/成本数学全部继承 v4：

| 参数 | 建议默认值 | 说明 |
| --- | --- | --- |
| `version` | `SP-2027-04-v5` | 新策略版本，旧版本冻结 |
| `proposal_ttl_minutes` | `240`（4 小时） | 常规补货需求有效期 |
| `urgent_proposal_ttl_minutes` | `60`（1 小时） | 需求行中存在 `order_urgent=true` 或 `arrival_after_stockout=true` 时，整条需求使用紧急有效期 |

规则：

1. 一条补货需求包含多个 SKU 时，取整条需求的最短时长：`ttl = urgent ? 60 : 240`。
2. `demand_valid_until = staged_at + ttl`（服务端本地时间，与现有 `now_db()` 的 naive datetime 保持一致）。
3. 提交后不因审批通过、部分批准或等待执行而延长；部分批准的子集同样受同一个 `demand_valid_until` 约束。
4. 补货工作台本身不产生 `demand_valid_until`，只展示当前策略的 TTL 说明与“提交后开始计时”的提示。

### 3.3 实际可执行截止时间

审批页和执行入口统一展示/校验：

```text
pending：effective_deadline = min(gates.expires_at, changes.demand_valid_until)
approved：effective_deadline = min(gates.expires_at, changes.demand_valid_until, changes.apply_expires_at)
```

只有同时满足以下条件才允许执行：

- `now <= demand_valid_until`（未过需求有效期）
- `now < gates.expires_at`（未过审批截止；已批准动作由既有逻辑保证）
- `now < apply_expires_at`（未过批准后 15min 执行窗口）
- 最新快照 `version/hash` 与提交时一致
- SKU 主数据、批准范围、数量、单价、运输方式未漂移

### 3.4 错误码

| 错误码 | 触发 | 处理 |
| --- | --- | --- |
| `PLAN_EXPIRED` | 提交后超过 `demand_valid_until`再审批/执行 | change/gate → `EXPIRED`；task `BLOCKED / PROPOSAL_EXPIRED`；返回需重算标记 |
| `REPLAN_REQUIRED` | 审批/执行前发现快照版本/哈希或重算 `plan_calc_id` 已变化 | 旧 gate → `SUPERSEDED`（待审批）/旧 change → `EXPIRED`（已批准）；不执行；返回重算差异 |
| `SNAPSHOT_CHANGED` | 执行时快照变化（保留既有错误码） | 既有语义保留，响应体附加 `replan_required=true` 与重算链接 |
| `APPROVAL_MISMATCH` | SKU/价格/数量/运输方式漂移（保留既有错误码） | 既有语义保留，附加 `replan_required=true` |

> `PLAN_EXPIRED` 与既有 `GATE_EXPIRED` / `APPROVAL_APPLY_EXPIRED` 分开：用户需要分清是“需求本身过期了，要重新算”，还是“审批/执行流程窗口超时”。

## 4. 关键口径与边界

### 4.1 过期后是否自动落库

采用**惰性落库 + 读时展示**，不额外引入后台定时任务：

- 读取审批/执行工作台时，按 `now` 计算展示状态（已过期 / 需重算）；
- 下一次 `decide` / `apply` / `expire_due_cur` 执行时，把过期状态原子落库：gate/change → `EXPIRED`，task → `BLOCKED`，写入审计与事件；
- 不因“页面没人打开”自动生成新需求或新审批。

### 4.2 超时后如何“重新计算补货需求”

过期或数据漂移后，旧 change 永久只读，不允许复活或改期限。重算采用两步：

1. **只读重算**：`GET /api/v1/replenishment/plan?warehouse_id=...&compare_change_id=CHG-...`
   - 按最新快照 + `SP-2027-04-v5` 重新计算当前补货建议；
   - 返回 `replan_diff`：旧计划 vs 新计划的 `plan_calc_id`、快照版本/哈希、各 SKU 建议数量、运输方式、到货日、最晚下单日、失效原因；
   - 纯读接口，无写操作、无新权限码（复用现有补货查看权限）。
2. **重新提交**：由人/Agent 走正常补货提交流程生成新的 change + gate，重新进行人工审批。
   - 不自动用旧审批覆盖新建议；
   - 不自动创建新 gate 后直接进入执行；
   - 新 change 重新计算自己的 `demand_valid_until`，并记录 `supersedes_change_id` 便于审计链路。

### 4.3 为什么不把 `latest_order_date` 直接当硬过期时间

`latest_order_date = stockout_date - lead_time_days` 是业务上的最晚下单日，但它依赖快照的 `as_of`：

- 演示环境 `ASA_AS_OF` 冻结在 `2026-12-28T12:00:00+08:00`，当前系统时间可能是数天后；若用真实系统时间与 `latest_order_date` 比较，所有演示补货需求会在提交时立刻“过期”，破坏既有手工验收和 E2E。
- v5 的硬有效期采用“提交时刻 + TTL”，与快照 `as_of` 解耦；
- `latest_order_date` 继续承担既有作用：`order_urgent` 展示“已过最晚下单日”，并触发紧急 TTL（60 分钟）；
- 未来接入实时生产数据后，可另立版本把自然截止时间纳入硬校验，不在 v5 混入。

### 4.4 旧数据兼容

- `changes.demand_valid_until` 允许为 `NULL`：v1–v4 及历史变更行视为不启用新需求有效期，只继续按既有 `gate.expires_at / apply_expires_at` 约束。
- 不修改历史 change、不接受对历史行补写有效期。

## 5. 状态机与时序

### 5.1 状态迁移

```mermaid
stateDiagram-v2
  [*] --> PENDING_GATE: stage_replenishment<br/>写 demand_valid_until
  PENDING_GATE --> APPROVED: decide=approve<br/>且未过需求有效期/审批截止
  PENDING_GATE --> REJECTED: decide=reject
  PENDING_GATE --> EXPIRED: 超过 demand_valid_until<br/>或 gates.expires_at
  PENDING_GATE --> SUPERSEDED: 审批前快照/重算结果变化
  APPROVED --> APPLYING: apply 通过全部时效+一致性校验
  APPROVED --> EXPIRED: 超过 demand_valid_until<br/>或 apply_expires_at
  APPROVED --> EXPIRED: apply 时快照/计划漂移
  APPLYING --> APPLIED
  APPLYING --> FAILED
  EXPIRED --> [*]: 只读展示 + 重新计算补货需求
  SUPERSEDED --> [*]: 只读展示 + 重新计算补货需求
```

### 5.2 审批与执行校验时序

```mermaid
sequenceDiagram
  actor User as 审批人
  participant API as API / ChangeService
  participant DB as Control DB
  participant Supply as SupplyService

  Note over User,DB: stage_replenishment 时
  API->>Supply: plan_replenishment / current snapshot
  API->>API: ttl = urgent ? 60 : 240<br/>demand_valid_until = now + ttl
  API->>DB: INSERT change/gate<br/>changes.demand_valid_until
  API-->>User: 返回 change + 截止时间

  User->>API: POST /gates/{id}/decision approve
  API->>API: 校验 now <= demand_valid_until 且 now < gate.expires_at
  alt 需求已过期
    API->>DB: gate/change=EXPIRED, task=BLOCKED
    API-->>User: PLAN_EXPIRED + replan_required
  else 快照或 plan_calc_id 已变化
    API->>DB: gate=EXPIRED(decided_via=timeout_job), change=EXPIRED, task=BLOCKED/REPLAN_REQUIRED
    API-->>User: REPLAN_REQUIRED + 重算差异
  else 有效
    API->>DB: gate=APPROVED, apply_expires_at=now+15min
  end

  User->>API: apply change
  API->>API: 校验 demand_valid_until / apply_expires_at
  API->>Supply: 校验快照 version+hash 与批准范围
  alt 通过
    API->>DB: APPLYING → APPLIED
  else 过期或漂移
    API->>DB: change=EXPIRED, task=BLOCKED
    API-->>User: PLAN_EXPIRED / REPLAN_REQUIRED
  end
```

## 6. 数据模型与迁移

### 6.1 数据库

新增迁移 `migrations/control/0004_replenishment_validity.sql`：

```sql
ALTER TABLE changes
  ADD COLUMN demand_valid_until DATETIME(3) NULL,
  ADD COLUMN supersedes_change_id VARCHAR(64) NULL,
  ADD KEY ix_changes_demand_valid (status, demand_valid_until);
```

- 仅加 nullable 列和索引，不重写存量数据。
- `demand_valid_until` 在 `stage_replenishment` 创建 change 时写入；非补货动作保持 `NULL`。
- 新提交且 `supersedes_change_id` 指向旧 change 时，旧 change 必须是 `EXPIRED` 且同仓库的补货 change（接口可传，审计详情记录）；不在旧表上做级联。
- 实际实现：`gates.ck_gates_status` 只允许 `PENDING / APPROVED / REJECTED / EXPIRED`，因此数据漂移时 gate 落 `EXPIRED` + `decided_via='timeout_job'`，task 落 `BLOCKED / blocked_reason='REPLAN_REQUIRED'`（需求超时则 task `BLOCKED / PROPOSAL_EXPIRED`）；前端按 `validity_state / expired_reason` 区分展示「需重新计算」与「需求已过期」。
- `scripts/bootstrap_db.py` 登记 `control/0004`（已应用到 dev 与 test 库）；不新增表 / 视图 / 触发器，结构指纹保持 95 表 / 1 视图 / 29 触发器；`tests/integration/test_m0_bootstrap.py`、`test_uat_28_backup_restore.py` 已更新迁移版本期望为 `[1,2,3,4]`。

### 6.2 change payload 新增字段（冻结快照）

`stage_replenishment` 的 `payload_json` 增加：

```json
{
  "policy_version": "SP-2027-04-v5",
  "demand_valid_until": "2026-12-31T15:30:00",
  "proposal_ttl_minutes": 60,
  "validity_reason": "URGENT",
  "supersedes_change_id": null
}
```

保留现有 `plan_calc_id / policy_version / as_of / snapshot_version / snapshot_hash / lines / budget`，不删除、不改名。

### 6.3 策略版本与 seed

- 新增 `app/rules/replenishment_v5.py`：`ReplenishmentPolicyV5`（`version="SP-2027-04-v5"`，继承 v4），新增字段 `proposal_ttl_minutes=240`、`urgent_proposal_ttl_minutes=60`，提供：
  - `ttl_for_lines(suggestions) -> tuple[int, str]`（任一建议行 `order_urgent=True` 或 `arrival_after_stockout=True` 取紧急 TTL，返回 `URGENT / STANDARD`）；
  - `demand_valid_until(staged_at, suggestions) -> datetime`；
  - `from_v4(base, ...)` / `from_supply_policy(base)` 复制 v4 全量字段并覆盖版本与 TTL；`to_dict()` 附加两个 TTL 字段。
- **实际实现与初稿差异**：DB `supply_policies` 只有一行 active 基础策略 `SP-2026-12-v1`（v2/v3/v4 均为代码层派生、无独立 policy 行）。因此 v5 同样不新增 `supply_policies` active 行，也不修改 `scripts/seed_supply.py`；`SupplyService.replenishment_workbench` 通过 `ReplenishmentPolicyV5.from_supply_policy(base_policy)` 从 active 基础策略派生，返回 `policy_version=SP-2027-04-v5` 与 `validity{proposal_ttl_minutes,urgent_proposal_ttl_minutes,generated_at,ttl_note}`。
- v1–v4 规则模块不改；`SupplyService.plan_replenishment` 既有 legacy v1 数学不切换（避免破坏既有 M4/M16 基线），v5 只给提交链路加时效元数据与校验（`stage_replenishment` 计算 `demand_valid_until` 写入 change 列与 payload，并透传 `order_urgent / arrival_after_stockout / latest_order_date` 行提示字段）。

## 7. API 变更

| 接口 | 变更 |
| --- | --- |
| `GET /api/v1/replenishment/plan` | 响应新增 `policy_version=SP-2027-04-v5`、`validity: {proposal_ttl_minutes, urgent_proposal_ttl_minutes, ttl_note}`；新增可选查询参数 `compare_change_id`，用于过期/漂移后的只读重算与 diff |
| `GET /api/v1/workbench/approvals` / change 状态接口 | 每项新增 `demand_valid_until`、`effective_deadline`、`validity_state`（`VALID / EXPIRED / REPLAN_REQUIRED`）、`expired_reason`、`replan_available`；`executable_only` 过滤增加需求有效期条件；`GET /api/v1/changes/{id}` 同样返回有效期字段 |
| `POST /api/v1/gates/{gate_id}/decision` | 审批前校验需求有效期与快照/计划一致性；过期（含批准/拒绝）返回 `PLAN_EXPIRED` 并落库 `EXPIRED / BLOCKED / PROPOSAL_EXPIRED`；漂移返回 `REPLAN_REQUIRED`，gate `EXPIRED` + `decided_via=timeout_job`、change `EXPIRED`、task `BLOCKED / REPLAN_REQUIRED`、run 无其他待审批 gate 时 `EXPIRED` |
| `POST /api/v1/changes/{change_id}/apply` | 执行前先 `expire_due_cur` 惰性过期，再做补货 preflight：过期返回 `PLAN_EXPIRED`；快照/`plan_calc_id`/冻结行漂移返回 `REPLAN_REQUIRED` 且不生成 execution / 采购单 / 运输单（`SNAPSHOT_CHANGED` / `APPROVAL_MISMATCH` 仍在 domain 执行入口保留） |
| 审计/时间线 | 记录 `PROPOSAL_EXPIRED`、`SUPERSEDED_BY_SNAPSHOT`、`REPLAN_REQUIRED` 及重算差异摘要 |

不新增权限码；不新增写接口；`compare_change_id` 为纯读。

### 7.1 `replan_diff` 响应结构（示意）

```json
{
  "compare_change_id": "CHG-20261231-0001",
  "reason": "PROPOSAL_EXPIRED",
  "old": {
    "plan_calc_id": "pc_old",
    "policy_version": "SP-2027-04-v5",
    "snapshot_version": 2,
    "snapshot_hash": "…",
    "as_of": "2026-12-28T12:00:00+08:00"
  },
  "current": {
    "plan_calc_id": "pc_new",
    "policy_version": "SP-2027-04-v5",
    "snapshot_version": 3,
    "snapshot_hash": "…",
    "as_of": "2026-12-31T10:00:00+08:00"
  },
  "changed": true,
  "lines": [
    {"sku_id": "SKU-1005", "old_qty": 20, "new_qty": 0, "old_transport": "AIR", "new_transport": null, "change": "REMOVED"}
  ]
}
```

## 8. 前端展示

### 8.1 补货工作台 `ReplenishmentPage`

- 顶部状态栏与「数据口径」抽屉展示 v5 策略、常规 240 分钟 / 紧急 60 分钟需求时效与口径说明（不新增倒计时定时器）。
- 工作台行仍展示 `latest_order_date / order_urgent`（既有业务提示），不改变只读边界。
- 带 `replan_from=CHG-...` 进入时请求 `compare_change_id` 并展示：
  - 顶部 `Alert`：原需求已过期/数据已变化，以下为最新快照重算结果；
  - 重算差异表：旧建议 vs 新建议（数量、运输方式、到货日、最晚下单日、变化标记）；
  - 说明“若确认采用新计划，请重新向审批人提交补货申请”，页面不提供直接执行写操作。

### 8.2 审批与执行队列 `ApprovalsPage`

- 补货类 Gate 展示「补货需求截止」与「实际可执行截止」（`effective_deadline`），并保留审批截止 / 决策记录。
- 状态标签按 `validity_state / expired_reason` 区分：「需求已过期」「需重新计算」；既有审批过期 / 执行窗口过期标签保持。
- 过期或漂移行操作区提供只读按钮「重新计算补货需求」→ 跳转 `/replenishment?replan_from=CHG-...`；审批抽屉同样展示需求截止、可执行截止与重算入口，并禁用过期审批提交。
- 执行错误信息通过 `ERROR_HINTS` 对 `PLAN_EXPIRED` / `REPLAN_REQUIRED` 给出明确重算指引，不显示“重试即可”。

## 9. 测试与验收

### 9.1 后端单测/集成测试

1. 纯规则：`proposal_ttl_minutes` 常规 240、含`order_urgent`/`arrival_after_stockout` 行时 60；自定义策略参数生效；边界 `now == demand_valid_until` 视为过期。
2. stage：写入 `demand_valid_until`、`validity_reason`、`proposal_ttl_minutes`、policy v5；旧动作不受影响。
3. decide：有效期内批准成功；过期返回 `PLAN_EXPIRED` 并落库 `EXPIRED / BLOCKED / PROPOSAL_EXPIRED`；快照变化返回 `REPLAN_REQUIRED`，gate `EXPIRED` + `decided_via=timeout_job`、task `BLOCKED / REPLAN_REQUIRED`。
4. apply：批准后超过需求有效期返回 `PLAN_EXPIRED`；超过 15min 窗口仍返回既有 `APPROVAL_APPLY_EXPIRED`；快照变化返回重算标记；成功路径与幂等重放不变。
5. 读模型：`approvals` 返回 `demand_valid_until / effective_deadline / validity_state`；`executable_only` 排除过期行；历史 `NULL` 行保持旧行为。
6. API：`GET /replenishment/plan?compare_change_id=` 只读重算与 diff 结构；无新权限码；契约测试覆盖。
7. 数据迁移：`0004` 可升可回滚（新列 nullable）；bootstrap/清理/结构指纹更新；文档一致性检查通过。

### 9.2 前端测试

1. `ReplenishmentPage`：v5 有效期提示；`replan_from` 时展示重算差异；不改写页面只读边界。
2. `ApprovalsPage`：需求有效截止/实际可执行截止展示；过期禁用按钮；重算入口跳转；既有审批/执行流程 E2E 7 条保持通过。
3. `pnpm verify`（eslint + tsc + vitest + vite build）通过；Playwright E2E 通过；1440×900 与 390×844 无横向溢出。

### 9.3 验收标准（Definition of Done）

- 提交补货需求后，接口与页面均能读到需求有效期，且默认 4h / 紧急 1h 可配置。
- 超过需求有效期后，旧需求不可审批、不可执行，并落库为 `EXPIRED`，原因 `PROPOSAL_EXPIRED`，不会生成任何采购写入。
- 新快照/重算结果变化时，旧需求不可审批/执行，返回重算差异并可跳转重新计算。
- 重新计算只读展示最新建议，新请求必须重新走人工审批；不存在自动批准路径。
- v1–v4 冻结规则未改动；历史 change 行为不变；`tests`、文档一致性、`verify_all` 门禁全部通过。

## 10. 任务拆分（实现阶段）

| Task | 内容 | 交付/验证 |
| --- | --- | --- |
| T1 | `ErrorCode` 增加 `PLAN_EXPIRED / REPLAN_REQUIRED`；新增 `app/rules/replenishment_v5.py` 与纯单测 | 规则单测通过，v1–v4 零改动 |
| T2 | 迁移 `control/0004`；更新 bootstrap 与迁移版本期望；`stage_replenishment` 写有效期字段；v5 策略代码派生（不新增 `supply_policies` 行） | 迁移与 stage 测试通过 |
| T3 | `decide_gate` / `apply_change` / `expire_due_cur` 增加有效期与漂移校验；审计与事件 | 过期、漂移、边界、幂等测试通过 |
| T4 | `approvals` 读模型字段与过滤；`replenishment/plan` 的 v5 元信息与 `compare_change_id` 重算 diff；契约测试 | API 契约测试通过 |
| T5 | `ReplenishmentPage` / `ApprovalsPage` 展示倒计时、过期态、重算入口与 diff | `pnpm verify` + E2E 通过 |
| T6 | 更新 `docs/02`、`docs/11`、`docs/15`、手工验收清单与文档一致性 token；跑 `verify_all` | 文档一致性 + 全量门禁通过 |

## 11. 已确认结论（2026-12-31 用户确认）

1. **TTL 默认值**：常规 `240` 分钟（4h）、紧急 `60` 分钟（1h）作为 v5 默认参数，已确认。
2. **重算交互**：采用“只读重算 + 展示新旧差异 + 重新走人工审批”，不自动生成新待审批需求、不自动批准，已确认。
3. **漂移落库时机**：读时判断 + 下次 decide/apply/expire 惰性落库，不新增后台定时任务，已确认。

## 12. 实现结果（2026-12-31）

- 新增：`app/rules/replenishment_v5.py`、`app/execution/validity.py`、`app/execution/replan.py`、`migrations/control/0004_replenishment_validity.sql`、3 个 M19 测试文件（单测 6 + 集成 8 + 契约 2，共 16 条）。
- 修改：`app/domain/errors.py`、`services/supply/service.py`、`app/decisions/service.py`、`app/decisions/gate_ledger.py`、`app/execution/service.py`、`app/execution/workbench.py`、`app/api/routes/replenishment.py`、前端 `types.ts / client.ts / presentation.ts / ReplenishmentPage.tsx / ApprovalsPage.tsx / ApprovalDrawer.tsx` 与 `presentation.test.ts`、`web/e2e/smoke.spec.ts`。
- v1–v4 规则模块未改动；`changes` 仅新增 nullable 列与索引，结构指纹仍为 95 表 / 1 视图 / 29 触发器。
- 验证：后端全量测试、文档一致性、前端 `pnpm verify`（含 8 条 Vitest）与 Playwright 7 条 E2E 结果见最终汇报与门禁输出；旧 M4 gate 过期测试显式隔离 `demand_valid_until` 后继续覆盖 `GATE_EXPIRED`。
- 已知边界：`latest_order_date` 仅用于紧急 TTL 触发与展示，不用真实系统时间硬判演示快照是否过期；`compare_change_id` 只读比较不创建新 change；`supersedes_change_id` 仅作为元数据与审计引用，不自动发起新审批。
