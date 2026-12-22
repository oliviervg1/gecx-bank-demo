import type { FirebaseApp, FirebaseOptions } from 'firebase/app'
import type { Auth, Dependencies, GoogleAuthProvider, UserCredential } from 'firebase/auth'
import { describe, expect, it, vi } from 'vitest'
import {
  createCloudbankAuthHandler,
  mapAuthError,
  type FirebaseModularSdk,
} from '../ciapClient'
import { loadAuthUiConfig, parseAllowedProviders, type AuthUiConfig } from '../config'

const SAMPLE_CONFIG: AuthUiConfig = {
  apiKey: 'AIzaSyExampleKey0123456789abcdefghij',
  authDomain: 'cloudbank-auth.web.app',
  projectId: 'demo-bank-proj',
  tenantId: 'cloudbank-ExtDemo-AbC12',
  appUrl: 'https://cloudbank-demo.example/',
  allowedProviders: ['password', 'google.com'],
}

function makeFakeSdk() {
  const apps: FirebaseApp[] = []
  const signInWithEmailAndPassword = vi.fn()
  const signInWithPopup = vi.fn()
  const sendPasswordResetEmail = vi.fn()
  const signOut = vi.fn().mockResolvedValue(undefined)
  const onAuthStateChanged = vi.fn()
  const setCustomParameters = vi.fn()

  const authInstance = {
    tenantId: null as string | null,
    app: { options: { apiKey: SAMPLE_CONFIG.apiKey } },
    signOut,
    onAuthStateChanged,
  } as unknown as Auth

  const initializeApp = vi.fn((options: FirebaseOptions, name?: string) => {
    const app = {
      name: name ?? '[DEFAULT]',
      options,
    } as FirebaseApp
    apps.push(app)
    return app
  })

  const initializeAuth = vi.fn((_app: FirebaseApp, _deps?: Dependencies) => authInstance)
  const getAuth = vi.fn((_app: FirebaseApp) => authInstance)
  const createGoogleProvider = vi.fn(
    () => ({ setCustomParameters }) as unknown as GoogleAuthProvider,
  )

  const sdk: FirebaseModularSdk = {
    getApps: () => apps,
    initializeApp,
    initializeAuth,
    getAuth,
    signInWithEmailAndPassword,
    signInWithPopup,
    sendPasswordResetEmail,
    createGoogleProvider,
  }

  return {
    sdk,
    authInstance,
    initializeApp,
    initializeAuth,
    getAuth,
    signInWithEmailAndPassword,
    signInWithPopup,
    sendPasswordResetEmail,
    setCustomParameters,
  }
}

