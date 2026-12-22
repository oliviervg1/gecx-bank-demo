import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AgentProvider, getIapSignOutHref, type AuthMode } from '../agent/AgentProvider'
import { BankingViewStateProvider } from '../agent/BankingViewStateProvider'
import { HeaderBar } from '../components/HeaderBar'
import { PersonaProvider } from '../personas/PersonaProvider'

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/')
})

describe('WorkbenchLayout IAP sign-out links', () => {
  it('maps auth modes to the exact IAP sign-out query parameter', () => {
    expect(getIapSignOutHref('gcip')).toBe('/?gcp-iap-mode=GCIP_SIGNOUT')
    expect(getIapSignOutHref('iam')).toBe('/?gcp-iap-mode=CLEAR_LOGIN_COOKIE')
    expect(getIapSignOutHref('local')).toBeNull()
    expect(getIapSignOutHref('token')).toBeNull()
    expect(getIapSignOutHref(null)).toBeNull()
  })

  it.each<[AuthMode, string | null]>([
    ['gcip', '/?gcp-iap-mode=GCIP_SIGNOUT'],
    ['iam', '/?gcp-iap-mode=CLEAR_LOGIN_COOKIE'],
    ['local', null],
    ['token', null],
  ])(
    'renders the expected Sign out link in desktop and mobile views (including locked screen) for auth_mode=%s',
    async (mode, expectedHref) => {
      const origFetch = globalThis.fetch
      globalThis.fetch = vi.fn().mockResolvedValue({
        status: 200,
        ok: true,
        type: 'basic',
        json: () => Promise.resolve({ authenticated: true, auth_mode: mode }),
      } as Response) as unknown as typeof fetch

      try {
        // Desktop split view (active + mock locked SignedOutScreen)
        const desktop = render(<App />)
        await act(async () => {
          await Promise.resolve()
          await Promise.resolve()
        })

        if (expectedHref) {
          const link = screen.getByTestId('iap-signout-link')
          expect(link).toHaveAttribute('href', expectedHref)
          expect(link).toHaveTextContent('Sign out')
        } else {
          expect(screen.queryByTestId('iap-signout-link')).toBeNull()
        }

        // Trigger in-app mock lock screen ("Profile -> Log out securely") and confirm hosted Sign out stays visible
        fireEvent.click(screen.getByRole('button', { name: 'Profile' }))
        fireEvent.click(screen.getByRole('button', { name: 'Log out securely' }))
        expect(screen.getByTestId('signed-out-screen')).toBeInTheDocument()
        if (expectedHref) {
          expect(screen.getAllByTestId('iap-signout-link')).toHaveLength(1)
          expect(screen.getByTestId('iap-signout-link')).toHaveAttribute('href', expectedHref)
        } else {
          expect(screen.queryByTestId('iap-signout-link')).toBeNull()
        }
        desktop.unmount()

        // Mobile view (?layout=mobile, active + mock locked SignedOutScreen)
        window.history.replaceState({}, '', '/?layout=mobile')
        const mobile = render(<App />)
        await act(async () => {
          await Promise.resolve()
          await Promise.resolve()
        })

        if (expectedHref) {
          expect(screen.getAllByTestId('iap-signout-link')).toHaveLength(1)
          expect(screen.getByTestId('iap-signout-link')).toHaveAttribute('href', expectedHref)
        } else {
          expect(screen.queryByTestId('iap-signout-link')).toBeNull()
        }

        fireEvent.click(screen.getByRole('button', { name: 'Profile' }))
        fireEvent.click(screen.getByRole('button', { name: 'Log out securely' }))
        expect(screen.getByTestId('signed-out-screen')).toBeInTheDocument()
        if (expectedHref) {
          expect(screen.getAllByTestId('iap-signout-link')).toHaveLength(1)
          expect(screen.getByTestId('iap-signout-link')).toHaveAttribute('href', expectedHref)
        } else {
          expect(screen.queryByTestId('iap-signout-link')).toBeNull()
        }
        mobile.unmount()

        // Standalone HeaderBar with showIapSignOut renders the shared link cleanly
        if (expectedHref) {
          render(
            <PersonaProvider>
              <BankingViewStateProvider>
                <AgentProvider>
                  <HeaderBar showIapSignOut />
                </AgentProvider>
              </BankingViewStateProvider>
            </PersonaProvider>,
          )
          await act(async () => {
            await Promise.resolve()
            await Promise.resolve()
          })
          expect(screen.getByTestId('iap-signout-link')).toHaveAttribute('href', expectedHref)
        }
      } finally {
        globalThis.fetch = origFetch
      }
    },
  )
})
