/**
 * Typed SDK boundary for `gcip-iap` v2 (`2.0.1`).
 *
 * The upstream package's `dist/index.d.ts` references a missing internal
 * `./ciap/firebase-auth` declaration. This file declares the exact runtime
 * surface exported by `gcip-iap/dist/index.esm.js` bound to modular `firebase/auth`.
 */
import type { Auth, User, UserCredential } from 'firebase/auth'

export interface CIAPError {
  httpErrorCode?: number
  code: string
  message: string
  reason?: Error
  retry?(): Promise<void>
  toJSON(): object
}

export interface ProjectConfig {
  projectId: string
  apiKey: string
}

export interface SelectedTenantInfo {
  email?: string
  tenantId: string | null
  providerIds?: string[]
}

export interface AuthenticationHandler {
  languageCode?: string | null
  getAuth(apiKey: string, tenantId: string | null): Auth
  startSignIn(auth: Auth, match?: SelectedTenantInfo): Promise<UserCredential>
  completeSignOut(): Promise<void>
  processUser?(user: User): Promise<User>
  showProgressBar?(): void
  hideProgressBar?(): void
  handleError?(error: Error | CIAPError): void
  selectTenant?(
    projectConfig: ProjectConfig,
    tenantIds: string[],
  ): Promise<SelectedTenantInfo>
}

export declare class Authentication {
  constructor(handler: AuthenticationHandler)
  start(): Promise<void>
  getOriginalURL(): Promise<string | null>
}
