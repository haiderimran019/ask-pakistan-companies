import { defineConfig, devices } from "@playwright/test";

const MOCK = 8765;
const WEB = 3100;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: `http://127.0.0.1:${WEB}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `node e2e/mock-api.mjs`,
      url: `http://127.0.0.1:${MOCK}/api/healthz`,
      env: { MOCK_API_PORT: String(MOCK) },
      reuseExistingServer: false,
    },
    {
      // Uses the production build: run `pnpm build` first (CI does).
      command: `pnpm start --port ${WEB}`,
      url: `http://127.0.0.1:${WEB}/`,
      env: { API_URL: `http://127.0.0.1:${MOCK}`, NEXT_TELEMETRY_DISABLED: "1" },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
