/**
 * Typed build-time configuration for the Cloudbank IAP Identity Platform sign-in page.
 */
export type AllowedProvider = 'password' | 'google.com'

export interface AuthUiConfig {
  readonly apiKey: string
  readonly authDomain: string
  readonly projectId: string
  readonly tenantId: string
  readonly appUrl: string
  readonly allowedProviders: readonly AllowedProvider[]
}

const VALID_PROVIDERS: ReadonlySet<string> = new Set(['password', 'google.com'])
const DOMAIN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i

export function parseAllowedProviders(raw: string | undefined): readonly AllowedProvider[] {
  if (raw === undefined) {
    throw new Error('VITE_AUTH_ALLOWED_PROVIDERS is required')
  }
  const trimmed = raw.trim()
  if (!trimmed) {
    throw new Error('VITE_AUTH_ALLOWED_PROVIDERS must not be empty')
  }
  const parsed: AllowedProvider[] = []
  for (const part of trimmed.split(',')) {
    const candidate = part.trim().toLowerCase()
    if (!candidate) {
      throw new Error('VITE_AUTH_ALLOWED_PROVIDERS must not contain empty entries')
    }
    if (!VALID_PROVIDERS.has(candidate)) {
      throw new Error(`Unsupported sign-in provider: ${part.trim()}`)
    }
    const provider = candidate as AllowedProvider
    if (!parsed.includes(provider)) {
      parsed.push(provider)
    }
  }
  return parsed
}

export function loadAuthUiConfig(env: Record<string, string | undefined>): AuthUiConfig {
  const apiKey = (env.VITE_AUTH_API_KEY ?? '').trim()
  const authDomain = (env.VITE_AUTH_DOMAIN ?? '').trim().toLowerCase()
  const projectId = (env.VITE_AUTH_PROJECT_ID ?? '').trim()
  const tenantId = (env.VITE_AUTH_TENANT_ID ?? '').trim()
  const appUrl = (env.VITE_AUTH_APP_URL ?? '').trim()

  if (!apiKey || !authDomain || !projectId || !tenantId || !appUrl) {
    throw new Error(
      'Missing required auth UI build configuration (VITE_AUTH_API_KEY, VITE_AUTH_DOMAIN, VITE_AUTH_PROJECT_ID, VITE_AUTH_TENANT_ID, VITE_AUTH_APP_URL, VITE_AUTH_ALLOWED_PROVIDERS)',
    )
  }

  let parsedUrl: URL
  try {
    parsedUrl = new URL(appUrl)
  } catch {
    throw new Error('VITE_AUTH_APP_URL must be a valid HTTPS URL')
  }
  if (parsedUrl.protocol !== 'https:') {
    throw new Error('VITE_AUTH_APP_URL must use https://')
  }
  if (parsedUrl.username || parsedUrl.password || !DOMAIN_RE.test(parsedUrl.hostname)) {
    throw new Error('VITE_AUTH_APP_URL must use a concrete hostname without wildcards or credentials')
  }

  return {
    apiKey,
    authDomain,
    projectId,
    tenantId,
    appUrl: parsedUrl.toString(),
    allowedProviders: parseAllowedProviders(env.VITE_AUTH_ALLOWED_PROVIDERS),
  }
}

export function readBuildAuthUiConfig(): AuthUiConfig {
  return loadAuthUiConfig(import.meta.env as Record<string, string | undefined>)
}
