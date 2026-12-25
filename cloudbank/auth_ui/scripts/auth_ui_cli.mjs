#!/usr/bin/env node
/**
 * Unified fail-closed CLI for `cloudbank/auth_ui` builds and Firebase Hosting config.
 *
 * Subcommands:
 *   - `build`: Validates all 6 non-synthetic `VITE_AUTH_*` vars, runs `tsc -b`
 *     and `vite build` into `dist/`, and writes `0600` `dist/.build-manifest.json`.
 *   - `build-ci`: Builds offline synthetic bundles into isolated `dist-ci/` and
 *     `dist-ci-password-only/` without touching `dist/`.
 *   - `render-hosting-config`: Verifies `dist/.build-manifest.json` SHA-256 and
 *     writes `0600` `firebase.json` and `.firebaserc` for a dedicated secondary
 *     Firebase Hosting site with provider-scoped CSP headers.
 */
import { spawnSync } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { chmodSync, existsSync, lstatSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import process from 'node:process'
import { fileURLToPath, pathToFileURL } from 'node:url'

const pkgDir = dirname(dirname(fileURLToPath(import.meta.url)))
const TEMPLATE_PATH = resolve(pkgDir, 'firebase.json.template')

const DOMAIN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i
const PROJECT_ID_RE = /^(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]$/
const TENANT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/
const API_KEY_RE = /^[A-Za-z0-9_-]{20,128}$/
const ALLOWED_PROVIDERS = new Set(['password', 'google.com'])
// Matches deploy_gcip_iap.py: 4-63 lowercase alphanumerics/hyphens, never ending in '-'.
const SITE_ID_RE = /^[a-z0-9][a-z0-9-]{2,61}[a-z0-9]$/

export const DEPLOY_MANIFEST_NAME = '.build-manifest.json'
export const CI_OUT_DIR = 'dist-ci'
export const CI_PASSWORD_ONLY_OUT_DIR = 'dist-ci-password-only'

export const CI_SYNTHETIC_ENV = {
  VITE_AUTH_API_KEY: 'ci-test-api-key-0000000000',
  VITE_AUTH_DOMAIN: 'cloudbank-auth-ci.web.app',
  VITE_AUTH_PROJECT_ID: 'cloudbank-ci-project',
  VITE_AUTH_TENANT_ID: 'cloudbank-CiTenant-01',
  VITE_AUTH_APP_URL: 'https://cloudbank-ci.example.invalid/',
  VITE_AUTH_ALLOWED_PROVIDERS: 'password,google.com',
}

export const CI_PASSWORD_ONLY_ENV = {
  ...CI_SYNTHETIC_ENV,
  VITE_AUTH_ALLOWED_PROVIDERS: 'password',
}

function hasPlaceholder(val) {
  return val.includes('<') || val.includes('>') || val.includes('*')
}

function isSyntheticCiIdentifier(value) {
  const lowered = value.toLowerCase()
  return (
    /^ci-/.test(lowered) ||
    /-ci$/.test(lowered) ||
    /-ci-/.test(lowered) ||
    /-ci\./.test(lowered) ||
    /\.invalid$/.test(lowered) ||
    /citenant/i.test(value)
  )
}

function parseAllowedProvidersStrict(raw) {
  if (raw === undefined || raw === null) {
    throw new Error(
      'VITE_AUTH_ALLOWED_PROVIDERS is required (explicitly set password, google.com, or password,google.com)',
    )
  }
  const trimmed = String(raw).trim()
  if (!trimmed) throw new Error('VITE_AUTH_ALLOWED_PROVIDERS must not be empty')
  const parsed = []
  for (const rawPart of trimmed.split(',')) {
    const candidate = rawPart.trim().toLowerCase()
    if (!candidate) {
      throw new Error('VITE_AUTH_ALLOWED_PROVIDERS must not contain empty comma-separated entries')
    }
    if (!ALLOWED_PROVIDERS.has(candidate)) {
      throw new Error(
        `VITE_AUTH_ALLOWED_PROVIDERS contains unsupported provider '${rawPart.trim()}' (allowed: password, google.com)`,
      )
    }
    if (!parsed.includes(candidate)) parsed.push(candidate)
  }
  return parsed
}

export function validateBuildEnv(env, { mode = 'deploy' } = {}) {
  if (mode !== 'deploy' && mode !== 'ci') {
    throw new Error(`Unsupported validation mode '${mode}' (expected deploy or ci)`)
  }
  const errors = []
  const isDeploy = mode === 'deploy'

  const apiKey = (env.VITE_AUTH_API_KEY ?? '').trim()
  const authDomain = (env.VITE_AUTH_DOMAIN ?? '').trim().toLowerCase()
  const projectId = (env.VITE_AUTH_PROJECT_ID ?? '').trim()
  const tenantId = (env.VITE_AUTH_TENANT_ID ?? '').trim()
  const appUrlRaw = (env.VITE_AUTH_APP_URL ?? '').trim()

  if (!apiKey || hasPlaceholder(apiKey) || !API_KEY_RE.test(apiKey)) {
    errors.push(
      'VITE_AUTH_API_KEY must be a valid Firebase Web API key (20-128 URL-safe characters without spaces or placeholders)',
    )
  } else if (isDeploy && isSyntheticCiIdentifier(apiKey)) {
    errors.push('VITE_AUTH_API_KEY must not use a synthetic CI placeholder for deploy builds')
  }

  if (!authDomain || hasPlaceholder(authDomain) || !DOMAIN_RE.test(authDomain)) {
    errors.push('VITE_AUTH_DOMAIN must be a valid bare hostname (e.g. site.web.app)')
  } else if (isDeploy && isSyntheticCiIdentifier(authDomain)) {
    errors.push('VITE_AUTH_DOMAIN must not use a synthetic CI domain for deploy builds')
  }

  if (!projectId || hasPlaceholder(projectId) || !PROJECT_ID_RE.test(projectId)) {
    errors.push('VITE_AUTH_PROJECT_ID must be a valid GCP project ID')
  } else if (isDeploy && isSyntheticCiIdentifier(projectId)) {
    errors.push('VITE_AUTH_PROJECT_ID must not use a synthetic CI project ID for deploy builds')
  }

  if (!tenantId || hasPlaceholder(tenantId) || !TENANT_ID_RE.test(tenantId)) {
    errors.push('VITE_AUTH_TENANT_ID must be a valid Identity Platform tenant ID')
  } else if (isDeploy && isSyntheticCiIdentifier(tenantId)) {
    errors.push('VITE_AUTH_TENANT_ID must not use a synthetic CI tenant ID for deploy builds')
  }

  let appUrl = ''
  let appOrigin = ''
  if (!appUrlRaw || hasPlaceholder(appUrlRaw)) {
    errors.push('VITE_AUTH_APP_URL must be an explicit HTTPS URL without wildcards or placeholders')
  } else {
    try {
      const parsed = new URL(appUrlRaw)
      if (parsed.protocol !== 'https:') errors.push('VITE_AUTH_APP_URL must use https://')
      if (parsed.username || parsed.password) errors.push('VITE_AUTH_APP_URL must not contain credentials')
      if (!DOMAIN_RE.test(parsed.hostname)) {
        errors.push('VITE_AUTH_APP_URL must use a valid concrete hostname without wildcards')
      } else if (isDeploy && isSyntheticCiIdentifier(parsed.hostname)) {
        errors.push('VITE_AUTH_APP_URL must not use a synthetic CI host for deploy builds')
      }
      appUrl = parsed.toString()
      appOrigin = parsed.origin
    } catch {
      errors.push('VITE_AUTH_APP_URL is not a valid URL')
    }
  }

  let allowedProviders = []
  try {
    allowedProviders = parseAllowedProvidersStrict(env.VITE_AUTH_ALLOWED_PROVIDERS)
  } catch (err) {
    errors.push(err instanceof Error ? err.message : String(err))
  }

  if (errors.length > 0) {
    throw new Error(`Invalid auth_ui build configuration:\n- ${errors.join('\n- ')}`)
  }
  return { apiKey, authDomain, projectId, tenantId, appUrl, appOrigin, allowedProviders }
}

export function computeDeployConfigDigest(validated) {
  const canonical = JSON.stringify({
    apiKey: validated.apiKey,
    authDomain: validated.authDomain,
    projectId: validated.projectId,
    tenantId: validated.tenantId,
    appUrl: validated.appUrl,
    allowedProviders: [...validated.allowedProviders],
  })
  return createHash('sha256').update(canonical).digest('hex')
}

export function buildDeployManifest(validated) {
  return {
    mode: 'deploy',
    configSha256: computeDeployConfigDigest(validated),
    projectId: validated.projectId,
    authDomain: validated.authDomain,
    tenantId: validated.tenantId,
    appOrigin: validated.appOrigin,
    appUrl: validated.appUrl,
    allowedProviders: [...validated.allowedProviders],
    builtAt: new Date().toISOString(),
  }
}

function parseOrigin(raw, label, { allowLoopbackHttp = false } = {}) {
  const trimmed = (raw ?? '').trim()
  if (!trimmed || hasPlaceholder(trimmed)) {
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

export function buildContentSecurityPolicy({
  targetOrigin,
  authDomain,
  allowedProviders,
  extraConnectOrigins = [],
  allowLoopbackHttp = false,
}) {
  const normalizedTarget = parseOrigin(targetOrigin, 'VITE_AUTH_APP_URL', { allowLoopbackHttp })
  const normalizedDomain = (authDomain ?? '').trim().toLowerCase()
  if (!Array.isArray(allowedProviders) || allowedProviders.length === 0) {
    throw new Error('allowedProviders must be a non-empty array of supported providers')
  }
  const providers = parseAllowedProvidersStrict(allowedProviders.join(','))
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

  // Omit Google script/frame origins in password-only mode (modular SDK omits popupRedirectResolver).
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
  const rendered = readFileSync(TEMPLATE_PATH, 'utf-8')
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

  if (
    typeof manifest.configSha256 !== 'string' ||
    manifest.configSha256 !== computeDeployConfigDigest(validated) ||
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

export function writePrivateFile(filePath, content) {
  try {
    const st = lstatSync(filePath)
    if (st.isSymbolicLink()) {
      throw new Error(`Refusing to write private file through symlink: ${filePath}`)
    }
    if (!st.isFile()) {
      throw new Error(`Refusing to overwrite non-regular private file: ${filePath}`)
    }
  } catch (err) {
    if (err?.code !== 'ENOENT') throw err
  }
  const tmpPath = join(
    dirname(filePath),
    `.${basename(filePath)}.${randomBytes(8).toString('hex')}.tmp`,
  )
  try {
    writeFileSync(tmpPath, content, { encoding: 'utf-8', mode: 0o600, flag: 'wx' })
    chmodSync(tmpPath, 0o600)
    renameSync(tmpPath, filePath)
  } catch (err) {
    rmSync(tmpPath, { force: true })
    throw err
  }
}

function runBin(binName, args, env) {
  const binPath = resolve(pkgDir, 'node_modules/.bin', binName)
  const result = spawnSync(binPath, args, { cwd: pkgDir, env, stdio: 'inherit' })
  if (result.status !== 0) process.exit(result.status ?? 1)
}

function runCli(command) {
  if (command === 'build') {
    const validated = validateBuildEnv(process.env, { mode: 'deploy' })
    const env = { ...process.env, CLOUDBANK_AUTH_UI_OUT_DIR: 'dist' }
    runBin('tsc', ['-b'], env)
    runBin('vite', ['build'], env)
    writePrivateFile(
      resolve(pkgDir, 'dist', DEPLOY_MANIFEST_NAME),
      `${JSON.stringify(buildDeployManifest(validated), null, 2)}\n`,
    )
    console.log(`Built deploy bundle in dist/ and wrote ${DEPLOY_MANIFEST_NAME}.`)
    return
  }

  if (command === 'build-ci') {
    validateBuildEnv(CI_SYNTHETIC_ENV, { mode: 'ci' })
    validateBuildEnv(CI_PASSWORD_ONLY_ENV, { mode: 'ci' })
    runBin('tsc', ['-b'], { ...process.env, ...CI_SYNTHETIC_ENV })
    runBin('vite', ['build'], { ...process.env, ...CI_SYNTHETIC_ENV, CLOUDBANK_AUTH_UI_OUT_DIR: CI_OUT_DIR })
    runBin('vite', ['build'], { ...process.env, ...CI_PASSWORD_ONLY_ENV, CLOUDBANK_AUTH_UI_OUT_DIR: CI_PASSWORD_ONLY_OUT_DIR })
    return
  }

  if (command === 'render-hosting-config') {
    const validated = validateBuildEnv(process.env, { mode: 'deploy' })
    const siteId = (process.env.FIREBASE_HOSTING_SITE ?? '').trim()
    verifyDeployDistManifest(resolve(pkgDir, 'dist'), validated)
    const firebaseConfig = renderHostingConfig({
      siteId,
      projectId: validated.projectId,
      targetOrigin: validated.appOrigin,
      authDomain: validated.authDomain,
      allowedProviders: validated.allowedProviders,
    })
    writePrivateFile(
      resolve(pkgDir, 'firebase.json'),
      `${JSON.stringify(firebaseConfig, null, 2)}\n`,
    )
    writePrivateFile(
      resolve(pkgDir, '.firebaserc'),
      `${JSON.stringify({ projects: { default: validated.projectId } }, null, 2)}\n`,
    )
    console.log(`Rendered firebase.json and .firebaserc for isolated site '${siteId}'.`)
    return
  }

  throw new Error('Usage: node scripts/auth_ui_cli.mjs <build|build-ci|render-hosting-config>')
}

const isMain = process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url
if (isMain) {
  try {
    runCli(process.argv[2])
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err))
    process.exit(1)
  }
}
