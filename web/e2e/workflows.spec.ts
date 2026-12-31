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
  await expect(page.getByText("API 就绪")).toBeVisible({ timeout: 15_000 });
}

test("登录后逐页巡检全部工作台菜单且无页面异常", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await loginAs(page, "U-2001");

  const stops: Array<{ menu: string; path: RegExp; heading: string }> = [
    { menu: "补货计划", path: /\/replenishment$/, heading: "补货计划" },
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

  await expect(page.getByText("API 就绪")).toBeVisible();
  expect(pageErrors).toEqual([]);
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
  const executeModal = page.locator(".ant-modal-confirm").filter({ hasText: "确认执行「补货申请」？" });
  await expect(executeModal).toBeVisible();
  await expect(executeModal.getByText(/部分批准/)).toBeVisible();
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
  await expect(page.getByText(/报告摘要 · RPT-/)).toBeVisible({ timeout: 20_000 });

  const eventsTab = page.getByRole("tab", { name: "实时进度与事件" });
  await eventsTab.click();
  await expect(page.getByText("运行事件（SSE 实时 + Last-Event-ID 续传）")).toBeVisible();
  await expect(page.locator(".event-kind").filter({ hasText: "run.completed" }).first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".timeline-event").filter({ hasText: "运行结束：" }).first()).toBeVisible();
  await expect(page.getByText(/Last-Event-ID:/)).toBeVisible();
  await expect(page.getByText(/已收 \d+ 条事件/)).toBeVisible();

  await page.getByRole("tab", { name: "报告与引用" }).click();
  await expect(page.getByText(/报告摘要 · RPT-/)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("引用与来源")).toBeVisible();
  await expect(page.locator(".ant-alert-error")).toHaveCount(0);
});