// Typed loader and pure helpers over shared/rewards_merchants.json.
// Supports 7 canonical categories and 5 strictly disjoint reward variants with
// exact cross-language parity against assist_rewards and parity_vectors.json.

import rawRewardsCatalog from '../../../shared/rewards_merchants.json'
import {
  isAllowedMapsLinkUrl,
  type PersonaId,
  type RewardsCanonicalCategoryId,
  type RewardsCategoryId,
  type RewardsItemState,
  type RewardsItineraryRole,
  type RewardsTravelMode,
} from '../agent/protocol'
import { formatPence } from '../util/currency'
import { halfUp } from '../util/savingsMath'

export type { RewardsItineraryRole }
export type RewardsCatalogMode = 'sample_demo' | 'partner_pilot'
export type RewardsItinerarySlot = 'morning' | 'late_morning' | 'lunch' | 'afternoon'
export interface PlannedItineraryStop {
  merchant: RewardsMerchant
  role: RewardsItineraryRole
}
export type RewardsRewardType =
  | 'percentage_off'
  | 'cashback'
  | 'fixed_off'
  | 'free_perk'
  | 'two_for_one'
export type RewardsDayKey = 'weekday' | 'saturday' | 'sunday'

export interface RewardsCityMeta {
  display_name: string
  area_label: string
  center_lat: number
  center_lng: number
  default_for_personas: PersonaId[]
}

export interface RewardsMerchant {
  id: string
  name: string
  city: string
  neighbourhood: string
  address: string
  postcode: string
  lat: number
  lng: number
  place_id?: string
  category: RewardsCanonicalCategoryId
  offer_title: string
  reward_type?: RewardsRewardType
  discount_pct?: number
  discount_pence?: number
  min_spend_pence?: number
  reward_badge?: string
  estimated_saving_pence?: number
  typical_spend_pence: number
  fallback_hours_by_day: {
    weekday: string
    saturday: string
    sunday: string
  }
  indoor: boolean
  short_blurb: string
  itinerary_slot: RewardsItinerarySlot
}

export interface RewardsCatalog {
  catalog_mode: RewardsCatalogMode
  cities: Record<string, RewardsCityMeta>
  merchants: RewardsMerchant[]
}

export const REWARDS_CATALOG: RewardsCatalog = rawRewardsCatalog as RewardsCatalog

export const REWARDS_CANONICAL_CATEGORIES: readonly RewardsCanonicalCategoryId[] = [
  'coffee_and_bakery',
  'dining',
  'food_markets',
  'shops',
  'florists',
  'wellness',
  'activities',
]

export const REWARDS_CATEGORY_OPTIONS: ReadonlyArray<{
  id: RewardsCanonicalCategoryId
  label: string
}> = [
  { id: 'coffee_and_bakery', label: 'Cafes & Bakeries' },
  { id: 'dining', label: 'Restaurants & Pubs' },
  { id: 'food_markets', label: 'Delis & Grocers' },
  { id: 'shops', label: 'Independent Shops' },
  { id: 'florists', label: 'Florists & Plants' },
  { id: 'wellness', label: 'Wellness & Fitness' },
  { id: 'activities', label: 'Arts & Activities' },
]

export const ITINERARY_SLOT_LABELS: Record<RewardsItineraryRole, string> = {
  morning: 'Morning',
  late_morning: 'Late morning',
  lunch: 'Lunch',
  afternoon: 'Afternoon',
  dinner: 'Dinner',
}

const MAX_ITINERARY_STOPS = 4
const MAX_SLOT_CANDIDATES = 6
const MAX_WALKABLE_METERS = 2600

const ITINERARY_ROLES_IN_ORDER: readonly RewardsItineraryRole[] = [
  'morning',
  'late_morning',
  'lunch',
  'afternoon',
  'dinner',
]

const VALID_ITINERARY_ROLE_SET = new Set<string>(ITINERARY_ROLES_IN_ORDER)

const ROLE_ORDER: Record<RewardsItineraryRole, number> = {
  morning: 0,
  late_morning: 1,
  lunch: 2,
  afternoon: 3,
  dinner: 4,
}

const FOOD_CATEGORIES = new Set<string>(['coffee_and_bakery', 'dining', 'food_markets'])
const NON_FOOD_CATEGORIES = new Set<string>(['shops', 'florists', 'wellness', 'activities'])
const HEAVY_FOOD_CATEGORIES = new Set<string>(['dining', 'food_markets'])

const VALID_CANONICAL_SET = new Set<string>(REWARDS_CANONICAL_CATEGORIES)
const UNSAFE_TEXT_RE = /[<>]|\p{Cc}/u

export function getRewardsCategoryLabel(category: RewardsCategoryId): string {
  if (category === 'all') return 'All'
  if (category === 'food_and_drink') return 'Food & Drink'
  return REWARDS_CATEGORY_OPTIONS.find((c) => c.id === category)?.label ?? 'Local'
}

export function getRewardsCityList(
  catalog: RewardsCatalog = REWARDS_CATALOG,
): Array<{ slug: string; meta: RewardsCityMeta }> {
  return Object.entries(catalog.cities).map(([slug, meta]) => ({ slug, meta }))
}

export function getDefaultCitySlugForPersona(
  persona: PersonaId,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): string {
  for (const [slug, meta] of Object.entries(catalog.cities)) {
    if (meta.default_for_personas.includes(persona)) {
      return slug
    }
  }
  return Object.keys(catalog.cities)[0] ?? ''
}

export function findCitySlug(
  cityInput: string | undefined,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): string {
  if (cityInput) {
    const lower = cityInput.trim().toLowerCase()
    if (lower in catalog.cities) return lower
    for (const [slug, meta] of Object.entries(catalog.cities)) {
      if (meta.display_name.toLowerCase() === lower) {
        return slug
      }
    }
  }
  return ''
}

export function resolveCitySlug(
  cityInput: string | undefined,
  fallbackPersona: PersonaId,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): string {
  return findCitySlug(cityInput, catalog) || getDefaultCitySlugForPersona(fallbackPersona, catalog)
}

