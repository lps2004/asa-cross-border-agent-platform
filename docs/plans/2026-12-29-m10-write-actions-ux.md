# M10 · 写动作可读化与审批体验优化计划

> 目标：不新增数据库迁移、不新增权限码、不接真实生产系统；把现有 5 类写动作与审批/执行流程从“审计后台口径”改成非技术用户能看懂、能完成操作的产品体验。
> 基线：`b187c3d`（M9 收尾后工作区干净）；验证口径：新增测试 + `pnpm build` + 真实浏览器走查 + `verify_all.ps1` 8 步全过。

## Task M10-T1 后端写动作可读化读模型（TDD）
- 新增 `app/execution/presentation.py`：动作中文名、写动作中文名、审批 payload 摘要（目标、摘要句、staged_items、staged_sku_ids、write_action_labels）。
- `WorkbenchService.approvals` 返回摘要字段、`apply_expires_at`、`approved_sku_ids`；`receipts/verifications` 返回动作中文名；`get_change_status` 返回同样摘要。
- `GET /api/v1/workbench/approvals` 新增 `scope=executable`：仅 `EXECUTOR/ADMIN` 可访问，只列本租户 `APPROVED` 且 gate/apply window 未过期的变更；保留 `mine`/`managed` 原语义。
- 新增契约/安全/单元测试覆盖摘要、部分批准后的 approved_sku_ids、scope 权限与跨租户隔离。

## Task M10-T2 审批抽屉支持部分 SKU 批准与写动作详情
- `ApprovalDrawer` 展示业务摘要：动作中文名、目标、写动作中文标签、staged SKU 列表（SKU/数量/运输/预计成本）。
- 补货申请支持“批准全部 staged SKU”或“仅批准所选 SKU”；部分批准发送 `decision_json={"approved_sku_ids":[...]}`，全量仍发 `null`；拒绝不发送 decision_json。
- 二次确认使用业务语言展示批准范围和金额；其他动作按原契约只读说明。

## Task M10-T3 审批页体验重排
- 顶部显示“现在该做什么”引导（按身份与待审批/待执行数量给出下一步）。
- 队列支持状态筛选：全部 / 待审批 / 已批准待执行 / 已结束；业务字段优先，技术 ID 降为次要信息；状态/动作使用中文标签（保留原始 code 可查看）。
- 保持 `scope=mine|managed` 权限边界与二次确认。

## Task M10-T4 执行员“待执行”视图
- `EXECUTOR/ADMIN` 登录审批页时新增“待执行队列”使用 `scope=executable`，可直接触发已批准且未过期变更，无需手输 CHG ID。
- 保留“按变更 ID 查询”作为跨用户入口；`MANAGER` 只审批不触发，明确展示角色边界。

## Task M10-T5 执行确认、回执与错误反馈可读化
- 执行二次确认改为业务语言：动作中文名、金额、影响范围、幂等与 UNKNOWN 承诺；原始 payload/JSON 折叠到“技术详情”。
- 回执/核对列表与变更查询首屏展示结论、业务回执标识、核验项通过数；`JSON.stringify` 原始数据折叠。
- `formatError` 对常见错误码提供中文可操作提示（保留错误码与 trace）。

## Task M10-T6 回归、浏览器走查与交付
- 新增测试通过、全量 pytest 通过；`pnpm build` 通过。
- 浏览器走查：`A-01` 审批抽屉中文摘要与部分批准；`U-1005` 待执行队列触发执行；回执/核对折叠详情；`U-2001` 无法访问 executable；跨租户隔离。
- 更新 `docs/11`、`docs/12`、`docs/14` 说明本迭代体验，最后运行 `pwsh -NoProfile -File scripts\verify_all.ps1` 并提交。