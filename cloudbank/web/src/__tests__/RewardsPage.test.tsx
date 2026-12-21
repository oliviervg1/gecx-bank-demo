import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { AgentContext, type AgentContextValue } from '../agent/AgentProvider'
import { RewardsPage } from '../pages/rewards/RewardsPage'
import { PersonaProvider } from '../personas/PersonaProvider'
import { PageProvider } from '../pages/PageProvider'
import {
  BankingViewStateProvider,
  useBankingViewState,
} from '../agent/BankingViewStateProvider'
import type { RewardsCatalog, RewardsMerchant } from '../data/rewardsCatalog'

const origFetch = globalThis.fetch

function makeVenue(
  id: string,
  name: string,
  city: string,
  category: RewardsMerchant['category'],
  slot: RewardsMerchant['itinerary_slot'],
  overrides: Partial<RewardsMerchant> = {},
): RewardsMerchant {
  return {
    id,
    name,
    city,
    neighbourhood: city === 'bath' ? 'Abbey Quarter' : 'Southbank',
    address: '10 Market Lane',
    postcode: city === 'bath' ? 'BA1 1AA' : 'EX1 1AA',
    lat: city === 'bath' ? 51.3814 : 50.7236,
    lng: city === 'bath' ? -2.359 : -3.5275,
    category,
    offer_title: 'artisan goods',
    discount_pct: 10,
    typical_spend_pence: 2000,
    fallback_hours_by_day: {
      weekday: '09:00-17:00',
      saturday: '10:00-17:00',
      sunday: '11:00-16:00',
    },
    indoor: true,
    short_blurb: 'Independent local venue.',
    itinerary_slot: slot,
    ...overrides,
  }
}

const SYNTHETIC_CATALOG: RewardsCatalog = {
  catalog_mode: 'sample_demo',
  cities: {
    bath: {
      display_name: 'Bath',
      area_label: 'Abbey Quarter, Bath',
      center_lat: 51.3814,
      center_lng: -2.359,
      default_for_personas: ['chloe', 'david', 'tom', 'sarah'],
    },
    exeter: {
      display_name: 'Exeter',
      area_label: 'Cathedral Quarter, Exeter',
      center_lat: 50.7236,
      center_lng: -3.5275,
      default_for_personas: [],
    },
  },
  merchants: [
    makeVenue('bath-1', 'Abbey Coffee', 'bath', 'food_and_drink', 'morning', {
      offer_title: 'coffee and pastries',
      typical_spend_pence: 1200,
    }),
    makeVenue('bath-2', 'Avon Florist', 'bath', 'florists', 'late_morning', {
      offer_title: 'fresh seasonal flowers',
      typical_spend_pence: 2500,
    }),
    makeVenue('bath-3', 'Roman Bistro', 'bath', 'food_and_drink', 'lunch', {
      offer_title: 'lunch plates',
      typical_spend_pence: 3000,
    }),
    makeVenue('bath-4', 'Pulteney Books', 'bath', 'shops', 'afternoon', {
      offer_title: 'independent books',
      typical_spend_pence: 2000,
    }),
    makeVenue('bath-5', 'Crescent Ceramics', 'bath', 'activities', 'afternoon'),
    makeVenue('bath-6', 'Milsom Tea', 'bath', 'food_and_drink', 'morning'),
    makeVenue('bath-7', 'Walcot Vinyl', 'bath', 'shops', 'afternoon'),
    makeVenue('exeter-1', 'Cathedral Bakery', 'exeter', 'food_and_drink', 'morning'),
  ],
}

let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ url: null }),
  })
  globalThis.fetch = fetchMock as unknown as typeof fetch
})

afterEach(() => {
  cleanup()
  globalThis.fetch = origFetch
})

let viewCtx: ReturnType<typeof useBankingViewState> | null = null

function StateHandle() {
  viewCtx = useBankingViewState()
  return null
}