export function getMerchantById(
  id: string,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant | undefined {
  return catalog.merchants.find((m) => m.id === id)
}

export function getAvailableCategoriesForCity(
  citySlug: string,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsCanonicalCategoryId[] {
  const present = new Set<RewardsCanonicalCategoryId>()
  for (const m of catalog.merchants) {
    if (m.city === citySlug && VALID_CANONICAL_SET.has(m.category)) {
      present.add(m.category)
    }
  }
  return REWARDS_CANONICAL_CATEGORIES.filter((cat) => present.has(cat))
}

export function getMerchantsForCity(
  citySlug: string,
  categories: readonly RewardsCanonicalCategoryId[] = [],
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant[] {
  const filterSet = new Set(categories)
  return catalog.merchants.filter(
    (m) => m.city === citySlug && (filterSet.size === 0 || filterSet.has(m.category)),
  )
}

export function joinNaturalList(items: readonly string[]): string {
  if (items.length === 0) return ''
  if (items.length === 1) return items[0]!
  if (items.length === 2) return `${items[0]!} and ${items[1]!}`
  return `${items.slice(0, -1).join(', ')}, and ${items[items.length - 1]!}`
}

function asFiniteCoord(val: unknown, low: number, high: number): number | null {
  if (typeof val !== 'number' || !Number.isFinite(val)) return null
  if (val >= low && val <= high) return val
  return null
}

function normalizeDayParts(rawRoles?: readonly string[]): RewardsItineraryRole[] {
  if (!Array.isArray(rawRoles) || rawRoles.length === 0) return []
  const found = new Set<string>()
  let afternoonCount = 0
  for (const item of rawRoles) {
    if (typeof item !== 'string') continue
    const norm = item.trim().toLowerCase()
    if (VALID_ITINERARY_ROLE_SET.has(norm)) {
      found.add(norm)
      if (norm === 'afternoon') afternoonCount += 1
    }
  }
  const distinct = ITINERARY_ROLES_IN_ORDER.filter((role) => found.has(role))
  if (distinct.length > MAX_ITINERARY_STOPS) {
    return ['morning', 'lunch', 'afternoon', 'dinner']
  }
  if (afternoonCount >= 2 && distinct.length < MAX_ITINERARY_STOPS) {
    const idx = distinct.indexOf('afternoon')
    return [...distinct.slice(0, idx + 1), 'afternoon', ...distinct.slice(idx + 1)]
  }
  return distinct
}

function parseHoursIntervals(hoursStr: string): Array<[number, number]> {
  const cleaned = (hoursStr || '').trim()
  if (!cleaned || cleaned.toLowerCase() === 'closed') return []
  const intervals: Array<[number, number]> = []
  for (const part of cleaned.split(',')) {
    const seg = part.trim()
    const dashIdx = seg.indexOf('-')
    if (dashIdx < 0) continue
    const startTok = seg.slice(0, dashIdx).trim()
    const endTok = seg.slice(dashIdx + 1).trim()
    const sColon = startTok.indexOf(':')
    const eColon = endTok.indexOf(':')
    if (sColon < 0 || eColon < 0) continue
    const shS = startTok.slice(0, sColon)
    const smS = startTok.slice(sColon + 1)
    const ehS = endTok.slice(0, eColon)
    const emS = endTok.slice(eColon + 1)
    if (
      !/^\d+$/.test(shS) ||
      !/^\d+$/.test(smS) ||
      !/^\d+$/.test(ehS) ||
      !/^\d+$/.test(emS)
    ) {
      continue
    }
    const sh = Number.parseInt(shS, 10)
    const sm = Number.parseInt(smS, 10)
    const eh = Number.parseInt(ehS, 10)
    const em = Number.parseInt(emS, 10)
    if (sh < 0 || sh > 24 || sm < 0 || sm > 59 || eh < 0 || eh > 24 || em < 0 || em > 59) {
      continue
    }
    if ((sh === 24 && sm !== 0) || (eh === 24 && em !== 0)) continue
    const startMin = sh * 60 + sm
    let endMin = eh * 60 + em
    if (endMin === startMin) continue
    if (endMin < startMin) endMin += 1440
    intervals.push([startMin, endMin])
  }
  return intervals
}

function isDinnerSuitable(merchant: RewardsMerchant, dayKey: RewardsDayKey): boolean {
  const intervals = parseHoursIntervals(merchant.fallback_hours_by_day?.[dayKey] ?? '')
  return intervals.some(([start, end]) => start >= 1020 || end >= 1170)
}

function dinnerServiceScore(merchant: RewardsMerchant, dayKey: RewardsDayKey): number {
  const intervals = parseHoursIntervals(merchant.fallback_hours_by_day?.[dayKey] ?? '')
  if (intervals.length >= 2 && intervals.some(([start]) => start >= 1020)) return 2
  if (intervals.some(([, end]) => end >= 1320)) return 1
  return 0
}

function isMorningSuitable(merchant: RewardsMerchant, dayKey: RewardsDayKey): boolean {
  const intervals = parseHoursIntervals(merchant.fallback_hours_by_day?.[dayKey] ?? '')
  return intervals.length > 0 && intervals[0]![0] <= 630
}

function pairDistanceMeters(lat1: number, lng1: number, lat2: number, lng2: number): number {
  return Math.floor(haversineMeters(lat1, lng1, lat2, lng2) + 0.5)
}

function merchantCoords(merchant: RewardsMerchant): [number, number] | null {
  const lat = asFiniteCoord(merchant.lat, -90, 90)
  const lng = asFiniteCoord(merchant.lng, -180, 180)
  if (lat === null || lng === null) return null
  return [lat, lng]
}

type RoleSpec = [RewardsItineraryRole, readonly string[]]

function preferredCatsForRole(
  role: RewardsItineraryRole,
  hasNonFood: boolean,
  hasFood: boolean,
  hasNonWorkoutNonFood: boolean,
  hasCafe: boolean,
  hasMealFood: boolean,
): readonly string[] {
  if (role === 'morning') {
    if (hasFood) return ['coffee_and_bakery', 'wellness']
    return ['wellness', 'shops', 'florists', 'activities']
  }
  if (role === 'late_morning') {
    if (hasNonFood) return ['shops', 'florists', 'wellness', 'activities']
    return ['food_markets', 'coffee_and_bakery', 'dining']
  }
  if (role === 'lunch') {
    if (hasMealFood) return ['dining', 'food_markets']
    if (hasFood) return ['coffee_and_bakery']
    return ['shops', 'florists', 'activities', 'wellness']
  }
  if (role === 'afternoon') {
    if (hasNonWorkoutNonFood) return ['activities', 'shops', 'florists']
    if (hasCafe && hasFood) return ['coffee_and_bakery']
    if (hasNonFood) return ['wellness']
    return ['food_markets', 'dining']
  }
  if (hasFood) return ['dining', 'food_markets']
  return ['activities', 'shops', 'florists', 'wellness']
}

function roleSpecsExplicit(
  cityOpen: readonly RewardsMerchant[],
  explicitDayParts: readonly RewardsItineraryRole[],
  dayKey: RewardsDayKey,
  availCats: ReadonlySet<string>,
  foodOpen: readonly RewardsMerchant[],
  nonFoodOpen: readonly RewardsMerchant[],
  nonWorkoutNonFood: readonly RewardsMerchant[],
  hasMealFood: boolean,
  targetStops: number = 0,
): RoleSpec[] {
  const hasFood = foodOpen.length > 0
  const hasNonFood = nonFoodOpen.length > 0
  const hasNonWorkout = nonWorkoutNonFood.length > 0
  const cafeOpen = cityOpen.filter((m) => m.category === 'coffee_and_bakery')
  const hasCafe = cafeOpen.length > 0
  const mealDinnerOpen = cityOpen.filter(
    (m) => HEAVY_FOOD_CATEGORIES.has(m.category) && isDinnerSuitable(m, dayKey),
  )

  const requestedMealPair =
    explicitDayParts.includes('lunch') && explicitDayParts.includes('dinner')
  let roles: RewardsItineraryRole[] = [...explicitDayParts]
  if (roles.includes('dinner') && mealDinnerOpen.length === 0) {
    roles = roles.filter((r) => r !== 'dinner')
  }
  if (roles.includes('lunch') && (!hasFood || (roles.includes('dinner') && foodOpen.length < 2))) {
    roles = roles.filter((r) => r !== 'lunch')
  }
  if (roles.length === 0) return []

  const effectiveCap =
    targetStops === 2 || targetStops === 3 || targetStops === 4
      ? Math.min(MAX_ITINERARY_STOPS, targetStops)
      : MAX_ITINERARY_STOPS
  const maxSlots = Math.min(cityOpen.length, effectiveCap)
  const hasCafeAfternoonFiller =
    hasCafe && availCats.has('dining') && (!roles.includes('morning') || cafeOpen.length >= 2)
  const hasAfternoonFiller = hasNonWorkout || hasCafeAfternoonFiller
  if (requestedMealPair) {
    const maxBetweenAfternoon =
      nonWorkoutNonFood.length >= 2 ? 2 : hasAfternoonFiller ? 1 : 0
    while (roles.filter((r) => r === 'afternoon').length > maxBetweenAfternoon) {
      roles.splice(roles.indexOf('afternoon'), 1)
    }
    if (!roles.includes('afternoon') && roles.length < maxSlots) {
      if (hasAfternoonFiller && roles.includes('lunch') && roles.includes('dinner')) {
        const lunchIdx = roles.indexOf('lunch')
        roles = [...roles.slice(0, lunchIdx + 1), 'afternoon', ...roles.slice(lunchIdx + 1)]
      } else if (
        availCats.has('wellness') &&
        !roles.includes('morning') &&
        (roles.includes('lunch') || roles.includes('dinner'))
      ) {
        roles = ['morning', ...roles]
      }
    }
    if (
      roles.includes('lunch') &&
      roles.includes('dinner') &&
      targetStops >= 4 &&
      roles.filter((r) => r === 'afternoon').length === 1 &&
      roles.length < maxSlots &&
      nonWorkoutNonFood.length >= 2
    ) {
      const aftIdx = roles.indexOf('afternoon')
      roles = [...roles.slice(0, aftIdx + 1), 'afternoon', ...roles.slice(aftIdx + 1)]
    }
  }
  const neededNonFoodForLateMorning =
    1 +
    (hasCafe ? 0 : 1) +
    (hasNonWorkout ? roles.filter((r) => r === 'afternoon').length : 0)
  if (
    explicitDayParts.includes('morning') &&
    roles.includes('morning') &&
    roles.includes('lunch') &&
    !roles.includes('late_morning') &&
    roles.length < maxSlots &&
    nonFoodOpen.length >= neededNonFoodForLateMorning
  ) {
    const mornIdx = roles.indexOf('morning')
    roles = [...roles.slice(0, mornIdx + 1), 'late_morning', ...roles.slice(mornIdx + 1)]
  }

  if (roles.length > maxSlots) {
    if (maxSlots === 2 && roles.includes('lunch') && roles.includes('dinner')) {
      roles = ['lunch', 'dinner']
    } else if (roles.includes('dinner') && maxSlots >= 2) {
      while (roles.length > maxSlots && roles.filter((r) => r === 'afternoon').length >= 2) {
        roles.splice(roles.indexOf('afternoon'), 1)
      }
      if (roles.length > maxSlots) {
        roles = [...roles.slice(0, maxSlots - 1), 'dinner']
      }
    } else {
      roles = roles.slice(0, maxSlots)
    }
  }
  return roles.map((role) => [
    role,
    preferredCatsForRole(role, hasNonFood, hasFood, hasNonWorkout, hasCafe, hasMealFood),
  ])
}

function roleSpecsFoodOnly(
  cityOpen: readonly RewardsMerchant[],
  availCats: ReadonlySet<string>,
  foodOpen: readonly RewardsMerchant[],
  diningOpen: readonly RewardsMerchant[],
  diningDinnerOpen: readonly RewardsMerchant[],
  hasCafe: boolean,
  hasMealFood: boolean,
  maxSlots: number = MAX_ITINERARY_STOPS,
): RoleSpec[] {
  let roles: RewardsItineraryRole[]
  if (availCats.size === 1 && availCats.has('dining')) {
    roles = diningOpen.length >= 2 && diningDinnerOpen.length > 0 ? ['lunch', 'dinner'] : ['lunch']
  } else if (availCats.size === 1) {
    const firstRole: RewardsItineraryRole = hasCafe ? 'morning' : 'late_morning'
    roles = foodOpen.length >= 2 ? [firstRole, 'afternoon'] : [firstRole]
  } else {
    roles = []
    if (hasCafe) {
      roles.push('morning')
    } else if (availCats.has('food_markets')) {
      roles.push('late_morning')
    }
    if (availCats.has('dining') || (availCats.has('food_markets') && !roles.includes('late_morning'))) {
      roles.push('lunch')
    }
    if (diningOpen.length >= 2 && diningDinnerOpen.length > 0 && roles.length < 3) {
      roles.push('dinner')
    }
    if (roles.length === 0) roles = ['lunch']
  }
  roles = roles.slice(0, Math.min(roles.length, cityOpen.length, maxSlots, 3))
  return roles.map((role) => [
    role,
    preferredCatsForRole(role, false, true, false, hasCafe, hasMealFood),
  ])
}

function roleSpecsNonFoodOnly(
  nonFoodOpen: readonly RewardsMerchant[],
  availCats: ReadonlySet<string>,
  hasNonWorkout: boolean,
  maxSlots: number = MAX_ITINERARY_STOPS,
): RoleSpec[] {
  const count = Math.min(maxSlots, nonFoodOpen.length)
  let roles: RewardsItineraryRole[]
  if (count === 1) {
    const rawSlot = nonFoodOpen[0]!.itinerary_slot
    roles =
      rawSlot === 'morning' || rawSlot === 'late_morning' || rawSlot === 'afternoon'
        ? [rawSlot]
        : ['afternoon']
  } else if (count === 2) {
    roles = availCats.has('wellness') ? ['morning', 'afternoon'] : ['late_morning', 'afternoon']
  } else if (count === 3) {
    roles = ['morning', 'late_morning', 'afternoon']
  } else {
    roles = ['morning', 'late_morning', 'afternoon', 'afternoon']
  }
  return roles.map((role) => [
    role,
    preferredCatsForRole(role, true, false, hasNonWorkout, false, false),
  ])
}

function roleSpecsMixed(
  availCats: ReadonlySet<string>,
  foodOpen: readonly RewardsMerchant[],
  nonFoodOpen: readonly RewardsMerchant[],
  diningDinnerOpen: readonly RewardsMerchant[],
  hasNonWorkout: boolean,
  hasCafe: boolean,
  hasMealFood: boolean,
): RoleSpec[] {
  if (!hasNonWorkout) {
    if (hasCafe && availCats.has('dining')) {
      return [
        ['morning', ['coffee_and_bakery']],
        ['late_morning', ['wellness']],
        ['lunch', ['dining']],
      ]
    }
    if (hasMealFood) {
      return [
        ['morning', ['wellness']],
        ['lunch', ['dining', 'food_markets']],
      ]
    }
    return [
      ['morning', ['wellness']],
      ['late_morning', ['coffee_and_bakery']],
    ]
  }

  if (nonFoodOpen.length >= 2 && foodOpen.length >= 2) {
    if (hasCafe || availCats.has('wellness')) {
      if (hasMealFood) {
        return [
          ['morning', ['coffee_and_bakery', 'wellness']],
          ['late_morning', ['shops', 'florists', 'wellness', 'activities']],
          ['lunch', ['dining', 'food_markets']],
          ['afternoon', ['activities', 'shops', 'florists']],
        ]
      }
      return [
        ['morning', ['coffee_and_bakery', 'wellness']],
        ['late_morning', ['shops', 'florists', 'wellness', 'activities']],
        ['afternoon', ['coffee_and_bakery']],
        ['afternoon', ['activities', 'shops', 'florists']],
      ]
    }
    if (diningDinnerOpen.length > 0) {
      return [
        ['late_morning', ['shops', 'florists', 'activities']],
        ['lunch', ['dining', 'food_markets']],
        ['afternoon', ['activities', 'shops', 'florists']],
        ['dinner', ['dining', 'food_markets']],
      ]
    }
    return [
      ['late_morning', ['shops', 'florists', 'activities']],
      ['lunch', ['dining', 'food_markets']],
      ['afternoon', ['activities', 'shops', 'florists']],
    ]
  }

  if (nonFoodOpen.length === 1 && foodOpen.length >= 2) {
    if (availCats.has('dining') && diningDinnerOpen.length > 0 && !hasCafe) {
      return [
        ['lunch', ['dining', 'food_markets']],
        ['afternoon', ['activities', 'shops', 'florists']],
        ['dinner', ['dining', 'food_markets']],
      ]
    }
    if (hasCafe && hasMealFood) {
      return [
        ['morning', ['coffee_and_bakery']],
        ['late_morning', ['shops', 'florists', 'activities']],
        ['lunch', ['dining', 'food_markets']],
      ]
    }
    if (hasCafe) {
      return [
        ['morning', ['coffee_and_bakery']],
        ['late_morning', ['shops', 'florists', 'activities']],
        ['afternoon', ['coffee_and_bakery']],
      ]
    }
    return [
      ['late_morning', ['shops', 'florists', 'activities']],
      ['lunch', ['dining', 'food_markets']],
    ]
  }

  if (foodOpen.length === 1 && nonFoodOpen.length >= 2) {
    if (foodOpen[0]!.category === 'coffee_and_bakery') {
      return [
        ['morning', ['coffee_and_bakery']],
        ['late_morning', ['shops', 'florists', 'wellness', 'activities']],
        ['afternoon', ['activities', 'shops', 'florists']],
      ]
    }
    return [
      ['late_morning', ['shops', 'florists', 'wellness', 'activities']],
      ['lunch', ['dining', 'food_markets']],
      ['afternoon', ['activities', 'shops', 'florists']],
    ]
  }

  if (foodOpen[0]!.category === 'coffee_and_bakery') {
    return [
      ['morning', ['coffee_and_bakery']],
      ['late_morning', ['shops', 'florists', 'wellness', 'activities']],
    ]
  }
  if (nonFoodOpen[0]!.category === 'activities' || nonFoodOpen[0]!.itinerary_slot === 'afternoon') {
    return [
      ['lunch', ['dining', 'food_markets']],
      ['afternoon', ['activities', 'shops', 'florists']],
    ]
  }
  return [
    ['late_morning', ['shops', 'florists', 'wellness']],
    ['lunch', ['dining', 'food_markets']],
  ]
}

function buildItineraryRoleSpecs(
  cityOpen: readonly RewardsMerchant[],
  explicitDayParts: readonly RewardsItineraryRole[],
  dayKey: RewardsDayKey,
  targetStops: number = 0,
): RoleSpec[] {
  if (cityOpen.length === 0) return []
  const effectiveCap =
    targetStops === 2 || targetStops === 3 || targetStops === 4
      ? Math.min(MAX_ITINERARY_STOPS, targetStops)
      : MAX_ITINERARY_STOPS
  const maxSlots = Math.min(cityOpen.length, effectiveCap)
  const availCats = new Set<string>(cityOpen.map((m) => m.category))
  const foodOpen = cityOpen.filter((m) => FOOD_CATEGORIES.has(m.category))
  const nonFoodOpen = cityOpen.filter((m) => NON_FOOD_CATEGORIES.has(m.category))
  const nonWorkoutNonFood = nonFoodOpen.filter((m) => m.category !== 'wellness')
  const hasNonWorkout = nonWorkoutNonFood.length > 0
  const hasCafe = availCats.has('coffee_and_bakery')
  const hasMealFood = availCats.has('dining') || availCats.has('food_markets')
  const diningOpen = cityOpen.filter((m) => m.category === 'dining')
  const diningDinnerOpen = diningOpen.filter((m) => isDinnerSuitable(m, dayKey))

  if (explicitDayParts.length > 0) {
    return roleSpecsExplicit(
      cityOpen,
      explicitDayParts,
      dayKey,
      availCats,
      foodOpen,
      nonFoodOpen,
      nonWorkoutNonFood,
      hasMealFood,
      targetStops,
    )
  }
  if (foodOpen.length > 0 && nonFoodOpen.length === 0) {
    return roleSpecsFoodOnly(
      cityOpen,
      availCats,
      foodOpen,
      diningOpen,
      diningDinnerOpen,
      hasCafe,
      hasMealFood,
      maxSlots,
    )
  }
  if (nonFoodOpen.length > 0 && foodOpen.length === 0) {
    return roleSpecsNonFoodOnly(nonFoodOpen, availCats, hasNonWorkout, maxSlots)
  }
  return roleSpecsMixed(
    availCats,
    foodOpen,
    nonFoodOpen,
    diningDinnerOpen,
    hasNonWorkout,
    hasCafe,
    hasMealFood,
  ).slice(0, maxSlots)
}

interface CandidateScore {
  scalars: [
    number,
    number,
    number,
    number,
    number,
    number,
    number,
    number,
    number,
    number,
    number,
  ]
  indexTiebreak: number[]
}

function compareCandidateScores(a: CandidateScore, b: CandidateScore): number {
  for (let i = 0; i < a.scalars.length; i++) {
    const diff = a.scalars[i]! - b.scalars[i]!
    if (diff !== 0) return diff
  }
  const len = Math.min(a.indexTiebreak.length, b.indexTiebreak.length)
  for (let i = 0; i < len; i++) {
    const diff = a.indexTiebreak[i]! - b.indexTiebreak[i]!
    if (diff !== 0) return diff
  }
  return a.indexTiebreak.length - b.indexTiebreak.length
}

function scoreItineraryCandidate(
  seq: readonly RewardsMerchant[],
  roleSpecs: readonly RoleSpec[],
  dayKey: RewardsDayKey,
  prioSet: ReadonlySet<string>,
  catIndex: ReadonlyMap<string, number>,
  originCoords: [number, number] | null,
  lockedSet?: ReadonlySet<string>,
): CandidateScore {
  const k = seq.length
  let adjacentFood = 0
  for (let i = 0; i < k - 1; i++) {
    if (FOOD_CATEGORIES.has(seq[i]!.category) && FOOD_CATEGORIES.has(seq[i + 1]!.category)) {
      adjacentFood += 1
    }
  }
  let postDiningWellness = 0
  for (let i = 0; i < k; i++) {
    if (HEAVY_FOOD_CATEGORIES.has(seq[i]!.category)) {
      for (let j = i + 1; j < k; j++) {
        if (seq[j]!.category === 'wellness') postDiningWellness += 1
      }
    }
  }
  let nonDinnerInDinner = 0
  let nonLunchInLunch = 0
  let nonMorningInMorning = 0
  let preferredMatches = 0
  let dinnerBonus = 0
  let prioOverlap = 0
  const distinctCats = new Set<string>()
  let totalMeters = 0
  let prevCoords = originCoords
  const indexTiebreak: number[] = []

  for (let i = 0; i < k; i++) {
    const m = seq[i]!
    const [role, prefCats] = roleSpecs[i]!
    if (
      role === 'dinner' &&
      (!HEAVY_FOOD_CATEGORIES.has(m.category) || !isDinnerSuitable(m, dayKey))
    ) {
      nonDinnerInDinner += 1
    }
    if (
      role === 'lunch' &&
      prefCats.some((cat) => FOOD_CATEGORIES.has(cat)) &&
      !FOOD_CATEGORIES.has(m.category)
    ) {
      nonLunchInLunch += 1
    }
    if (role === 'morning' && !isMorningSuitable(m, dayKey)) {
      nonMorningInMorning += 1
    }
    if (prefCats.includes(m.category)) preferredMatches += 1
    distinctCats.add(m.category)
    if (role === 'dinner') dinnerBonus += dinnerServiceScore(m, dayKey)
    if (prioSet.has(m.id)) prioOverlap += 1
    const curCoords = merchantCoords(m)
    if (prevCoords !== null && curCoords !== null) {
      totalMeters += pairDistanceMeters(prevCoords[0], prevCoords[1], curCoords[0], curCoords[1])
    }
    prevCoords = curCoords
    indexTiebreak.push(catIndex.get(m.id) ?? 9999)
  }

  const chosenIds = new Set<string>(seq.map((m) => m.id))
  let missingLocked = 0
  if (lockedSet && lockedSet.size > 0) {
    for (const lid of lockedSet) {
      if (!chosenIds.has(lid)) missingLocked += 1
    }
  }

  return {
    scalars: [
      nonDinnerInDinner,
      nonLunchInLunch,
      missingLocked,
      adjacentFood,
      postDiningWellness,
      nonMorningInMorning,
      -preferredMatches,
      -distinctCats.size,
      -dinnerBonus,
      -prioOverlap,
      totalMeters,
    ],
    indexTiebreak,
  }
}

function filterWalkableOpenMerchants(
  cityOpen: readonly RewardsMerchant[],
  originCoords: [number, number] | null,
  keepIds: ReadonlySet<string>,
): RewardsMerchant[] {
  if (originCoords === null || cityOpen.length === 0) return [...cityOpen]
  const distFromOrigin = (m: RewardsMerchant): number => {
    const coords = merchantCoords(m)
    if (coords === null) return 0
    return pairDistanceMeters(originCoords[0], originCoords[1], coords[0], coords[1])
  }
  const nearby = cityOpen.filter(
    (m) => distFromOrigin(m) <= MAX_WALKABLE_METERS || keepIds.has(m.id),
  )
  if (nearby.some((m) => distFromOrigin(m) <= MAX_WALKABLE_METERS)) {
    return nearby
  }
  let anchor = cityOpen[0]!
  let minDist = distFromOrigin(anchor)
  for (let i = 1; i < cityOpen.length; i++) {
    const d = distFromOrigin(cityOpen[i]!)
    if (d < minDist) {
      minDist = d
      anchor = cityOpen[i]!
    }
  }
  const aCoords = merchantCoords(anchor)
  if (aCoords === null) return [...cityOpen]
  const clustered = cityOpen.filter((m) => {
    if (keepIds.has(m.id)) return true
    const mc = merchantCoords(m)
    return (
      mc === null || pairDistanceMeters(aCoords[0], aCoords[1], mc[0], mc[1]) <= MAX_WALKABLE_METERS
    )
  })
  return clustered.length > 0 ? clustered : [...cityOpen]
}

/**
 * Exact 1:1 mirror of assist_rewards._select_itinerary_plan.
 * Plans logically paced, walkable, non-stacked, shortest-path (merchant, role) stops strictly
 * within selectedCategories and opening hours, matching parity_vectors.json element-for-element.
 */
export function selectItineraryPlan(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[],
  dayKey: RewardsDayKey = 'weekday',
  prioritizedIds: readonly string[] = [],
  merchants: readonly RewardsMerchant[] = REWARDS_CATALOG.merchants,
  includeClosedFallback: boolean = false,
  originLat?: number | null,
  originLng?: number | null,
  dayParts: readonly string[] = [],
  targetStops: number = 0,
  lockedIds: readonly string[] = [],
  explicitIncludeIds: readonly string[] = [],
): PlannedItineraryStop[] {
  const catIndex = new Map<string, number>()
  merchants.forEach((m, idx) => catIndex.set(m.id, idx))

  const filterSet = new Set<string>(selectedCategories.filter((c) => VALID_CANONICAL_SET.has(c)))
  const cityMerchants = merchants.filter(
    (m) => m.city === citySlug && (filterSet.size === 0 || filterSet.has(m.category)),
  )
  let cityOpen = cityMerchants.filter(
    (m) => m.fallback_hours_by_day[dayKey].trim().toLowerCase() !== 'closed',
  )
  const cityClosed = cityMerchants.filter(
    (m) => m.fallback_hours_by_day[dayKey].trim().toLowerCase() === 'closed',
  )

  const effectiveCap =
    targetStops === 2 || targetStops === 3 || targetStops === 4
      ? Math.min(MAX_ITINERARY_STOPS, targetStops)
      : MAX_ITINERARY_STOPS

  if (cityOpen.length === 0) {
    if (!includeClosedFallback) return []
    const fallbackStops = cityClosed.slice(0, effectiveCap)
    fallbackStops.sort((a, b) => {
      const rankA = VALID_ITINERARY_ROLE_SET.has(a.itinerary_slot)
        ? ROLE_ORDER[a.itinerary_slot]
        : 99
      const rankB = VALID_ITINERARY_ROLE_SET.has(b.itinerary_slot)
        ? ROLE_ORDER[b.itinerary_slot]
        : 99
      if (rankA !== rankB) return rankA - rankB
      return (catIndex.get(a.id) ?? 9999) - (catIndex.get(b.id) ?? 9999)
    })
    return fallbackStops.map((m) => ({
      merchant: m,
      role: VALID_ITINERARY_ROLE_SET.has(m.itinerary_slot) ? m.itinerary_slot : 'afternoon',
    }))
  }

  const validLat = asFiniteCoord(originLat, -90, 90)
  const validLng = asFiniteCoord(originLng, -180, 180)
  const originCoords: [number, number] | null =
    validLat !== null && validLng !== null ? [validLat, validLng] : null
  const prioSet = new Set<string>(prioritizedIds.filter((id) => typeof id === 'string'))
  const rawLockedSet = new Set<string>(lockedIds.filter((id) => typeof id === 'string'))
  const keepWalkableIds = new Set<string>([
    ...rawLockedSet,
    ...explicitIncludeIds.filter((id) => typeof id === 'string'),
  ])
  cityOpen = filterWalkableOpenMerchants(cityOpen, originCoords, keepWalkableIds)
  const openIds = new Set<string>(cityOpen.map((m) => m.id))
  const activeLockedSet = new Set<string>([...rawLockedSet].filter((id) => openIds.has(id)))

  const explicitParts = normalizeDayParts(dayParts)
  const roleSpecs = buildItineraryRoleSpecs(cityOpen, explicitParts, dayKey, targetStops)
  if (roleSpecs.length === 0) return []

  const originDist = (m: RewardsMerchant): number => {
    const coords = merchantCoords(m)
    if (originCoords === null || coords === null) return 0
    return pairDistanceMeters(originCoords[0], originCoords[1], coords[0], coords[1])
  }

  const lockedMerchants = cityOpen.filter((m) => activeLockedSet.has(m.id))
  const slotCandidates: RewardsMerchant[][] = roleSpecs.map(([role, prefCats]) => {
    const ranked = [...cityOpen].sort((a, b) => {
      const aPref = prefCats.includes(a.category) ? 0 : 1
      const bPref = prefCats.includes(b.category) ? 0 : 1
      if (aPref !== bPref) return aPref - bPref

      const aFit =
        (role === 'dinner' && HEAVY_FOOD_CATEGORIES.has(a.category) && isDinnerSuitable(a, dayKey)) ||
        (role === 'morning' && isMorningSuitable(a, dayKey)) ||
        (role !== 'dinner' && role !== 'morning')
          ? 0
          : 1
      const bFit =
        (role === 'dinner' && HEAVY_FOOD_CATEGORIES.has(b.category) && isDinnerSuitable(b, dayKey)) ||
        (role === 'morning' && isMorningSuitable(b, dayKey)) ||
        (role !== 'dinner' && role !== 'morning')
          ? 0
          : 1
      if (aFit !== bFit) return aFit - bFit

      const aLock = activeLockedSet.has(a.id) ? 0 : 1
      const bLock = activeLockedSet.has(b.id) ? 0 : 1
      if (aLock !== bLock) return aLock - bLock

      const aPrio = prioSet.has(a.id) ? 0 : 1
      const bPrio = prioSet.has(b.id) ? 0 : 1
      if (aPrio !== bPrio) return aPrio - bPrio

      const distDiff = originDist(a) - originDist(b)
      if (distDiff !== 0) return distDiff

      return (catIndex.get(a.id) ?? 9999) - (catIndex.get(b.id) ?? 9999)
    })
    const cands = ranked.slice(0, MAX_SLOT_CANDIDATES)
    const candIds = new Set<string>(cands.map((m) => m.id))
    for (const lm of lockedMerchants) {
      if (!candIds.has(lm.id)) {
        cands.push(lm)
        candIds.add(lm.id)
      }
    }
    return cands
  })

  let bestScore: CandidateScore | null = null
  let bestSeq: RewardsMerchant[] = []
  const numSlots = roleSpecs.length

  const search = (slotIdx: number, chosen: RewardsMerchant[], usedIds: Set<string>): void => {
    if (slotIdx === numSlots) {
      const score = scoreItineraryCandidate(
        chosen,
        roleSpecs,
        dayKey,
        prioSet,
        catIndex,
        originCoords,
        activeLockedSet,
      )
      if (bestScore === null || compareCandidateScores(score, bestScore) < 0) {
        bestScore = score
        bestSeq = [...chosen]
      }
      return
    }
    for (const cand of slotCandidates[slotIdx]!) {
      if (usedIds.has(cand.id)) continue
      usedIds.add(cand.id)
      chosen.push(cand)
      search(slotIdx + 1, chosen, usedIds)
      chosen.pop()
      usedIds.delete(cand.id)
    }
  }

  search(0, [], new Set<string>())
  return bestSeq.map((merchant, idx) => ({ merchant, role: roleSpecs[idx]![0] }))
}

/**
 * Compatibility wrapper returning ordered stop objects from selectItineraryPlan.
 */
export function selectItineraryStops(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[],
  dayKey: RewardsDayKey = 'weekday',
  prioritizedIds: readonly string[] = [],
  merchants: readonly RewardsMerchant[] = REWARDS_CATALOG.merchants,
  includeClosedFallback: boolean = false,
  originLat?: number | null,
  originLng?: number | null,
  dayParts: readonly string[] = [],
  targetStops: number = 0,
  lockedIds: readonly string[] = [],
  explicitIncludeIds: readonly string[] = [],
): RewardsMerchant[] {
  return selectItineraryPlan(
    citySlug,
    selectedCategories,
    dayKey,
    prioritizedIds,
    merchants,
    includeClosedFallback,
    originLat,
    originLng,
    dayParts,
    targetStops,
    lockedIds,
    explicitIncludeIds,
  ).map((item) => item.merchant)
}

let londonWeekdayFormatter: Intl.DateTimeFormat | null | undefined

export function getTodayRewardsDayKey(now: Date = new Date()): RewardsDayKey {
  if (londonWeekdayFormatter === undefined) {
    try {
      londonWeekdayFormatter = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Europe/London',
        weekday: 'short',
      })
    } catch {
      londonWeekdayFormatter = null
    }
  }
  if (londonWeekdayFormatter !== null) {
    try {
      const weekday = londonWeekdayFormatter.format(now)
      if (weekday === 'Sat') return 'saturday'
      if (weekday === 'Sun') return 'sunday'
      return 'weekday'
    } catch {
      // Fall through to local Date.prototype.getDay()
    }
  }
  const day = now.getDay()
  if (day === 6) return 'saturday'
  if (day === 0) return 'sunday'
  return 'weekday'
}

export function buildManualItineraryPlan(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[] = [],
  catalog: RewardsCatalog = REWARDS_CATALOG,
  dayKey: RewardsDayKey = 'weekday',
): PlannedItineraryStop[] {
  const cityMeta = catalog.cities[citySlug]
  return selectItineraryPlan(
    citySlug,
    selectedCategories,
    dayKey,
    [],
    catalog.merchants,
    false,
    cityMeta ? quantizeCoord3dp(cityMeta.center_lat) : undefined,
    cityMeta ? quantizeCoord3dp(cityMeta.center_lng) : undefined,
    [],
  )
}

export function buildManualItinerary(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[] = [],
  catalog: RewardsCatalog = REWARDS_CATALOG,
  dayKey: RewardsDayKey = 'weekday',
): RewardsMerchant[] {
  return buildManualItineraryPlan(citySlug, selectedCategories, catalog, dayKey).map(
    (item) => item.merchant,
  )
}

export function haversineMeters(
  lat1: number,
  lng1: number,
  lat2: number,
  lng2: number,
): number {
  const rad = Math.PI / 180
  const dLat = (lat2 - lat1) * rad
  const dLng = (lng2 - lng1) * rad
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLng / 2) ** 2
  return 2 * 6_371_000 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)))
}

