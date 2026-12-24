import { defineConfig, devices } from "@playwright/test";

const WEB = 3217; // 3100 is often taken by other local services

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: `http://127.0.0.1:${WEB}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    // Uses the production build: run `pnpm build` first (CI does). The site is static, built
    // from src/data/snapshot.json, so no API or database is needed.
    command: `pnpm start --port ${WEB}`,
    url: `http://127.0.0.1:${WEB}/`,
    env: { NEXT_TELEMETRY_DISABLED: "1" },
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
