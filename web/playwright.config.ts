import { defineConfig, devices } from '@playwright/test';

// 10.10: end-to-end smoke tests against the running compose stack (ADR 0035).
export default defineConfig({
  testDir: 'e2e',
  testMatch: '**/*.e2e.ts', // not *.spec.ts: those belong to Vitest
  forbidOnly: !!process.env['CI'],
  retries: process.env['CI'] ? 1 : 0,
  reporter: 'list',
  use: {
    baseURL: process.env['E2E_BASE_URL'] ?? 'http://localhost:8080',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  // no webServer: the stack runs under `docker compose up --wait`
});
