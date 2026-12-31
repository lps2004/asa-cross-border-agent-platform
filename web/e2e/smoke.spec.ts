import { expect, test, type Page } from "@playwright/test";
import { seedDemo } from "./demo-seed";

test.beforeAll(() => {
  seedDemo("in-transit");
});

async function loginAsDefault(page: Page) {
  await page.goto("/login");
  await expect(page.getByText("ASA 多 Agent 工作台 · 开发登录")).toBeVisible();
  await page.getByRole("button", { name: /进入工作台/ }).click();
  await expect(page).toHaveURL(/\/$/);
}

test("登录后进入驾驶舱，登录主操作首屏可见且核心摘要卡可见", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByText("ASA 多 Agent 工作台 · 开发登录")).toBeVisible();

  const primaryButton = page.getByRole("button", { name: /进入工作台/ });
  await expect(primaryButton).toBeVisible();
  const buttonBox = await primaryButton.boundingBox();
  expect(buttonBox!.y + buttonBox!.height, "primary login action should be visible within 1440x900 first screen").toBeLessThanOrEqual(900);
  const identityColumns = await page.locator(".identity-grid").evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(" ").length);
  expect(identityColumns).toBe(2);

  await primaryButton.click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "驾驶舱", level: 1 })).toBeVisible();
  await expect(page.getByText("API 就绪")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("待审批（当前用户可见范围）")).toBeVisible();
  await expect(page.getByText("数据健康摘要")).toBeVisible();
  await expect(page.getByText("评测摘要", { exact: true })).toBeVisible();
});

test("补货计划展示 v5 策略、风险摘要、筛选排序、拆解抽屉与口径入口", async ({ page }) => {
  await loginAsDefault(page);
  await page.getByRole("menuitem", { name: "补货计划" }).click();
  await expect(page).toHaveURL(/\/replenishment$/);
  await expect(page.getByRole("heading", { name: "补货计划", level: 1 })).toBeVisible();

  await expect(page.getByText("策略 v5", { exact: true })).toBeVisible();
  await expect(page.getByText("仿真演示数据").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^阻断\s*1$/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^已过期\s*1$/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^在途风险\s*3$/ })).toBeVisible();
  await expect(page.getByText("建议补货 SKU")).toBeVisible();
  await expect(page.getByText("预计最早断货日")).toBeVisible();
  await expect(page.getByText("计划采购金额")).toBeVisible();
  await expect(page.getByText("显示 8 / 8 个 SKU")).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "SKU / 商品" })).toBeVisible();

  await page.getByRole("button", { name: /^阻断\s*1$/ }).click();
  await expect(page.getByText("显示 1 / 8 个 SKU")).toBeVisible();
  await page.getByRole("button", { name: /^阻断\s*1$/ }).click();
  await expect(page.getByText("显示 8 / 8 个 SKU")).toBeVisible();

  const suggestedHeader = page.getByRole("columnheader", { name: /建议补货/ });
  await suggestedHeader.click();
  await expect(suggestedHeader).toHaveAttribute("aria-sort", "descending");
  const stockoutHeader = page.getByRole("columnheader", { name: /断货日/ });
  await stockoutHeader.click();
  await expect(stockoutHeader).toHaveAttribute("aria-sort", "ascending");

  await page.getByRole("button", { name: /数据口径/ }).click();
  const policyDrawer = page.locator(".ant-drawer-open");
  await expect(policyDrawer).toBeVisible();
  await expect(policyDrawer.getByText("SP-2027-04-v5").first()).toBeVisible();
  await expect(policyDrawer.getByText("schema 2", { exact: false }).first()).toBeVisible();
  await expect(policyDrawer.getByText("个 SKU 被收货/质检事实阻断补货")).toBeVisible();
  await expect(policyDrawer.getByText("在途批次风险提示", { exact: false })).toBeVisible();
  await policyDrawer.getByRole("button", { name: "关闭" }).click();
  await expect(page.locator(".ant-drawer-open")).toHaveCount(0);

  await page.getByRole("row", { name: /SKU-1001/ }).first().click();
  const drawer = page.locator(".ant-drawer-open");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("为什么建议这个数量")).toBeVisible();
  await expect(drawer.getByText("预测与供给明细")).toBeVisible();
  await expect(drawer.getByText("1. 历史清洗")).toBeVisible();
  await expect(drawer.getByText("可售库存分桶")).toBeVisible();
  await expect(drawer.getByText("收货质检阻断提示")).toBeVisible();
  await expect(drawer.getByText("收货与质检事实")).toBeVisible();
  await expect(drawer.getByText("RCV-1001").first()).toBeVisible();
  await expect(drawer.locator(".replenishment-sku-title").filter({ hasText: "B-1001-LATE" }).first()).toBeVisible();
  await expect(drawer.getByText("在途批次提示")).toBeVisible();
  await expect(drawer.getByText("库存投影（37 天）")).toBeVisible();

  await drawer.getByRole("button", { name: "前往审批与执行" }).click();
  await expect(page).toHaveURL(/\/approvals$/);
  await expect(page.getByRole("heading", { name: "审批与执行", level: 1 })).toBeVisible();
});

