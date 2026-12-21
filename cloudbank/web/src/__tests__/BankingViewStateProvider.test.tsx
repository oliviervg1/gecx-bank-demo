import { describe, it, expect, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import {
  BankingViewStateProvider,
  useBankingViewState,
} from '../agent/BankingViewStateProvider'
import { PageProvider, usePage } from '../pages/PageProvider'

let captured: ReturnType<typeof useBankingViewState> | null = null
let capturedPage: string | null = null

function Probe() {
  captured = useBankingViewState()
  capturedPage = usePage().page
  return null
}

function renderWithProvider() {
  captured = null
  capturedPage = null
  return render(
    <PageProvider>
      <BankingViewStateProvider>
        <Probe />
      </BankingViewStateProvider>
    </PageProvider>,
  )
}

describe('BankingViewStateProvider & unified ui_view_state sync', () => {
  it('throws when useBankingViewState is used outside BankingViewStateProvider', () => {
    function BareProbe() {
      useBankingViewState()
      return null
    }
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => render(<BareProbe />)).toThrow(/useBankingViewState/i)
    spy.mockRestore()
  })

  it('defaults to overview and this_month with zeroed calculators', () => {
    renderWithProvider()
    expect(captured?.view).toBe('overview')
    expect(captured?.period).toBe('this_month')
    expect(captured?.extraMonthlyPence).toBe(0)
    expect(captured?.monthlyOverpaymentPence).toBe(0)
    expect(captured?.navigationAnnouncement).toBe('')
  })

  it('updates view, category, vendor, and direction via setView', async () => {
    renderWithProvider()
    await act(async () => {
      captured?.setView({ view: 'category', category: 'coffee_shops' })
    })
    expect(captured?.view).toBe('category')
    expect(captured?.category).toBe('coffee_shops')
    expect(captured?.direction).toBe('forward')

    await act(async () => {
      captured?.setView({ view: 'overview' })
    })
    expect(captured?.view).toBe('overview')
    expect(captured?.category).toBeUndefined()
    expect(captured?.direction).toBe('back')
  })

  it('synchronizes page, calculators, per-vendor anomaly_by_vendor, and polite navigation announcements via applyServerUiState', async () => {
    renderWithProvider()
    await act(async () => {
      captured?.applyServerUiState({
        seq: 1,
        page: 'spending',
        view: 'subscriptions',
        period: 'last_month',
        highlight_vendor: 'Netflix',
        anomaly_status: 'confirmed',
      })
    })
    expect(capturedPage).toBe('spending')
    expect(captured?.period).toBe('last_month')
    expect(captured?.highlightVendor).toBe('Netflix')
    expect(captured?.anomalyStatus).toBe('confirmed')
    expect(captured?.getVendorAnomalyStatus('Netflix')).toBe('confirmed')
    // M-04: confirming Netflix MUST NOT mark another merchant (e.g., PureGym) as confirmed!
    expect(captured?.getVendorAnomalyStatus('PureGym')).toBe('')
    expect(captured?.navigationAnnouncement).toBe('Showing Spending: Subscriptions')

    await act(async () => {
      captured?.applyServerUiState({
        seq: 2,
        page: 'spending',
        view: 'overview',
        anomaly_by_vendor: {
          Netflix: 'confirmed',
          PureGym: 'unrecognised',
        },
      })
    })
    expect(captured?.getVendorAnomalyStatus('netflix')).toBe('confirmed')
    expect(captured?.getVendorAnomalyStatus('PureGym')).toBe('unrecognised')
    expect(captured?.getVendorAnomalyStatus('Spotify')).toBe('')

    await act(async () => {
      captured?.applyServerUiState({
        seq: 3,
        page: 'savings',
        extra_monthly_pence: 4500,
        custom_target_pence: 1500000,
      })
    })
    expect(capturedPage).toBe('savings')
    expect(captured?.extraMonthlyPence).toBe(4500)
    expect(captured?.customTargetPence).toBe(1500000)
    expect(captured?.navigationAnnouncement).toBe('Showing Savings')

    await act(async () => {
      captured?.applyServerUiState({
        seq: 4,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_city: 'Bristol',
        rewards_area_label: 'Clifton & Harbourside, Bristol',
        rewards_location_source: 'browser',
        rewards_travel_mode: 'DRIVE',
        rewards_sample_offers: true,
        rewards_merchant_ids: ['bristol-primrose-cafe'],
        rewards_items: {
          'bristol-primrose-cafe': {
            distance_meters: 420,
            duration_minutes: 6,
            distance_status: 'live',
            hours_text: 'Open today 08:30-16:30',
            hours_status: 'verified',
            maps_uri: 'https://maps.google.com/?cid=1000001',
          },
        },
        rewards_itinerary_legs: [
          {
            from_id: 'bristol-primrose-cafe',
            to_id: 'bristol-clifton-flowers',
            distance_meters: 300,
            duration_minutes: 4,
            distance_status: 'live',
          },
        ],
        rewards_weather: {
          summary: 'Partly cloudy',
          temp_c: 13,
          rain_chance_pct: 20,
          date_label: 'Saturday',
          indoor_hint: 'Good walking weather.',
        },
        maps_sources: [
          {
            title: 'Primrose Cafe on Google Maps',
            uri: 'https://maps.google.com/?cid=1000001',
            kind: 'place',
          },
        ],
      })
    })
    expect(capturedPage).toBe('rewards')
    expect(captured?.rewardsView).toBe('itinerary')
    expect(captured?.rewardsCity).toBe('Bristol')
    expect(captured?.rewardsWeather?.temp_c).toBe(13)
    expect(captured?.rewardsHasLiveAgentData).toBe(true)
    expect(captured?.navigationAnnouncement).toBe('Showing Rewards: Weekend Itinerary')

    // F5: Manual category/view/city switch clears ALL dependent live rewards fields
    await act(async () => {
      captured?.setRewardsCategory('florists')
    })
    expect(captured?.rewardsCategory).toBe('florists')
    expect(captured?.rewardsHasLiveAgentData).toBe(false)
    expect(captured?.rewardsItems).toEqual({})
    expect(captured?.rewardsAreaLabel).toBe('')
    expect(captured?.rewardsTravelMode).toBe('WALK')
    expect(captured?.rewardsItineraryLegs).toEqual([])
    expect(captured?.rewardsMapsSources).toEqual([])

    // Re-apply live browser-location rewards, then invalidate on location change/revoke (F5)
    await act(async () => {
      captured?.applyServerUiState({
        seq: 5,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_city: 'Bristol',
        rewards_area_label: 'your shared location',
        rewards_location_source: 'browser',
        rewards_travel_mode: 'WALK',
        rewards_merchant_ids: ['bristol-primrose-cafe'],
        rewards_items: {
          'bristol-primrose-cafe': {
            distance_meters: 210,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Open today 08:30-16:30',
            hours_status: 'verified',
            maps_uri: 'https://maps.google.com/?cid=1000001',
          },
        },
        maps_sources: [
          {
            title: 'Primrose Cafe on Google Maps',
            uri: 'https://maps.google.com/?cid=1000001',
            kind: 'place',
          },
        ],
      })
    })
    expect(captured?.rewardsHasLiveAgentData).toBe(true)
    await act(async () => {
      captured?.invalidateLiveRewardsForLocationChange()
    })
    expect(captured?.rewardsHasLiveAgentData).toBe(false)
    expect(captured?.rewardsItems).toEqual({})
    expect(captured?.rewardsAreaLabel).toBe('')
    expect(captured?.rewardsMapsSources).toEqual([])
    expect(captured?.rewardsCity).toBe('Bristol')

    await act(async () => {
      captured?.setRewardsCity('Leeds')
    })
    expect(captured?.rewardsCity).toBe('Leeds')
    expect(captured?.rewardsWeather).toBeNull()

    await act(async () => {
      captured?.resetUiState()
    })
    expect(capturedPage).toBe('home')
    expect(captured?.extraMonthlyPence).toBe(0)
    expect(captured?.anomalyStatus).toBe('')
    expect(captured?.anomalyByVendor).toEqual({})
    expect(captured?.rewardsCity).toBe('')
    expect(captured?.rewardsWeather).toBeNull()
    expect(captured?.navigationAnnouncement).toBe('')
  })
})

function DirectionProbe() {
  const { view, setView, direction } = useBankingViewState()
  return (
    <div>
      <span data-testid="view">{view}</span>
      <span data-testid="direction">{direction}</span>
      <button onClick={() => setView({ view: 'category', category: 'coffee_shops' })}>drill</button>
      <button onClick={() => setView({ view: 'overview' })}>overview</button>
    </div>
  )
}

describe('BankingViewStateProvider direction', () => {
  it('tracks forward into subview and back into overview', () => {
    render(
      <BankingViewStateProvider>
        <DirectionProbe />
      </BankingViewStateProvider>,
    )
    act(() => {
      fireEvent.click(screen.getByText('drill'))
    })
    expect(screen.getByTestId('view').textContent).toBe('category')
    expect(screen.getByTestId('direction').textContent).toBe('forward')

    act(() => {
      fireEvent.click(screen.getByText('overview'))
    })
    expect(screen.getByTestId('view').textContent).toBe('overview')
    expect(screen.getByTestId('direction').textContent).toBe('back')
  })
})
