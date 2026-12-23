import AxeBuilder from '@axe-core/playwright'
import { devices, expect, test, type Page } from '@playwright/test'
import { CI_SYNTHETIC_ENV } from '../scripts/auth_ui_cli.mjs'

const AUTH_ORIGIN = `http://localhost:${Number.parseInt(process.env.CLOUDBANK_AUTH_UI_E2E_PORT ?? '4174', 10) || 4174}`
const PASSWORD_ONLY_ORIGIN = `http://localhost:${Number.parseInt(process.env.CLOUDBANK_AUTH_UI_PW_ONLY_PORT ?? '4175', 10) || 4175}`
const REDIRECT_ORIGIN = `http://localhost:${Number.parseInt(process.env.CLOUDBANK_AUTH_UI_REDIRECT_PORT ?? '4176', 10) || 4176}`
const TARGET_ORIGIN = `http://localhost:${Number.parseInt(process.env.CLOUDBANK_AUTH_UI_TARGET_PORT ?? '4177', 10) || 4177}`

function makeFakeFirebaseIdToken(tenantId: string, email: string): string {
  const b64url = (obj: object) =>
    Buffer.from(JSON.stringify(obj))
      .toString('base64')
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/g, '')
  const now = Math.floor(Date.now() / 1000)
  const header = b64url({ alg: 'RS256', typ: 'JWT' })
  const payload = b64url({
    iss: `https://securetoken.google.com/${CI_SYNTHETIC_ENV.VITE_AUTH_PROJECT_ID}`,
    aud: CI_SYNTHETIC_ENV.VITE_AUTH_PROJECT_ID,
    sub: 'uid-e2e-reviewer',
    user_id: 'uid-e2e-reviewer',
    email,
    email_verified: true,
    auth_time: now,
    iat: now,
    exp: now + 3600,
    firebase: {
      tenant: tenantId,
      sign_in_provider: 'password',
    },
  })
  return `${header}.${payload}.simulated-signature`
}

async function attachPersistentMonitors(page: Page) {
  const cspViolations: string[] = []
  const consoleErrors: string[] = []

  // Expose a Node-side binding so CSP events fired on the auth page survive cross-origin
  // navigations to the target application.
  await page.exposeBinding('__reportCspViolation', (_source, detail: string) => {
    cspViolations.push(detail)
  })
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      const report = (
        window as unknown as { __reportCspViolation?: (detail: string) => void }
      ).__reportCspViolation
      report?.(`${event.effectiveDirective}:${event.blockedURI}`)
    })
  })

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text())
    }
  })

  return {
    assertClean({ ignoreConsoleErrorSubstrings = [] }: { ignoreConsoleErrorSubstrings?: string[] } = {}) {
      const unexpectedConsoleErrors = consoleErrors.filter(
        (text) => !ignoreConsoleErrorSubstrings.some((pattern) => text.includes(pattern)),
      )
      expect(cspViolations, 'Expected zero CSP violations across all navigations').toEqual([])
      expect(unexpectedConsoleErrors, 'Expected zero unexpected browser console errors').toEqual([])
    },
  }
}

async function mockProjectConfig(page: Page, authorizedDomains: string[]) {
  await page.route('https://www.googleapis.com/identitytoolkit/v3/relyingparty/getProjectConfig*', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        projectId: CI_SYNTHETIC_ENV.VITE_AUTH_PROJECT_ID,
        authorizedDomains,
      }),
    }),
  )
}

async function mockPasswordAuthEndpoints(page: Page, tenantId: string, email: string) {
  const idToken = makeFakeFirebaseIdToken(tenantId, email)

  await page.route('https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword*', async (route) => {
    const body = JSON.parse(route.request().postData() ?? '{}')
    expect(body.tenantId).toBe(tenantId)
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        localId: 'uid-e2e-reviewer',
        email: body.email,
        idToken,
        refreshToken: 'simulated-refresh-token',
        expiresIn: '3600',
        registered: true,
      }),
    })
  })

  await page.route('https://identitytoolkit.googleapis.com/v1/accounts:lookup*', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        users: [
          {
            localId: 'uid-e2e-reviewer',
            email,
            emailVerified: true,
            tenantId,
            providerUserInfo: [{ providerId: 'password', email }],
          },
        ],
      }),
    }),
  )
}

