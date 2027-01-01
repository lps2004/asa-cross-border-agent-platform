import { expect, test, type Page } from "@playwright/test";
import { seedDemo } from "./demo-seed";

test.use({ viewport: { width: 1440, height: 900 } });

test.beforeAll(() => {
  seedDemo("workflow");
});

async function expectNoHorizontalOverflow(page: Page) {
  const metrics = await page.evaluate(() => {
    const overflowingTables: string[] = [];
    document.querySelectorAll<HTMLElement>(".ant-table-content, .ant-table-body").forEach((el) => {
      if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 2) {
        overflowingTables.push(`${el.clientWidth}/${el.scrollWidth}`);
      }
    });
    return {
      pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
      overflowingTables,
    };
  });
  expect(metrics.pageOverflow, `page horizontal overflow: ${JSON.stringify(metrics)}`).toBeLessThanOrEqual(1);
  expect(metrics.overflowingTables, `table inner horizontal overflow: ${JSON.stringify(metrics)}`).toEqual([]);
}

async function startAgentInterpretErrorWatch(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __agentInterpretErrorSeen?: boolean; __agentInterpretErrorTimer?: number };
    w.__agentInterpretErrorSeen = false;
    w.__agentInterpretErrorTimer = window.setInterval(() => {
      const drawer = document.querySelector(".agent-interpret-drawer");
      if (drawer?.textContent?.includes("无法获取解读进度")) w.__agentInterpretErrorSeen = true;
    }, 80);
  });
}

async function stopAgentInterpretErrorWatch(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const w = window as unknown as { __agentInterpretErrorSeen?: boolean; __agentInterpretErrorTimer?: number };
    if (w.__agentInterpretErrorTimer) window.clearInterval(w.__agentInterpretErrorTimer);
    return Boolean(w.__agentInterpretErrorSeen);
  });
}

async function loginAs(page: Page, userId: string) {
  await page.goto("/login");
  await expect(page.getByText("ASA 多 Agent 工作台 · 开发登录")).toBeVisible();
  if (userId !== "U-2001") {
    const option = page
      .locator(".ant-radio-wrapper")
      .filter({ hasText: new RegExp(`\\b${userId}\\b`) })
      .filter({ hasText: "ENV-000001" })
      .first();
    await option.click();
  }
  await expect(page.getByRole("button", { name: new RegExp(`以 ${userId}`) })).toBeVisible();
  await page.getByRole("button", { name: /进入工作台/ }).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await expect(page.getByText("服务正常").first()).toBeVisible({ timeout: 15_000 });
}

