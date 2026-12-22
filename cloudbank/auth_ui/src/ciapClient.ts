/**
 * Typed `gcip-iap` v2 (`2.0.1`) AuthenticationHandler bound to modular `firebase/auth`.
 *
 * `gcip-iap` invokes `auth.app.options.apiKey`, `auth.onAuthStateChanged`, and
 * `auth.signOut()` directly on the `Auth` object returned by `getAuth()`, which
 * modular `firebase/auth`'s `Auth` interface implements natively.
 *
 * Using `initializeAuth` lets password-only deployments omit
 * `browserPopupRedirectResolver` completely so the SDK never proactively loads
 * `https://apis.google.com/js/api.js` or `__/auth/iframe` on mobile browsers.
 */
import { getApps, initializeApp, type FirebaseApp, type FirebaseOptions } from 'firebase/app'
import {
  browserLocalPersistence,
  browserPopupRedirectResolver,
  getAuth,
  GoogleAuthProvider,
  indexedDBLocalPersistence,
  initializeAuth,
  sendPasswordResetEmail,
  signInWithEmailAndPassword,
  signInWithPopup,
  type Auth,
  type Dependencies,
  type UserCredential,
} from 'firebase/auth'
import {
  Authentication,
  type AuthenticationHandler,
  type CIAPError,
  type SelectedTenantInfo,
} from 'gcip-iap'
import type { AuthUiConfig } from './config'

export interface SignInSession {
  readonly tenantId: string
  readonly emailHint: string
  signInWithEmailPassword(email: string, password: string): Promise<void>
  signInWithGoogle(): Promise<void>
  sendPasswordReset(email: string): Promise<void>
}

export interface FriendlyError {
  readonly message: string
  readonly retry?: () => Promise<void>
}

export interface AuthUiCallbacks {
  onLoadingChange(loading: boolean): void
  onSignInReady(session: SignInSession): void
  onSignedOut(): void
  onError(error: FriendlyError): void
}

export interface FirebaseModularSdk {
  getApps(): FirebaseApp[]
  initializeApp(options: FirebaseOptions, name?: string): FirebaseApp
  initializeAuth(app: FirebaseApp, deps?: Dependencies): Auth
  getAuth(app: FirebaseApp): Auth
  signInWithEmailAndPassword(auth: Auth, email: string, password: string): Promise<UserCredential>
  signInWithPopup(auth: Auth, provider: GoogleAuthProvider): Promise<UserCredential>
  sendPasswordResetEmail(auth: Auth, email: string): Promise<void>
  createGoogleProvider(): GoogleAuthProvider
}

const DEFAULT_FIREBASE_SDK: FirebaseModularSdk = {
  getApps,
  initializeApp,
  initializeAuth,
  getAuth,
  signInWithEmailAndPassword,
  signInWithPopup,
  sendPasswordResetEmail,
  createGoogleProvider: () => new GoogleAuthProvider(),
}

export function mapAuthError(error: unknown): FriendlyError {
  const code =
    typeof error === 'object' && error !== null && 'code' in error
      ? String((error as { code: unknown }).code)
      : ''
  const retryFn =
    typeof error === 'object' &&
    error !== null &&
    'retry' in error &&
    typeof (error as { retry?: unknown }).retry === 'function'
      ? (error as CIAPError).retry
      : undefined

  let message: string
  switch (code) {
    case 'auth/invalid-credential':
    case 'auth/wrong-password':
    case 'auth/user-not-found':
    case 'auth/invalid-login-credentials':
      message =
        'The email address or password was not recognized. Check your details or use Reset password.'
      break
    case 'auth/invalid-email':
      message = 'Enter a valid email address.'
      break
    case 'auth/user-disabled':
      message = 'This account has been disabled. Contact your Cloudbank administrator.'
      break
    case 'auth/admin-restricted-operation':
      message =
        'Self-registration is disabled for this workspace. Use an invited account or contact your administrator.'
      break
    case 'auth/too-many-requests':
      message = 'Too many attempts. Wait a few minutes before trying again.'
      break
    case 'auth/popup-closed-by-user':
    case 'auth/cancelled-popup-request':
      message = 'Google sign-in was cancelled before completion.'
      break
    case 'auth/popup-blocked':
      message =
        'Your browser blocked the Google sign-in window. Allow popups for this page and try again.'
      break
    case 'auth/network-request-failed':
    case 'unavailable':
    case 'deadline-exceeded':
      message = 'Network error while contacting the authentication service. Please try again.'
      break
    case 'permission-denied':
      message = 'This sign-in page is not authorized for the requested application domain.'
      break
    case 'invalid-argument':
      message = 'Open Cloudbank directly to start a fresh sign-in session.'
      break
    default:
      message = 'Sign-in could not be completed. Return to Cloudbank and try again.'
      break
  }

  return retryFn ? { message, retry: retryFn } : { message }
}

