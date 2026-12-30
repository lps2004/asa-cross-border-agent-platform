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

test("登录后进入驾驶舱，API 就绪且核心摘要卡可见", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);

  await loginAsDefault(page);
  await expect(page.getByRole("heading", { name: "驾驶舱", level: 1 })).toBeVisible();
  await expect(page.getByText("API 就绪")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("待审批（当前用户可见范围）")).toBeVisible();
  await expect(page.getByText("数据健康摘要")).toBeVisible();
  await expect(page.getByText("评测摘要", { exact: true })).toBeVisible();
});

test("补货计划展示 v4 策略、分桶与收货质检阻断、拆解抽屉与跳转审批入口", async ({ page }) => {
  await loginAsDefault(page);
  await page.getByRole("menuitem", { name: "补货计划" }).click();
  await expect(page).toHaveURL(/\/replenishment$/);
  await expect(page.getByRole("heading", { name: "补货计划", level: 1 })).toBeVisible();

  await expect(page.getByText("SP-2027-03-v4").first()).toBeVisible();
  await expect(page.getByText("schema 2", { exact: false }).first()).toBeVisible();
  await expect(page.getByText("在途批次风险提示", { exact: false })).toBeVisible();
  await expect(page.getByText("个 SKU 被收货/质检事实阻断补货")).toBeVisible();
  await expect(page.getByText("收货/质检阻断", { exact: false }).first()).toBeVisible();
  await expect(page.getByText("建议补货 SKU")).toBeVisible();
  await expect(page.getByText("预计最早断货日")).toBeVisible();
  await expect(page.getByText("计划采购金额")).toBeVisible();
  await expect(page.getByText("SKU-1001").first()).toBeVisible();

  await page.getByRole("row", { name: /SKU-1001/ }).first().click();
  const drawer = page.locator(".ant-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("为什么建议这个数量")).toBeVisible();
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
  await expect(page.getByText("质量门禁", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("已登记数据域")).toBeVisible();
  await expect(page.getByText("最近导入任务", { exact: true })).toBeVisible();
  await expect(page.getByText("补货库存口径（只读仓储事实）")).toBeVisible();
  await expect(page.getByText("SP-2027-03-v4", { exact: false })).toBeVisible();
  await expect(page.getByText("阻断 SKU").first()).toBeVisible();

  await page.getByRole("menuitem", { name: "评测看板" }).click();
  await expect(page.getByRole("heading", { name: "评测看板", level: 1 })).toBeVisible();
  await expect(page.getByText("执行面 · 规则模式")).toBeVisible();
  await expect(page.getByText("执行面 · 脚本模式")).toBeVisible();
  await expect(page.getByText("多 Agent · JOINT 案例")).toBeVisible();
  await expect(page.getByText("执行面评测", { exact: true }).first()).toBeVisible();
});

test.describe("窄屏响应式冒烟", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("窄屏登录后可打开补货计划且页面无横向溢出", async ({ page }) => {
    await loginAsDefault(page);
    await expect(page.getByRole("heading", { name: "驾驶舱", level: 1 })).toBeVisible();

    await page.goto("/replenishment");
    await expect(page.getByRole("heading", { name: "补货计划", level: 1 })).toBeVisible();
    await expect(page.getByText("建议补货 SKU")).toBeVisible();
    await expect(page.getByText("计划采购金额")).toBeVisible();
    await expect(page.getByText("SP-2027-03-v4").first()).toBeVisible();
    await expect(page.getByText("SKU-1001").first()).toBeVisible();
    await expect(page.locator(".ant-layout-sider")).toHaveClass(/ant-layout-sider-collapsed/);
    await page.waitForTimeout(300);

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
});