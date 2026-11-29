import { chromium } from "@playwright/test";

const cdp = process.env.CC_CDP || "http://127.0.0.1:9222";
const base = process.env.CC_BASE_URL || "http://127.0.0.1:8790";

const browser = await chromium.connectOverCDP(cdp);
const contexts = browser.contexts();
const context = contexts[0] || (await browser.newContext());
const page = await context.newPage();
const errors = [];
page.on("pageerror", (err) => errors.push(String(err)));
await page.goto(`${base}/dash?tab=metrics`, { waitUntil: "domcontentloaded", timeout: 20000 });
await page.waitForTimeout(2500);
const title = await page.title();
const text = (await page.locator("body").innerText()).slice(0, 300);
await page.screenshot({ path: ".probe-cdp.png", fullPage: true });
console.log(JSON.stringify({ title, text, errors, shot: true }, null, 2));
await browser.close();
