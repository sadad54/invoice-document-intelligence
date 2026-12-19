import { defineConfig } from "@playwright/test";

// Runs against a live stack (docker compose up, or scripts/dev.py + npm run dev).
export default defineConfig({
  testDir: "./tests",
  timeout: 120_000,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    // Use an installed Chrome when present (PW_CHANNEL=chrome); default is Playwright's own Chromium.
    channel: process.env.PW_CHANNEL || undefined,
    launchOptions: process.env.PW_EXECUTABLE ? { executablePath: process.env.PW_EXECUTABLE } : {},
  },
  outputDir: "tests/results",
});
