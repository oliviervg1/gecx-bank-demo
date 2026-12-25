import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AgentContext, type AgentContextValue } from '../agent/AgentProvider'
import { RewardsPage, buildManualItineraryPrompt } from '../pages/rewards/RewardsPage'
import { PersonaProvider } from '../personas/PersonaProvider'
import { PageProvider } from '../pages/PageProvider'
import {
  BankingViewStateProvider,
  useBankingViewState,
} from '../agent/BankingViewStateProvider'
import type { RewardsCatalog, RewardsDayKey, RewardsMerchant } from '../data/rewardsCatalog'
import { makeStubAgent } from './testHelpers'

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
    reward_type: 'percentage_off',
    discount_pct: 10,
    typical_spend_pence: 2000,
    fallback_hours_by_day: {
      weekday: '09:00-17:00',
      saturday: '10:00-17:00',
      sunday: '11:00-16:00',
    },
    indoor: true,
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
    makeVenue('bath-1', 'Abbey Coffee', 'bath', 'coffee_and_bakery', 'morning', {
      offer_title: 'with any speciality coffee',
      reward_type: 'free_perk',
      discount_pct: undefined,
      reward_badge: 'Free pastry',
      estimated_saving_pence: 350,
      typical_spend_pence: 1200,
    }),
    makeVenue('bath-2', 'Avon Florist', 'bath', 'florists', 'late_morning', {
      offer_title: 'fresh seasonal flowers',
      reward_type: 'percentage_off',
      discount_pct: 15,
      typical_spend_pence: 2500,
    }),
    makeVenue('bath-3', 'Roman Bistro', 'bath', 'dining', 'lunch', {
      offer_title: 'lunch plates',
      reward_type: 'fixed_off',
      discount_pct: undefined,
      discount_pence: 500,
      min_spend_pence: 2500,
      typical_spend_pence: 3000,
    }),
    makeVenue('bath-4', 'Pulteney Books', 'bath', 'shops', 'afternoon', {
      offer_title: 'independent books',
      reward_type: 'cashback',
      discount_pct: 12,
      typical_spend_pence: 2000,
    }),
    makeVenue('bath-5', 'Crescent Ceramics', 'bath', 'activities', 'afternoon', {
      offer_title: 'pottery studio sessions',
      reward_type: 'two_for_one',
      discount_pct: undefined,
      estimated_saving_pence: 1200,
      typical_spend_pence: 2400,
    }),
    makeVenue('bath-6', 'Milsom Deli', 'bath', 'food_markets', 'morning'),
    makeVenue('bath-7', 'Walcot Vinyl', 'bath', 'shops', 'afternoon'),
    makeVenue('exeter-1', 'Cathedral Bakery', 'exeter', 'coffee_and_bakery', 'morning'),
  ],
}

const ARRIVAL_POLY = '_p~iF~ps|U_ulLnnqC_mqNvxq`@'
const LEG1_POLY = '_p~iF~ps|U_ulLnnqC'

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

function renderRewards(
  agentOverrides: Partial<AgentContextValue> = {},
  catalog: RewardsCatalog = SYNTHETIC_CATALOG,
  manualDayKey?: RewardsDayKey,
) {
  viewCtx = null
  const agentVal = makeStubAgent(agentOverrides)
  return {
    agentVal,
    ...render(
      <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
        <PageProvider>
          <BankingViewStateProvider>
            <AgentContext.Provider value={agentVal}>
              <StateHandle />
              <RewardsPage catalog={catalog} manualDayKey={manualDayKey} />
            </AgentContext.Provider>
          </BankingViewStateProvider>
        </PageProvider>
      </PersonaProvider>,
    ),
  }
}

