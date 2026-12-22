import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { AuthUiCallbacks, SignInSession } from '../ciapClient'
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
    const retry = vi.fn()

    const { unmount } = render(
      <App
        config={SAMPLE_CONFIG}
        startAuth={(_cfg, cb: AuthUiCallbacks) => {
          retry.mockImplementation(async () => {
            cb.onSignInReady(recoveredSession)
          })
          cb.onError({ message: 'Network error', retry })
        }}
      />,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('Network error')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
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
})
