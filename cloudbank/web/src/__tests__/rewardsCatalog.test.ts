import { describe, it, expect } from 'vitest'
import {
  REWARDS_CATALOG,
  buildGoogleMapsDirectionsUrl,
  buildManualItinerary,
  decodeGooglePolyline,
  estimateCombinedSavingsPence,
  formatOfferSummary,
  formatTravelDuration,
  formatUkDistance,
  getDefaultCitySlugForPersona,
  getMerchantsForCity,
  resolveDisplayedHours,
  resolveMerchantMapsLink,
  type RewardsCatalog,
} from '../data/rewardsCatalog'

const PILOT_CATALOG: RewardsCatalog = {
  catalog_mode: 'partner_pilot',
  cities: {
    edinburgh: {
      display_name: 'Edinburgh',
      area_label: 'Old Town',
      center_lat: 55.9502,
      center_lng: -3.1883,
      default_for_personas: ['chloe', 'david', 'tom', 'sarah'],
    },
  },
  merchants: [
    {
      id: 'edinburgh-coffee',
      name: 'Cairn Roasters',
      city: 'edinburgh',
      neighbourhood: 'Old Town',
      address: '14 Victoria Street, Edinburgh',
      postcode: 'EH1 2HG',
      lat: 55.9486,
      lng: -3.1932,
      category: 'food_and_drink',
      offer_title: 'coffee and pastries',
      discount_pct: 5,
      typical_spend_pence: 1150,
      fallback_hours_by_day: {
        weekday: '08:00-17:00',
        saturday: '09:00-17:00',
        sunday: '09:30-16:00',
      },
      indoor: true,
      short_blurb: 'Old Town coffee roastery.',
      itinerary_slot: 'morning',
    },
    {
      id: 'edinburgh-books',
      name: 'Thistle Bookshop',
      city: 'edinburgh',
      neighbourhood: 'Grassmarket',
      address: '8 West Bow, Edinburgh',
      postcode: 'EH1 2HH',
      lat: 55.9481,
      lng: -3.1945,
      category: 'shops',
      offer_title: 'independent books',
      discount_pct: 15,
      typical_spend_pence: 2133,
      fallback_hours_by_day: {
        weekday: '10:00-18:00',
        saturday: '10:00-18:00',
        sunday: '11:00-17:00',
      },
      indoor: true,
      short_blurb: 'Independent Scottish bookshop.',
      itinerary_slot: 'afternoon',
    },
  ],
}

