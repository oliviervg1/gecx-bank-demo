import { describe, it, expect } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { CategoryDrilldownView } from '../pages/spending/CategoryDrilldownView'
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

function renderWith(category: string) {
  viewCtx = null
  return render(
    <PersonaProvider initialDemoDate="2026-11-24">
      <BankingViewStateProvider>
        <StateHandle />
        <CategoryDrilldownView category={category} />
      </BankingViewStateProvider>
    </PersonaProvider>,
  )
}

describe('CategoryDrilldownView', () => {
  it('shows breadcrumb, exact £18.70 November coffee shops total, semantic SVG chart, and back chevron', () => {
    renderWith('coffee_shops')
    expect(screen.getByText(/Spending › Coffee shops/)).toBeInTheDocument()
    expect(screen.getByText('£18.70')).toBeInTheDocument()
    const slot = document.querySelector('[data-chart-slot="category_vendors"]')
    expect(slot).not.toBeNull()
    expect(slot?.querySelector('svg[role="img"]')).not.toBeNull()
    expect(slot?.querySelectorAll('[data-bar-merchant]').length).toBeGreaterThan(0)
    expect(screen.getByLabelText('Back to Spending overview')).toBeInTheDocument()

    const rows = document.querySelectorAll('[data-component-id^="txn-"]')
    expect(rows.length).toBeGreaterThan(0)
    rows.forEach((r) => {
      expect(r.textContent).toMatch(/Pret a Manger|Costa Coffee/)
    })
  })

  it('resolves anomaly badges and suppresses flagged once confirmed or unrecognised in category rows', () => {
    renderWith('subscriptions')
    const netflix = document.querySelector('[data-component-id="txn-netflix"]')
    expect(netflix?.textContent).toContain('flagged')

    act(() => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'spending',
        view: 'category',
        category: 'subscriptions',
        anomaly_by_vendor: { Netflix: 'unrecognised' },
      })
    })
    expect(netflix?.textContent).toContain('Not recognised')
    expect(netflix?.textContent).not.toContain('flagged')

    act(() => {
      viewCtx?.applyServerUiState({
        seq: 2,
        page: 'spending',
        view: 'category',
        category: 'subscriptions',
        anomaly_by_vendor: { Netflix: 'confirmed' },
      })
    })
    expect(netflix?.textContent).toContain('Confirmed')
    expect(netflix?.textContent).not.toContain('flagged')
  })
})
