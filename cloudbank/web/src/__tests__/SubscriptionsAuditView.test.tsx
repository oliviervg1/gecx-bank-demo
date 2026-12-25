import { describe, it, expect } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { SubscriptionsAuditView } from '../pages/spending/SubscriptionsAuditView'
import { PersonaProvider } from '../personas/PersonaProvider'
import {
  BankingViewStateProvider,
  useBankingViewState,
} from '../agent/BankingViewStateProvider'

let viewCtx: ReturnType<typeof useBankingViewState> | null = null

function StateHandle() {
  viewCtx = useBankingViewState()
  return null
}

function renderPage() {
  viewCtx = null
  return render(
    <PersonaProvider initialDemoDate="2026-11-24">
      <BankingViewStateProvider>
        <StateHandle />
        <SubscriptionsAuditView />
      </BankingViewStateProvider>
    </PersonaProvider>,
  )
}

describe('SubscriptionsAuditView', () => {
  it('shows unresolved flagged prompt until resolved to unrecognised or confirmed via TransactionRow', () => {
    renderPage()
    expect(screen.getByText(/Spending › Subscriptions/)).toBeInTheDocument()
    expect(screen.getByText('£1,731.90')).toBeInTheDocument()
    const netflix = document.querySelector('[data-component-id="txn-netflix"]')
    expect(netflix?.getAttribute('data-highlighted')).toBe('true')
    expect(netflix?.textContent).toContain('flagged')
    expect(screen.getByLabelText('Back to Spending overview')).toBeInTheDocument()

    act(() => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'spending',
        view: 'subscriptions',
        anomaly_by_vendor: { Netflix: 'unrecognised' },
      })
    })
    expect(netflix?.textContent).toContain('Not recognised')
    expect(netflix?.textContent).not.toContain('flagged')

    act(() => {
      viewCtx?.applyServerUiState({
        seq: 2,
        page: 'spending',
        view: 'subscriptions',
        anomaly_by_vendor: { Netflix: 'confirmed' },
      })
    })
    expect(netflix?.textContent).toContain('Confirmed')
    expect(netflix?.textContent).not.toContain('flagged')
  })
})
