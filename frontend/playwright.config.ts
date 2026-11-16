import { defineConfig } from "@playwright/test";

/**
 * Browser smoke tests (TESTING.md "Browser" layer). Phase 0 covers the
 * app shell only; feature workflows arrive with their phases.
 *
 * The dev server is used so tests stay deterministic and do not require
 * PostgreSQL/RabbitMQ; production same-origin routing is covered by
 * backend/tests/test_spa_routing.py and the Compose stack.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: "http://localhost:5173",
  },
  webServer: {
    command: "pnpm dev --port 5173 --strictPort",
    url: "http://localhost:5173",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
