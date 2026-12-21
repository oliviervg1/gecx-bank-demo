import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { HomePage } from '../pages/home/HomePage'
import { PersonaProvider } from '../personas/PersonaProvider'
import { PageProvider, usePage } from '../pages/PageProvider'
import {
  REWARDS_CATALOG,
  formatOfferSummary,
  getDefaultCitySlugForPersona,
  getMerchantsForCity,
} from '../data/rewardsCatalog'

function PageProbe() {
  const { page } = usePage()
  return <span data-testid="active-page">{page}</span>
}

function renderHome(persona: 'chloe' | 'tom' = 'chloe') {
  return render(
    <PersonaProvider initialPersona={persona} initialDemoDate="2026-11-24">
      <PageProvider>
        <PageProbe />
        <HomePage />
      </PageProvider>
    </PersonaProvider>,
  )
}

describe('HomePage', () => {
  it('renders Chloe’s Current, Savings, Mortgage, and Local Rewards rows with dynamic offer summary', () => {
    renderHome('chloe')
    const citySlug = getDefaultCitySlugForPersona('chloe')
    const expectedOfferSummary = formatOfferSummary(
      REWARDS_CATALOG,
      getMerchantsForCity(citySlug),
    )
    expect(screen.getByText('Accounts Overview')).toBeInTheDocument()
    expect(screen.getByText('£4,250.75')).toBeInTheDocument()
    expect(screen.getByText('£4,850.00')).toBeInTheDocument()
    expect(screen.getByText('£214,500.00')).toBeInTheDocument()
    expect(screen.getByText('Local Rewards')).toBeInTheDocument()
    expect(screen.getByText(expectedOfferSummary)).toBeInTheDocument()
    expect(screen.getByText('Concierge Summary')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Local Rewards/i }))
    expect(screen.getByTestId('active-page')).toHaveTextContent('rewards')
  })

  it('renders First-Home Readiness instead of a mortgage balance for renter Tom', () => {
    renderHome('tom')
    expect(screen.getByText('First-Home Readiness')).toBeInTheDocument()
    expect(screen.getByText('£189,000.00')).toBeInTheDocument()
  })
})