export function createCloudbankAuthHandler(
  config: AuthUiConfig,
  callbacks: AuthUiCallbacks,
  sdk: FirebaseModularSdk = DEFAULT_FIREBASE_SDK,
): AuthenticationHandler {
  const allowPassword = config.allowedProviders.includes('password')
  const allowGoogle = config.allowedProviders.includes('google.com')

  const getOrInitTenantAuth = (apiKey: string, tenantId: string | null): Auth => {
    if (apiKey !== config.apiKey) {
      throw new Error('Unexpected API key for Cloudbank sign-in')
    }
    if (!tenantId || tenantId !== config.tenantId) {
      throw new Error('Unexpected or missing tenant ID for Cloudbank sign-in')
    }

    const existing = sdk.getApps().find((app) => app.name === tenantId)
    let auth: Auth
    if (existing) {
      auth = sdk.getAuth(existing)
    } else {
      const app = sdk.initializeApp(
        {
          apiKey: config.apiKey,
          authDomain: config.authDomain,
          projectId: config.projectId,
        },
        tenantId,
      )
      const deps: Dependencies = allowGoogle
        ? {
            persistence: [indexedDBLocalPersistence, browserLocalPersistence],
            popupRedirectResolver: browserPopupRedirectResolver,
          }
        : {
            persistence: [indexedDBLocalPersistence, browserLocalPersistence],
          }
      auth = sdk.initializeAuth(app, deps)
    }

    auth.tenantId = tenantId
    if (auth.tenantId !== tenantId) {
      throw new Error('Failed to bind Firebase Auth instance to configured tenant')
    }
    return auth
  }

  return {
    getAuth(apiKey: string, tenantId: string | null): Auth {
      return getOrInitTenantAuth(apiKey, tenantId)
    },

    startSignIn(auth: Auth, match?: SelectedTenantInfo): Promise<UserCredential> {
      if (auth.tenantId !== config.tenantId) {
        return Promise.reject(new Error('Tenant mismatch on active Firebase Auth instance'))
      }

      return new Promise<UserCredential>((resolve) => {
        const session: SignInSession = {
          tenantId: config.tenantId,
          emailHint: match?.email ?? '',
          async signInWithEmailPassword(email: string, password: string): Promise<void> {
            if (!allowPassword) {
              throw { code: 'auth/admin-restricted-operation' }
            }
            const trimmedEmail = email.trim()
            if (!trimmedEmail || !password) {
              throw { code: 'auth/invalid-credential' }
            }
            const credential = await sdk.signInWithEmailAndPassword(auth, trimmedEmail, password)
            resolve(credential)
          },
          async signInWithGoogle(): Promise<void> {
            if (!allowGoogle) {
              throw { code: 'auth/admin-restricted-operation' }
            }
            const provider = sdk.createGoogleProvider()
            provider.setCustomParameters({ prompt: 'select_account' })
            const credential = await sdk.signInWithPopup(auth, provider)
            resolve(credential)
          },
          async sendPasswordReset(email: string): Promise<void> {
            if (!allowPassword) {
              throw { code: 'auth/admin-restricted-operation' }
            }
            const trimmedEmail = email.trim()
            if (!trimmedEmail) {
              throw { code: 'auth/invalid-email' }
            }
            await sdk.sendPasswordResetEmail(auth, trimmedEmail)
          },
        }

        callbacks.onLoadingChange(false)
        callbacks.onSignInReady(session)
      })
    },

    async completeSignOut(): Promise<void> {
      callbacks.onLoadingChange(false)
      callbacks.onSignedOut()
    },

    showProgressBar(): void {
      callbacks.onLoadingChange(true)
    },

    hideProgressBar(): void {
      callbacks.onLoadingChange(false)
    },

    handleError(error: Error | CIAPError): void {
      callbacks.onLoadingChange(false)
      callbacks.onError(mapAuthError(error))
    },
  }
}

export function startCiapAuthentication(
  config: AuthUiConfig,
  callbacks: AuthUiCallbacks,
): Authentication {
  const handler = createCloudbankAuthHandler(config, callbacks)
  const ciap = new Authentication(handler)
  void ciap.start().catch(() => {
    // Errors are already forwarded to `handler.handleError`.
  })
  return ciap
}

export type StartAuthFn = (config: AuthUiConfig, callbacks: AuthUiCallbacks) => unknown

export interface AuthSessionController {
  subscribe(callbacks: AuthUiCallbacks): () => void
}

export function createCiapAuthController(
  config: AuthUiConfig,
  startAuth: StartAuthFn = startCiapAuthentication,
): AuthSessionController {
  const subscribers = new Set<AuthUiCallbacks>()
  let started = false
  let loading = true
  let status: 'loading' | 'signin' | 'signedout' | 'error' = 'loading'
  let currentSession: SignInSession | null = null
  let currentError: FriendlyError | null = null

  const broadcastCallbacks: AuthUiCallbacks = {
    onLoadingChange(nextLoading) {
      loading = nextLoading
      for (const sub of subscribers) sub.onLoadingChange(nextLoading)
    },
    onSignInReady(session) {
      loading = false
      status = 'signin'
      currentSession = session
      currentError = null
      for (const sub of subscribers) sub.onSignInReady(session)
    },
    onSignedOut() {
      loading = false
      status = 'signedout'
      currentSession = null
      currentError = null
      for (const sub of subscribers) sub.onSignedOut()
    },
    onError(error) {
      loading = false
      status = 'error'
      currentError = error
      for (const sub of subscribers) sub.onError(error)
    },
  }

  return {
    subscribe(callbacks: AuthUiCallbacks): () => void {
      subscribers.add(callbacks)
      if (!started) {
        started = true
        startAuth(config, broadcastCallbacks)
      } else {
        // Replay coherent terminal/ready status FIRST, then current loading flag so an
        // in-flight progress state is not clobbered by onSignInReady's setBusy(false).
        if (status === 'signin' && currentSession) {
          callbacks.onSignInReady(currentSession)
        } else if (status === 'signedout') {
          callbacks.onSignedOut()
        } else if (status === 'error' && currentError) {
          callbacks.onError(currentError)
        }
        callbacks.onLoadingChange(loading)
      }
      return () => {
        subscribers.delete(callbacks)
      }
    },
  }
}
