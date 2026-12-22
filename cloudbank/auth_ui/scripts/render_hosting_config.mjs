#!/usr/bin/env node
/**
 * Renders gitignored `firebase.json` and `.firebaserc` for an isolated
 * secondary Firebase Hosting site with a strictly scoped Content-Security-Policy.
 *
 * Uses the same fail-closed `validateBuildEnv` validator as `scripts/build_deploy.mjs`
 * and refuses to write Hosting config unless `dist/` contains a matching successful
 * deploy build manifest (`dist/.build-manifest.json`).
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'
import {
  DOMAIN_RE,
  PROJECT_ID_RE,
  isMainModule,
  isSyntheticCiIdentifier,
  parseAllowedProvidersStrict,
  validateBuildEnv,
} from './validate_build_env.mjs'
import { computeDeployConfigDigest, DEPLOY_MANIFEST_NAME } from './build_deploy.mjs'

const pkgDir = dirname(dirname(fileURLToPath(import.meta.url)))
const TEMPLATE_PATH = resolve(pkgDir, 'firebase.json.template')

const SITE_ID_RE = /^[a-z0-9][a-z0-9-]{2,62}$/

function parseOrigin(raw, label, { allowLoopbackHttp = false } = {}) {
  const trimmed = (raw ?? '').trim()
  if (!trimmed || trimmed.includes('*') || trimmed.includes('<') || trimmed.includes('>')) {
    throw new Error(`${label} must be a concrete origin without wildcards or placeholders`)
  }
  let parsed
  try {
    parsed = new URL(trimmed)
  } catch {
    throw new Error(`${label} is not a valid URL: ${trimmed}`)
  }
  const isLoopback = parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost'
  if (parsed.protocol !== 'https:' && !(allowLoopbackHttp && parsed.protocol === 'http:' && isLoopback)) {
    throw new Error(`${label} must use https://`)
  }
  if (!allowLoopbackHttp && (!DOMAIN_RE.test(parsed.hostname) || isSyntheticCiIdentifier(parsed.hostname))) {
    throw new Error(`${label} must use a concrete non-synthetic hostname for Firebase Hosting`)
  }
  return parsed.origin
}

function normalizeProvidersList(allowedProviders) {
  if (!Array.isArray(allowedProviders) || allowedProviders.length === 0) {
    throw new Error('allowedProviders must be a non-empty array of supported providers')
  }
  return parseAllowedProvidersStrict(allowedProviders.join(','))
}

export function buildContentSecurityPolicy({
  targetOrigin,
  authDomain,
  allowedProviders,
  extraConnectOrigins = [],
  allowLoopbackHttp = false,
}) {
  const normalizedTarget = parseOrigin(targetOrigin, 'VITE_AUTH_APP_URL', { allowLoopbackHttp })
  const normalizedDomain = (authDomain ?? '').trim().toLowerCase()
  const providers = normalizeProvidersList(allowedProviders)
  const allowGoogle = providers.includes('google.com')

  if (!allowLoopbackHttp) {
    if (!DOMAIN_RE.test(normalizedDomain) || isSyntheticCiIdentifier(normalizedDomain)) {
      throw new Error('VITE_AUTH_DOMAIN must be a concrete non-synthetic bare hostname')
    }
  } else if (!normalizedDomain) {
    throw new Error('VITE_AUTH_DOMAIN is required')
  }

  const normalizedExtras = extraConnectOrigins.map((origin, idx) =>
    parseOrigin(origin, `extraConnectOrigins[${idx}]`, { allowLoopbackHttp }),
  )

  const connectSources = [
    "'self'",
    'https://www.googleapis.com',
    'https://identitytoolkit.googleapis.com',
    'https://securetoken.googleapis.com',
    'https://iap.googleapis.com',
    normalizedTarget,
    ...normalizedExtras,
  ]

  const authFrameOrigin =
    normalizedDomain.startsWith('http://') || normalizedDomain.startsWith('https://')
      ? parseOrigin(normalizedDomain, 'VITE_AUTH_DOMAIN', { allowLoopbackHttp })
      : `https://${normalizedDomain}`

  // Modular `firebase/auth` omits `popupRedirectResolver` in password-only mode,
  // so `apis.google.com` and Google auth frames are only needed when `google.com` is enabled.
  const scriptSrc = allowGoogle ? "script-src 'self' https://apis.google.com" : "script-src 'self'"
  const frameSrc = allowGoogle
    ? `frame-src 'self' ${authFrameOrigin} https://accounts.google.com`
    : "frame-src 'none'"

  return [
    "default-src 'none'",
    scriptSrc,
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src ${Array.from(new Set(connectSources)).join(' ')}`,
    frameSrc,
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "object-src 'none'",
  ].join('; ')
}

export function renderHostingConfig({
  siteId,
  projectId,
  targetOrigin,
  authDomain,
  allowedProviders,
  extraConnectOrigins = [],
  allowLoopbackHttp = false,
}) {
  const trimmedSite = (siteId ?? '').trim().toLowerCase()
  const trimmedProject = (projectId ?? '').trim()
  if (!SITE_ID_RE.test(trimmedSite)) {
    throw new Error('FIREBASE_HOSTING_SITE must be a valid isolated Firebase Hosting site ID')
  }
  if (!allowLoopbackHttp) {
    if (isSyntheticCiIdentifier(trimmedSite)) {
      throw new Error('FIREBASE_HOSTING_SITE must not use a synthetic CI site ID for live hosting')
    }
    if (!PROJECT_ID_RE.test(trimmedProject)) {
      throw new Error('VITE_AUTH_PROJECT_ID must be a valid GCP project ID')
    }
    if (trimmedSite === trimmedProject.toLowerCase()) {
      throw new Error(
        `FIREBASE_HOSTING_SITE ('${trimmedSite}') must be a dedicated secondary Hosting site, not the project's default site matching '${trimmedProject}'`,
      )
    }
    const normalizedDomain = (authDomain ?? '').trim().toLowerCase()
    if (
      normalizedDomain === `${trimmedProject.toLowerCase()}.web.app` ||
      normalizedDomain === `${trimmedProject.toLowerCase()}.firebaseapp.com`
    ) {
      throw new Error(
        `VITE_AUTH_DOMAIN ('${normalizedDomain}') must not target the project's default Hosting domain`,
      )
    }
    if (
      (normalizedDomain.endsWith('.web.app') || normalizedDomain.endsWith('.firebaseapp.com')) &&
      normalizedDomain !== `${trimmedSite}.web.app` &&
      normalizedDomain !== `${trimmedSite}.firebaseapp.com`
    ) {
      throw new Error(
        `VITE_AUTH_DOMAIN ('${normalizedDomain}') is a Firebase managed domain that does not match FIREBASE_HOSTING_SITE ('${trimmedSite}')`,
      )
    }
  }

  const csp = buildContentSecurityPolicy({
    targetOrigin,
    authDomain,
    allowedProviders,
    extraConnectOrigins,
    allowLoopbackHttp,
  })
  const template = readFileSync(TEMPLATE_PATH, 'utf-8')
  const rendered = template
    .replace('__FIREBASE_HOSTING_SITE__', trimmedSite)
    .replace('__CONTENT_SECURITY_POLICY__', csp)
  return JSON.parse(rendered)
}

export function verifyDeployDistManifest(distDir, validated) {
  const indexPath = resolve(distDir, 'index.html')
  const manifestPath = resolve(distDir, DEPLOY_MANIFEST_NAME)
  if (!existsSync(indexPath)) {
    throw new Error(
      `Missing deploy bundle at ${indexPath}. Run 'npm run build' with the live deploy variables first.`,
    )
  }
  if (!existsSync(manifestPath)) {
    throw new Error(
      `Missing deploy manifest at ${manifestPath}. Rebuild with 'npm run build' (never 'npm run build:ci') before rendering Firebase Hosting config.`,
    )
  }
  let manifest
  try {
    manifest = JSON.parse(readFileSync(manifestPath, 'utf-8'))
  } catch {
    throw new Error(`Invalid JSON in ${manifestPath}; rebuild with 'npm run build'.`)
  }
  if (manifest?.mode !== 'deploy') {
    throw new Error(`Refusing non-deploy bundle in ${distDir}; rebuild with 'npm run build'.`)
  }
  const sameProviders =
    Array.isArray(manifest.allowedProviders) &&
    manifest.allowedProviders.length === validated.allowedProviders.length &&
    manifest.allowedProviders.every((p, idx) => p === validated.allowedProviders[idx])

  const expectedDigest = computeDeployConfigDigest(validated)
  if (
    typeof manifest.configSha256 !== 'string' ||
    manifest.configSha256 !== expectedDigest ||
    manifest.projectId !== validated.projectId ||
    manifest.authDomain !== validated.authDomain ||
    manifest.tenantId !== validated.tenantId ||
    manifest.appOrigin !== validated.appOrigin ||
    manifest.appUrl !== validated.appUrl ||
    !sameProviders
  ) {
    throw new Error(
      `Existing dist/ deploy bundle does not match the current VITE_AUTH_* environment. Re-run 'npm run build' with the same environment before rendering Firebase Hosting config.`,
    )
  }
}

if (isMainModule(import.meta.url)) {
  try {
    const validated = validateBuildEnv(process.env, { mode: 'deploy' })
    const siteId = (process.env.FIREBASE_HOSTING_SITE ?? '').trim()
    const distDir = resolve(pkgDir, 'dist')
    verifyDeployDistManifest(distDir, validated)

    const firebaseConfig = renderHostingConfig({
      siteId,
      projectId: validated.projectId,
      targetOrigin: validated.appOrigin,
      authDomain: validated.authDomain,
      allowedProviders: validated.allowedProviders,
    })

    const firebaseJsonPath = resolve(pkgDir, 'firebase.json')
    const firebasercPath = resolve(pkgDir, '.firebaserc')
    writeFileSync(firebaseJsonPath, `${JSON.stringify(firebaseConfig, null, 2)}\n`, {
      encoding: 'utf-8',
      mode: 0o600,
    })
    writeFileSync(
      firebasercPath,
      `${JSON.stringify({ projects: { default: validated.projectId } }, null, 2)}\n`,
      { encoding: 'utf-8', mode: 0o600 },
    )
    console.log(`Rendered firebase.json and .firebaserc for isolated site '${siteId}'.`)
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err))
    process.exit(1)
  }
}
