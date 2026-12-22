import { type FormEvent, useEffect, useRef, useState } from 'react'
import {
  type AuthSessionController,
  type AuthUiCallbacks,
  createCiapAuthController,
  type FriendlyError,
  mapAuthError,
  type SignInSession,
  type StartAuthFn,
  startCiapAuthentication,
} from './ciapClient'
import type { AuthUiConfig } from './config'

type ViewState = 'loading' | 'signin' | 'reset' | 'signedout' | 'error'

export interface AppProps {
  readonly config: AuthUiConfig
  readonly startAuth?: StartAuthFn
  readonly controller?: AuthSessionController
}

export function App({ config, startAuth = startCiapAuthentication, controller }: AppProps) {
  const [view, setView] = useState<ViewState>('loading')
  const [busy, setBusy] = useState(true)
  const [session, setSession] = useState<SignInSession | null>(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [resetSent, setResetSent] = useState(false)
  const [fatalError, setFatalError] = useState<FriendlyError | null>(null)

  const allowPassword = config.allowedProviders.includes('password')
  const allowGoogle = config.allowedProviders.includes('google.com')

  const fallbackRef = useRef<{
    config: AuthUiConfig
    startAuth: StartAuthFn
    controller: AuthSessionController
  } | null>(null)

  useEffect(() => {
    let active = true
    const callbacks: AuthUiCallbacks = {
      onLoadingChange(loading) {
        if (!active) return
        setBusy(loading)
      },
      onSignInReady(nextSession) {
        if (!active) return
        setBusy(false)
        setSession(nextSession)
        if (nextSession.emailHint) {
          setEmail(nextSession.emailHint)
        }
        setFormError(null)
        setFatalError(null)
        setResetSent(false)
        setView('signin')
      },
      onSignedOut() {
        if (!active) return
        setBusy(false)
        setSession(null)
        setPassword('')
        setFormError(null)
        setFatalError(null)
        setView('signedout')
      },
      onError(err) {
        if (!active) return
        setBusy(false)
        setFatalError(err)
        setView('error')
      },
    }

    let activeController = controller
    if (!activeController) {
      if (
        !fallbackRef.current ||
        fallbackRef.current.config !== config ||
        fallbackRef.current.startAuth !== startAuth
      ) {
        fallbackRef.current = {
          config,
          startAuth,
          controller: createCiapAuthController(config, startAuth),
        }
      }
      activeController = fallbackRef.current.controller
    }
    const unsubscribe = activeController.subscribe(callbacks)
    return () => {
      active = false
      unsubscribe()
    }
  }, [config, startAuth, controller])

  async function handlePasswordSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!session || busy) return
    setFormError(null)
    setBusy(true)
    try {
      await session.signInWithEmailPassword(email, password)
      setPassword('')
    } catch (err) {
      setBusy(false)
      setFormError(mapAuthError(err).message)
    }
  }

  async function handleGoogleSignIn() {
    if (!session || busy) return
    setFormError(null)
    setBusy(true)
    try {
      await session.signInWithGoogle()
    } catch (err) {
      setBusy(false)
      setFormError(mapAuthError(err).message)
    }
  }

  async function handlePasswordResetSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!session || busy) return
    setFormError(null)
    setBusy(true)
    try {
      await session.sendPasswordReset(email)
      setResetSent(true)
    } catch (err) {
      const code =
        typeof err === 'object' && err !== null && 'code' in err
          ? String((err as { code: unknown }).code)
          : ''
      // Avoid enumerating whether an email is registered on password-reset requests.
      if (code === 'auth/user-not-found') {
        setResetSent(true)
      } else {
        setFormError(mapAuthError(err).message)
      }
    } finally {
      setBusy(false)
    }
  }

  async function handleRetry() {
    if (!fatalError?.retry || busy) return
    setBusy(true)
    setFatalError(null)
    setView('loading')
    try {
      await fatalError.retry()
    } catch (err) {
      setBusy(false)
      setFatalError(mapAuthError(err))
      setView('error')
    }
  }

  return (
    <div className="auth-shell">
      <main className="auth-card">
        <header className="brand-header">
          <span className="brand-mark" aria-hidden="true">
            C
          </span>
          <span className="brand-name">Cloudbank</span>
          <span className="brand-subtitle">Authorized Access</span>
        </header>

        {view === 'loading' && (
          <section aria-live="polite">
            <h1>Signing in</h1>
            <p className="status-text">Verifying your session with Cloudbank…</p>
          </section>
        )}

        {view === 'signin' && (
          <section>
            <h1>Sign in to Cloudbank</h1>
            <p className="lead">Use your invited account credentials to continue.</p>

            {formError && (
              <div className="alert" role="alert">
                {formError}
              </div>
            )}

            {allowPassword && (
              <form onSubmit={handlePasswordSubmit} noValidate>
                <div className="field">
                  <label htmlFor="auth-email">Email address</label>
                  <input
                    id="auth-email"
                    name="email"
                    type="email"
                    autoComplete="username"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    disabled={busy}
                  />
                </div>

                <div className="field">
                  <label htmlFor="auth-password">Password</label>
                  <input
                    id="auth-password"
                    name="password"
                    type="password"
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    disabled={busy}
                  />
                </div>

                <div className="actions-row">
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => {
                      setPassword('')
                      setFormError(null)
                      setResetSent(false)
                      setView('reset')
                    }}
                    disabled={busy}
                  >
                    Set or reset password
                  </button>
                </div>

                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? 'Signing in…' : 'Sign in'}
                </button>
              </form>
            )}

            {allowPassword && allowGoogle && (
              <div className="divider" aria-hidden="true">
                or
              </div>
            )}

            {allowGoogle && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleGoogleSignIn}
                disabled={busy}
              >
                <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
                  <path
                    fill="#4285F4"
                    d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.71-1.57 2.68-3.89 2.68-6.62z"
                  />
                  <path
                    fill="#34A853"
                    d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.81.54-1.84.86-3.04.86-2.34 0-4.33-1.58-5.04-3.71H.96v2.33A9 9 0 0 0 9 18z"
                  />
                  <path
                    fill="#FBBC05"
                    d="M3.96 10.71A5.41 5.41 0 0 1 3.68 9c0-.59.1-1.17.28-1.71V4.96H.96A9 9 0 0 0 0 9c0 1.45.35 2.82.96 4.04l3-2.33z"
                  />
                  <path
                    fill="#EA4335"
                    d="M9 3.58c1.32 0 2.51.45 3.44 1.35l2.58-2.58C13.46.89 11.43 0 9 0A9 9 0 0 0 .96 4.96l3 2.33C4.67 5.16 6.66 3.58 9 3.58z"
                  />
                </svg>
                <span>Sign in with Google</span>
              </button>
            )}

            <p className="footnote">
              Access is by invitation only. Self-registration is disabled for this workspace.
            </p>
          </section>
        )}

        {view === 'reset' && (
          <section>
            <h1>Set or reset your password</h1>
            <p className="lead">
              Enter your invited email address to receive a password link.
            </p>

            {formError && (
              <div className="alert" role="alert">
                {formError}
              </div>
            )}

            {resetSent ? (
              <div className="stack">
                <div className="alert alert-info" role="status">
                  If an invited account exists for that address, a password link has been sent to
                  your inbox.
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    setFormError(null)
                    setResetSent(false)
                    setView('signin')
                  }}
                >
                  Back to sign in
                </button>
              </div>
            ) : (
              <form onSubmit={handlePasswordResetSubmit} noValidate className="stack">
                <div className="field">
                  <label htmlFor="reset-email">Email address</label>
                  <input
                    id="reset-email"
                    name="email"
                    type="email"
                    autoComplete="username"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    disabled={busy}
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? 'Sending link…' : 'Send password link'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => {
                    setFormError(null)
                    setView('signin')
                  }}
                  disabled={busy}
                >
                  Back to sign in
                </button>
              </form>
            )}
          </section>
        )}

        {view === 'signedout' && (
          <section className="stack">
            <h1>Signed out</h1>
            <p className="lead">
              You have signed out of Cloudbank. Return to the application to sign in with another
              account.
            </p>
            <a className="primary-link" href={config.appUrl}>
              Return to Cloudbank
            </a>
          </section>
        )}

        {view === 'error' && (
          <section className="stack">
            <h1>Unable to sign in</h1>
            <div className="alert" role="alert">
              {fatalError?.message ??
                'Sign-in could not be completed. Return to Cloudbank and try again.'}
            </div>
            {fatalError?.retry && (
              <button type="button" className="btn btn-primary" onClick={handleRetry} disabled={busy}>
                Try again
              </button>
            )}
            <a className="primary-link" href={config.appUrl}>
              Return to Cloudbank
            </a>
          </section>
        )}
      </main>
    </div>
  )
}
