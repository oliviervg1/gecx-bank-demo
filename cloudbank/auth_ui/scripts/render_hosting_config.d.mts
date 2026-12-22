import type { ValidatedBuildConfig } from './validate_build_env.mjs'

export interface HostingHeader {
  key: string
  value: string
}

export interface HostingHeaderRule {
  source: string
  headers: HostingHeader[]
}

export interface RenderedFirebaseConfig {
  hosting: {
    site: string
    public: string
    ignore: string[]
    headers: HostingHeaderRule[]
  }
}

export function buildContentSecurityPolicy(options: {
  targetOrigin: string
  authDomain: string
  allowedProviders: readonly ('password' | 'google.com')[]
  extraConnectOrigins?: string[]
  allowLoopbackHttp?: boolean
}): string

export function renderHostingConfig(options: {
  siteId: string
  projectId: string
  targetOrigin: string
  authDomain: string
  allowedProviders: readonly ('password' | 'google.com')[]
  extraConnectOrigins?: string[]
  allowLoopbackHttp?: boolean
}): RenderedFirebaseConfig

export function verifyDeployDistManifest(distDir: string, validated: ValidatedBuildConfig): void
