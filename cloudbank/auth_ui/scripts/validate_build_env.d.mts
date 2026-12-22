export interface ValidatedBuildConfig {
  apiKey: string
  authDomain: string
  projectId: string
  tenantId: string
  appUrl: string
  appOrigin: string
  allowedProviders: ('password' | 'google.com')[]
}

export function isMainModule(metaUrl: string): boolean
export function isSyntheticCiIdentifier(value: string): boolean
export function parseAllowedProvidersStrict(
  raw: string | undefined,
): ('password' | 'google.com')[]
export function validateBuildEnv(
  env: Record<string, string | undefined>,
  options?: { mode?: string },
): ValidatedBuildConfig