test('completes cross-origin login, cookie verification, same-browser signout clearing tenant state, and re-login prompt', async ({
  page,
  request,
}) => {
  const monitors = await attachPersistentMonitors(page)
  const tenantId = CI_SYNTHETIC_ENV.VITE_AUTH_TENANT_ID
  const apiKey = CI_SYNTHETIC_ENV.VITE_AUTH_API_KEY
  const email = 'reviewer@partner.example'

  // Unauthenticated access to the simulated target destination MUST fail without the IAP cookie
  const unauthResp = await request.get(`${TARGET_ORIGIN}/target-app/signed-in`)
  expect(unauthResp.status()).toBe(401)

  await mockProjectConfig(page, ['localhost'])
  await mockPasswordAuthEndpoints(page, tenantId, email)

  const loginUrl1 =
    `${AUTH_ORIGIN}/?mode=login` +
    `&apiKey=${encodeURIComponent(apiKey)}` +
    `&tid=${encodeURIComponent(tenantId)}` +
    `&state=state-flow-1` +
    `&redirect_uri=${encodeURIComponent(`${REDIRECT_ORIGIN}/iap-redirect`)}`

  const response = await page.goto(loginUrl1)
  expect(response?.headers()['content-security-policy']).toContain("default-src 'none'")
  expect(response?.headers()['content-security-policy']).toContain(TARGET_ORIGIN)
  expect(response?.headers()['content-security-policy']).toContain(REDIRECT_ORIGIN)
  expect(response?.headers()['cross-origin-opener-policy']).toBe('same-origin-allow-popups')
  expect(response?.headers()['cache-control']).toBe('no-store')

  await expect(page.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in with Google' })).toBeVisible()

  const axeLogin = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze()
  expect(axeLogin.violations).toEqual([])

  await page.getByLabel('Email address').fill(email)
  await page.getByLabel('Password').fill('ValidPassword123!')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  await page.waitForURL(`${TARGET_ORIGIN}/target-app/signed-in`)
  await expect(page.getByRole('heading', { name: 'Cloudbank Session Established' })).toBeVisible()
  await expect(page.locator('#exchange-status')).toHaveText(`verified:${email}:state-flow-1`)

  // Same browser context now signs out via `mode=signout`, clearing the persisted tenant user
  await page.goto(`${AUTH_ORIGIN}/?mode=signout&apiKey=${encodeURIComponent(apiKey)}`)
  await expect(page.getByRole('heading', { name: 'Signed out' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Return to Cloudbank' })).toHaveAttribute(
    'href',
    CI_SYNTHETIC_ENV.VITE_AUTH_APP_URL,
  )

  const axeSignOut = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze()
  expect(axeSignOut.violations).toEqual([])

  // Re-entering login in the same browser MUST offer the account form again (not silently reuse the old session)
  const loginUrl2 =
    `${AUTH_ORIGIN}/?mode=login` +
    `&apiKey=${encodeURIComponent(apiKey)}` +
    `&tid=${encodeURIComponent(tenantId)}` +
    `&state=state-flow-2` +
    `&redirect_uri=${encodeURIComponent(`${REDIRECT_ORIGIN}/iap-redirect`)}`

  await page.goto(loginUrl2)
  await expect(page.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeVisible()
  await expect(page.getByLabel('Email address')).toBeVisible()

  monitors.assertClean()
})

test('recovers from transient SDK error via Try again, supports password reset, and handles Google popup cleanly', async ({
  page,
}) => {
  const monitors = await attachPersistentMonitors(page)
  const tenantId = CI_SYNTHETIC_ENV.VITE_AUTH_TENANT_ID
  const apiKey = CI_SYNTHETIC_ENV.VITE_AUTH_API_KEY

  // First `getProjectConfig` fails transiently (503) so `gcip-iap` surfaces a recoverable retry error
  let projectConfigCalls = 0
  await page.route('https://www.googleapis.com/identitytoolkit/v3/relyingparty/getProjectConfig*', (route) => {
    projectConfigCalls += 1
    if (projectConfigCalls === 1) {
      return route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ error: { code: 503, message: 'UNAVAILABLE' } }),
      })
    }
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        projectId: CI_SYNTHETIC_ENV.VITE_AUTH_PROJECT_ID,
        authorizedDomains: ['localhost'],
      }),
    })
  })

  const resetPayloads: Array<Record<string, unknown>> = []
  await page.route('https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode*', async (route) => {
    resetPayloads.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>)
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ email: 'reviewer@partner.example' }),
    })
  })

  const loginUrl =
    `${AUTH_ORIGIN}/?mode=login` +
    `&apiKey=${encodeURIComponent(apiKey)}` +
    `&tid=${encodeURIComponent(tenantId)}` +
    `&state=state-retry-1` +
    `&redirect_uri=${encodeURIComponent(`${REDIRECT_ORIGIN}/iap-redirect`)}`

  await page.goto(loginUrl)
  await expect(page.getByRole('heading', { name: 'Unable to sign in' })).toBeVisible()
  await expect(page.getByRole('alert')).toContainText('Network error')
  const tryAgainBtn = page.getByRole('button', { name: 'Try again' })
  await expect(tryAgainBtn).toBeVisible()

  await tryAgainBtn.click()
  await expect(page.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeVisible()
  expect(projectConfigCalls).toBe(2)

  // Password reset flow + axe-core check
  await page.getByRole('button', { name: 'Set or reset password' }).click()
  await expect(page.getByRole('heading', { name: 'Set or reset your password' })).toBeVisible()

  const axeReset = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze()
  expect(axeReset.violations).toEqual([])

  await page.getByLabel('Email address').fill('reviewer@partner.example')
  await page.getByRole('button', { name: 'Send password link' }).click()
  await expect(page.getByRole('status')).toContainText('password link has been sent')
  expect(resetPayloads[0]?.tenantId).toBe(tenantId)
  expect(resetPayloads[0]?.requestType).toBe('PASSWORD_RESET')

  // Mock `https://apis.google.com/js/api.js` offline so Chromium genuinely enforces
  // `script-src 'self' https://apis.google.com` and lets Firebase Auth reach `window.open`.
  await page.route('https://apis.google.com/js/api.js*', async (route) => {
    const reqUrl = new URL(route.request().url())
    const cbName = reqUrl.searchParams.get('onload') ?? ''
    if (!/^[A-Za-z0-9_]+$/.test(cbName)) {
      await route.fulfill({ status: 400, contentType: 'text/javascript', body: '' })
      return
    }
    const stubScript = `
      window.gapi = {
        load: function(name, opts) {
          var cb = typeof opts === 'function' ? opts : opts && opts.callback;
          if (cb) setTimeout(cb, 0);
        },
        iframes: {
          CROSS_ORIGIN_IFRAMES_FILTER: {},
          getContext: function() {
            return {
              open: function(_opts, onOpen) {
                var fakeIframe = {
                  restyle: function() { return Promise.resolve(); },
                  ping: function(cb) { if (cb) cb(); return Promise.resolve(); },
                  register: function() {},
                  send: function(_type, _data, cb) { if (cb) cb({ status: 'ACK' }); }
                };
                return onOpen(fakeIframe);
              }
            };
          }
        }
      };
      if (typeof window[${JSON.stringify(cbName)}] === 'function') {
        window[${JSON.stringify(cbName)}]();
      }
    `
    await route.fulfill({
      status: 200,
      contentType: 'text/javascript; charset=utf-8',
      body: stubScript,
    })
  })

  await page.getByRole('button', { name: 'Back to sign in' }).click()
  await page.evaluate(() => {
    window.open = () => null
  })
  await page.getByRole('button', { name: 'Sign in with Google' }).click()
  await expect(page.getByRole('alert')).toContainText('blocked the Google sign-in window')

  // Allow only the intentional simulated 503 network console entry from the retry test.
  monitors.assertClean({ ignoreConsoleErrorSubstrings: ['status of 503'] })
})

