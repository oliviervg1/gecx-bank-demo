#!/usr/bin/env node
/**
 * Multi-origin local E2E server for `cloudbank/auth_ui` CI bundles.
 *
 * Runs four distinct loopback origins (all bound to `127.0.0.1`, addressed via
 * `http://localhost:<port>` because `gcip-iap` v2 permits `localhost` or `https`):
 *   1. Auth UI (dual-provider `dist-ci/`, default port 4174)
 *   2. Auth UI (password-only `dist-ci-password-only/`, default port 4175)
 *   3. Simulated IAP Redirect Server (`POST /iap-redirect`, default port 4176)
 *   4. Simulated Cloud Run target (`GET /target-app/set-cookie` + cookie-gated
 *      `GET /target-app/signed-in`, default port 4177)
 */
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { readFileSync, statSync } from 'node:fs'
import { dirname, extname, resolve, sep } from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'
import { CI_OUT_DIR, CI_PASSWORD_ONLY_OUT_DIR, CI_SYNTHETIC_ENV } from '../scripts/build_ci.mjs'
import { renderHostingConfig } from '../scripts/render_hosting_config.mjs'

const pkgDir = dirname(dirname(fileURLToPath(import.meta.url)))
const authPort = Number.parseInt(process.env.CLOUDBANK_AUTH_UI_E2E_PORT ?? '4174', 10) || 4174
const passwordOnlyPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_PW_ONLY_PORT ?? '4175', 10) || 4175
const redirectPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_REDIRECT_PORT ?? '4176', 10) || 4176
const targetPort =
  Number.parseInt(process.env.CLOUDBANK_AUTH_UI_TARGET_PORT ?? '4177', 10) || 4177

const authOrigin = `http://localhost:${authPort}`
const passwordOnlyOrigin = `http://localhost:${passwordOnlyPort}`
const redirectOrigin = `http://localhost:${redirectPort}`
const targetOrigin = `http://localhost:${targetPort}`
const allowedAuthOrigins = new Set([authOrigin, passwordOnlyOrigin])

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.json': 'application/json; charset=utf-8',
}

/** @type {Map<string, { email: string; state: string; tenant: string }>} */
const pendingRedirectTokens = new Map()
/** @type {Map<string, { email: string; state: string; tenant: string }>} */
const activeSessionCookies = new Map()

function readBody(req) {
  return new Promise((resolveBody, rejectBody) => {
    const chunks = []
    req.on('data', (chunk) => chunks.push(chunk))
    req.on('end', () => resolveBody(Buffer.concat(chunks).toString('utf-8')))
    req.on('error', rejectBody)
  })
}

function decodeJwtPayload(token) {
  const parts = String(token).split('.')
  if (parts.length !== 3) return null
  try {
    const padded = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    return JSON.parse(Buffer.from(padded, 'base64').toString('utf-8'))
  } catch {
    return null
  }
}

function parseCookieHeader(headerValue) {
  const cookies = new Map()
  for (const part of String(headerValue ?? '').split(';')) {
    const idx = part.indexOf('=')
    if (idx <= 0) continue
    cookies.set(part.slice(0, idx).trim(), part.slice(idx + 1).trim())
  }
  return cookies
}

function createStaticAuthServer({ distSubdir, siteId, origin, allowedProviders }) {
  const distDir = resolve(pkgDir, distSubdir)
  const rendered = renderHostingConfig({
    siteId,
    projectId: CI_SYNTHETIC_ENV.VITE_AUTH_PROJECT_ID,
    targetOrigin,
    authDomain: origin,
    allowedProviders,
    extraConnectOrigins: [redirectOrigin],
    allowLoopbackHttp: true,
  })
  const securityHeaders = Object.fromEntries(
    rendered.hosting.headers[0].headers.map((entry) => [entry.key, entry.value]),
  )

  return createServer((req, res) => {
    const url = new URL(req.url ?? '/', origin)
    if (url.pathname === '/healthz') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' })
      res.end('ok')
      return
    }

    const relativePath = url.pathname === '/' ? 'index.html' : url.pathname.replace(/^\/+/, '')
    const candidate = resolve(distDir, relativePath)
    if (candidate !== distDir && !candidate.startsWith(`${distDir}${sep}`)) {
      res.writeHead(404, securityHeaders)
      res.end('Not Found')
      return
    }

    try {
      const stat = statSync(candidate)
      if (!stat.isFile()) {
        res.writeHead(404, securityHeaders)
        res.end('Not Found')
        return
      }
      const ext = extname(candidate)
      const cacheControl = relativePath.startsWith('assets/')
        ? 'public, max-age=31536000, immutable'
        : 'no-store'
      res.writeHead(200, {
        ...securityHeaders,
        'Content-Type': MIME_TYPES[ext] ?? 'application/octet-stream',
        'Cache-Control': cacheControl,
      })
      res.end(readFileSync(candidate))
    } catch {
      res.writeHead(404, securityHeaders)
      res.end('Not Found')
    }
  })
}

const dualAuthServer = createStaticAuthServer({
  distSubdir: CI_OUT_DIR,
  siteId: 'cloudbank-auth-e2e',
  origin: authOrigin,
  allowedProviders: ['password', 'google.com'],
})

const passwordOnlyAuthServer = createStaticAuthServer({
  distSubdir: CI_PASSWORD_ONLY_OUT_DIR,
  siteId: 'cloudbank-auth-pw-e2e',
  origin: passwordOnlyOrigin,
  allowedProviders: ['password'],
})

