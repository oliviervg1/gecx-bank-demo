import { describe, it, expect } from 'vitest'
import {
  REWARDS_CATALOG,
  buildGoogleMapsDirectionsUrl,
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
  getOpenMerchantsForCity,
  getTodayRewardsDayKey,
  merchantSavingPence,
  quantizeCoord3dp,
  resolveDisplayedHours,
  resolveMerchantMapsLink,
  type CatalogueSummaryMerchant,
  type MerchantOfferFields,
  type RewardsCatalog,
  type RewardsCatalogMode,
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

const SAVING_AND_BADGE_CASES: Array<{
  id: string
  merchant: MerchantOfferFields
  expected_saving_pence: number
  expected_badge: string
}> = [
  {
    id: 'percentage_off_whole_penny',
    merchant: {
      reward_type: 'percentage_off',
      discount_pct: 15,
      typical_spend_pence: 2400,
      offer_title: 'design books and prints',
    },
    expected_saving_pence: 360,
    expected_badge: '15% off',
  },
  {
    id: 'percentage_off_half_penny_rounds_up',
    merchant: {
      reward_type: 'percentage_off',
      discount_pct: 15,
      typical_spend_pence: 1350,
      offer_title: 'hand-tied flowers',
    },
    expected_saving_pence: 203,
    expected_badge: '15% off',
  },
  {
    id: 'percentage_off_omitted_type_defaults',
    merchant: {
      discount_pct: 10,
      typical_spend_pence: 1275,
      offer_title: 'deli items',
    },
    expected_saving_pence: 128,
    expected_badge: '10% off',
  },
  {
    id: 'cashback_half_penny_rounds_up',
    merchant: {
      reward_type: 'cashback',
      discount_pct: 15,
      typical_spend_pence: 2150,
      offer_title: 'reformer pilates sessions',
    },
    expected_saving_pence: 323,
    expected_badge: '15% cashback',
  },
  {
    id: 'fixed_off_with_min_spend',
    merchant: {
      reward_type: 'fixed_off',
      discount_pence: 500,
      min_spend_pence: 2500,
      typical_spend_pence: 2800,
      offer_title: 'sharing boards and lunch',
    },
    expected_saving_pence: 500,
    expected_badge: '£5 off £25+',
  },
  {
    id: 'fixed_off_without_min_spend',
    merchant: {
      reward_type: 'fixed_off',
      discount_pence: 350,
      typical_spend_pence: 1800,
      offer_title: 'street food stalls',
    },
    expected_saving_pence: 350,
    expected_badge: '£3.50 off',
  },
  {
    id: 'free_perk_saving_and_badge',
    merchant: {
      reward_type: 'free_perk',
      reward_badge: 'Free doughnut',
      estimated_saving_pence: 420,
      typical_spend_pence: 1200,
      offer_title: 'with any speciality coffee',
    },
    expected_saving_pence: 420,
    expected_badge: 'Free doughnut',
  },
  {
    id: 'two_for_one_saving_and_badge',
    merchant: {
      reward_type: 'two_for_one',
      estimated_saving_pence: 1200,
      typical_spend_pence: 2400,
      offer_title: 'independent cinema tickets',
    },
    expected_saving_pence: 1200,
    expected_badge: '2-for-1',
  },
]

const CATALOGUE_SUMMARY_CASES: Array<{
  id: string
  catalog_mode: RewardsCatalogMode
  merchants: CatalogueSummaryMerchant[]
  expected_header: string
}> = [
  {
    id: 'only_percentage_single_demo',
    catalog_mode: 'sample_demo',
    merchants: [{ reward_type: 'percentage_off', discount_pct: 10 }],
    expected_header: '10% local rewards',
  },
  {
    id: 'only_percentage_range_pilot',
    catalog_mode: 'partner_pilot',
    merchants: [
      { reward_type: 'percentage_off', discount_pct: 15 },
      { reward_type: 'percentage_off', discount_pct: 20 },
    ],
    expected_header: '15%–20% partner offers',
  },
  {
    id: 'only_cashback_single_pilot',
    catalog_mode: 'partner_pilot',
    merchants: [{ reward_type: 'cashback', discount_pct: 15 }],
    expected_header: '15% cashback offers',
  },
  {
    id: 'only_cashback_range_demo',
    catalog_mode: 'sample_demo',
    merchants: [
      { reward_type: 'cashback', discount_pct: 10 },
      { reward_type: 'cashback', discount_pct: 15 },
    ],
    expected_header: '10%–15% cashback rewards',
  },
  {
    id: 'mixed_discount_and_perks_no_cashback',
    catalog_mode: 'sample_demo',
    merchants: [
      { reward_type: 'percentage_off', discount_pct: 15 },
      { reward_type: 'fixed_off', discount_pence: 500 },
    ],
    expected_header: 'Up to 15% off & local perks',
  },
  {
    id: 'mixed_discount_cashback_and_perks_keeps_discount_cap_separate',
    catalog_mode: 'sample_demo',
    merchants: [
      { reward_type: 'percentage_off', discount_pct: 15 },
      { reward_type: 'cashback', discount_pct: 25 },
      { reward_type: 'free_perk', reward_badge: 'Free pastry' },
    ],
    expected_header: 'Up to 15% off, cashback & perks',
  },
  {
    id: 'cashback_and_perks_without_discount',
    catalog_mode: 'partner_pilot',
    merchants: [
      { reward_type: 'cashback', discount_pct: 15 },
      { reward_type: 'two_for_one', estimated_saving_pence: 1200 },
    ],
    expected_header: 'Up to 15% cashback & local perks',
  },
  {
    id: 'non_percentage_only_demo',
    catalog_mode: 'sample_demo',
    merchants: [
      { reward_type: 'fixed_off', discount_pence: 400 },
      { reward_type: 'free_perk', reward_badge: 'Free coffee' },
    ],
    expected_header: 'Local rewards & perks',
  },
  {
    id: 'non_percentage_only_pilot',
    catalog_mode: 'partner_pilot',
    merchants: [
      { reward_type: 'fixed_off', discount_pence: 400 },
      { reward_type: 'two_for_one', estimated_saving_pence: 1000 },
    ],
    expected_header: 'Local partner perks & savings',
  },
]

const COORD_3DP_VECTORS = [
  { id: 'positive_even_half_tie', raw: 53.4805, expected_float: 53.481, expected_str: '53.481' },
  { id: 'positive_odd_half_tie', raw: 53.4815, expected_float: 53.482, expected_str: '53.482' },
  { id: 'negative_odd_half_tie', raw: -2.0035, expected_float: -2.004, expected_str: '-2.004' },
  { id: 'negative_even_half_tie', raw: -2.0025, expected_float: -2.003, expected_str: '-2.003' },
  { id: 'raw_below_half_no_double_round', raw: 53.48049, expected_float: 53.48, expected_str: '53.480' },
  { id: 'negative_near_zero_no_minus_zero', raw: -0.0004, expected_float: 0.0, expected_str: '0.000' },
  { id: 'negative_half_near_zero', raw: -0.0005, expected_float: -0.001, expected_str: '-0.001' },
]

describe('rewardsCatalog helpers', () => {
  it.each(SAVING_AND_BADGE_CASES)('computes saving & badge for $id', (row) => {
    expect(merchantSavingPence(row.merchant)).toBe(row.expected_saving_pence)
    expect(formatOfferBadge(row.merchant)).toBe(row.expected_badge)
  })

  it.each(CATALOGUE_SUMMARY_CASES)('computes separated catalogue summary for $id', (row) => {
    expect(formatOfferSummary({ catalog_mode: row.catalog_mode }, row.merchants)).toBe(
      row.expected_header,
    )
  })

  it.each(COORD_3DP_VECTORS)('quantizes 3dp half-up coord $id ($raw -> $expected_str)', (row) => {
    const qVal = quantizeCoord3dp(row.raw)
    expect(qVal).toBe(row.expected_float)
    expect(Object.is(qVal, -0)).toBe(false)
    expect(formatCoord3dp(row.raw)).toBe(row.expected_str)
  })

  it('loads the active catalog and computes exact integer-pence savings and summary headers', () => {
    if (REWARDS_CATALOG.catalog_mode === 'sample_demo') {
      expect(REWARDS_CATALOG.merchants.length).toBeGreaterThanOrEqual(64)
    } else {
      expect(REWARDS_CATALOG.merchants.length).toBeGreaterThanOrEqual(1)
    }

    expect(formatOfferSummary(PILOT_CATALOG)).toBe('5%–15% partner offers')
    expect(formatOfferSummary(PILOT_CATALOG, [PILOT_CATALOG.merchants[0]!])).toBe(
      '5% partner offers',
    )
    // Half-up integer pence: halfUp(1150 * 5, 100) = 58; halfUp(2133 * 15, 100) = 320 -> 378p
    expect(estimateCombinedSavingsPence(PILOT_CATALOG.merchants)).toBe(378)

    const activeSummary = formatOfferSummary(REWARDS_CATALOG)
    expect(activeSummary.toLowerCase()).not.toContain('illustrative')
    expect(activeSummary.length).toBeGreaterThan(5)
  })

  it('resolves persona default cities, city available categories, multi-category filtering, and display formatting', () => {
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

  it('orders open merchants by itinerary_slot and excludes closed venues for the requested day', () => {
    const yorkCatalog: RewardsCatalog = {
      catalog_mode: 'partner_pilot',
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
          ...PILOT_CATALOG.merchants[1]!,
          id: 'york-afternoon',
          city: 'york',
          category: 'activities',
          itinerary_slot: 'afternoon',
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
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-lunch',
          city: 'york',
          category: 'dining',
          itinerary_slot: 'lunch',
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
          id: 'york-morning-a',
          city: 'york',
          category: 'coffee_and_bakery',
          itinerary_slot: 'morning',
        },
        {
          ...PILOT_CATALOG.merchants[0]!,
          id: 'york-morning-b',
          city: 'york',
          category: 'coffee_and_bakery',
          itinerary_slot: 'morning',
        },
      ],
    }

    const saturdayOpen = getOpenMerchantsForCity('york', [], yorkCatalog, 'saturday')
    expect(saturdayOpen.map((m) => m.id)).toEqual([
      'york-morning-a',
      'york-morning-b',
      'york-late-open',
      'york-lunch',
      'york-afternoon',
    ])
    expect(getOpenMerchantsForCity('york', ['shops'], yorkCatalog, 'saturday').map((m) => m.id)).toEqual([
      'york-late-open',
    ])

    // All-closed day returns empty array
    const allClosed: RewardsMerchant[] = yorkCatalog.merchants.map((m) => ({
      ...m,
      fallback_hours_by_day: { weekday: '09:00-17:00', saturday: 'Closed', sunday: 'Closed' },
    }))
    expect(
      getOpenMerchantsForCity('york', [], { ...yorkCatalog, merchants: allClosed }, 'sunday'),
    ).toEqual([])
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
    expect(getTodayRewardsDayKey(new Date('2026-12-21T12:00:00Z'))).toBe('weekday')
    expect(getTodayRewardsDayKey(new Date('2026-12-26T12:00:00Z'))).toBe('saturday')
    expect(getTodayRewardsDayKey(new Date('2026-12-27T12:00:00Z'))).toBe('sunday')
    expect(getTodayRewardsDayKey(new Date('2026-06-26T23:30:00Z'))).toBe('saturday')
    expect(getTodayRewardsDayKey(new Date('2026-06-28T23:30:00Z'))).toBe('weekday')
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