function makeStubAgent(overrides: Partial<AgentContextValue> = {}): AgentContextValue {
  return {
    phase: 'ready',
    connState: 'ready',
    micState: 'idle',
    sessionId: 'sess-stub',
    micDenied: false,
    authExpired: false,
    pushToTalk: true,
    spacebarShortcutEnabled: true,
    setSpacebarShortcutEnabled: vi.fn(),
    activeAgentName: 'root_agent',
    turns: [],
    latestUiState: null,
    latestUiTier: null,
    transcript: null,
    agentText: null,
    errorMessage: null,
    locationStatus: 'unchanged',
    locationCoords: null,
    locationGrantId: null,
    locationRequestPending: false,
    locationError: null,
    requestBrowserLocation: vi.fn(),
    clearBrowserLocation: vi.fn(),
    beginTalking: vi.fn(async () => {}),
    endTalking: vi.fn(),
    startMic: vi.fn(async () => {}),
    stopMic: vi.fn(),
    submitText: vi.fn(),
    reconnect: vi.fn(),
    reloadPage: vi.fn(),
    disconnect: vi.fn(),
    ...overrides,
  }
}

function renderRewards(
  agentOverrides: Partial<AgentContextValue> = {},
  catalog: RewardsCatalog = SYNTHETIC_CATALOG,
) {
  viewCtx = null
  const agentVal = makeStubAgent(agentOverrides)
  return render(
    <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
      <PageProvider>
        <BankingViewStateProvider>
          <AgentContext.Provider value={agentVal}>
            <StateHandle />
            <RewardsPage catalog={catalog} />
          </AgentContext.Provider>
        </BankingViewStateProvider>
      </PageProvider>
    </PersonaProvider>,
  )
}

