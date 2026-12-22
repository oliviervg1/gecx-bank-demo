import type { ValidatedBuildConfig } from './validate_build_env.mjs'

export const DEPLOY_MANIFEST_NAME: string

export interface DeployBuildManifest {
  mode: 'deploy'
  configSha256: string
  projectId: string
  authDomain: string
  tenantId: string
  appOrigin: string
  appUrl: string
  allowedProviders: ('password' | 'google.com')[]
  builtAt: string
}

export function computeDeployConfigDigest(validated: ValidatedBuildConfig): string
export function buildDeployManifest(validated: ValidatedBuildConfig): DeployBuildManifest