function expandDecimalString(raw: string): {
  neg: boolean
  intPart: string
  fracPart: string
} {
  const trimmed = raw.trim()
  const neg = trimmed.startsWith('-')
  const unsigned = neg || trimmed.startsWith('+') ? trimmed.slice(1) : trimmed
  const expIdx = unsigned.search(/[eE]/)
  let mantissa = unsigned
  let exp = 0
  if (expIdx >= 0) {
    mantissa = unsigned.slice(0, expIdx)
    exp = Number.parseInt(unsigned.slice(expIdx + 1), 10)
  }
  const dotIdx = mantissa.indexOf('.')
  const digits =
    dotIdx >= 0 ? mantissa.slice(0, dotIdx) + mantissa.slice(dotIdx + 1) : mantissa
  const intLen = (dotIdx >= 0 ? dotIdx : mantissa.length) + exp
  if (intLen <= 0) {
    return { neg, intPart: '0', fracPart: '0'.repeat(-intLen) + digits }
  }
  if (intLen >= digits.length) {
    return { neg, intPart: digits + '0'.repeat(intLen - digits.length), fracPart: '' }
  }
  return { neg, intPart: digits.slice(0, intLen), fracPart: digits.slice(intLen) }
}

/**
 * Format a finite WGS-84 degree coordinate to exact 3dp (~110 m) using Decimal half-up rounding,
 * matching cxas_shared/polyline_utils.py (_format_coord_3dp) on positive and negative half ties.
 */
