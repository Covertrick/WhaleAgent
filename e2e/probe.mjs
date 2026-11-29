import { chromium } from "@playwright/test";

const base = process.env.CC_BASE_URL || "http://127.0.0.1:8790";
const channel = process.env.CC_CHANNEL || "msedge";
const browser = await chromium.launch({ channel, headless: true });
const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
const errors = [];
page.on("pageerror", (err) => errors.push(String(err)));
await page.goto(`${base}/dash?tab=metrics`, { waitUntil: "domcontentloaded", timeout: 15000 });
await page.waitForTimeout(2000);
const title = await page.title();
const text = (await page.locator("body").innerText()).slice(0, 200);
console.log(JSON.stringify({ title, text, errors }, null, 2));
await browser.close();
