import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const isCI = Boolean(process.env.CI)
const proxyPort = Number.parseInt(process.env.CLOUDBANK_E2E_PROXY_PORT ?? '8765', 10) || 8765
const webPort = Number.parseInt(process.env.CLOUDBANK_E2E_WEB_PORT ?? '4173', 10) || 4173
const distDir = fileURLToPath(new URL('./dist', import.meta.url))

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,
  workers: 1,
  timeout: 30_000,
  reporter: isCI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    trace: 'retain-on-failure',
    viewport: { width: 1280, height: 800 },
    launchOptions: {
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
        '--autoplay-policy=no-user-gesture-required',
      ],
    },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    {
      command: `node e2e/run_isolated.mjs --from-env PROXY_STATIC_DIR=CLOUDBANK_E2E_STATIC_DIR -- sh -c '[ -f dist/index.html ] || ./node_modules/.bin/vite build; exec uv --directory ../proxy run --locked python ../web/e2e/fake_bidi_server.py'`,
      url: `http://127.0.0.1:${proxyPort}/health`,
      reuseExistingServer: false,
      timeout: 30_000,
      // run_isolated.mjs strips ambient PROXY_* vars (including PROXY_MAPS_STATIC_* so E2E stays
      // on the coordinate-free stop summary card) and maps PROXY_STATIC_DIR via --from-env.
      env: {
        CLOUDBANK_E2E_PROXY_PORT: String(proxyPort),
        CLOUDBANK_E2E_STATIC_DIR: distDir,
        CLOUDBANK_E2E_WEB_PORT: String(webPort),
      },
    },
    {
      // Use a dedicated Vite mode so Vite 8.4+ per-project command locks stay
      // disjoint from interactive `npm run preview` and secondary in-test previews
      // while remaining compatible with Vite 8.3.
      command: `node e2e/run_isolated.mjs -- ./node_modules/.bin/vite preview --host 127.0.0.1 --port ${webPort} --strictPort --mode e2e-preview`,
      url: `http://127.0.0.1:${webPort}`,
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        VITE_PROXY_TARGET: `ws://127.0.0.1:${proxyPort}`,
      },
    },
  ],
})
