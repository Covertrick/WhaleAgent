/**
 * 截图脚本：需要真实浏览器（Playwright Chromium）。
 *
 *   python -m agent.admin.preview --port 8788 &
 *   python scripts/seed_observability_demo.py
 *   npx playwright install chromium
 *   node e2e/screenshots.mjs
 *
 * 输出到 docs/assets/control-center/。脚本不会生成任何占位图。
 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const base = process.env.CC_BASE_URL || "http://127.0.0.1:8788";
const outDir = join(process.cwd(), "docs", "assets", "control-center");

async function main() {
  mkdirSync(outDir, { recursive: true });
  const runs = await fetch(`${base}/api/runs?limit=20`).then((r) => r.json());
  const runId = (runs.runs || [])[0]?.run_id;
  if (!runId) {
    console.error("没有 Run：先跑 python scripts/seed_observability_demo.py");
    process.exit(1);
  }

  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1600, height: 1400 } });

  const pages = [
    ["overview", `/dash?tab=overview&run=${runId}`],
    ["state", `/dash?tab=state&run=${runId}`],
    ["evidence", `/dash?tab=evidence&run=${runId}`],
    ["ledger", `/dash?tab=ledger&run=${runId}`],
    ["metrics", "/dash?tab=metrics"],
    ["policies", "/dash?tab=policies"],
    ["memory", "/dash?tab=memver"],
  ];

  for (const [name, path] of pages) {
    await page.goto(`${base}${path}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: join(outDir, `${name}.png`), fullPage: true });
    console.log("saved", name);
  }
  await browser.close();
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
