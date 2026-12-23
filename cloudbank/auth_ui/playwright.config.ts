import { defineConfig, devices } from '@playwright/test'

const isCI = Boolean(process.env.CI)
const authUiPort = Number.parseInt(process.env.CLOUDBANK_AUTH_UI_E2E_PORT ?? '4174', 10) || 4174
const passwordOnlyPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_PW_ONLY_PORT ?? '4175', 10) || 4175
const redirectPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_REDIRECT_PORT ?? '4176', 10) || 4176
const targetPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_TARGET_PORT ?? '4177', 10) || 4177

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,
  workers: 1,
  timeout: 30_000,
  reporter: isCI ? [['github'], ['list']] : 'list',
  use: {
    // `gcip-iap` v2 `isLocalhostOrHttpsURL` permits `http://localhost:...`
    // (and `https://...`) while rejecting `http://127.0.0.1:...`.
    baseURL: `http://localhost:${authUiPort}`,
    trace: 'retain-on-failure',
    viewport: { width: 1280, height: 800 },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    // Always rebuild fresh CI bundles (`dist-ci/` and `dist-ci-password-only/`) so E2E
    // never reuses stale artifacts or overwrites a live Hosting deploy in `dist/`.
    command: "sh -c 'node scripts/auth_ui_cli.mjs build-ci && exec node e2e/serve_auth_ui.mjs'",
    url: `http://localhost:${authUiPort}/healthz`,
    reuseExistingServer: false,
    timeout: 45_000,
    env: {
      ...process.env,
      CLOUDBANK_AUTH_UI_E2E_PORT: String(authUiPort),
      CLOUDBANK_AUTH_UI_PW_ONLY_PORT: String(passwordOnlyPort),
      CLOUDBANK_AUTH_UI_REDIRECT_PORT: String(redirectPort),
      CLOUDBANK_AUTH_UI_TARGET_PORT: String(targetPort),
    },
  },
})
