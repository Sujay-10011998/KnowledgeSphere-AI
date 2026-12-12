import { defineConfig, devices } from "@playwright/test";

const PORT = Number(process.env.E2E_PORT || 3107);

/**
 * End-to-end tests against a production build. The API is mocked in each test
 * (see e2e/fixtures.ts), so no backend or database is needed.
 * Browser: the installed Microsoft Edge (`E2E_CHANNEL=chrome` for Chrome,
 * or `E2E_CHANNEL=` with `npx playwright install chromium` for bundled Chromium).
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], channel: process.env.E2E_CHANNEL ?? "msedge" },
    },
  ],
  webServer: {
    command: `npm run build && npx next start -p ${PORT}`,
    url: `http://127.0.0.1:${PORT}/login`,
    reuseExistingServer: !process.env.CI,
    timeout: 300_000,
  },
});
