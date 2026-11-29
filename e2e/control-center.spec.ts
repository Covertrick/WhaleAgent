import { expect, test } from "@playwright/test";

/**
 * 真实浏览器端到端：只验证「页面能渲染后端真实状态」，
 * 不做数据断言之外的业务推断。
 *
 * 运行前提：
 *   python scripts/seed_observability_demo.py     # 产生真实 Run
 *   npx playwright install chromium
 *   npx playwright test
 */

async function pickRun(page: import("@playwright/test").Page): Promise<string> {
  const response = await page.request.get("/api/runs?limit=20");
  expect(response.ok()).toBeTruthy();
  const data = await response.json();
  const runs = data.runs || [];
  expect(runs.length).toBeGreaterThan(0);
  return runs[0].run_id;
}

test("dashboard 加载且无控制台错误", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(String(err)));
  await page.goto("/dash");
  await expect(page.locator("body")).toContainText("WhaleAgent");
  expect(errors).toEqual([]);
});

test("状态页展示版本与快照", async ({ page }) => {
  const run = await pickRun(page);
  await page.goto(`/dash?tab=state&run=${run}`);
  await expect(page.locator("section[v-show]").first()).toBeVisible();
  await expect(page.locator("body")).toContainText(/版本时间线|NOT_RECORDED/);
});

test("证据页与账本页可渲染", async ({ page }) => {
  const run = await pickRun(page);
  await page.goto(`/dash?tab=evidence&run=${run}`);
  await expect(page.locator("body")).toContainText(/Evidence|NOT_RECORDED/);
  await page.goto(`/dash?tab=ledger&run=${run}`);
  await expect(page.locator("body")).toContainText(/账本|UNKNOWN|NOT_RECORDED/);
});

test("指标页显示真实窗口", async ({ page }) => {
  await page.goto("/dash?tab=metrics");
  await expect(page.locator("body")).toContainText(/成功率|NOT_RECORDED/);
});

test("策略页列出注册策略", async ({ page }) => {
  await page.goto("/dash?tab=policies");
  await expect(page.locator("body")).toContainText(/react|egaa|NOT_RECORDED/);
});

test("记忆版本页显示 current 或 NOT_RECORDED", async ({ page }) => {
  await page.goto("/dash?tab=memver");
  await expect(page.locator("body")).toContainText(/memory_v|NOT_RECORDED/);
});

test("概览页无 500（所有面板接口健康）", async ({ page }) => {
  const failures: string[] = [];
  page.on("response", (response) => {
    if (response.status() >= 500) failures.push(response.url());
  });
  await page.goto("/dash?tab=overview");
  await page.waitForTimeout(1500);
  expect(failures).toEqual([]);
});
