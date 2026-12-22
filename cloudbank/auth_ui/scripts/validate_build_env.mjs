#!/usr/bin/env node
/**
 * Fail-closed validator for `cloudbank/auth_ui` build and Hosting configuration.
 *
 * Shared single source of truth across deploy builds (`scripts/build_deploy.mjs`),
 * offline CI builds (`scripts/build_ci.mjs`), and Firebase Hosting config rendering
 * (`scripts/render_hosting_config.mjs`).
 */
import { resolve } from 'node:path'
import process from 'node:process'
import { pathToFileURL } from 'node:url'

export const DOMAIN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i
export const PROJECT_ID_RE = /^(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]$/
export const TENANT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/
export const API_KEY_RE = /^[A-Za-z0-9_-]{20,128}$/
export const ALLOWED_PROVIDERS = new Set(['password', 'google.com'])

export function isMainModule(metaUrl) {
  if (!process.argv[1]) return false
  return pathToFileURL(resolve(process.argv[1])).href === metaUrl
}

function hasPlaceholder(val) {
  return val.includes('<') || val.includes('>') || val.includes('*')
}

export function isSyntheticCiIdentifier(value) {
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

export function parseAllowedProvidersStrict(raw) {
  if (raw === undefined || raw === null) {
    throw new Error(
      'VITE_AUTH_ALLOWED_PROVIDERS is required (explicitly set password, google.com, or password,google.com)',
    )
  }
  const trimmed = String(raw).trim()
  if (!trimmed) {
    throw new Error('VITE_AUTH_ALLOWED_PROVIDERS must not be empty')
  }
  const parsed = []
  for (const rawPart of trimmed.split(',')) {
    const candidate = rawPart.trim().toLowerCase()
    if (!candidate) {
      throw new Error(
        'VITE_AUTH_ALLOWED_PROVIDERS must not contain empty comma-separated entries',
      )
    }
    if (!ALLOWED_PROVIDERS.has(candidate)) {
      throw new Error(
        `VITE_AUTH_ALLOWED_PROVIDERS contains unsupported provider '${rawPart.trim()}' (allowed: password, google.com)`,
      )
    }
    if (!parsed.includes(candidate)) {
      parsed.push(candidate)
    }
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
  const rawProviders = env.VITE_AUTH_ALLOWED_PROVIDERS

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
      if (parsed.protocol !== 'https:') {
        errors.push('VITE_AUTH_APP_URL must use https://')
      }
      if (parsed.username || parsed.password) {
        errors.push('VITE_AUTH_APP_URL must not contain credentials')
      }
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
    allowedProviders = parseAllowedProvidersStrict(rawProviders)
  } catch (err) {
    errors.push(err instanceof Error ? err.message : String(err))
  }

  if (errors.length > 0) {
    throw new Error(`Invalid auth_ui build configuration:\n- ${errors.join('\n- ')}`)
  }

  return {
    apiKey,
    authDomain,
    projectId,
    tenantId,
    appUrl,
    appOrigin,
    allowedProviders,
  }
}

if (isMainModule(import.meta.url)) {
  const modeArg = process.argv.find((arg) => arg.startsWith('--mode='))
  const mode = modeArg ? modeArg.slice('--mode='.length) : 'deploy'
  try {
    validateBuildEnv(process.env, { mode })
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err))
    process.exit(1)
  }
}