describe('RewardsPage', () => {
  it('paginates 7+ merchant cities at 6 per page (F9), supports aria-pressed selection (F11), avoids duplicate rate text (F12), and shows informed consent (F4)', async () => {
    renderRewards()
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())

    expect(screen.getByRole('heading', { name: 'Local Rewards' })).toBeInTheDocument()
    // F4: Informed pre-click disclosure names recipients, purpose, optional map pin, and clearing (no "Never saved")
    const disclosure = screen.getByTestId('rewards-location-disclosure')
    expect(disclosure).toHaveTextContent(/Cloudbank concierge and Google Maps/i)
    expect(disclosure).toHaveTextContent(/approximate map pin/i)
    expect(disclosure).not.toHaveTextContent(/Never saved/i)

    // F9: 7 venues in Bath paginate to 6 on page 1, 1 on page 2
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 1–6 of 7 venues/)
    expect(screen.getByText('Abbey Coffee')).toBeInTheDocument()
    expect(screen.queryByText('Walcot Vinyl')).toBeNull()

    // F12: Discount rate appears once per row and omits repetitive "illustrative" copy; header shows concise Demo preview badge
    const abbeyRow = screen.getByTestId('rewards-offer-row-bath-1')
    expect(abbeyRow.textContent?.match(/10% off/g)).toHaveLength(1)
    expect(abbeyRow.textContent?.toLowerCase()).not.toContain('illustrative')
    expect(screen.getByTestId('rewards-sample-badge')).toHaveTextContent(/Demo preview/i)
    expect(screen.getByTestId('rewards-sample-badge').textContent?.toLowerCase()).not.toContain(
      'illustrative',
    )
    expect(abbeyRow).toHaveTextContent(/Typical Mon–Fri hours: 09:00-17:00/)

    // F11: Row selection button toggles aria-pressed
    const selectBtn = abbeyRow.querySelector('button')!
    expect(selectBtn).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(selectBtn)
    expect(selectBtn).toHaveAttribute('aria-pressed', 'true')

    // Page 2 shows 7th venue cleanly
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 7–7 of 7 venues/)
    expect(screen.getByText('Walcot Vinyl')).toBeInTheDocument()

    // Switching category resets pagination
    fireEvent.click(screen.getByRole('button', { name: 'Florists' }))
    expect(screen.getByText('Avon Florist')).toBeInTheDocument()
    expect(screen.queryByTestId('rewards-pagination')).toBeNull()

    // Switching city updates venues and settles async map URL fetch cleanly inside act()
    const callsBeforeCity = fetchMock.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Exeter' }))
    expect(screen.getByText('Cathedral Bakery')).toBeInTheDocument()
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeCity))
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('omits origin pin by default, scopes pin consent to session grantId (resetting across expiry/replacement even for identical coords), and enforces 25km relevance on live browser views too (F3, F4)', async () => {
    const firstAgent = makeStubAgent({
      sessionId: 'sess-a',
      locationStatus: 'set',
      locationCoords: { lat: 51.3815, lng: -2.3592 },
      locationGrantId: 1,
    })
    const { rerender } = render(
      <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
        <PageProvider>
          <BankingViewStateProvider>
            <AgentContext.Provider value={firstAgent}>
              <StateHandle />
              <RewardsPage catalog={SYNTHETIC_CATALOG} />
            </AgentContext.Provider>
          </BankingViewStateProvider>
        </PageProvider>
      </PersonaProvider>,
    )

    // Origin pin button is available in Bath (relevant area) and OFF by default
    const pinBtn = screen.getByTestId('toggle-origin-pin-btn')
    expect(pinBtn).toHaveAttribute('aria-pressed', 'false')

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const initialBody = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(initialBody.showOriginPin).toBe(false)
    expect(initialBody).not.toHaveProperty('origin')

    // Toggling pin ON sends rounded 3dp origin
    fireEvent.click(pinBtn)
    expect(pinBtn).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2))
    const optedInBody = JSON.parse(
      String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
    )
    expect(optedInBody.showOriginPin).toBe(true)
    expect(optedInBody.origin).toEqual({ lat: 51.382, lng: -2.359 })

    // F3: Session A expires/replaces while RewardsPage stays mounted, then Session B opts in with the EXACT SAME coordinates ->
    // pin consent MUST remain OFF and ZERO origin may be posted until fresh opt-in!
    const expiredAgent = makeStubAgent({
      sessionId: null,
      locationStatus: 'unchanged',
      locationCoords: null,
      locationGrantId: null,
    })
    rerender(
      <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
        <PageProvider>
          <BankingViewStateProvider>
            <AgentContext.Provider value={expiredAgent}>
              <StateHandle />
              <RewardsPage catalog={SYNTHETIC_CATALOG} />
            </AgentContext.Provider>
          </BankingViewStateProvider>
        </PageProvider>
      </PersonaProvider>,
    )
    expect(screen.queryByTestId('toggle-origin-pin-btn')).toBeNull()

    const sessionBAgent = makeStubAgent({
      sessionId: 'sess-b',
      locationStatus: 'set',
      locationCoords: { lat: 51.3815, lng: -2.3592 },
      locationGrantId: 2,
    })
    const callsBeforeB = fetchMock.mock.calls.length
    rerender(
      <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
        <PageProvider>
          <BankingViewStateProvider>
            <AgentContext.Provider value={sessionBAgent}>
              <StateHandle />
              <RewardsPage catalog={SYNTHETIC_CATALOG} />
            </AgentContext.Provider>
          </BankingViewStateProvider>
        </PageProvider>
      </PersonaProvider>,
    )
    const pinBtnB = screen.getByTestId('toggle-origin-pin-btn')
    expect(pinBtnB).toHaveAttribute('aria-pressed', 'false')
    // No POST after session B opt-in includes origin before fresh pin click
    for (const call of fetchMock.mock.calls.slice(callsBeforeB)) {
      const parsed = JSON.parse(String((call[1] as RequestInit).body))
      expect(parsed.showOriginPin).toBe(false)
      expect(parsed).not.toHaveProperty('origin')
    }

    // F3: Even with live rewards_location_source === 'browser', viewing a distant merchant (> 25 km)
    // hides the pin toggle and omits origin!
    fireEvent.click(pinBtnB)
    expect(pinBtnB).toHaveAttribute('aria-pressed', 'true')
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 10,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_city: 'Exeter',
        rewards_area_label: 'Cathedral Quarter, Exeter',
        rewards_location_source: 'browser',
        rewards_merchant_ids: ['exeter-1'],
      })
    })
    expect(screen.queryByTestId('toggle-origin-pin-btn')).toBeNull()
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeB))
    const distantLiveBody = JSON.parse(
      String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
    )
    expect(distantLiveBody.showOriginPin).toBe(false)
    expect(distantLiveBody).not.toHaveProperty('origin')
  })

  it('renders empty itinerary guidance with no map or savings when all venues in a city are closed on Saturday (F4)', async () => {
    const allClosedCatalog: RewardsCatalog = {
      catalog_mode: 'partner_pilot',
      cities: {
        quietville: {
          display_name: 'Quietville',
          area_label: 'Market Square, Quietville',
          center_lat: 52.1,
          center_lng: -1.2,
          default_for_personas: ['chloe', 'david', 'tom', 'sarah'],
        },
      },
      merchants: [
        makeVenue('qv-1', 'Weekday Bakery', 'quietville', 'food_and_drink', 'morning', {
          fallback_hours_by_day: { weekday: '08:00-16:00', saturday: 'Closed', sunday: 'Closed' },
        }),
      ],
    }

    renderRewards({}, allClosedCatalog)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'Weekend Itinerary' }))
    expect(screen.getByTestId('rewards-itinerary-panel')).toHaveTextContent(
      /No weekend itinerary stops are listed in Quietville right now/i,
    )
    expect(screen.queryByTestId('rewards-map-section')).toBeNull()
    expect(screen.queryByTestId('rewards-itinerary-summary')).toBeNull()
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('preserves Sunday unverified hours (F6), formats DRIVE-arrival itinerary legs as WALK + omits incomplete totals (F7), excludes closed stops from savings (F8), and labels placeUrl as Open in Google Maps (F12)', async () => {
    renderRewards()

    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_city: 'Bath',
        rewards_area_label: 'Abbey Quarter, Bath',
        rewards_location_source: 'persona',
        rewards_travel_mode: 'DRIVE',
        rewards_sample_offers: true,
        rewards_merchant_ids: ['bath-1', 'bath-2', 'bath-3'],
        rewards_items: {
          'bath-1': {
            distance_meters: 210,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Sunday 11:00-16:00',
            hours_status: 'unverified',
            maps_uri: 'https://maps.google.com/?cid=1000000001',
          },
          'bath-2': {
            distance_meters: 340,
            duration_minutes: 5,
            distance_status: 'live',
            hours_text: 'Closed Sunday',
            hours_status: 'closed',
            maps_uri: 'https://maps.google.com/?cid=1000000002',
          },
          'bath-3': {
            distance_meters: 480,
            duration_minutes: 7,
            distance_status: 'live',
            hours_text: 'Open Sunday 11:30-16:00',
            hours_status: 'verified',
            maps_uri: 'https://www.google.com/maps/dir/?api=1&destination=51.38,-2.35&travelmode=walking',
          },
        },
        // Only 1 leg for 3 stops -> incomplete leg coverage!
        rewards_itinerary_legs: [
          {
            from_id: 'bath-1',
            to_id: 'bath-2',
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: '_p~iF~ps|U_ulLnnqC',
          },
        ],
        rewards_weather: {
          summary: 'Light rain',
          temp_c: 11,
          rain_chance_pct: 60,
          date_label: 'Sunday',
          indoor_hint: 'All stops are indoors.',
        },
        maps_sources: [
          {
            title: 'Abbey Coffee on Google Maps',
            uri: 'https://maps.google.com/?cid=1000000001',
            kind: 'place',
          },
          {
            title: 'Weather on Google Search',
            uri: 'https://www.google.com/search?q=weather+Bath',
            kind: 'weather',
          },
        ],
      })
    })

    // F6: Neutral precipitation label when precip_type is omitted
    expect(screen.getByTestId('rewards-weather-strip')).toHaveTextContent(
      /Light rain, 11°C \(60% precipitation chance\)\./,
    )

    // F6: Sunday unverified hours rendered verbatim with unconfirmed indicator (NOT Saturday fallback!)
    expect(screen.getByText('Typical hours (unconfirmed): Sunday 11:00-16:00')).toBeInTheDocument()

    // F7: Inter-stop leg says "4 min walk" despite DRIVE arrival, walking beta notice is shown,
    // and incomplete legs (1 of 2) omit "Total walking:"
    expect(screen.getByTestId('rewards-leg-bath-1-bath-2')).toHaveTextContent(/4 min walk/)
    expect(screen.getByTestId('rewards-walking-beta-notice')).toBeInTheDocument()
    const summary = screen.getByTestId('rewards-itinerary-summary')
    expect(summary).not.toHaveTextContent(/Total walking/i)
    expect(summary).toHaveTextContent(/3 local stops in Bath/)

    // F8: Closed stop (bath-2, £2.50 savings) excluded from estimated savings!
    // Open stops: bath-1 (10% of £12.00 = £1.20) + bath-3 (10% of £30.00 = £3.00) = £4.20
    expect(summary).toHaveTextContent(/~£4\.20/)

    // F12: Place URL labelled "Open in Google Maps"; /maps/dir URL labelled "Directions"
    const stop1Link = screen.getByTestId('rewards-itinerary-stop-bath-1').querySelector('a')!
    expect(stop1Link).toHaveTextContent(/Open in Google Maps/)
    const stop3Link = screen.getByTestId('rewards-itinerary-stop-bath-3').querySelector('a')!
    expect(stop3Link).toHaveTextContent(/Directions/)

    // F13: Shared MapsSourcesList renders both valid links
    const sourcesBlock = screen.getByTestId('rewards-page-maps-sources')
    expect(sourcesBlock).toHaveTextContent(/Google Maps data/i)
    expect(sourcesBlock.querySelectorAll('a')).toHaveLength(2)

    // Now supply complete leg coverage (both legs) -> shows "Total walking: 9 min walk" (NEVER "drive"!)
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 2,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_city: 'Bath',
        rewards_area_label: 'Abbey Quarter, Bath',
        rewards_location_source: 'persona',
        rewards_travel_mode: 'DRIVE',
        rewards_sample_offers: true,
        rewards_merchant_ids: ['bath-1', 'bath-2', 'bath-3'],
        rewards_itinerary_legs: [
          {
            from_id: 'bath-1',
            to_id: 'bath-2',
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
          },
          {
            from_id: 'bath-2',
            to_id: 'bath-3',
            distance_meters: 360,
            duration_minutes: 5,
            distance_status: 'live',
          },
        ],
        rewards_weather: {
          summary: 'Light snow',
          temp_c: 1,
          rain_chance_pct: 80,
          precip_type: 'snow',
          is_daily_high: true,
          date_label: 'Saturday',
          indoor_hint: 'All stops on this route are indoors if wintry weather arrives.',
        },
      })
    })
    expect(screen.getByTestId('rewards-weather-strip')).toHaveTextContent(
      /Light snow, high 1°C \(80% snow chance\)\./,
    )
    expect(screen.getByTestId('rewards-weather-strip')).not.toHaveTextContent(/rain chance/i)
    expect(screen.getByTestId('rewards-itinerary-summary')).toHaveTextContent(
      /Total walking:\s*9 min walk/,
    )
    expect(screen.getByTestId('rewards-itinerary-summary')).not.toHaveTextContent(/drive/i)
    await act(async () => {
      await Promise.resolve()
    })
  })
})
