import { describe, it, expect } from 'vitest'
import {
  REWARDS_CATALOG,
  buildGoogleMapsDirectionsUrl,
  buildManualItinerary,
  buildManualItineraryPlan,
  decodeGooglePolyline,
  estimateCombinedSavingsPence,
  findCitySlug,
  formatCoord3dp,
  formatOfferBadge,
  formatOfferSummary,
  formatTravelDuration,
  formatUkDistance,
  getAvailableCategoriesForCity,
  getDefaultCitySlugForPersona,
  getMerchantsForCity,
  getTodayRewardsDayKey,
  quantizeCoord3dp,
  resolveDisplayedHours,
  resolveMerchantMapsLink,
  selectItineraryPlan,
  validateRewardsMerchantVariant,
  type RewardsCatalog,
  type RewardsMerchant,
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
      category: 'coffee_and_bakery',
      offer_title: 'coffee and pastries',
      reward_type: 'percentage_off',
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
      reward_type: 'percentage_off',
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
  it('validates all 5 disjoint reward variants, rejects invalid field combinations, and formats badges/details', () => {
    for (const m of REWARDS_CATALOG.merchants) {
      expect(validateRewardsMerchantVariant(m), `merchant ${m.id}`).toBeNull()
    }
    if (REWARDS_CATALOG.catalog_mode === 'sample_demo') {
      expect(REWARDS_CATALOG.merchants.length).toBeGreaterThanOrEqual(64)
    } else {
      expect(REWARDS_CATALOG.merchants.length).toBeGreaterThanOrEqual(1)
    }

    const fixedMerchant: RewardsMerchant = {
      ...PILOT_CATALOG.merchants[0]!,
      id: 'fixed-1',
      reward_type: 'fixed_off',
      discount_pct: undefined,
      discount_pence: 500,
      min_spend_pence: 2500,
      typical_spend_pence: 3000,
      offer_title: 'sharing boards',
    }
    expect(validateRewardsMerchantVariant(fixedMerchant)).toBeNull()
    expect(formatOfferBadge(fixedMerchant)).toBe('£5 off £25+')

    const perkMerchant: RewardsMerchant = {
      ...PILOT_CATALOG.merchants[0]!,
      id: 'perk-1',
      reward_type: 'free_perk',
      discount_pct: undefined,
      reward_badge: 'Free doughnut',
      estimated_saving_pence: 380,
      typical_spend_pence: 1200,
      offer_title: 'with any speciality coffee',
    }
    expect(validateRewardsMerchantVariant(perkMerchant)).toBeNull()
    expect(formatOfferBadge(perkMerchant)).toBe('Free doughnut')

    const twoForOneMerchant: RewardsMerchant = {
      ...PILOT_CATALOG.merchants[0]!,
      id: 'tfo-1',
      reward_type: 'two_for_one',
      discount_pct: undefined,
      estimated_saving_pence: 1200,
      typical_spend_pence: 2400,
      offer_title: 'independent cinema tickets',
    }
    expect(validateRewardsMerchantVariant(twoForOneMerchant)).toBeNull()
    expect(formatOfferBadge(twoForOneMerchant)).toBe('2-for-1')

    // Disjoint / cross-field violations fail loudly
    expect(
      validateRewardsMerchantVariant({
        ...fixedMerchant,
        discount_pct: 10,
      }),
    ).toMatch(/forbids/)
    expect(
      validateRewardsMerchantVariant({
        ...fixedMerchant,
        min_spend_pence: 5000,
      }),
    ).toMatch(/min_spend_pence cannot exceed/)
    expect(
      validateRewardsMerchantVariant({
        ...perkMerchant,
        estimated_saving_pence: 5000,
      }),
    ).toMatch(/estimated_saving_pence/)
    expect(
      validateRewardsMerchantVariant({
        ...twoForOneMerchant,
        reward_badge: 'Extra badge',
      }),
    ).toMatch(/forbids/)
  })

  it('computes dynamic separated discount vs cashback offer summaries and exact integer-pence savings', () => {
    expect(formatOfferSummary(PILOT_CATALOG)).toBe('5%–15% partner offers')
    expect(formatOfferSummary(PILOT_CATALOG, [PILOT_CATALOG.merchants[0]!])).toBe(
      '5% partner offers',
    )

    // Cashback-only pilot never mislabels cashback as "% off"
    const cashbackOnly = [{ reward_type: 'cashback' as const, discount_pct: 15 }]
    expect(formatOfferSummary(PILOT_CATALOG, cashbackOnly)).toBe('15% cashback offers')

    // Mixed discount (15%) + higher cashback (25%) keeps discount cap strictly at 15%
    const mixed = [
      { reward_type: 'percentage_off' as const, discount_pct: 15 },
      { reward_type: 'cashback' as const, discount_pct: 25 },
      { reward_type: 'free_perk' as const, reward_badge: 'Free pastry' },
    ]
    expect(formatOfferSummary(PILOT_CATALOG, mixed)).toBe('Up to 15% off, cashback & perks')

    // Half-up integer pence: halfUp(1150 * 5, 100) = 58; halfUp(2133 * 15, 100) = 320 -> 378p
    expect(estimateCombinedSavingsPence(PILOT_CATALOG.merchants)).toBe(378)

    const activeSummary = formatOfferSummary(REWARDS_CATALOG)
    expect(activeSummary.toLowerCase()).not.toContain('illustrative')
    expect(activeSummary.length).toBeGreaterThan(5)
  })

  it('resolves persona default cities, city available categories, multi-category filtering, and 3dp half-up coords', () => {
    expect(getDefaultCitySlugForPersona('chloe', PILOT_CATALOG)).toBe('edinburgh')
    expect(findCitySlug('Edinburgh', PILOT_CATALOG)).toBe('edinburgh')
    expect(findCitySlug('Unknown City', PILOT_CATALOG)).toBe('')
    expect(getAvailableCategoriesForCity('edinburgh', PILOT_CATALOG)).toEqual([
      'coffee_and_bakery',
      'shops',
    ])
    expect(getMerchantsForCity('edinburgh', ['shops'], PILOT_CATALOG)).toHaveLength(1)
    expect(
      getMerchantsForCity('edinburgh', ['coffee_and_bakery', 'shops'], PILOT_CATALOG),
    ).toHaveLength(2)

    const itinerary = buildManualItinerary('edinburgh', [], PILOT_CATALOG)
    expect(itinerary.map((m) => m.id)).toEqual(['edinburgh-coffee', 'edinburgh-books'])
    expect(buildManualItinerary('edinburgh', ['shops'], PILOT_CATALOG).map((m) => m.id)).toEqual([
      'edinburgh-books',
    ])

    expect(formatCoord3dp(53.4805)).toBe('53.481')
    expect(quantizeCoord3dp(-2.0035)).toBe(-2.004)
    expect(Object.is(quantizeCoord3dp(-0.0004), -0)).toBe(false)
    expect(formatCoord3dp(-0.0004)).toBe('0.000')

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

  it('maps Europe/London dates to weekday, saturday, and sunday day keys cleanly including BST midnight boundaries', () => {
    // 2026-12-21 is Monday, 2026-12-26 is Saturday, 2026-12-27 is Sunday in Europe/London (GMT)
    expect(getTodayRewardsDayKey(new Date('2026-12-21T12:00:00Z'))).toBe('weekday')
    expect(getTodayRewardsDayKey(new Date('2026-12-26T12:00:00Z'))).toBe('saturday')
    expect(getTodayRewardsDayKey(new Date('2026-12-27T12:00:00Z'))).toBe('sunday')
    // Summer BST (UTC+1): Friday 23:30 UTC -> Saturday 00:30 London; Sunday 23:30 UTC -> Monday 00:30 London
    expect(getTodayRewardsDayKey(new Date('2026-06-26T23:30:00Z'))).toBe('saturday')
    expect(getTodayRewardsDayKey(new Date('2026-06-28T23:30:00Z'))).toBe('weekday')
  })

  it('builds 4-slot manual itineraries without skipping lunch and excludes closed venues for the requested day', () => {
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
          category: 'coffee_and_bakery',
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
          category: 'dining',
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

    // Explicitly testing Saturday excludes the Saturday-closed florist while keeping lunch
    const stops = buildManualItinerary('york', [], fourSlotCatalog, 'saturday')
    expect(stops.map((s) => s.itinerary_slot)).toEqual([
      'morning',
      'late_morning',
      'lunch',
      'afternoon',
    ])
    expect(stops.map((s) => s.id)).not.toContain('york-late-closed')
    expect(stops.map((s) => s.id)).toContain('york-lunch-bistro')

    // Competing open stops: avoids stacking back-to-back food (picks Alpha Books over Zeta Bakery)
    // and breaks exact equal-distance same-category ties deterministically by catalogue order.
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
          category: 'coffee_and_bakery',
          itinerary_slot: 'morning',
        },
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-late-zeta',
          name: 'Zeta Bakery',
          city: 'york',
          category: 'coffee_and_bakery',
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
          category: 'dining',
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
    expect(buildManualItinerary('york', [], competingSlotCatalog).map((s) => s.id)).toEqual([
      'york-morn',
      'york-late-alpha',
      'york-lunch',
      'york-afternoon',
    ])

    const equalCategoryTieCatalog: RewardsCatalog = {
      ...competingSlotCatalog,
      merchants: competingSlotCatalog.merchants.map((m) =>
        m.id === 'york-late-zeta'
          ? {
              ...m,
              category: 'shops' as const,
              lat: PILOT_CATALOG.merchants[1]!.lat,
              lng: PILOT_CATALOG.merchants[1]!.lng,
            }
          : m,
      ),
    }
    expect(buildManualItinerary('york', [], equalCategoryTieCatalog).map((s) => s.id)).toEqual([
      'york-morn',
      'york-late-zeta',
      'york-lunch',
      'york-afternoon',
    ])

    if (REWARDS_CATALOG.catalog_mode === 'sample_demo') {
      // Real Manchester weekday 'All' itinerary never stacks back-to-back food or schedules post-lunch wellness.
      const mcrPlan = buildManualItineraryPlan('manchester', [], REWARDS_CATALOG)
      expect(mcrPlan).toHaveLength(4)
      const foodCats = new Set(['coffee_and_bakery', 'dining', 'food_markets'])
      for (let i = 0; i < mcrPlan.length - 1; i++) {
        expect(
          foodCats.has(mcrPlan[i]!.merchant.category) &&
            foodCats.has(mcrPlan[i + 1]!.merchant.category),
        ).toBe(false)
      }
      const lunchIdx = mcrPlan.findIndex((p) => p.merchant.category === 'dining')
      if (lunchIdx >= 0) {
        expect(mcrPlan.slice(lunchIdx + 1).some((p) => p.merchant.category === 'wellness')).toBe(
          false,
        )
      }

      // Dining-only manual itinerary caps at 2 stops labelled Lunch and Dinner.
      const londonDiningPlan = buildManualItineraryPlan('london', ['dining'], REWARDS_CATALOG)
      expect(londonDiningPlan.map((p) => p.role)).toEqual(['lunch', 'dinner'])
    }

    // All-closed Saturday city returns empty list (never reintroduces closed venues)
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
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'closed-2',
          city: 'closedtown',
          fallback_hours_by_day: { weekday: '09:00-17:00', saturday: 'Closed', sunday: 'Closed' },
        },
        {
          ...PILOT_CATALOG.merchants[1]!,
          id: 'closed-3',
          city: 'closedtown',
          fallback_hours_by_day: { weekday: '09:00-17:00', saturday: 'Closed', sunday: 'Closed' },
        },
      ],
    }
    expect(buildManualItinerary('closedtown', [], allClosedCatalog, 'saturday')).toEqual([])
    expect(buildManualItinerary('closedtown', [], allClosedCatalog, 'weekday')).toHaveLength(3)
    expect(
      selectItineraryPlan(
        'closedtown',
        [],
        'saturday',
        [],
        allClosedCatalog.merchants,
        true,
        null,
        null,
        [],
        2,
      ),
    ).toHaveLength(2)
  })

  it('preserves day-specific unverified hours and labels place vs directions Google Maps links accurately', () => {
    const venue = PILOT_CATALOG.merchants[0]!
    expect(resolveDisplayedHours(venue, undefined, 'weekday')).toBe(
      'Typical Mon–Fri hours: 08:00-17:00',
    )
    expect(resolveDisplayedHours(venue, undefined, 'saturday')).toBe(
      'Typical Saturday hours: 09:00-17:00',
    )
    expect(resolveDisplayedHours(venue, undefined, 'sunday')).toBe(
      'Typical Sunday hours: 09:30-16:00',
    )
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
        'sunday',
      ),
    ).toBe('Typical hours (unconfirmed): Sunday 09:30-16:00')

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
          maps_uri:
            'https://www.google.com/maps/dir/?api=1&destination=55.94,-3.19&travelmode=walking',
        },
        'WALK',
      ).label,
    ).toBe('Directions')
    expect(resolveMerchantMapsLink(venue, undefined, 'WALK').label).toBe('Directions')
  })
})
