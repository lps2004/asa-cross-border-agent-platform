# M11 · 工程化与演示收口优化计划

> 目标：在不新增数据库迁移、不新增权限码、不新增业务功能、不接真实外部系统的前提下，收口 ASA 的前端加载性能、演示数据准备与交付验证。
> 基线：`908d876`（M10 完成后工作区干净）；当前前端单包约 1.27 MB（gzip 399 KB）。
> 验证口径：`pnpm build` + 后端回归测试 + 真实浏览器生产构建走查 + 文档一致性/验收检查 + `verify_all.ps1` 8 步。

## Task M11-T1 前端路由懒加载与分包
- `web/src/App.tsx`：页面组件改为 `React.lazy` + `Suspense`，按路由拆分代码；保留登录/鉴权跳转逻辑。
- `web/vite.config.ts`：`build.rollupOptions.output.manualChunks` 仅固定拆分 React 与 TanStack Query；AntD 等其余依赖交给 Rollup 随路由自动拆分，避免强制合并成超大 AntD vendor chunk。
- 验证：`pnpm build` 通过；记录分包前后产物大小；浏览器走查登录、驾驶舱、经营问答、预警、审批、数据健康、评测看板均正常加载。
- 约束：不通过调高 `chunkSizeWarningLimit` 隐藏警告；若 AntD vendor 仍大，如实记录。

## Task M11-T2 演示数据一键准备脚本与空态说明
- 新增 `scripts/prepare_demo.ps1`：解析项目根目录、定位 Python（支持 `ASA_PYTHON` 覆盖，默认 `D:\python3.13\python.exe` 或 PATH）、调用 `scripts/seed_demo_workflow.py` 生成/复用 dev 的 PENDING 演示审批，并打印下一步演示入口。
- 约束：只写本机 dev 库，不写 test 库；复用 `seed_demo_workflow.py` 幂等逻辑，不新增第二套造数逻辑。
- 更新 `docs/11`、`docs/12`、`README.md` 中演示前准备说明，改用一键脚本（保留原手工命令作为等价说明）。

## Task M11-T3 文档与交付说明收口
- 更新 `docs/11` 的启动/演示准备、`docs/12` 的演示前 60 秒准备、`README.md` 相关段落，记录 M11 前端分包与演示脚本。
- 新增/更新计划文件与验收记录；不改变 M0–M10 的历史数字与边界口径。

## Task M11-T4 回归、浏览器走查与提交
- 前端：`Set-Location web; pnpm build` 通过，检查产物分包；真实浏览器（内置浏览器，生产构建静态代理）走查主要页面无白屏/控制台错误。
- 后端：新增/改动涉前端与脚本，跑 M10 关键测试与全量 `verify_all.ps1`（`413 passed` 基线不变）。
- 文档：`check_docs_consistency.py`、`check_acceptance.py` 通过。
- 收尾：`git commit`；如 `verify_all` 重置了 dev canonical seed，最后运行 `scripts/prepare_demo.ps1` 留下可演示的 PENDING gate（除非用户明确要求保持 canonical）。

## 执行结果（2026-12-29）

- **T1 已完成**：`App.tsx` 全页面 `React.lazy + Suspense`；Vite 仅固定拆分 `react-vendor` / `query-vendor`，其余依赖交给 Rollup 随路由自动拆分。生产构建无 >500 KB 警告：初始入口 `index` 499.68 KB（gzip 162.34 KB）+ `react-vendor` 161.71 KB（gzip 52.68 KB）+ `query-vendor` 41.38 KB（gzip 12.26 KB）≈ **702.77 KB / gzip 217.15 KB**，较拆分前 1,268.85 KB / gzip 399.47 KB 下降约 45%；`ApprovalsPage`、`AnalysisDetailPage`、`EvaluationsPage`、`Table` 等按路由加载。
- **T2 已完成**：`scripts/prepare_demo.ps1` 实跑通过（默认 `D:\python3.13\python.exe`，支持 `ASA_PYTHON`），复用/生成 dev 的 PENDING gate `G-3b11c9c5ee6fa7197aff / CHG-72b1fcc9d0bbfb32628b`；只写 dev。
- **T3 已完成**：`docs/11`、`docs/12`、`README.md` 已同步演示脚本与 M11 分包口径；`check_docs_consistency.py`、`check_acceptance.py` 通过。
- **T4 已完成**：`pnpm build` 通过；内置浏览器（5174 生产构建静态代理）走查驾驶舱、经营问答、预警与方案、审批与执行、数据健康、评测看板 6 页均正常加载无白屏，懒加载 chunk 按路由请求；`verify_all.ps1` 8 步通过（`413 passed, 3 warnings`，末行 `M9 GATE OK`）。