export function formatCoord3dp(coord: number): string {
  if (!Number.isFinite(coord)) return '0.000'
  const { neg, intPart, fracPart } = expandDecimalString(String(coord))
  const paddedFrac = `${fracPart}0000`
  let scaled = BigInt(`${intPart}${paddedFrac.slice(0, 3)}`)
  const fourthDigit = paddedFrac.charCodeAt(3) - 48
  if (fourthDigit >= 5) {
    scaled += 1n
  }
  if (scaled === 0n) return '0.000'
  const whole = scaled / 1000n
  const frac = (scaled % 1000n).toString().padStart(3, '0')
  return `${neg ? '-' : ''}${whole}.${frac}`
}

/**
 * Return exact half-up 3dp quantized coordinate number (never -0),
 * matching cxas_shared/polyline_utils.py (_quantize_coord_3dp).
 */
export function quantizeCoord3dp(coord: number): number {
  const val = Number(formatCoord3dp(coord))
  return val === 0 ? 0 : val
}

function formatWholeOrPenceGBP(amountPence: number): string {
  const truncated = Math.trunc(amountPence)
  const absPence = Math.abs(truncated)
  const sign = truncated < 0 ? '-' : ''
  if (absPence % 100 === 0) {
    const wholePounds = absPence / 100
    const formatted = formatPence(absPence).slice(0, -3)
    return `${sign}£${wholePounds >= 1000 ? formatted : String(wholePounds)}`
  }
  return `${sign}£${formatPence(absPence)}`
}