describe('RewardsPage', () => {
  it('supports multi-select category chips, renders all 5 varied reward badges, paginates at 6 per page, and shows informed consent', async () => {
    renderRewards()
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())

    expect(screen.getByRole('heading', { name: 'Local Rewards' })).toBeInTheDocument()
    const disclosure = screen.getByTestId('rewards-location-disclosure')
    expect(disclosure).toHaveTextContent(/Cloudbank concierge and Google Maps/i)
    expect(disclosure).toHaveTextContent(/approximate map pin/i)
    expect(disclosure).not.toHaveTextContent(/Never saved/i)

    // 7 venues in Bath paginate 6 on page 1, 1 on page 2
    const nearbyPanel = screen.getByTestId('rewards-nearby-panel')
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 1–6 of 7 venues/)
    expect(within(nearbyPanel).getByText('Abbey Coffee')).toBeInTheDocument()
    expect(within(nearbyPanel).queryByText('Walcot Vinyl')).toBeNull()

    // Varied reward badges across all 5 variants on page 1 + row aria-pressed + page-2 pagination
    const abbeyRow = screen.getByTestId('rewards-offer-row-bath-1')
    expect(abbeyRow).toHaveTextContent('Free pastry')
    expect(abbeyRow.textContent?.toLowerCase()).not.toContain('illustrative')
    const selectBtn = abbeyRow.querySelector('button')!
    expect(selectBtn).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(selectBtn)
    expect(selectBtn).toHaveAttribute('aria-pressed', 'true')

    expect(screen.getByTestId('rewards-offer-row-bath-2')).toHaveTextContent('15% off')
    expect(screen.getByTestId('rewards-offer-row-bath-3')).toHaveTextContent('£5 off £25+')
    expect(screen.getByTestId('rewards-offer-row-bath-4')).toHaveTextContent('12% cashback')
    expect(screen.getByTestId('rewards-offer-row-bath-5')).toHaveTextContent('2-for-1')
    expect(screen.getByTestId('rewards-sample-badge')).toHaveTextContent(
      /Up to 15% off, cashback & perks · Demo preview/,
    )

    // Page 2 shows 7th venue cleanly, then return to page 1 before category filtering
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 7–7 of 7 venues/)
    expect(within(nearbyPanel).getByText('Walcot Vinyl')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }))
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 1–6 of 7 venues/)

    // Bath has 6 categories (no wellness) -> Wellness & Fitness chip is omitted cleanly
    expect(screen.queryByRole('button', { name: 'Wellness & Fitness' })).toBeNull()
    const allChip = screen.getByRole('button', { name: 'All' })
    const cafesChip = screen.getByRole('button', { name: 'Cafes & Bakeries' })
    const shopsChip = screen.getByRole('button', { name: 'Independent Shops' })
    expect(allChip).toHaveAttribute('aria-pressed', 'true')

    // Multi-select Cafes & Bakeries + Independent Shops shows both categories combined (3 venues)
    fireEvent.click(cafesChip)
    expect(allChip).toHaveAttribute('aria-pressed', 'false')
    expect(cafesChip).toHaveAttribute('aria-pressed', 'true')
    expect(within(nearbyPanel).getByText('Abbey Coffee')).toBeInTheDocument()
    expect(within(nearbyPanel).queryByText('Pulteney Books')).toBeNull()

    fireEvent.click(shopsChip)
    expect(cafesChip).toHaveAttribute('aria-pressed', 'true')
    expect(shopsChip).toHaveAttribute('aria-pressed', 'true')
    expect(within(nearbyPanel).getByText('Abbey Coffee')).toBeInTheDocument()
    expect(within(nearbyPanel).getByText('Pulteney Books')).toBeInTheDocument()
    expect(within(nearbyPanel).getByText('Walcot Vinyl')).toBeInTheDocument()

    // Clicking All resets multi-selection
    fireEvent.click(allChip)
    expect(allChip).toHaveAttribute('aria-pressed', 'true')
    expect(cafesChip).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByTestId('rewards-pagination')).toHaveTextContent(/Showing 1–6 of 7 venues/)

    // Switching city updates available chips (Exeter has only Cafes & Bakeries)
    const callsBeforeCity = fetchMock.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Exeter' }))
    expect(within(nearbyPanel).getByText('Cathedral Bakery')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Independent Shops' })).toBeNull()
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeCity))
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('builds context-aware manual itinerary CTA prompts across spoken area, distant browser grant, and local browser grant without leaking coords', async () => {
    // Pure helper unit assertions across all 3 Plan §1.4 precedence rules
    expect(
      buildManualItineraryPrompt({
        selectedCategories: [],
        activeCitySlug: 'bath',
        cityDisplayName: 'Bath',
        confirmedSpokenArea: 'BA1 2AB, Bath',
        confirmedSpokenCitySlug: 'bath',
        isOriginRelevantToViewedArea: true,
      }),
    ).toBe(
      'Build a walking itinerary for a balanced mix of all categories near BA1 2AB, Bath.',
    )

    expect(
      buildManualItineraryPrompt({
        selectedCategories: ['coffee_and_bakery', 'shops'],
        activeCitySlug: 'bath',
        cityDisplayName: 'Bath',
        confirmedSpokenArea: '',
        confirmedSpokenCitySlug: '',
        isOriginRelevantToViewedArea: true,
      }),
    ).toBe(
      'Build a walking itinerary for Cafes & Bakeries and Independent Shops near my shared location.',
    )

    expect(
      buildManualItineraryPrompt({
        selectedCategories: [],
        activeCitySlug: 'exeter',
        cityDisplayName: 'Exeter',
        confirmedSpokenArea: '',
        confirmedSpokenCitySlug: '',
        isOriginRelevantToViewedArea: false,
      }),
    ).toBe('Build a walking itinerary for a balanced mix of all categories in Exeter.')

    // Interactive test 1: Confirmed spoken area -> switch to manual Walking Itinerary tab -> CTA preserves spoken area even with active browser grant!
    const submitSpy = vi.fn()
    renderRewards({
      submitText: submitSpy,
      location: {
        kind: 'set',
        coords: { lat: 51.3814, lng: -2.359 },
        grantId: 5,
        sessionId: 'sess-stub',
      },
    })

    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_categories: ['coffee_and_bakery', 'shops'],
        rewards_city: 'Bath',
        rewards_area_label: 'BA1 2AB, Bath',
        rewards_location_source: 'spoken',
        rewards_origin_coords: { lat: 51.381, lng: -2.359 },
        rewards_merchant_ids: ['bath-1', 'bath-4'],
      })
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    const ctaBtn = screen.getByTestId('build-live-itinerary-cta')
    fireEvent.click(ctaBtn)
    expect(submitSpy).toHaveBeenLastCalledWith(
      'Build a walking itinerary for Cafes & Bakeries and Independent Shops near BA1 2AB, Bath.',
    )

    // Interactive test 2: Switch manually to Exeter while Bath browser grant is active -> CTA explicitly names "in Exeter" (not shared location!)
    fireEvent.click(screen.getByRole('button', { name: 'Exeter' }))
    fireEvent.click(screen.getByTestId('build-live-itinerary-cta'))
    expect(submitSpy).toHaveBeenLastCalledWith(
      'Build a walking itinerary for a balanced mix of all categories in Exeter.',
    )
    expect(String(submitSpy.mock.calls[1]![0])).not.toMatch(/51\.38|-2\.35/)

    // Out-of-catalogue confirmedSpokenCity MUST NOT fall back to persona default city (Bath)
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 2,
        page: 'rewards',
        rewards_view: 'nearby',
        rewards_city: 'UnknownTown',
        rewards_area_label: 'High Street, UnknownTown',
        rewards_location_source: 'spoken',
        rewards_origin_coords: { lat: 54.5, lng: -1.5 },
        rewards_merchant_ids: [],
      })
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    fireEvent.click(screen.getByTestId('build-live-itinerary-cta'))
    expect(submitSpy).toHaveBeenLastCalledWith(
      'Build a walking itinerary for a balanced mix of all categories near my shared location.',
    )
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('enforces browser pin & arrival polyline gating across grant expiry/regrant with identical coords and 25km relevance, while showing confirmed spoken origin + arrival automatically', async () => {
    const browserAgent = makeStubAgent({
      sessionId: 'sess-a',
      location: {
        kind: 'set',
        coords: { lat: 51.3815, lng: -2.3592 },
        grantId: 7,
        sessionId: 'sess-a',
      },
    })
    const { rerender } = render(
      <PersonaProvider initialPersona="chloe" initialDemoDate="2026-11-24">
        <PageProvider>
          <BankingViewStateProvider>
            <AgentContext.Provider value={browserAgent}>
              <StateHandle />
              <RewardsPage catalog={SYNTHETIC_CATALOG} />
            </AgentContext.Provider>
          </BankingViewStateProvider>
        </PageProvider>
      </PersonaProvider>,
    )

    // Live browser itinerary arrives with arrival leg + inter-stop leg; default pin is OFF ->
    // BOTH origin AND arrival polyline MUST be withheld from POST /api/maps/static-url and arrival banner!
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_categories: ['coffee_and_bakery', 'florists'],
        rewards_city: 'Bath',
        rewards_area_label: 'your shared location in Bath',
        rewards_location_source: 'browser',
        rewards_location_grant_id: 7,
        rewards_merchant_ids: ['bath-1', 'bath-2'],
        rewards_arrival_leg: {
          to_id: 'bath-1',
          distance_meters: 180,
          duration_minutes: 2,
          distance_status: 'live',
          encoded_polyline: ARRIVAL_POLY,
        },
        rewards_itinerary_legs: [
          {
            from_id: 'bath-1',
            to_id: 'bath-2',
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
          },
        ],
      })
    })
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const pinOffBody = JSON.parse(
      String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
    )
    expect(pinOffBody.showOriginPin).toBe(false)
    expect(pinOffBody).not.toHaveProperty('origin')
    expect(pinOffBody.encodedPolylines).toEqual([LEG1_POLY])
    expect(screen.queryByTestId('rewards-arrival-leg')).toBeNull()

    // Opting in to approximate pin enables BOTH origin (quantized server-side by proxy) AND [arrivalPoly, legPoly]
    const pinBtn = screen.getByTestId('toggle-origin-pin-btn')
    fireEvent.click(pinBtn)
    await waitFor(() => {
      const latest = JSON.parse(
        String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
      )
      expect(latest.showOriginPin).toBe(true)
      expect(latest.origin).toEqual({ lat: 51.3815, lng: -2.3592 })
      expect(latest.encodedPolylines).toEqual([ARRIVAL_POLY, LEG1_POLY])
    })
    expect(screen.getByTestId('rewards-arrival-leg')).toHaveTextContent(/2 min walk/)

    // Session A expires/replaces while RewardsPage stays mounted, then Session B regrants with
    // the EXACT SAME coordinates -> pin consent MUST reset to OFF and withhold BOTH origin AND arrival leg!
    const expiredAgent = makeStubAgent({
      sessionId: null,
      location: { kind: 'unchanged' },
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
      location: {
        kind: 'set',
        coords: { lat: 51.3815, lng: -2.3592 },
        grantId: 8,
        sessionId: 'sess-b',
      },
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
    expect(screen.queryByTestId('rewards-arrival-leg')).toBeNull()
    for (const call of fetchMock.mock.calls.slice(callsBeforeB)) {
      const parsed = JSON.parse(String((call[1] as RequestInit).body))
      expect(parsed.showOriginPin).toBe(false)
      expect(parsed).not.toHaveProperty('origin')
      expect(parsed.encodedPolylines).not.toContain(ARRIVAL_POLY)
    }

    // Even with live rewards_location_source === 'browser', viewing a distant merchant (> 25 km)
    // hides the pin toggle and omits origin and arrival polyline!
    fireEvent.click(pinBtnB)
    expect(pinBtnB).toHaveAttribute('aria-pressed', 'true')
    const callsBeforeDistant = fetchMock.mock.calls.length
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 2,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_city: 'Exeter',
        rewards_area_label: 'Cathedral Quarter, Exeter',
        rewards_location_source: 'browser',
        rewards_location_grant_id: 8,
        rewards_merchant_ids: ['exeter-1'],
        rewards_arrival_leg: {
          to_id: 'exeter-1',
          distance_meters: 150,
          duration_minutes: 2,
          distance_status: 'live',
          encoded_polyline: ARRIVAL_POLY,
        },
      })
    })
    expect(screen.queryByTestId('toggle-origin-pin-btn')).toBeNull()
    expect(screen.queryByTestId('rewards-arrival-leg')).toBeNull()
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeDistant))
    const distantLiveBody = JSON.parse(
      String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
    )
    expect(distantLiveBody.showOriginPin).toBe(false)
    expect(distantLiveBody).not.toHaveProperty('origin')
    expect(distantLiveBody).not.toHaveProperty('encodedPolylines')

    // Confirmed spoken itinerary automatically renders coarse 3dp origin + arrival leg without browser pin toggle
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 3,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_categories: ['coffee_and_bakery', 'florists'],
        rewards_city: 'Bath',
        rewards_area_label: 'BA1 1AA, Bath',
        rewards_location_source: 'spoken',
        rewards_origin_coords: { lat: 51.381, lng: -2.359 },
        rewards_merchant_ids: ['bath-1', 'bath-2'],
        rewards_arrival_leg: {
          to_id: 'bath-1',
          distance_meters: 150,
          duration_minutes: 2,
          distance_status: 'live',
          encoded_polyline: ARRIVAL_POLY,
        },
        rewards_itinerary_legs: [
          {
            from_id: 'bath-1',
            to_id: 'bath-2',
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
          },
        ],
      })
    })
    expect(screen.queryByTestId('toggle-origin-pin-btn')).toBeNull()
    await waitFor(() => {
      const latest = JSON.parse(
        String((fetchMock.mock.calls[fetchMock.mock.calls.length - 1]![1] as RequestInit).body),
      )
      expect(latest.showOriginPin).toBe(true)
      expect(latest.origin).toEqual({ lat: 51.381, lng: -2.359 })
      expect(latest.encodedPolylines).toEqual([ARRIVAL_POLY, LEG1_POLY])
    })
    expect(screen.getByTestId('rewards-arrival-leg')).toHaveTextContent(/BA1 1AA, Bath/)
  })

  it('renders empty itinerary guidance with no map or savings when all venues are closed on the active day, while showing open weekday venues on weekdays', async () => {
    const weekdayOnlyCatalog: RewardsCatalog = {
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
        makeVenue('qv-1', 'Weekday Bakery', 'quietville', 'coffee_and_bakery', 'morning', {
          fallback_hours_by_day: { weekday: '08:00-16:00', saturday: 'Closed', sunday: 'Closed' },
        }),
      ],
    }

    renderRewards({}, weekdayOnlyCatalog, 'saturday')
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    expect(screen.getByTestId('rewards-itinerary-panel')).toHaveTextContent(
      /No walking itinerary stops are listed in Quietville right now/i,
    )
    expect(screen.queryByTestId('rewards-map-section')).toBeNull()
    expect(screen.queryByTestId('rewards-itinerary-summary')).toBeNull()

    cleanup()
    renderRewards({}, weekdayOnlyCatalog, 'weekday')
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    const itineraryPanel = screen.getByTestId('rewards-itinerary-panel')
    expect(itineraryPanel).toHaveTextContent(/Previewing today's open stops/i)
    expect(within(itineraryPanel).getByText('Weekday Bakery')).toBeInTheDocument()
    expect(
      within(itineraryPanel).getByText('Typical Mon–Fri hours: 08:00-16:00'),
    ).toBeInTheDocument()
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('excludes closed stops from mixed-variant savings, formats DRIVE-arrival inter-stop legs as WALK, shows incomplete leg coverage honestly, and labels Google Maps links', async () => {
    renderRewards()

    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_city: 'Bath',
        rewards_area_label: 'Abbey Quarter, Bath',
        rewards_location_source: 'persona',
        rewards_origin_coords: { lat: 51.381, lng: -2.359 },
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
            maps_uri:
              'https://www.google.com/maps/dir/?api=1&destination=51.38,-2.35&travelmode=walking',
          },
        },
        rewards_itinerary_legs: [
          {
            from_id: 'bath-1',
            to_id: 'bath-2',
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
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

    // Open stops: bath-1 (Free pastry = 350p) + bath-3 (£5 off £25+ = 500p) = £8.50 (closed bath-2 excluded!)
    const summary = screen.getByTestId('rewards-itinerary-summary')
    expect(summary).toHaveTextContent(/~£8\.50/)
    expect(summary).not.toHaveTextContent(/Walking between stops/i)
    expect(screen.getByTestId('rewards-leg-bath-1-bath-2')).toHaveTextContent(/4 min walk/)
    expect(screen.getByTestId('rewards-walking-beta-notice')).toBeInTheDocument()
    expect(screen.getByTestId('rewards-incomplete-route-caption')).toBeInTheDocument()
    expect(screen.getByText('Typical hours (unconfirmed): Sunday 11:00-16:00')).toBeInTheDocument()

    const stop1Link = screen.getByTestId('rewards-itinerary-stop-bath-1').querySelector('a')!
    expect(stop1Link).toHaveTextContent(/Open in Google Maps/)
    const stop3Link = screen.getByTestId('rewards-itinerary-stop-bath-3').querySelector('a')!
    expect(stop3Link).toHaveTextContent(/Directions/)

    // Complete leg coverage with DRIVE arrival -> shows "Walking between stops: 9 min walk" (NEVER "drive"!)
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
      /Walking between stops:\s*9 min walk/,
    )
    expect(screen.getByTestId('rewards-itinerary-summary')).not.toHaveTextContent(/drive/i)
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('renders static slot badges in manual itinerary browse and overrides with live itinerary_role (including Dinner)', async () => {
    const diningCatalog: RewardsCatalog = {
      ...SYNTHETIC_CATALOG,
      merchants: [
        ...SYNTHETIC_CATALOG.merchants,
        makeVenue('bath-dinner', 'Abbey Tapas', 'bath', 'dining', 'lunch', {
          fallback_hours_by_day: {
            weekday: '12:00-15:00, 17:00-22:30',
            saturday: '12:00-15:00, 17:00-22:30',
            sunday: '12:00-21:00',
          },
        }),
      ],
    }

    renderRewards({}, diningCatalog)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())

    // Manual dining-only browse lists open venues ordered by static itinerary_slot
    fireEvent.click(screen.getByRole('button', { name: 'Restaurants & Pubs' }))
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    const manualRoles = screen
      .getAllByTestId('rewards-itinerary-stop-role')
      .map((el) => el.textContent?.trim())
    expect(manualRoles).toEqual(['Lunch', 'Lunch'])

    // Live agent itinerary_role overrides static itinerary_slot (including Dinner)
    await act(async () => {
      viewCtx?.applyServerUiState({
        seq: 1,
        page: 'rewards',
        rewards_view: 'itinerary',
        rewards_categories: ['dining', 'activities'],
        rewards_city: 'Bath',
        rewards_area_label: 'Abbey Quarter, Bath',
        rewards_location_source: 'persona',
        rewards_origin_coords: { lat: 51.381, lng: -2.359 },
        rewards_merchant_ids: ['bath-3', 'bath-5', 'bath-dinner'],
        rewards_items: {
          'bath-3': {
            distance_meters: 120,
            duration_minutes: 2,
            distance_status: 'live',
            hours_text: 'Open Saturday 11:00-21:00',
            hours_status: 'verified',
            itinerary_role: 'lunch',
          },
          'bath-5': {
            distance_meters: 220,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Open Saturday 10:00-18:00',
            hours_status: 'verified',
            itinerary_role: 'afternoon',
          },
          'bath-dinner': {
            distance_meters: 280,
            duration_minutes: 4,
            distance_status: 'live',
            hours_text: 'Open Saturday 12:00-15:00, 17:00-22:30',
            hours_status: 'verified',
            itinerary_role: 'dinner',
          },
        },
      })
    })
    const liveRoles = screen
      .getAllByTestId('rewards-itinerary-stop-role')
      .map((el) => el.textContent?.trim())
    expect(liveRoles).toEqual(['Lunch', 'Afternoon', 'Dinner'])
    await act(async () => {
      await Promise.resolve()
    })
  })

  it('disables the manual Walking Itinerary CTA while a concierge message is already queued during connecting', async () => {
    const submitSpy = vi.fn()
    renderRewards({ phase: 'connecting', textQueued: true, submitText: submitSpy })
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())

    const callsBeforeTab = fetchMock.mock.calls.length
    fireEvent.click(screen.getByRole('tab', { name: 'Walking Itinerary' }))
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeTab))
    const ctaBtn = screen.getByTestId('build-live-itinerary-cta')
    expect(ctaBtn).toBeDisabled()
    fireEvent.click(ctaBtn)
    expect(submitSpy).not.toHaveBeenCalled()
    await act(async () => {
      await Promise.resolve()
    })
  })
})