describe('auth_ui config parsing', () => {
  it('parses valid explicit 6-field config', () => {
    const cfg = loadAuthUiConfig({
      VITE_AUTH_API_KEY: 'AIzaSyExampleKey0123456789abcdefghij',
      VITE_AUTH_DOMAIN: 'auth.example.com',
      VITE_AUTH_PROJECT_ID: 'demo-proj-1',
      VITE_AUTH_TENANT_ID: 'Tenant-Mixed-01',
      VITE_AUTH_APP_URL: 'https://app.example.com',
      VITE_AUTH_ALLOWED_PROVIDERS: 'password,google.com',
    })
    expect(cfg.tenantId).toBe('Tenant-Mixed-01')
    expect(cfg.allowedProviders).toEqual(['password', 'google.com'])
  })

  it('fails closed on missing fields, wildcard/non-HTTPS app URL, or empty/omitted/unsupported providers', () => {
    expect(() => loadAuthUiConfig({})).toThrow(/Missing required/)
    expect(() =>
      loadAuthUiConfig({
        VITE_AUTH_API_KEY: 'AIzaSyExampleKey0123456789abcdefghij',
        VITE_AUTH_DOMAIN: 'auth.example.com',
        VITE_AUTH_PROJECT_ID: 'demo-proj-1',
        VITE_AUTH_TENANT_ID: 'tenant-1',
        VITE_AUTH_APP_URL: 'http://insecure.example.com',
        VITE_AUTH_ALLOWED_PROVIDERS: 'password',
      }),
    ).toThrow(/https:\/\//)
    expect(() =>
      loadAuthUiConfig({
        VITE_AUTH_API_KEY: 'AIzaSyExampleKey0123456789abcdefghij',
        VITE_AUTH_DOMAIN: 'auth.example.com',
        VITE_AUTH_PROJECT_ID: 'demo-proj-1',
        VITE_AUTH_TENANT_ID: 'tenant-1',
        VITE_AUTH_APP_URL: 'https://*.run.app',
        VITE_AUTH_ALLOWED_PROVIDERS: 'password',
      }),
    ).toThrow(/wildcards/)
    expect(() => parseAllowedProviders(undefined)).toThrow(/is required/)
    expect(() => parseAllowedProviders('')).toThrow(/must not be empty/)
    expect(() => parseAllowedProviders('password,')).toThrow(/empty entries/)
    expect(() => parseAllowedProviders('anonymous')).toThrow(/Unsupported/)
  })
})

describe('createCloudbankAuthHandler', () => {
  it('validates apiKey and exact tenantId, initializes named app with popup resolver only when google.com is enabled', () => {
    const { sdk, authInstance, initializeApp, initializeAuth, getAuth } = makeFakeSdk()
    const callbacks = {
      onLoadingChange: vi.fn(),
      onSignInReady: vi.fn(),
      onSignedOut: vi.fn(),
      onError: vi.fn(),
    }
    const handler = createCloudbankAuthHandler(SAMPLE_CONFIG, callbacks, sdk)

    expect(() => handler.getAuth('wrong-key', SAMPLE_CONFIG.tenantId)).toThrow(/API key/)
    expect(() => handler.getAuth(SAMPLE_CONFIG.apiKey, null)).toThrow(/tenant ID/)
    expect(() =>
      handler.getAuth(SAMPLE_CONFIG.apiKey, SAMPLE_CONFIG.tenantId.toLowerCase()),
    ).toThrow(/tenant ID/)

    const auth1 = handler.getAuth(SAMPLE_CONFIG.apiKey, SAMPLE_CONFIG.tenantId)
    expect(auth1).toBe(authInstance)
    expect(authInstance.tenantId).toBe(SAMPLE_CONFIG.tenantId)
    expect(initializeApp).toHaveBeenCalledTimes(1)
    expect(initializeAuth).toHaveBeenCalledTimes(1)
    expect(initializeAuth.mock.calls[0]?.[1]?.popupRedirectResolver).toBeDefined()

    // Second call reuses existing named app via getAuth without re-initializing
    const auth2 = handler.getAuth(SAMPLE_CONFIG.apiKey, SAMPLE_CONFIG.tenantId)
    expect(auth2).toBe(authInstance)
    expect(initializeApp).toHaveBeenCalledTimes(1)
    expect(initializeAuth).toHaveBeenCalledTimes(1)
    expect(getAuth).toHaveBeenCalledTimes(1)

    // Password-only config omits popupRedirectResolver so gapi is never loaded
    const pwSdk = makeFakeSdk()
    const pwHandler = createCloudbankAuthHandler(
      { ...SAMPLE_CONFIG, allowedProviders: ['password'] },
      callbacks,
      pwSdk.sdk,
    )
    pwHandler.getAuth(SAMPLE_CONFIG.apiKey, SAMPLE_CONFIG.tenantId)
    expect(pwSdk.initializeAuth).toHaveBeenCalledTimes(1)
    expect(pwSdk.initializeAuth.mock.calls[0]?.[1]?.popupRedirectResolver).toBeUndefined()
  })

  it('completes password sign-in, Google popup sign-in, and password reset on tenant-bound auth', async () => {
    const {
      sdk,
      authInstance,
      signInWithEmailAndPassword,
      signInWithPopup,
      sendPasswordResetEmail,
      setCustomParameters,
    } = makeFakeSdk()
    const callbacks = {
      onLoadingChange: vi.fn(),
      onSignInReady: vi.fn(),
      onSignedOut: vi.fn(),
      onError: vi.fn(),
    }
    const handler = createCloudbankAuthHandler(SAMPLE_CONFIG, callbacks, sdk)
    const auth = handler.getAuth(SAMPLE_CONFIG.apiKey, SAMPLE_CONFIG.tenantId)

    const fakeCred = {
      user: { uid: 'uid-1', tenantId: SAMPLE_CONFIG.tenantId },
    } as unknown as UserCredential
    signInWithEmailAndPassword.mockResolvedValueOnce(fakeCred)

    const pendingCred = handler.startSignIn(auth, {
      tenantId: SAMPLE_CONFIG.tenantId,
      email: 'reviewer@example.com',
    })
    const session = callbacks.onSignInReady.mock.calls[0]?.[0]
    expect(session.emailHint).toBe('reviewer@example.com')

    await session.sendPasswordReset(' reviewer@example.com ')
    expect(sendPasswordResetEmail).toHaveBeenCalledWith(auth, 'reviewer@example.com')

    await session.signInWithEmailPassword(' reviewer@example.com ', 'secret-pass')
    expect(signInWithEmailAndPassword).toHaveBeenCalledWith(
      auth,
      'reviewer@example.com',
      'secret-pass',
    )
    await expect(pendingCred).resolves.toBe(fakeCred)

    // Google Sign-In popup path
    signInWithPopup.mockResolvedValueOnce(fakeCred)
    const pendingGoogle = handler.startSignIn(auth)
    const session2 = callbacks.onSignInReady.mock.calls[1]?.[0]
    await session2.signInWithGoogle()
    expect(setCustomParameters).toHaveBeenCalledWith({ prompt: 'select_account' })
    expect(signInWithPopup).toHaveBeenCalledTimes(1)
    await expect(pendingGoogle).resolves.toBe(fakeCred)

    // Rejects startSignIn if auth.tenantId was mutated away from configured tenant
    authInstance.tenantId = 'wrong-tenant'
    await expect(handler.startSignIn(auth)).rejects.toThrow(/Tenant mismatch/)
  })

  it('maps Firebase and CIAP errors cleanly and preserves retry callbacks', () => {
    const retry = vi.fn().mockResolvedValue(undefined)
    const recoverable = mapAuthError({ code: 'unavailable', retry })
    expect(recoverable.message).toMatch(/Network error/)
    expect(recoverable.retry).toBe(retry)

    expect(mapAuthError({ code: 'auth/admin-restricted-operation' }).message).toMatch(
      /Self-registration is disabled/,
    )
    expect(mapAuthError({ code: 'permission-denied' }).message).toMatch(/not authorized/)
    expect(mapAuthError(new Error('opaque')).message).toMatch(/could not be completed/)
  })

  it('rejects signInWithEmailPassword and sendPasswordReset with zero SDK calls in Google-only mode', async () => {
    const {
      sdk,
      signInWithEmailAndPassword,
      sendPasswordResetEmail,
    } = makeFakeSdk()
    const callbacks = {
      onLoadingChange: vi.fn(),
      onSignInReady: vi.fn(),
      onSignedOut: vi.fn(),
      onError: vi.fn(),
    }
    const googleOnlyConfig: AuthUiConfig = {
      ...SAMPLE_CONFIG,
      allowedProviders: ['google.com'],
    }
    const handler = createCloudbankAuthHandler(googleOnlyConfig, callbacks, sdk)
    const auth = handler.getAuth(googleOnlyConfig.apiKey, googleOnlyConfig.tenantId)
    void handler.startSignIn(auth)
    const session = callbacks.onSignInReady.mock.calls[0]?.[0]

    await expect(
      session.signInWithEmailPassword('reviewer@example.com', 'secret-pass'),
    ).rejects.toEqual({ code: 'auth/admin-restricted-operation' })
    await expect(
      session.sendPasswordReset('reviewer@example.com'),
    ).rejects.toEqual({ code: 'auth/admin-restricted-operation' })
    expect(signInWithEmailAndPassword).not.toHaveBeenCalled()
    expect(sendPasswordResetEmail).not.toHaveBeenCalled()
  })
})
