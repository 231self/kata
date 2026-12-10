import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 75_000,
  expect: { timeout: 25_000 },
  workers: 1,
  reporter: "line",
  forbidOnly: Boolean(process.env.CI),
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 1000 },
    baseURL: process.env.SDLC_E2E_URL ?? "http://127.0.0.1:8080",
    trace: "retain-on-failure",
  },
});