export function merchantRewardType(
  merchant: Pick<RewardsMerchant, 'reward_type'>,
): RewardsRewardType {
  return merchant.reward_type ?? 'percentage_off'
}

/**
 * Validate disjoint oneOf reward variant constraints matching rewards_merchants.schema.json
 * and Python test_rewards_schemas.validate_rewards_catalog. Returns null when valid.
 */
export function validateRewardsMerchantVariant(
  merchant: Partial<RewardsMerchant>,
): string | null {
  const spend = merchant.typical_spend_pence
  if (typeof spend !== 'number' || !Number.isInteger(spend) || spend < 100 || spend > 100_000) {
    return 'typical_spend_pence must be an integer in 100..100000'
  }
  const rtype = merchantRewardType(merchant)
  const hasPct = merchant.discount_pct !== undefined
  const hasDiscPence = merchant.discount_pence !== undefined
  const hasMinSpend = merchant.min_spend_pence !== undefined
  const hasBadge = merchant.reward_badge !== undefined
  const hasEstSaving = merchant.estimated_saving_pence !== undefined

  if (rtype === 'percentage_off' || rtype === 'cashback') {
    if (
      !hasPct ||
      !Number.isInteger(merchant.discount_pct) ||
      merchant.discount_pct! < 1 ||
      merchant.discount_pct! > 50
    ) {
      return `${rtype} requires integer discount_pct in 1..50`
    }
    if (hasDiscPence || hasMinSpend || hasBadge || hasEstSaving) {
      return `${rtype} forbids discount_pence, min_spend_pence, reward_badge, and estimated_saving_pence`
    }
    return null
  }
  if (rtype === 'fixed_off') {
    if (
      !hasDiscPence ||
      !Number.isInteger(merchant.discount_pence) ||
      merchant.discount_pence! < 100 ||
      merchant.discount_pence! > 50_000
    ) {
      return 'fixed_off requires integer discount_pence in 100..50000'
    }
    if (merchant.discount_pence! > spend) {
      return 'fixed_off discount_pence cannot exceed typical_spend_pence'
    }
    if (hasMinSpend) {
      if (
        !Number.isInteger(merchant.min_spend_pence) ||
        merchant.min_spend_pence! < 100 ||
        merchant.min_spend_pence! > 100_000
      ) {
        return 'fixed_off min_spend_pence must be an integer in 100..100000'
      }
      if (merchant.min_spend_pence! > spend) {
        return 'fixed_off min_spend_pence cannot exceed typical_spend_pence'
      }
    }
    if (hasPct || hasBadge || hasEstSaving) {
      return 'fixed_off forbids discount_pct, reward_badge, and estimated_saving_pence'
    }
    return null
  }
  if (rtype === 'free_perk') {
    if (
      !hasBadge ||
      typeof merchant.reward_badge !== 'string' ||
      merchant.reward_badge.trim().length < 1 ||
      merchant.reward_badge.length > 40 ||
      UNSAFE_TEXT_RE.test(merchant.reward_badge)
    ) {
      return 'free_perk requires safe non-empty reward_badge (1..40 chars)'
    }
    if (
      !hasEstSaving ||
      !Number.isInteger(merchant.estimated_saving_pence) ||
      merchant.estimated_saving_pence! < 100 ||
      merchant.estimated_saving_pence! > 50_000 ||
      merchant.estimated_saving_pence! > spend
    ) {
      return 'free_perk requires integer estimated_saving_pence in 100..50000 <= typical_spend_pence'
    }
    if (hasPct || hasDiscPence || hasMinSpend) {
      return 'free_perk forbids discount_pct, discount_pence, and min_spend_pence'
    }
    return null
  }
  if (rtype === 'two_for_one') {
    if (
      !hasEstSaving ||
      !Number.isInteger(merchant.estimated_saving_pence) ||
      merchant.estimated_saving_pence! < 100 ||
      merchant.estimated_saving_pence! > 50_000 ||
      merchant.estimated_saving_pence! > spend
    ) {
      return 'two_for_one requires integer estimated_saving_pence in 100..50000 <= typical_spend_pence'
    }
    if (hasPct || hasDiscPence || hasMinSpend || hasBadge) {
      return 'two_for_one forbids discount_pct, discount_pence, min_spend_pence, and reward_badge'
    }
    return null
  }
  return `unsupported reward_type: ${String(rtype)}`
}

