import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import {
  type AuthUiCallbacks,
  type SignInSession,
} from '../ciapClient'
import type { AuthUiConfig } from '../config'

const SAMPLE_CONFIG: AuthUiConfig = {
  apiKey: 'AIzaSyExampleKey0123456789abcdefghij',
  authDomain: 'cloudbank-auth.web.app',
  projectId: 'demo-bank-proj',
  tenantId: 'cloudbank-ExtDemo-AbC12',
  appUrl: 'https://cloudbank-demo.example/',
  allowedProviders: ['password', 'google.com'],
}

describe('Auth UI App component', () => {
  it('renders email/password and Google sign-in without self-registration and handles reset flow', async () => {
    const signInWithEmailPassword = vi.fn().mockRejectedValueOnce({ code: 'auth/wrong-password' })
    const signInWithGoogle = vi.fn().mockResolvedValue(undefined)
    const sendPasswordReset = vi.fn().mockResolvedValue(undefined)

    const session: SignInSession = {
      tenantId: SAMPLE_CONFIG.tenantId,
      emailHint: '',
      signInWithEmailPassword,
      signInWithGoogle,
      sendPasswordReset,
    }

    render(
      <App
        config={SAMPLE_CONFIG}
        startAuth={(_cfg, cb: AuthUiCallbacks) => {
          cb.onLoadingChange(false)
          cb.onSignInReady(session)
        }}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in with Google' })).toBeInTheDocument()
    expect(screen.queryByText(/create account|sign up/i)).not.toBeInTheDocument()

    // Invalid password surfaces accessible error alert
    fireEvent.change(screen.getByLabelText('Email address'), {
      target: { value: 'reviewer@partner.example' },
    })
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'bad-password' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/not recognized/)
    })

    // Password reset view sends reset link and displays non-enumerating status message
    fireEvent.click(screen.getByRole('button', { name: 'Set or reset password' }))
    expect(screen.getByRole('heading', { name: 'Set or reset your password' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send password link' }))

    await waitFor(() => {
      expect(sendPasswordReset).toHaveBeenCalledWith('reviewer@partner.example')
      expect(screen.getByRole('status')).toHaveTextContent(/password link has been sent/)
    })

    // Returning to sign in and clicking Google Sign-In invokes handler
    fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))
    fireEvent.click(screen.getByRole('button', { name: 'Sign in with Google' }))
    await waitFor(() => {
      expect(signInWithGoogle).toHaveBeenCalledTimes(1)
    })
  })

  it('recovers from retryable error into sign-in view and renders signed-out view with return link', async () => {
    const recoveredSession: SignInSession = {
      tenantId: SAMPLE_CONFIG.tenantId,
      emailHint: 'reviewer@partner.example',
      signInWithEmailPassword: vi.fn().mockResolvedValue(undefined),
      signInWithGoogle: vi.fn().mockResolvedValue(undefined),
      sendPasswordReset: vi.fn().mockResolvedValue(undefined),
    }
    let finishRetry: (() => void) | null = null
    const retry = vi.fn()

    const { unmount } = render(
      <App
        config={SAMPLE_CONFIG}
        startAuth={(_cfg, cb: AuthUiCallbacks) => {
          retry.mockImplementation(async () => {
            cb.onLoadingChange(true)
            await new Promise<void>((resolve) => {
              finishRetry = () => {
                cb.onSignInReady(recoveredSession)
                resolve()
              }
            })
          })
          cb.onError({ message: 'Network error', retry })
        }}
      />,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('Network error')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    // Progress notifications while retrying must keep the loading view active rather than re-entering stale error.
    expect(screen.getByRole('heading', { name: 'Signing in' })).toBeInTheDocument()
    act(() => {
      finishRetry?.()
    })
    await waitFor(() => {
      expect(retry).toHaveBeenCalledTimes(1)
      expect(screen.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeInTheDocument()
    })
    unmount()

    render(
      <App
        config={SAMPLE_CONFIG}
        startAuth={(_cfg, cb: AuthUiCallbacks) => {
          cb.onSignedOut()
        }}
      />,
    )
    expect(screen.getByRole('heading', { name: 'Signed out' })).toBeInTheDocument()
    const returnLink = screen.getByRole('link', { name: 'Return to Cloudbank' })
    expect(returnLink).toHaveAttribute('href', SAMPLE_CONFIG.appUrl)
  })

  it('starts Authentication only once under React StrictMode and replays deferred session state', async () => {
    let capturedCb: AuthUiCallbacks | null = null
    const startAuth = vi.fn((_cfg: AuthUiConfig, cb: AuthUiCallbacks) => {
      capturedCb = cb
    })
    const session: SignInSession = {
      tenantId: SAMPLE_CONFIG.tenantId,
      emailHint: 'strict@partner.example',
      signInWithEmailPassword: vi.fn().mockResolvedValue(undefined),
      signInWithGoogle: vi.fn().mockResolvedValue(undefined),
      sendPasswordReset: vi.fn().mockResolvedValue(undefined),
    }

    render(
      <StrictMode>
        <App config={SAMPLE_CONFIG} startAuth={startAuth} />
      </StrictMode>,
    )

    expect(startAuth).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('heading', { name: 'Signing in' })).toBeInTheDocument()

    act(() => {
      capturedCb?.onSignInReady(session)
    })

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Sign in to Cloudbank' })).toBeInTheDocument()
      expect(screen.getByLabelText('Email address')).toHaveValue('strict@partner.example')
    })
    expect(startAuth).toHaveBeenCalledTimes(1)
  })

  it('clears typed password on reset view switch, successful submit, and sign-out', async () => {
    let capturedCb: AuthUiCallbacks | null = null
    const signInWithEmailPassword = vi.fn().mockResolvedValue(undefined)
    const session: SignInSession = {
      tenantId: SAMPLE_CONFIG.tenantId,
      emailHint: 'reviewer@partner.example',
      signInWithEmailPassword,
      signInWithGoogle: vi.fn().mockResolvedValue(undefined),
      sendPasswordReset: vi.fn().mockResolvedValue(undefined),
    }

    render(
      <App
        config={SAMPLE_CONFIG}
        startAuth={(_cfg, cb: AuthUiCallbacks) => {
          capturedCb = cb
          cb.onSignInReady(session)
        }}
      />,
    )

    // 1. Typing a password then opening reset view clears the password when returning to sign in.
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'typed-secret-1' } })
    expect(screen.getByLabelText('Password')).toHaveValue('typed-secret-1')
    fireEvent.click(screen.getByRole('button', { name: 'Set or reset password' }))
    fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))
    expect(screen.getByLabelText('Password')).toHaveValue('')

    // 2. Successful password submit clears the password input.
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'typed-secret-2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => {
      expect(signInWithEmailPassword).toHaveBeenCalledWith('reviewer@partner.example', 'typed-secret-2')
      expect(screen.getByLabelText('Password')).toHaveValue('')
    })

    // 3. Sign-out followed by a fresh sign-in session never retains prior password state.
    act(() => {
      capturedCb?.onSignInReady(session)
    })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'typed-secret-3' } })
    act(() => {
      capturedCb?.onSignedOut()
    })
    expect(screen.getByRole('heading', { name: 'Signed out' })).toBeInTheDocument()
    act(() => {
      capturedCb?.onSignInReady(session)
    })
    expect(screen.getByLabelText('Password')).toHaveValue('')
  })

  it('preserves busy state when remounting onto the singleton auth session during ready -> loading', async () => {
    const session: SignInSession = {
      tenantId: SAMPLE_CONFIG.tenantId,
      emailHint: 'reviewer@partner.example',
      signInWithEmailPassword: vi.fn().mockResolvedValue(undefined),
      signInWithGoogle: vi.fn().mockResolvedValue(undefined),
      sendPasswordReset: vi.fn().mockResolvedValue(undefined),
    }
    const startAuth = vi.fn((_cfg: AuthUiConfig, cb: AuthUiCallbacks) => {
      cb.onSignInReady(session)
      cb.onLoadingChange(true)
    })

    const { unmount } = render(<App config={SAMPLE_CONFIG} startAuth={startAuth} />)
    expect(screen.getByRole('button', { name: /Signing in/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Sign in with Google' })).toBeDisabled()
    unmount()

    // Remounting onto the same (config, startAuth) replays coherent ready + busy state without restarting
    render(<App config={SAMPLE_CONFIG} startAuth={startAuth} />)
    expect(screen.getByRole('button', { name: /Signing in/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Sign in with Google' })).toBeDisabled()
    expect(startAuth).toHaveBeenCalledTimes(1)
  })
})