test('handles unauthorized domain errors and runs password-only mode on mobile Chromium with strict CSP and zero gapi loads', async ({
  page,
  browser,
}) => {
  const monitors = await attachPersistentMonitors(page)
  const tenantId = CI_SYNTHETIC_ENV.VITE_AUTH_TENANT_ID
  const apiKey = CI_SYNTHETIC_ENV.VITE_AUTH_API_KEY

  // Unauthorized domain triggers gcip-iap permission-denied -> accessible error screen
  await mockProjectConfig(page, ['other-domain.example'])
  await page.goto(
    `${AUTH_ORIGIN}/?mode=login&apiKey=${encodeURIComponent(apiKey)}&tid=${encodeURIComponent(tenantId)}&state=state-denied&redirect_uri=${encodeURIComponent(`${REDIRECT_ORIGIN}/iap-redirect`)}`,
  )
  await expect(page.getByRole('alert')).toContainText(
    'not authorized for the requested application domain',
  )
  monitors.assertClean()

  // Mobile Chromium against password-only bundle (`script-src 'self'; frame-src 'none'`):
  // omitting `popupRedirectResolver` ensures ZERO `apis.google.com` loads or CSP violations.
  const mobileContext = await browser.newContext({
    ...devices['Pixel 7'],
  })
  const mobilePage = await mobileContext.newPage()
  const mobileMonitors = await attachPersistentMonitors(mobilePage)
  let gapiRequested = false
  await mobilePage.route('https://apis.google.com/**', (route) => {
    gapiRequested = true
    return route.abort('blockedbyclient')
  })

  const mobileEmail = 'mobile-reviewer@partner.example'
  await mockProjectConfig(mobilePage, ['localhost'])
  await mockPasswordAuthEndpoints(mobilePage, tenantId, mobileEmail)

  const pwOnlyUrl =
    `${PASSWORD_ONLY_ORIGIN}/?mode=login` +
    `&apiKey=${encodeURIComponent(apiKey)}` +
    `&tid=${encodeURIComponent(tenantId)}` +
    `&state=state-mobile-pw` +
    `&redirect_uri=${encodeURIComponent(`${REDIRECT_ORIGIN}/iap-redirect`)}`

  const pwResp = await mobilePage.goto(pwOnlyUrl)
  expect(pwResp?.headers()['content-security-policy']).toContain("script-src 'self';")
  expect(pwResp?.headers()['content-security-policy']).toContain("frame-src 'none'")

  await expect(mobilePage.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeVisible()
  await expect(mobilePage.getByRole('button', { name: 'Sign in with Google' })).toHaveCount(0)

  const axeMobile = await new AxeBuilder({ page: mobilePage })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze()
  expect(axeMobile.violations).toEqual([])

  await mobilePage.getByLabel('Email address').fill(mobileEmail)
  await mobilePage.getByLabel('Password').fill('ValidPassword123!')
  await mobilePage.getByRole('button', { name: 'Sign in', exact: true }).click()

  await mobilePage.waitForURL(`${TARGET_ORIGIN}/target-app/signed-in`)
  await expect(mobilePage.locator('#exchange-status')).toHaveText(
    `verified:${mobileEmail}:state-mobile-pw`,
  )
  expect(gapiRequested).toBe(false)
  mobileMonitors.assertClean()

  await mobileContext.close()
})