test("数据健康与评测看板顶部结论卡正常展示", async ({ page }) => {
  await loginAsDefault(page);

  await page.getByRole("menuitem", { name: "数据健康" }).click();
  await expect(page.getByRole("heading", { name: "数据健康", level: 1 })).toBeVisible();
  await expect(page.locator(".status-strip").first()).toBeVisible();
  const qualityStrip = await page.locator(".status-strip").first().boundingBox();
  expect(qualityStrip!.height).toBeLessThanOrEqual(64);
  await expect(page.getByText("质量门禁", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("已登记数据域")).toBeVisible();
  await expect(page.getByText("最近导入任务", { exact: true })).toBeVisible();
  await expect(page.getByText("补货库存口径（只读仓储事实）")).toBeVisible();
  await expect(page.getByText("SP-2027-04-v5", { exact: false })).toBeVisible();
  await expect(page.getByText("阻断 SKU").first()).toBeVisible();

  await page.getByRole("menuitem", { name: "评测看板" }).click();
  await expect(page.getByRole("heading", { name: "评测看板", level: 1 })).toBeVisible();
  await expect(page.locator(".status-strip").filter({ hasText: "只读评测看板" })).toBeVisible();
  await expect(page.getByText("执行面 · 规则模式")).toBeVisible();
  await expect(page.getByText("执行面 · 脚本模式")).toBeVisible();
  await expect(page.getByText("多 Agent · JOINT 案例")).toBeVisible();
  await expect(page.getByText("执行面评测", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("300 条执行基线未运行 live")).toBeVisible();
  await expect(page.getByText("专项实时评测（真实模型）")).toBeVisible();
  await expect(page.getByText("真实模型 live 已执行并通过门槛")).toBeVisible();
  await expect(page.locator(".ant-card").filter({ hasText: "UAT-29 live 质量" }).getByText("40 / 40")).toBeVisible();
  await expect(page.locator(".ant-card").filter({ hasText: "红队 live" }).getByText("48 / 48")).toBeVisible();
  await expect(page.getByText("实时模式已阻断")).toHaveCount(0);
});

test.describe("窄屏响应式冒烟", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("窄屏登录后可打开补货计划且全部工作台页面无横向溢出", async ({ page }) => {
    await loginAsDefault(page);
    await expect(page.getByRole("heading", { name: "驾驶舱", level: 1 })).toBeVisible();

    const routes: Array<{ path: string; heading: string }> = [
      { path: "/replenishment", heading: "补货计划" },
      { path: "/analysis", heading: "经营问答" },
      { path: "/alerts", heading: "预警与方案" },
      { path: "/approvals", heading: "审批与执行" },
      { path: "/quality", heading: "数据健康" },
      { path: "/evaluations", heading: "评测看板" },
      { path: "/", heading: "驾驶舱" },
    ];

    for (const route of routes) {
      await page.goto(route.path);
      await expect(page.getByRole("heading", { name: route.heading, level: 1 })).toBeVisible({ timeout: 15_000 });
      await expect(page.locator(".ant-spin-spinning")).toHaveCount(0, { timeout: 15_000 });
      await page.waitForTimeout(200);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${route.path} should not overflow horizontally at 390px`).toBeLessThanOrEqual(1);
      if (route.path === "/replenishment") {
        await expect(page.getByText("建议补货 SKU")).toBeVisible();
        await expect(page.getByText("计划采购金额")).toBeVisible();
        await expect(page.getByText("策略 v5", { exact: true })).toBeVisible();
        await expect(page.getByText("SKU-1001").first()).toBeVisible();
      }
      if (route.path === "/approvals") {
        await expect(page.locator(".status-strip").first()).toBeVisible();
      }
    }
    await expect(page.locator(".ant-layout-sider")).toHaveClass(/ant-layout-sider-collapsed/);
  });
});