const redirectServer = createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', redirectOrigin)
  const reqOrigin = req.headers.origin ?? ''
  const corsHeaders = allowedAuthOrigins.has(reqOrigin)
    ? {
        'Access-Control-Allow-Origin': reqOrigin,
        'Access-Control-Allow-Methods': 'POST, OPTIONS',
        'Access-Control-Allow-Headers': 'content-type',
        Vary: 'Origin',
      }
    : {}

  if (req.method === 'OPTIONS' && url.pathname === '/iap-redirect') {
    res.writeHead(204, corsHeaders)
    res.end()
    return
  }

  if (req.method === 'POST' && url.pathname === '/iap-redirect') {
    if (!allowedAuthOrigins.has(reqOrigin)) {
      res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' })
      res.end(JSON.stringify({ error: { status: 'PERMISSION_DENIED', message: 'Disallowed Origin' } }))
      return
    }
    const raw = await readBody(req)
    let parsed
    try {
      parsed = JSON.parse(raw || '{}')
    } catch {
      res.writeHead(400, { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8' })
      res.end(JSON.stringify({ error: { status: 'INVALID_ARGUMENT', message: 'Invalid JSON' } }))
      return
    }

    const payload = decodeJwtPayload(parsed.id_token)
    const tenant = payload?.firebase?.tenant
    const email = typeof payload?.email === 'string' ? payload.email : ''
    const state = typeof parsed.state === 'string' ? parsed.state : ''

    if (
      !email ||
      tenant !== CI_SYNTHETIC_ENV.VITE_AUTH_TENANT_ID ||
      !state.startsWith('state-')
    ) {
      res.writeHead(400, { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8' })
      res.end(
        JSON.stringify({
          error: { status: 'INVALID_ARGUMENT', message: 'Invalid tenant token or state' },
        }),
      )
      return
    }

    const redirectToken = `iap-3p-${randomUUID()}`
    pendingRedirectTokens.set(redirectToken, { email, state, tenant })
    res.writeHead(200, {
      ...corsHeaders,
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    })
    res.end(
      JSON.stringify({
        redirectToken,
        originalUri: `${targetOrigin}/target-app/signed-in`,
        targetUri: `${targetOrigin}/target-app/set-cookie`,
      }),
    )
    return
  }

  res.writeHead(404, corsHeaders)
  res.end('Not Found')
})

const targetServer = createServer((req, res) => {
  const url = new URL(req.url ?? '/', targetOrigin)
  const reqOrigin = req.headers.origin ?? ''
  const corsHeaders = allowedAuthOrigins.has(reqOrigin)
    ? {
        'Access-Control-Allow-Origin': reqOrigin,
        'Access-Control-Allow-Credentials': 'true',
        'Access-Control-Allow-Methods': 'GET, OPTIONS',
        'Access-Control-Allow-Headers': 'x-iap-3p-token',
        Vary: 'Origin',
      }
    : {}

  if (req.method === 'OPTIONS' && url.pathname === '/target-app/set-cookie') {
    res.writeHead(204, corsHeaders)
    res.end()
    return
  }

  if (req.method === 'GET' && url.pathname === '/target-app/set-cookie') {
    const token = String(req.headers['x-iap-3p-token'] ?? '')
    const exchange = pendingRedirectTokens.get(token)
    if (!exchange || !allowedAuthOrigins.has(reqOrigin)) {
      res.writeHead(401, { ...corsHeaders, 'Content-Type': 'text/plain; charset=utf-8' })
      res.end('Invalid or unknown x-iap-3p-token')
      return
    }
    pendingRedirectTokens.delete(token)
    const cookieVal = `sess-${randomUUID()}`
    activeSessionCookies.set(cookieVal, exchange)
    res.writeHead(200, {
      ...corsHeaders,
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'no-store',
      'Set-Cookie': `GCP_IAAP_AUTH_TOKEN=${cookieVal}; Path=/target-app; HttpOnly; SameSite=Lax`,
    })
    res.end('OK')
    return
  }

  if (req.method === 'GET' && url.pathname === '/target-app/signed-in') {
    const cookies = parseCookieHeader(req.headers.cookie)
    const token = cookies.get('GCP_IAAP_AUTH_TOKEN') ?? ''
    const session = activeSessionCookies.get(token)
    if (!session) {
      res.writeHead(401, {
        'Content-Type': 'text/plain; charset=utf-8',
        'Cache-Control': 'no-store',
      })
      res.end('Missing or invalid IAP session cookie')
      return
    }
    res.writeHead(200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
    })
    res.end(
      `<!doctype html><html lang="en"><body><h1>Cloudbank Session Established</h1><p id="exchange-status">verified:${session.email}:${session.state}</p></body></html>`,
    )
    return
  }

  res.writeHead(404)
  res.end('Not Found')
})

dualAuthServer.listen(authPort, '127.0.0.1', () => {
  console.log(`auth_ui dual-provider E2E server listening on ${authOrigin}`)
})
passwordOnlyAuthServer.listen(passwordOnlyPort, '127.0.0.1', () => {
  console.log(`auth_ui password-only E2E server listening on ${passwordOnlyOrigin}`)
})
redirectServer.listen(redirectPort, '127.0.0.1', () => {
  console.log(`simulated IAP redirect server listening on ${redirectOrigin}`)
})
targetServer.listen(targetPort, '127.0.0.1', () => {
  console.log(`simulated Cloud Run target server listening on ${targetOrigin}`)
})