test("登录后逐页巡检全部工作台菜单且无页面异常", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await loginAs(page, "U-2001");

  const stops: Array<{ menu: string; path: RegExp; heading: string }> = [
    { menu: "经营视图", path: /\/operations$/, heading: "经营视图" },
    { menu: "补货计划", path: /\/replenishment$/, heading: "补货计划" },
    { menu: "采购履约", path: /\/procurement$/, heading: "采购履约" },
    { menu: "经营问答", path: /\/analysis$/, heading: "经营问答" },
    { menu: "预警与方案", path: /\/alerts$/, heading: "预警与方案" },
    { menu: "审批与执行", path: /\/approvals$/, heading: "审批与执行" },
    { menu: "数据健康", path: /\/quality$/, heading: "数据健康" },
    { menu: "评测看板", path: /\/evaluations$/, heading: "评测看板" },
    { menu: "驾驶舱", path: /\/$/, heading: "驾驶舱" },
  ];

  for (const stop of stops) {
    await page.getByRole("menuitem", { name: stop.menu }).click();
    await expect(page).toHaveURL(stop.path);
    await expect(page.getByRole("heading", { name: stop.heading, level: 1 })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator(".ant-spin-spinning")).toHaveCount(0, { timeout: 15_000 });
    await expect(page.locator(".ant-alert-error")).toHaveCount(0);
    await page.waitForTimeout(200);
    await expectNoHorizontalOverflow(page);

    if (stop.menu === "审批与执行" || stop.menu === "数据健康" || stop.menu === "评测看板") {
      const strip = page.locator(".status-strip").first();
      await expect(strip).toBeVisible();
      const box = await strip.boundingBox();
      expect(box!.height, `${stop.menu} status strip should stay compact`).toBeLessThanOrEqual(64);
    }

    if (stop.menu === "审批与执行") {
      await expect(page.locator(".ant-table-cell-fix-right")).toHaveCount(0);
    }

    if (stop.menu === "预警与方案") {
      await expect(page.locator(".ant-table-cell-fix-right")).toHaveCount(0);
      const alertRow = page.locator(".ant-tabs-tabpane-active tbody tr.ant-table-row").first();
      await expect(alertRow).toBeVisible({ timeout: 15_000 });
      await alertRow.click();
      await expect(page.getByText("时间窗", { exact: true })).toBeVisible();
      await expect(page.getByText("规则版本", { exact: true })).toBeVisible();
      await expect(page.getByText("认领人 / 时间", { exact: true })).toBeVisible();

      await page.getByRole("tab", { name: /方案与候选比较/ }).click();
      await expect(page.getByText("尚未选择方案")).toBeVisible();
      await expect(page.getByRole("button", { name: "去预警列表选择" })).toBeVisible();

      await page.getByRole("tab", { name: /效果观察/ }).click();
      const obsRows = page.locator(".ant-tabs-tabpane-active tbody tr.ant-table-row");
      if ((await obsRows.count()) > 0) {
        await obsRows.first().getByRole("button", { name: "查看详情" }).click();
        const drawer = page.locator(".ant-drawer-open");
        await expect(drawer).toBeVisible();
        await expect(drawer.getByText("基线", { exact: true })).toBeVisible();
        await expect(drawer.getByText("观测值", { exact: true })).toBeVisible();
        await expect(drawer.getByText("混杂因素", { exact: true })).toBeVisible();
        await drawer.locator(".ant-drawer-close").click();
        await expect(page.locator(".ant-drawer-open")).toHaveCount(0);
      }
      await page.getByRole("tab", { name: /预警列表/ }).click();
    }

    if (stop.menu === "经营问答") {
      await expect(page.getByRole("button", { name: "提交分析" })).toBeVisible();
      await expect(page.locator("details.tech-details")).toHaveCount(1);
      await expect(page.getByText("知识检索词（可选）")).toHaveCount(0);
      const sceneSelect = page.locator(".ant-form-item").filter({ hasText: /^场景/ }).locator(".ant-select");
      const questionInput = page.locator("textarea").first();

      await expect(page.locator(".scene-guide")).toContainText("「补货建议」能回答什么");
      await expect(page.locator(".scene-example-btn").filter({ hasText: "本周哪些 SKU 需要补货" }).first()).toBeVisible();

      await sceneSelect.click();
      await page.locator(".ant-select-item-option").filter({ hasText: "客户之声" }).click();
      await expect(page.locator(".scene-guide")).toContainText("「客户之声」能回答什么");
      await page.locator(".scene-example-btn").filter({ hasText: "当前客户投诉率是多少" }).click();
      await expect(questionInput).toHaveValue(/WH-US-01 当前客户投诉率是多少/);

      await sceneSelect.click();
      await page.locator(".ant-select-item-option").filter({ hasText: "知识问答" }).click();
      await expect(page.getByText("知识检索词（可选，默认使用问题本身）")).toBeVisible();
      await expect(page.locator(".scene-guide")).toContainText("知识库");
      await page.locator(".scene-example-btn").filter({ hasText: "退货政策有哪些要求" }).click();
      await expect(questionInput).toHaveValue("退货政策有哪些要求？");
      await expect(page.locator(".ant-form-item").filter({ hasText: /^知识检索词/ }).locator("input")).toHaveValue("退货政策");

      await sceneSelect.click();
      await page.locator(".ant-select-item-option").filter({ hasText: "补货建议" }).click();
      await expect(page.getByText("知识检索词（可选）")).toHaveCount(0);
      await questionInput.fill("当前客户投诉率是多少");
      await expect(page.locator(".scene-feedback")).toContainText("看起来更像「客户之声」场景");
      await page.locator(".scene-feedback").getByRole("button", { name: /切换到「客户之声」/ }).click();
      await expect(sceneSelect.locator(".ant-select-selection-item")).toHaveText("客户之声");
      await expect(page.locator(".scene-feedback")).toHaveCount(0);
      await sceneSelect.click();
      await page.locator(".ant-select-item-option").filter({ hasText: "补货建议" }).click();
    }
  }

  await expect(page.getByText("服务正常").first()).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test("经营视图概览、选品评估抽屉与 Agent 解读端到端只读", async ({ page }) => {
  await loginAs(page, "U-2001");
  await page.getByRole("menuitem", { name: "经营视图" }).click();
  await expect(page).toHaveURL(/\/operations$/);
  await expect(page.getByRole("heading", { name: "经营视图", level: 1 })).toBeVisible();
  await expect(page.locator(".ant-spin-spinning")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);

  await expect(page.locator(".operations-freshness")).toContainText("销售窗口");
  await expect(page.locator(".operations-freshness")).toContainText("库存快照");
  await expect(page.getByText("估算毛利未含平台费/广告/物流，不等同贡献毛利")).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /商品 \/ SKU/ })).toBeVisible();
  await expect(page.getByRole("row", { name: /SKU-1001/ }).first()).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await expect(page.getByRole("button", { name: /审批|执行|应用|改价|上架|下架|提交分析|采购下单/ })).toHaveCount(0);

  await page.getByRole("tab", { name: "选品评估" }).click();
  await expect(page.getByText(/演示市场快照 · 非真实抓取 · 截至/)).toBeVisible();
  await expect(page.getByText("MKT-DEMO-2026-12-28-01").first()).toBeVisible();
  await expect(page.getByText(/只输出评估建议，不修改商品/)).toBeVisible();
  await expect(page.getByText("固定权重：需求 30% · 竞争 25% · 利润 25% · 供应 10% · 售后 10%", { exact: false })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "推荐档位" })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "推荐理由摘要" })).toBeVisible();
  const ofr001Row = page.getByRole("row", { name: /OFR-US-001/ }).first();
  await expect(ofr001Row).toContainText("优先考虑");
  await expect(ofr001Row).toContainText("综合 79 ≥ 75 · 利润 90 ≥ 60");
  await expect(ofr001Row).toContainText("供应 未评分");
  await expect(page.getByRole("row", { name: /OFR-US-011/ }).first()).toContainText("持续观察");
  await expect(page.getByRole("row", { name: /OFR-US-012/ }).first()).toContainText("暂不推荐");
  await expectNoHorizontalOverflow(page);
  await expect(page.getByRole("button", { name: /审批|执行|应用|改价|上架|下架|提交分析|采购下单/ })).toHaveCount(0);

  await page.getByRole("button", { name: "查看 OFR-US-001 依据" }).click();
  const drawer = page.locator(".operations-candidate-drawer .ant-drawer-content");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("候选依据 · OFR-US-001")).toBeVisible();
  await expect(drawer.getByText("为什么这样推荐")).toBeVisible();
  await expect(drawer.getByText(/命中「优先考虑」/)).toBeVisible();
  await expect(drawer.getByText(/档位规则：优先考虑 = 综合 ≥ 75/)).toBeVisible();
  await expect(drawer.getByText(/参考价 \$52\.57（近窗口自有净均价）/)).toBeVisible();
  await expect(drawer.getByText(/成本 \$12\.00（库存快照单位成本）/)).toBeVisible();
  await expect(drawer.getByText("家居收纳").first()).toBeVisible();
  await expect(drawer.getByText("OWN_WINDOW_NET_AVG")).toHaveCount(0);
  await expect(drawer.getByText("五维评分与权重使用")).toBeVisible();
  await expect(drawer.getByText("计算依据")).toBeVisible();
  await expect(drawer.getByText("依据缺口（", { exact: false })).toBeVisible();
  await expect(drawer.getByText("演示来源与引用")).toBeVisible();
  await expect(drawer.getByText("demo://", { exact: false }).first()).toBeVisible();
  await expect(drawer.getByText("SKU-1001").first()).toBeVisible();
  await expect(drawer.getByRole("button", { name: /审批|执行|应用|改价|上架|下架|提交分析|采购下单/ })).toHaveCount(0);
  await drawer.locator(".ant-drawer-close").click();
  await expect(page.locator(".ant-drawer-open")).toHaveCount(0);

  await startAgentInterpretErrorWatch(page);
  await page.getByRole("button", { name: "用 Agent 解读" }).click();
  await expect(page).toHaveURL(/\/operations$/);
  const agentDrawer = page.locator(".agent-interpret-drawer .ant-drawer-content");
  await expect(agentDrawer).toBeVisible();
  await expect(agentDrawer.getByText("Agent 解读 · 选品评估")).toBeVisible();
  await expect(agentDrawer.getByText(/WH-US-01 的选品评估结果是什么/)).toBeVisible();
  await expect(agentDrawer.getByText("WH-US-01 选品评估报告（演示市场快照）")).toBeVisible({ timeout: 60_000 });
  expect(await stopAgentInterpretErrorWatch(page), "解读进度轮询不应闪现 404 错误").toBe(false);
  await expect(agentDrawer.getByText("报告摘要")).toBeVisible();
  await expect(agentDrawer.getByText(/候选 12 个/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/低数据候选 12 个/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/OFR-US-001/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/MKT-DEMO-2026-12-28-01/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/非真实抓取/).first()).toBeVisible();
  await expect(agentDrawer.getByText("限制说明（3）")).toBeVisible();
  await expect(agentDrawer.getByText("引用来源摘要")).toBeVisible();
  await expect(agentDrawer.getByText(/共 \d+ 条引用/)).toBeVisible();
  await expect(agentDrawer.getByRole("button", { name: /打开完整分析报告/ })).toBeVisible();
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);

  await agentDrawer.locator(".ant-drawer-close").click();
  await expect(page.locator(".agent-interpret-drawer .ant-drawer-content")).toBeHidden();
  await expect(page).toHaveURL(/\/operations$/);
  await expect(page.getByRole("tab", { name: "选品评估" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("heading", { name: "经营问答", level: 1 })).toHaveCount(0);
});

