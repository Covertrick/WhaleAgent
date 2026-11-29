import { defineConfig } from "@playwright/test";

const baseURL = process.env.CC_BASE_URL || "http://127.0.0.1:8788";

export default defineConfig({
  testDir: ".",
  timeout: 30_000,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL,
    headless: true,
    viewport: { width: 1440, height: 1200 },
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: process.env.CC_BASE_URL
    ? undefined
    : {
        command: "python -m agent.admin.preview --port 8788",
        url: `${baseURL}/health`,
        reuseExistingServer: true,
        timeout: 30_000,
        cwd: "..",
      },
});
