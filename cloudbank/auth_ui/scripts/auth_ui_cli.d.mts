export interface ValidatedAuthUiBuildEnv {
  apiKey: string
  authDomain: string
  projectId: string
  tenantId: string
  appUrl: string
  appOrigin: string
  allowedProviders: string[]
}

export interface DeployBuildManifest {
  mode: 'deploy'
  configSha256: string
  projectId: string
  authDomain: string
  tenantId: string
  appOrigin: string
  appUrl: string
  allowedProviders: string[]
  builtAt: string
}

export interface CspOptions {
  targetOrigin: string
  authDomain: string
  allowedProviders: string[]
  extraConnectOrigins?: string[]
  allowLoopbackHttp?: boolean
}

export interface RenderHostingConfigOptions extends CspOptions {
  siteId: string
  projectId: string
}

export interface RenderedFirebaseConfig {
  hosting: {
    site: string
    public: string
    ignore: string[]
    headers: Array<{ source: string; headers: Array<{ key: string; value: string }> }>
  }
}

export type CiAuthEnv = {
  readonly VITE_AUTH_API_KEY: string
  readonly VITE_AUTH_DOMAIN: string
  readonly VITE_AUTH_PROJECT_ID: string
  readonly VITE_AUTH_TENANT_ID: string
  readonly VITE_AUTH_APP_URL: string
  readonly VITE_AUTH_ALLOWED_PROVIDERS: string
}

export const DEPLOY_MANIFEST_NAME: string
export const CI_OUT_DIR: string
export const CI_PASSWORD_ONLY_OUT_DIR: string
export const CI_SYNTHETIC_ENV: CiAuthEnv
export const CI_PASSWORD_ONLY_ENV: CiAuthEnv

export function validateBuildEnv(
  env: Partial<Record<string, string | undefined>>,
  options?: { mode?: 'deploy' | 'ci' },
): ValidatedAuthUiBuildEnv
export function computeDeployConfigDigest(validated: ValidatedAuthUiBuildEnv): string
export function buildDeployManifest(validated: ValidatedAuthUiBuildEnv): DeployBuildManifest
export function buildContentSecurityPolicy(options: CspOptions): string
export function renderHostingConfig(options: RenderHostingConfigOptions): RenderedFirebaseConfig
export function verifyDeployDistManifest(distDir: string, validated: ValidatedAuthUiBuildEnv): void
export function writePrivateFile(filePath: string, content: string): void