export type MerchantOfferFields = Pick<
  RewardsMerchant,
  | 'offer_title'
  | 'typical_spend_pence'
  | 'reward_type'
  | 'discount_pct'
  | 'discount_pence'
  | 'min_spend_pence'
  | 'reward_badge'
  | 'estimated_saving_pence'
>

export function merchantSavingPence(merchant: MerchantOfferFields): number {
  const rtype = merchantRewardType(merchant)
  if (rtype === 'percentage_off' || rtype === 'cashback') {
    return halfUp(merchant.typical_spend_pence * (merchant.discount_pct ?? 0), 100)
  }
  if (rtype === 'fixed_off') {
    return merchant.discount_pence ?? 0
  }
  if (rtype === 'free_perk' || rtype === 'two_for_one') {
    return merchant.estimated_saving_pence ?? 0
  }
  return 0
}

export function formatOfferBadge(merchant: MerchantOfferFields): string {
  const rtype = merchantRewardType(merchant)
  if (rtype === 'percentage_off') {
    return `${merchant.discount_pct ?? 0}% off`
  }
  if (rtype === 'cashback') {
    return `${merchant.discount_pct ?? 0}% cashback`
  }
  if (rtype === 'fixed_off') {
    const disc = formatWholeOrPenceGBP(merchant.discount_pence ?? 0)
    const minSpend = merchant.min_spend_pence ?? 0
    if (minSpend > 0) {
      return `${disc} off ${formatWholeOrPenceGBP(minSpend)}+`
    }
    return `${disc} off`
  }
  if (rtype === 'free_perk') {
    return merchant.reward_badge ?? 'Local perk'
  }
  if (rtype === 'two_for_one') {
    return '2-for-1'
  }
  return 'Local offer'
}