test("经营视图竞品差异页签、人工确认清单、差异抽屉与 Agent 解读端到端只读", async ({ page }) => {
  await loginAs(page, "U-2001");
  await page.getByRole("menuitem", { name: "经营视图" }).click();
  await expect(page).toHaveURL(/\/operations$/);
  await expect(page.getByRole("heading", { name: "经营视图", level: 1 })).toBeVisible();
  await expect(page.locator(".ant-spin-spinning")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);

  await page.getByRole("tab", { name: "竞品差异" }).click();
  await expect(page.getByText(/演示市场快照 · 非真实抓取 · 截至/)).toBeVisible();
  await expect(page.getByText("OWN-DEMO-2026-12-28-01").first()).toBeVisible();
  await expect(page.getByText("COMPETITOR-2027-01-v1").first()).toBeVisible();
  await expect(page.getByText(/置信度阈值 0\.75/).first()).toBeVisible();
  await expect(page.getByText(/低于阈值的进入待人工确认队列/).first()).toBeVisible();
  await expect(page.getByText("待人工确认匹配（2）")).toBeVisible();
  await expect(page.getByRole("row", { name: /OFR-US-002/ }).first()).toContainText("0.58");
  await expect(page.getByRole("row", { name: /OFR-US-005/ }).first()).toContainText("0.63");
  await expect(page.getByText("未匹配新品观察（2）")).toBeVisible();
  await expect(page.getByRole("row", { name: /OFR-US-011/ }).first()).toBeVisible();
  await expect(page.getByRole("row", { name: /OFR-US-012/ }).first()).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "竞品判定" })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "核心差异" })).toBeVisible();
  const compareCard = page.locator(".ant-card").filter({ hasText: "SKU 竞品差异对比（8）" });
  const skuRow = compareCard.locator("tbody tr.ant-table-row").filter({ hasText: "SKU-1001" }).first();
  await expect(skuRow).toContainText("家居收纳");
  await expect(skuRow).toContainText("高于竞品中位价");
  await expect(skuRow).toContainText("已确认 1 条 · 最高置信度 0.94 · 待确认 1 条");
  await expect(skuRow).toContainText("较最低价 +14.31% · 较中位价 +14.31%");
  await expect(skuRow).toContainText("均分 4.60 · 评论 1280 条");
  await expect(skuRow).toContainText("共有 2 · 我方独有 1");
  await expect(skuRow).toContainText("评估价格响应");
  await expect(page.getByText(/本页不自动改价、上架、下架、补货、审批或执行/).first()).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await expect(page.getByRole("button", { name: /审批|执行|应用|改价|上架|下架|提交分析|采购下单/ })).toHaveCount(0);

  await page.getByRole("button", { name: "查看 SKU-1001 竞品差异依据" }).click();
  const drawer = page.locator(".operations-competitor-drawer .ant-drawer-content");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("竞品差异 · SKU-1001")).toBeVisible();
  await expect(drawer.getByText("家居收纳").first()).toBeVisible();
  await expect(drawer.getByText("一句话竞品差异结论")).toBeVisible();
  await expect(drawer.getByText(/较竞品最低价 \+14\.31%/)).toBeVisible();
  await expect(drawer.getByText("为什么算竞品")).toBeVisible();
  await expect(drawer.getByText(/不抓取真实竞品内部信息/)).toBeVisible();
  await expect(drawer.getByText(/OFR-US-001（合成竞品甲 · 演示平台A，置信度 0\.94）/)).toBeVisible();
  await expect(drawer.getByText(/OFR-US-002（置信度 0\.58）/)).toBeVisible();
  await expect(drawer.getByText("价格差异（仅已确认匹配）")).toBeVisible();
  await expect(drawer.getByText("评论差异（仅已确认匹配）")).toBeVisible();
  await expect(drawer.getByText("卖点差异（字符串精确匹配）")).toBeVisible();
  await expect(drawer.getByText("调整建议（", { exact: false }).first()).toBeVisible();
  await expect(drawer.getByText("演示来源与引用")).toBeVisible();
  await expect(drawer.getByText(/demo:\/\//).first()).toBeVisible();
  await expect(drawer.getByText("需人工确认").first()).toBeVisible();
  await expect(drawer.getByRole("button", { name: /审批|执行|应用|改价|上架|下架|提交分析|采购下单/ })).toHaveCount(0);
  await drawer.locator(".ant-drawer-close").click();
  await expect(page.locator(".ant-drawer-open")).toHaveCount(0);

  await startAgentInterpretErrorWatch(page);
  await page.getByRole("button", { name: "用 Agent 解读" }).click();
  await expect(page).toHaveURL(/\/operations$/);
  const agentDrawer = page.locator(".agent-interpret-drawer .ant-drawer-content");
  await expect(agentDrawer).toBeVisible();
  await expect(agentDrawer.getByText("Agent 解读 · 竞品差异")).toBeVisible();
  await expect(agentDrawer.getByText(/WH-US-01 的竞品差异和调整建议是什么/)).toBeVisible();
  await expect(agentDrawer.getByText("WH-US-01 竞品差异与调整建议报告（演示市场快照）")).toBeVisible({ timeout: 60_000 });
  expect(await stopAgentInterpretErrorWatch(page), "解读进度轮询不应闪现 404 错误").toBe(false);
  await expect(agentDrawer.getByText("报告摘要")).toBeVisible();
  await expect(agentDrawer.getByText(/对比 SKU 8 个/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/SKU-1013/).first()).toBeVisible();
  await expect(agentDrawer.getByText(/非真实抓取/).first()).toBeVisible();
  await expect(agentDrawer.getByText("引用来源摘要")).toBeVisible();
  await expect(agentDrawer.getByRole("button", { name: /打开完整分析报告/ })).toBeVisible();
  await agentDrawer.getByRole("button", { name: /打开完整分析报告/ }).click();

  await expect(page).toHaveURL(/\/analysis\/ANL-[A-Za-z0-9]+/, { timeout: 20_000 });
  await expect(page.locator(".page-header .ant-tag").filter({ hasText: /已完成|已降级/ }).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("tab", { name: "报告与引用" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("WH-US-01 竞品差异与调整建议报告（演示市场快照）")).toBeVisible({ timeout: 20_000 });
  const reportPane = page.locator(".ant-tabs-tabpane-active");
  await expect(reportPane.getByText(/SKU-1013/).first()).toBeVisible();
  await expect(reportPane.getByText(/非真实抓取/).first()).toBeVisible();
  await expect(reportPane.getByText(/人工确认/).first()).toBeVisible();
  await expect(reportPane.getByText("引用与来源")).toBeVisible();
  await reportPane.getByRole("button", { name: /展开查看全部/ }).click();
  await expect(reportPane.getByText(/OFR-US-002/).first()).toBeVisible();
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);
});

test("执行前预演只读核对与 Agent 补货规划端到端", async ({ page }) => {
  await loginAs(page, "A-01");
  await page.getByRole("menuitem", { name: "审批与执行" }).click();
  await expect(page.getByRole("heading", { name: "审批与执行", level: 1 })).toBeVisible();

  const pendingRow = page
    .locator("tbody tr.ant-table-row")
    .filter({ hasText: "补货申请" })
    .filter({ hasText: "待审批" })
    .filter({ hasText: "U-2001" })
    .first();
  await expect(pendingRow).toBeVisible({ timeout: 15_000 });
  await pendingRow.getByRole("button", { name: /审\s*批/ }).click();
  const approvalDrawer = page.locator(".ant-drawer").filter({ hasText: "人工审批 · 补货申请" });
  await expect(approvalDrawer).toBeVisible();
  await approvalDrawer.getByRole("button", { name: "执行前预演" }).click();

  const previewDrawer = page.locator(".ant-drawer").filter({ hasText: "执行前预演 · 补货申请" });
  await expect(previewDrawer).toBeVisible({ timeout: 15_000 });
  await expect(previewDrawer.getByText("执行前预演：待人工审批")).toBeVisible({ timeout: 15_000 });
  await expect(previewDrawer.getByText("GATE_NOT_APPROVED").first()).toBeVisible();
  await expect(previewDrawer.getByText("按申请全部明细（待审批）").first()).toBeVisible();
  await expect(previewDrawer.getByText(/采购单草稿 \d+ 张/).first()).toBeVisible();
  await expect(previewDrawer.getByText(/头程运输单草稿 \d+ 张/).first()).toBeVisible();
  await expect(previewDrawer.getByText(/草稿键 supplier:/).first()).toBeVisible();
  await expect(previewDrawer.getByText(/writes_performed = 0/).first()).toBeVisible();
  await expect(previewDrawer.getByText("口径、假设与引用")).toBeVisible();
  const pageOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(pageOverflow).toBeLessThanOrEqual(1);
  await previewDrawer.locator(".ant-drawer-close").click();
  await expect(previewDrawer).toHaveCount(0);
  await approvalDrawer.locator(".ant-drawer-close").click();
  await expect(page.locator(".ant-drawer-open")).toHaveCount(0);

  await page.getByRole("button", { name: "切换身份" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await loginAs(page, "U-2001");
  await page.getByRole("menuitem", { name: "补货计划" }).click();
  await expect(page).toHaveURL(/\/replenishment$/);
  await page.getByRole("button", { name: /Agent 补货规划/ }).click();
  await expect(page).toHaveURL(/\/analysis\?scene=REPLENISHMENT_PLAN&warehouse_id=WH-US-01$/);
  await expect(page.getByRole("heading", { name: "经营问答", level: 1 })).toBeVisible();
  const sceneSelect = page.locator(".ant-form-item").filter({ hasText: /^场景/ }).locator(".ant-select");
  await expect(sceneSelect.locator(".ant-select-selection-item")).toHaveText("补货规划");
  const warehouseInput = page.locator(".ant-form-item").filter({ hasText: /^仓库/ }).locator("input");
  await expect(warehouseInput).toHaveValue("WH-US-01");
  await expect(page.getByText("补货规划为只读分析")).toBeVisible();
  await expect(page.locator(".scene-guide")).toContainText("SP-2027-04-v5");
  await expect(page.locator(".scene-guide")).toContainText("供应商履约风险");

  const questionInput = page.locator("textarea").first();
  await page.locator(".scene-example-btn").filter({ hasText: "的补货规划是什么" }).click();
  await expect(questionInput).toHaveValue(/WH-US-01 的补货规划是什么/);
  await page.getByRole("button", { name: "提交分析" }).click();

  await expect(page).toHaveURL(/\/analysis\/ANL-[A-Za-z0-9]+/, { timeout: 20_000 });
  await expect(page.locator(".page-header .ant-tag").filter({ hasText: /已完成|已降级/ }).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("tab", { name: "报告与引用" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("WH-US-01 补货规划报告（v5 规则基准 + 履约风险）")).toBeVisible({ timeout: 20_000 });
  const reportPane = page.locator(".ant-tabs-tabpane-active");
  await expect(reportPane.getByText(/基于 策略 v5/).first()).toBeVisible();
  await expect(reportPane.getByText("引用与来源")).toBeVisible();
  await expect(reportPane.getByText(/不改写 v5 数量/).first()).toBeVisible();
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);
});

test("A-01 部分批准补货 SKU，U-2001 触发执行并生成回执与核对", async ({ page }) => {
  const expectedChangeId = "CHG-";

  await loginAs(page, "A-01");
  await page.getByRole("menuitem", { name: "审批与执行" }).click();
  await expect(page.getByRole("heading", { name: "审批与执行", level: 1 })).toBeVisible();
  await expect(page.locator(".status-strip").first()).toBeVisible();
  const scopeItem = page.locator(".approval-toolbar .ant-select-selection-item").first();
  await expect(scopeItem).toContainText("待审批 · 租户队列");
  expect(await scopeItem.evaluate((el) => el.scrollWidth > el.clientWidth + 1), "scope option label should not be ellipsized").toBe(false);
  await expectNoHorizontalOverflow(page);
  await expect(page.locator(".ant-table-cell-fix-right")).toHaveCount(0);

  const pendingRow = page
    .locator("tbody tr.ant-table-row")
    .filter({ hasText: "补货申请" })
    .filter({ hasText: "待审批" })
    .filter({ hasText: "U-2001" })
    .first();
  await expect(pendingRow).toBeVisible({ timeout: 15_000 });
  const rowText = (await pendingRow.innerText()).replace(/\s+/g, " ");
  const match = rowText.match(/CHG-[A-Za-z0-9-]+/);
  expect(match, `pending replenishment row should expose change id: ${rowText}`).not.toBeNull();
  const changeId = match![0];
  expect(changeId.startsWith(expectedChangeId)).toBe(true);

  await pendingRow.getByRole("button", { name: /审\s*批/ }).click();
  const drawer = page.locator(".ant-drawer").filter({ hasText: "人工审批 · 补货申请" });
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("补货 SKU 明细")).toBeVisible();

  await drawer.getByRole("radio", { name: /仅批准所选 SKU/ }).check();
  const firstSkuRow = drawer.locator("tbody tr.ant-table-row").first();
  await expect(firstSkuRow).toBeVisible();
  await firstSkuRow.locator("input[type=checkbox]").check({ force: true });

  const partialButton = drawer.getByRole("button", { name: /批准所选 1 个 SKU（需二次确认）/ });
  await expect(partialButton).toBeVisible();
  await partialButton.click();

  const confirmModal = page.locator(".ant-modal-confirm").filter({ hasText: "二次确认：批准「补货申请」？" });
  await expect(confirmModal).toBeVisible();
  await expect(confirmModal.getByText(/仅所选\s*1\s*个 SKU/)).toBeVisible();
  await confirmModal.getByRole("button", { name: "确认批准所选 SKU" }).click();

  await expect(page.locator(".ant-message").getByText(/已批准：补货申请（已批准 1 个 SKU）/)).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".ant-drawer-open")).toHaveCount(0);

  await page.getByRole("button", { name: "切换身份" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await loginAs(page, "U-2001");
  await page.getByRole("menuitem", { name: "审批与执行" }).click();

  const approvedRow = page.locator("tbody tr.ant-table-row").filter({ hasText: changeId }).first();
  await expect(approvedRow).toBeVisible({ timeout: 15_000 });
  await expect(approvedRow.getByText("已批准 · 待执行").first()).toBeVisible();
  await expect(approvedRow.getByText(/部分批准/)).toBeVisible();

  await approvedRow.getByRole("button", { name: "触发执行" }).click();
  const executeModal = page.locator(".ant-modal").filter({ hasText: "确认执行「补货申请」？" });
  await expect(executeModal).toBeVisible();
  await expect(executeModal.getByText("预演结论：可执行")).toBeVisible({ timeout: 15_000 });
  await expect(executeModal.getByText(/部分批准/).first()).toBeVisible();
  await expect(executeModal.getByText(/writes_performed = 0/).first()).toBeVisible();
  await executeModal.getByRole("button", { name: "确认执行" }).click();

  const resultBanner = page.locator(".ant-alert").filter({ hasText: "最近一次执行 · 补货申请：执行成功" });
  await expect(resultBanner).toBeVisible({ timeout: 20_000 });
  await expect(resultBanner.getByText(/采购单 PO-/)).toBeVisible();
  await expect(resultBanner.getByText(/头程运输单 SHP-/)).toBeVisible();

  await page.getByRole("tab", { name: /回执与核对/ }).click();
  const receiptRow = page.locator(".ant-tabs-tabpane-active tbody tr.ant-table-row").filter({ hasText: changeId }).first();
  await expect(receiptRow).toBeVisible({ timeout: 15_000 });
  await expect(receiptRow.getByText("执行成功", { exact: true })).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await expect(page.locator(".ant-table-cell-fix-right")).toHaveCount(0);

  await receiptRow.locator(".ant-table-row-expand-icon").click();
  await expect(page.getByText("技术详情（原始回执 JSON）")).toBeVisible();

  await receiptRow.getByRole("button", { name: "轮询回执" }).click();
  await expect(page.locator(".ant-message").getByText(/回执轮询完成：执行成功/)).toBeVisible({ timeout: 15_000 });

  await receiptRow.getByRole("button", { name: "回读核对" }).click();
  await expect(page.locator(".ant-message").getByText(/核对结果：核对通过/)).toBeVisible({ timeout: 15_000 });
  await expect(receiptRow.getByText("核对通过", { exact: true })).toBeVisible();
});

test("经营问答提交后进入分析详情，通过 SSE 收到完成事件并展示报告", async ({ page }) => {
  await loginAs(page, "U-2001");
  await page.getByRole("menuitem", { name: "经营问答" }).click();
  await expect(page.getByRole("heading", { name: "经营问答", level: 1 })).toBeVisible();

  const question = `E2E 补货分析：WH-US-01 本周哪些 SKU 需要补货？（${Date.now()}）`;
  await page.getByPlaceholder(/WH-US-01 本周哪些 SKU 需要补货/).fill(question);
  await page.getByRole("button", { name: "提交分析" }).click();

  await expect(page).toHaveURL(/\/analysis\/ANL-[A-Za-z0-9]+/, { timeout: 20_000 });
  await expect(page.getByRole("heading", { name: "分析详情", level: 1 })).toBeVisible();
  await expect(page.getByText(question)).toBeVisible();

  // 提交后无需手动切换页签，报告生成后应自动切到「报告与引用」并显示答案
  await expect(page.locator(".page-header .ant-tag").filter({ hasText: /已完成|已降级/ }).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("tab", { name: "报告与引用" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("报告摘要", { exact: true })).toBeVisible({ timeout: 20_000 });

  const eventsTab = page.getByRole("tab", { name: "处理进度" });
  await eventsTab.click();
  await expect(page.getByText("处理记录", { exact: true })).toBeVisible();
  await expect(page.locator(".analysis-progress-summary").getByText("分析已完成")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".analysis-progress-summary")).toContainText(/共收到 \d+ 条处理记录/);
  await expect(page.locator(".analysis-timeline").getByText("分析完成", { exact: true })).toBeVisible();
  await expect(page.locator(".analysis-progress").getByText("SSE 未连接")).toHaveCount(0);

  await page.locator(".analysis-tech-details > summary").click();
  await expect(page.locator(".event-kind").filter({ hasText: "run.completed" }).first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".raw-event-item").filter({ hasText: "运行结束：" }).first()).toBeVisible();
  await expect(page.getByText(/Last-Event-ID:/)).toBeVisible();
  await expect(page.getByText(/已收 \d+ 条事件/)).toBeVisible();

  await page.getByRole("tab", { name: "报告与引用" }).click();
  await expect(page.getByText("报告摘要", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("引用与来源")).toBeVisible();
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);
});