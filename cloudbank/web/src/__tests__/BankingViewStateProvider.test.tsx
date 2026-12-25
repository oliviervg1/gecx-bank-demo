import { describe, it, expect, vi } from 'vitest'
import { act, render } from '@testing-library/react'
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

  it('defaults to overview and this_month with zeroed calculators and empty multi-category filters', () => {
    renderWithProvider()
    expect(captured?.spending.view).toBe('overview')
    expect(captured?.spending.period).toBe('this_month')
    expect(captured?.savings.extraMonthlyPence).toBe(0)
    expect(captured?.mortgage.monthlyOverpaymentPence).toBe(0)
    expect(captured?.rewards.categories).toEqual([])
    expect(captured?.rewards.arrivalLeg).toBeNull()
    expect(captured?.rewards.originCoords).toBeNull()
    expect(captured?.rewards.confirmedSpokenArea).toBe('')
    expect(captured?.navigationAnnouncement).toBe('')
  })

  it('updates view, category, and vendor via setView', async () => {
    renderWithProvider()
    await act(async () => {
      captured?.setView({ view: 'category', category: 'coffee_shops' })
    })
    expect(captured?.spending.view).toBe('category')
    expect(captured?.spending.category).toBe('coffee_shops')

    await act(async () => {
      captured?.setView({ view: 'overview' })
    })
    expect(captured?.spending.view).toBe('overview')
    expect(captured?.spending.category).toBeUndefined()
  })

  it('synchronizes multi-category rewards, arrival leg, origin coords, and preserves confirmed spoken area across manual tab/category switches', async () => {
    renderWithProvider()
    await act(async () => {
      captured?.applyServerUiState({
        seq: 1,
        page: 'spending',
        view: 'subscriptions',
        period: 'last_month',
        highlight_vendor: 'Netflix',
        anomaly_by_vendor: { Netflix: 'confirmed' },
      })
    })
    expect(capturedPage).toBe('spending')
    expect(captured?.spending.period).toBe('last_month')
    expect(captured?.spending.highlightVendor).toBe('Netflix')
    expect(captured?.getVendorAnomalyStatus('Netflix')).toBe('confirmed')
    expect(captured?.getVendorAnomalyStatus('PureGym')).toBe('')
    expect(captured?.navigationAnnouncement).toBe('Showing Spending: Subscriptions')

    // Absent anomaly_by_vendor preserves current statuses; supplied map replaces as authoritative snapshot
    await act(async () => {
      captured?.applyServerUiState({
        seq: 2,
        page: 'home',
      })
    })
    expect(captured?.getVendorAnomalyStatus('Netflix')).toBe('confirmed')

    // Per-vendor case-insensitive anomaly lookup and savings calculator sync
    await act(async () => {
      captured?.applyServerUiState({
        seq: 3,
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

    // Supplying an updated snapshot without PureGym replaces the map authoritatively
    await act(async () => {
      captured?.applyServerUiState({
        seq: 4,
        page: 'profile',
        anomaly_by_vendor: { Netflix: 'unrecognised' },
      })
    })
    expect(captured?.getVendorAnomalyStatus('Netflix')).toBe('unrecognised')
    expect(captured?.getVendorAnomalyStatus('PureGym')).toBe('')

    await act(async () => {
      captured?.applyServerUiState({
        seq: 5,
        page: 'savings',
        extra_monthly_pence: 4500,
        custom_target_pence: 1500000,
      })
    })
    expect(capturedPage).toBe('savings')
    expect(captured?.savings.extraMonthlyPence).toBe(4500)
    expect(captured?.savings.customTargetPence).toBe(1500000)
    expect(captured?.navigationAnnouncement).toBe('Showing Savings')

    // Spoken area confirmation with arrival leg & coarse 3dp origin coords
    await act(async () => {
      captured?.applyServerUiState({
        seq: 6,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_categories: ['coffee_and_bakery', 'shops'],
        rewards_city: 'Bristol',
        rewards_area_label: 'BS8 4AA, Bristol',
        rewards_location_source: 'spoken',
        rewards_origin_coords: { lat: 51.456, lng: -2.616 },
        rewards_travel_mode: 'WALK',
        rewards_sample_offers: true,
        rewards_merchant_ids: ['bristol-primrose-cafe'],
        rewards_arrival_leg: {
          to_id: 'bristol-primrose-cafe',
          distance_meters: 240,
          duration_minutes: 3,
          distance_status: 'live',
          encoded_polyline: '_p~iF~ps|U_ulLnnqC',
        },
        rewards_items: {
          'bristol-primrose-cafe': {
            distance_meters: 240,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Open Saturday 08:30-17:30',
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
    expect(captured?.rewards.view).toBe('itinerary')
    expect(captured?.rewards.categories).toEqual(['coffee_and_bakery', 'shops'])
    expect(captured?.rewards.city).toBe('Bristol')
    expect(captured?.rewards.arrivalLeg?.to_id).toBe('bristol-primrose-cafe')
    expect(captured?.rewards.originCoords).toEqual({ lat: 51.456, lng: -2.616 })
    expect(captured?.rewards.confirmedSpokenArea).toBe('BS8 4AA, Bristol')
    expect(captured?.rewards.confirmedSpokenCity).toBe('Bristol')
    expect(captured?.rewards.hasLiveAgentData).toBe(true)
    expect(captured?.navigationAnnouncement).toBe('Showing Rewards: Walking Itinerary')

    // Manual category toggle clears dependent live agent data (arrival/origin/legs/items)
    // while PRESERVING confirmedSpokenArea + confirmedSpokenCity!
    await act(async () => {
      captured?.toggleRewardsCategory('florists')
    })
    expect(captured?.rewards.categories).toEqual(['coffee_and_bakery', 'shops', 'florists'])
    expect(captured?.rewards.hasLiveAgentData).toBe(false)
    expect(captured?.rewards.items).toEqual({})
    expect(captured?.rewards.arrivalLeg).toBeNull()
    expect(captured?.rewards.originCoords).toBeNull()
    expect(captured?.rewards.itineraryLegs).toEqual([])
    expect(captured?.rewards.mapsSources).toEqual([])
    expect(captured?.rewards.confirmedSpokenArea).toBe('BS8 4AA, Bristol')
    expect(captured?.rewards.confirmedSpokenCity).toBe('Bristol')

    // Toggling off one category and pressing 'all' resets to [] while still keeping spoken area
    await act(async () => {
      captured?.toggleRewardsCategory('shops')
    })
    expect(captured?.rewards.categories).toEqual(['coffee_and_bakery', 'florists'])
    await act(async () => {
      captured?.toggleRewardsCategory('all')
    })
    expect(captured?.rewards.categories).toEqual([])
    expect(captured?.rewards.confirmedSpokenArea).toBe('BS8 4AA, Bristol')

    // Partial schema-valid rewards frame omitting rewards_location_source MUST NOT wipe confirmedSpokenArea!
    await act(async () => {
      captured?.applyServerUiState({
        seq: 5,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_city: 'Bristol',
      })
    })
    expect(captured?.rewards.confirmedSpokenArea).toBe('BS8 4AA, Bristol')
    expect(captured?.rewards.confirmedSpokenCity).toBe('Bristol')

    // Fresh browser location grant / revocation clears confirmedSpokenArea even when live data was already cleared
    await act(async () => {
      captured?.invalidateLiveRewardsForLocationChange()
    })
    expect(captured?.rewards.confirmedSpokenArea).toBe('')
    expect(captured?.rewards.confirmedSpokenCity).toBe('')

    // Re-set spoken area, then verify explicit city switch clears confirmedSpokenArea and categories
    await act(async () => {
      captured?.applyServerUiState({
        seq: 6,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_categories: ['shops'],
        rewards_city: 'Bristol',
        rewards_area_label: 'BS8 4AA, Bristol',
        rewards_location_source: 'spoken',
        rewards_origin_coords: { lat: 51.456, lng: -2.616 },
      })
    })
    expect(captured?.rewards.confirmedSpokenArea).toBe('BS8 4AA, Bristol')
    await act(async () => {
      captured?.setRewardsCity('Leeds')
    })
    expect(captured?.rewards.city).toBe('Leeds')
    expect(captured?.rewards.categories).toEqual([])
    expect(captured?.rewards.confirmedSpokenArea).toBe('')
    expect(captured?.rewards.confirmedSpokenCity).toBe('')

    // Session reset clears everything cleanly
    await act(async () => {
      captured?.resetUiState()
    })
    expect(capturedPage).toBe('home')
    expect(captured?.savings.extraMonthlyPence).toBe(0)
    expect(captured?.savings.customTargetPence).toBe(0)
    expect(captured?.spending.anomalyByVendor).toEqual({})
    expect(captured?.rewards.city).toBe('')
    expect(captured?.rewards.categories).toEqual([])
    expect(captured?.rewards.arrivalLeg).toBeNull()
    expect(captured?.rewards.originCoords).toBeNull()
    expect(captured?.rewards.confirmedSpokenArea).toBe('')
    expect(captured?.navigationAnnouncement).toBe('')
  })
})