export type CatalogueSummaryMerchant = Pick<
  RewardsMerchant,
  'reward_type' | 'discount_pct' | 'discount_pence' | 'reward_badge' | 'estimated_saving_pence'
>

/**
 * Compute separated discount vs cashback catalogue header summary matching
 * assist_rewards._catalogue_header_summary and shared/parity_vectors.json.
 */
export function formatOfferSummary(
  catalog: Pick<RewardsCatalog, 'catalog_mode'> & {
    merchants?: readonly CatalogueSummaryMerchant[]
  } = REWARDS_CATALOG,
  merchants?: readonly CatalogueSummaryMerchant[],
): string {
  const effectiveMerchants = merchants ?? catalog.merchants ?? REWARDS_CATALOG.merchants
  const isDemo = catalog.catalog_mode === 'sample_demo'
  if (effectiveMerchants.length === 0) {
    return isDemo ? 'Local rewards' : 'Local partner offers'
  }

  const discountSet = new Set<number>()
  const cashbackSet = new Set<number>()
  let hasNonPct = false

  for (const m of effectiveMerchants) {
    const rtype = merchantRewardType(m)
    if (rtype === 'percentage_off' && typeof m.discount_pct === 'number') {
      discountSet.add(m.discount_pct)
    } else if (rtype === 'cashback' && typeof m.discount_pct === 'number') {
      cashbackSet.add(m.discount_pct)
    } else if (rtype === 'fixed_off' || rtype === 'free_perk' || rtype === 'two_for_one') {
      hasNonPct = true
    }
  }

  const discountPcts = Array.from(discountSet).sort((a, b) => a - b)
  const cashbackPcts = Array.from(cashbackSet).sort((a, b) => a - b)

  if (discountPcts.length > 0 && cashbackPcts.length === 0 && !hasNonPct) {
    const rate =
      discountPcts.length === 1
        ? `${discountPcts[0]}%`
        : `${discountPcts[0]}%\u2013${discountPcts[discountPcts.length - 1]}%`
    return isDemo ? `${rate} local rewards` : `${rate} partner offers`
  }
  if (cashbackPcts.length > 0 && discountPcts.length === 0 && !hasNonPct) {
    const rate =
      cashbackPcts.length === 1
        ? `${cashbackPcts[0]}%`
        : `${cashbackPcts[0]}%\u2013${cashbackPcts[cashbackPcts.length - 1]}%`
    return isDemo ? `${rate} cashback rewards` : `${rate} cashback offers`
  }
  if (discountPcts.length > 0) {
    const maxDisc = discountPcts[discountPcts.length - 1]!
    if (cashbackPcts.length > 0) {
      return `Up to ${maxDisc}% off, cashback & perks`
    }
    return `Up to ${maxDisc}% off & local perks`
  }
  if (cashbackPcts.length > 0) {
    const maxCb = cashbackPcts[cashbackPcts.length - 1]!
    return `Up to ${maxCb}% cashback & local perks`
  }
  return isDemo ? 'Local rewards & perks' : 'Local partner perks & savings'
}