describe('rewardsCatalog helpers', () => {
  it('computes dynamic offer summaries and exact integer-pence savings without hardcoded 10% assumptions', () => {
    // Mixed 5% and 15% partner_pilot catalogue -> "5–15% partner offers" (zero "Sample" or "10%")
    expect(formatOfferSummary(PILOT_CATALOG)).toBe('5–15% partner offers')
    expect(formatOfferSummary(PILOT_CATALOG, [PILOT_CATALOG.merchants[0]!])).toBe(
      '5% partner offers',
    )

    // Half-up integer pence: round(1150 * 5 / 100) = 58; round(2133 * 15 / 100) = 320 -> 378p
    expect(estimateCombinedSavingsPence(PILOT_CATALOG.merchants)).toBe(378)

    // Active bundle check adapts to whatever catalog_mode and discounts are present
    const activeSummary = formatOfferSummary(REWARDS_CATALOG)
    expect(activeSummary.toLowerCase()).not.toContain('illustrative')
    if (REWARDS_CATALOG.catalog_mode === 'sample_demo') {
      expect(activeSummary).toMatch(/local rewards$/i)
    } else {
      expect(activeSummary).toMatch(/partner offers$/i)
    }
  })

  it('resolves persona default cities, builds ordered manual itineraries, and formats UK distances', () => {
    expect(getDefaultCitySlugForPersona('chloe', PILOT_CATALOG)).toBe('edinburgh')
    expect(getMerchantsForCity('edinburgh', 'shops', PILOT_CATALOG)).toHaveLength(1)

    const itinerary = buildManualItinerary('edinburgh', PILOT_CATALOG)
    expect(itinerary.map((m) => m.id)).toEqual(['edinburgh-coffee', 'edinburgh-books'])

    expect(formatUkDistance(120)).toBe('120 m')
    expect(formatUkDistance(644)).toBe('0.4 mi')
    expect(formatUkDistance(644, true)).toBe('~0.4 mi')
    expect(formatTravelDuration(6, 'WALK')).toBe('6 min walk')
    expect(formatTravelDuration(9, 'DRIVE', true)).toBe('~9 min drive')

    const dirUrl = buildGoogleMapsDirectionsUrl(PILOT_CATALOG.merchants[0]!, 'WALK')
    expect(dirUrl).toBe(
      'https://www.google.com/maps/dir/?api=1&destination=55.948600%2C-3.193200&travelmode=walking',
    )
  })

  it('decodes Google encoded polylines accurately and rejects malformed or oversized inputs', () => {
    // Classic Google polyline example: (38.5, -120.2), (40.7, -120.95), (43.252, -126.453)
    const pts = decodeGooglePolyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@')
    expect(pts).toHaveLength(3)
    expect(pts[0]!.lat).toBeCloseTo(38.5, 4)
    expect(pts[0]!.lng).toBeCloseTo(-120.2, 4)
    expect(pts[1]!.lat).toBeCloseTo(40.7, 4)
    expect(pts[1]!.lng).toBeCloseTo(-120.95, 4)
    expect(pts[2]!.lat).toBeCloseTo(43.252, 4)
    expect(pts[2]!.lng).toBeCloseTo(-126.453, 4)

    expect(decodeGooglePolyline('')).toEqual([])
    expect(decodeGooglePolyline('bad space')).toEqual([])
    expect(decodeGooglePolyline('a'.repeat(1801))).toEqual([])
  })

  it('builds 4-slot manual itineraries without skipping lunch and excludes Saturday-closed venues (F8)', () => {
    const fourSlotCatalog: RewardsCatalog = {
      catalog_mode: 'sample_demo',
      cities: {
        york: {
          display_name: 'York',
          area_label: 'Shambles, York',
          center_lat: 53.9591,
          center_lng: -1.0815,
          default_for_personas: ['chloe'],
        },
      },
      merchants: [
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-morning-cafe',
          city: 'york',
          category: 'food_and_drink',
          itinerary_slot: 'morning',
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-late-closed',
          city: 'york',
          category: 'florists',
          itinerary_slot: 'late_morning',
          fallback_hours_by_day: { weekday: '09:00-17:00', saturday: 'Closed', sunday: 'Closed' },
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-late-open',
          city: 'york',
          category: 'shops',
          itinerary_slot: 'late_morning',
        },
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-lunch-bistro',
          city: 'york',
          category: 'food_and_drink',
          itinerary_slot: 'lunch',
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-afternoon-gallery',
          city: 'york',
          category: 'activities',
          itinerary_slot: 'afternoon',
        },
      ],
    }

    const stops = buildManualItinerary('york', fourSlotCatalog)
    expect(stops.map((s) => s.itinerary_slot)).toEqual([
      'morning',
      'late_morning',
      'lunch',
      'afternoon',
    ])
    expect(stops.map((s) => s.id)).not.toContain('york-late-closed')
    expect(stops.map((s) => s.id)).toContain('york-lunch-bistro')

    // Final Sweep F4: Competing Saturday-open stops in the same slot preserve catalogue order
    // (NOT alphabetical or category tie-breaking), matching assist_rewards._select_itinerary_stops 1:1.
    const competingSlotCatalog: RewardsCatalog = {
      catalog_mode: 'partner_pilot',
      cities: {
        york: fourSlotCatalog.cities.york!,
      },
      merchants: [
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-morn',
          name: 'Morning Cup',
          city: 'york',
          category: 'food_and_drink',
          itinerary_slot: 'morning',
        },
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-late-zeta',
          name: 'Zeta Bakery',
          city: 'york',
          category: 'food_and_drink',
          itinerary_slot: 'late_morning',
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-late-alpha',
          name: 'Alpha Books',
          city: 'york',
          category: 'shops',
          itinerary_slot: 'late_morning',
        },
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-lunch',
          name: 'Midday Plate',
          city: 'york',
          category: 'food_and_drink',
          itinerary_slot: 'lunch',
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-afternoon',
          name: 'Evening Cinema',
          city: 'york',
          category: 'activities',
          itinerary_slot: 'afternoon',
        },
      ],
    }
    expect(buildManualItinerary('york', competingSlotCatalog).map((s) => s.id)).toEqual([
      'york-morn',
      'york-late-zeta',
      'york-lunch',
      'york-afternoon',
    ])

    // F4: All-closed Saturday city returns empty list (never reintroduces closed venues)
    const allClosedCatalog: RewardsCatalog = {
      catalog_mode: 'partner_pilot',
      cities: {
        closedtown: {
          display_name: 'Closedtown',
          area_label: 'High Street, Closedtown',
          center_lat: 52.0,
          center_lng: -1.0,
          default_for_personas: ['chloe'],
        },
      },
      merchants: [
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'closed-1',
          city: 'closedtown',
          fallback_hours_by_day: { weekday: '09:00-17:00', saturday: 'Closed', sunday: 'Closed' },
        },
      ],
    }
    expect(buildManualItinerary('closedtown', allClosedCatalog)).toEqual([])
  })

  it('preserves day-specific unverified hours (F6) and labels place vs directions Google Maps links accurately (F12)', () => {
    const venue = PILOT_CATALOG.merchants[0]!
    // Manual fallback labels day explicitly
    expect(resolveDisplayedHours(venue, undefined, 'nearby')).toBe(
      'Typical Mon–Fri hours: 08:00-17:00',
    )
    expect(resolveDisplayedHours(venue, undefined, 'itinerary')).toBe(
      'Typical Saturday hours: 09:00-17:00',
    )
    // Live unverified Sunday hours must NOT be overwritten with weekday/Saturday fallback
    expect(
      resolveDisplayedHours(
        venue,
        {
          distance_meters: 200,
          duration_minutes: 3,
          distance_status: 'live',
          hours_text: 'Sunday 09:30-16:00',
          hours_status: 'unverified',
          maps_uri: 'https://maps.google.com/?cid=101',
        },
        'itinerary',
      ),
    ).toBe('Typical hours (unconfirmed): Sunday 09:30-16:00')

    // Place URL -> "Open in Google Maps"; /maps/dir URL or fallback -> "Directions"
    expect(
      resolveMerchantMapsLink(
        venue,
        {
          distance_meters: 200,
          duration_minutes: 3,
          distance_status: 'live',
          hours_text: 'Open today',
          hours_status: 'verified',
          maps_uri: 'https://maps.google.com/?cid=101',
        },
        'WALK',
      ),
    ).toEqual({
      href: 'https://maps.google.com/?cid=101',
      label: 'Open in Google Maps',
    })
    expect(
      resolveMerchantMapsLink(
        venue,
        {
          distance_meters: 200,
          duration_minutes: 3,
          distance_status: 'live',
          hours_text: 'Open today',
          hours_status: 'verified',
          maps_uri: 'https://www.google.com/maps/dir/?api=1&destination=55.94,-3.19&travelmode=walking',
        },
        'WALK',
      ).label,
    ).toBe('Directions')
    expect(resolveMerchantMapsLink(venue, undefined, 'WALK').label).toBe('Directions')
  })
})