export function estimateCombinedSavingsPence(
  merchants: readonly MerchantOfferFields[],
): number {
  let total = 0
  for (const m of merchants) {
    total += merchantSavingPence(m)
  }
  return total
}

export function formatTypicalHours(
  merchant: RewardsMerchant,
  dayKey: RewardsDayKey = 'weekday',
): string {
  const raw = merchant.fallback_hours_by_day[dayKey]
  const label =
    dayKey === 'saturday'
      ? 'Typical Saturday hours'
      : dayKey === 'sunday'
        ? 'Typical Sunday hours'
        : 'Typical Mon–Fri hours'
  if (raw.toLowerCase() === 'closed') {
    return `${label}: Closed`
  }
  return `${label}: ${raw}`
}

export function resolveDisplayedHours(
  merchant: RewardsMerchant,
  live: RewardsItemState | undefined,
  dayKey: RewardsDayKey = 'weekday',
): string {
  if (!live) {
    return formatTypicalHours(merchant, dayKey)
  }
  if (live.hours_status === 'verified' || live.hours_status === 'closed') {
    return live.hours_text
  }
  return /typical|unconfirmed/i.test(live.hours_text)
    ? live.hours_text
    : `Typical hours (unconfirmed): ${live.hours_text}`
}

export function resolveMerchantMapsLink(
  merchant: RewardsMerchant,
  live: RewardsItemState | undefined,
  travelMode: RewardsTravelMode,
): { href: string; label: 'Directions' | 'Open in Google Maps' } {
  if (live?.maps_uri && isAllowedMapsLinkUrl(live.maps_uri)) {
    const isDirections = /\/maps\/dir\b/i.test(live.maps_uri)
    return {
      href: live.maps_uri,
      label: isDirections ? 'Directions' : 'Open in Google Maps',
    }
  }
  return {
    href: buildGoogleMapsDirectionsUrl(merchant, travelMode),
    label: 'Directions',
  }
}

export function formatUkDistance(meters: number, approximate: boolean = false): string {
  const prefix = approximate ? '~' : ''
  if (meters < 160) {
    const roundedMeters = Math.max(50, Math.round(meters / 10) * 10)
    return `${prefix}${roundedMeters} m`
  }
  const miles = meters / 1609.344
  return `${prefix}${miles.toFixed(1)} mi`
}

export function formatTravelDuration(
  minutes: number,
  travelMode: RewardsTravelMode,
  approximate: boolean = false,
): string {
  const prefix = approximate ? '~' : ''
  const unit = travelMode === 'DRIVE' ? 'drive' : 'walk'
  return `${prefix}${minutes} min ${unit}`
}

export function buildGoogleMapsDirectionsUrl(
  merchant: RewardsMerchant,
  travelMode: RewardsTravelMode,
): string {
  const mode = travelMode === 'DRIVE' ? 'driving' : 'walking'
  const dest = `${merchant.lat.toFixed(6)},${merchant.lng.toFixed(6)}`
  return `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(dest)}&travelmode=${mode}`
}

export interface DecodedPoint {
  lat: number
  lng: number
}

/**
 * Decode a Google Maps encoded polyline (1e5 precision) for the offline SVG fallback map.
 * Returns an empty array if the string is invalid or exceeds the 1,800-char wire ceiling.
 */
export function decodeGooglePolyline(encoded: string): DecodedPoint[] {
  if (!encoded || encoded.length < 2 || encoded.length > 1800) {
    return []
  }
  const points: DecodedPoint[] = []
  let index = 0
  let lat = 0
  let lng = 0

  while (index < encoded.length) {
    let shift = 0
    let result = 0
    let byte: number
    do {
      if (index >= encoded.length) return []
      byte = encoded.charCodeAt(index++) - 63
      if (byte < 0 || byte > 63) return []
      result |= (byte & 0x1f) << shift
      shift += 5
      if (shift > 30) return []
    } while (byte >= 0x20)
    const dLat = result & 1 ? ~(result >> 1) : result >> 1
    lat += dLat

    shift = 0
    result = 0
    do {
      if (index >= encoded.length) return []
      byte = encoded.charCodeAt(index++) - 63
      if (byte < 0 || byte > 63) return []
      result |= (byte & 0x1f) << shift
      shift += 5
      if (shift > 30) return []
    } while (byte >= 0x20)
    const dLng = result & 1 ? ~(result >> 1) : result >> 1
    lng += dLng

    const decodedLat = lat / 1e5
    const decodedLng = lng / 1e5
    if (
      !Number.isFinite(decodedLat) ||
      !Number.isFinite(decodedLng) ||
      decodedLat < -90 ||
      decodedLat > 90 ||
      decodedLng < -180 ||
      decodedLng > 180
    ) {
      return []
    }
    points.push({ lat: decodedLat, lng: decodedLng })
  }
  return points
}
