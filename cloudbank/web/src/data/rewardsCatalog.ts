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
  type RewardsTravelMode,
} from '../agent/protocol'
import { formatPence } from '../util/currency'
import { halfUp } from '../util/savingsMath'

export type RewardsCatalogMode = 'sample_demo' | 'partner_pilot'
export type RewardsItinerarySlot = 'morning' | 'late_morning' | 'lunch' | 'afternoon'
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

export const ITINERARY_SLOT_LABELS: Record<RewardsItinerarySlot, string> = {
  morning: 'Morning',
  late_morning: 'Late morning',
  lunch: 'Lunch',
  afternoon: 'Afternoon',
}

const ITINERARY_SLOTS_IN_ORDER: readonly RewardsItinerarySlot[] = [
  'morning',
  'late_morning',
  'lunch',
  'afternoon',
]

const SLOT_ORDER: Record<RewardsItinerarySlot, number> = {
  morning: 0,
  late_morning: 1,
  lunch: 2,
  afternoon: 3,
}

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

/**
 * Exact 1:1 mirror of assist_rewards._select_itinerary_stops.
 * Filters strictly to selectedCategories (never injecting unselected categories),
 * prioritizes last_overview_ids across distinct itinerary slots, tops up to 4 stops,
 * and sorts stably by (itinerary_slot, catalogue_index).
 */
export function selectItineraryStops(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[],
  dayKey: RewardsDayKey = 'saturday',
  prioritizedIds: readonly string[] = [],
  merchants: readonly RewardsMerchant[] = REWARDS_CATALOG.merchants,
  includeClosedFallback: boolean = false,
): RewardsMerchant[] {
  const catIndex = new Map<string, number>()
  merchants.forEach((m, idx) => catIndex.set(m.id, idx))

  const filterSet = new Set<string>(
    selectedCategories.filter((c) => VALID_CANONICAL_SET.has(c)),
  )
  const cityMerchants = merchants.filter(
    (m) => m.city === citySlug && (filterSet.size === 0 || filterSet.has(m.category)),
  )
  const cityOpen = cityMerchants.filter(
    (m) => m.fallback_hours_by_day[dayKey].trim().toLowerCase() !== 'closed',
  )
  const cityClosed = cityMerchants.filter(
    (m) => m.fallback_hours_by_day[dayKey].trim().toLowerCase() === 'closed',
  )

  let stops: RewardsMerchant[] = []
  if (cityOpen.length === 0) {
    if (!includeClosedFallback) return []
    stops = cityClosed.slice(0, 4)
  } else {
    const openById = new Map<string, RewardsMerchant>()
    for (const m of cityOpen) openById.set(m.id, m)

    const prioList: RewardsMerchant[] = []
    const prioSeen = new Set<string>()
    for (const mid of prioritizedIds) {
      const m = openById.get(mid)
      if (m && !prioSeen.has(mid)) {
        prioList.push(m)
        prioSeen.add(mid)
      }
    }
    const otherList = cityOpen.filter((m) => !prioSeen.has(m.id))

    const usedIds = new Set<string>()
    // Pass 1: distinct slots from prioritized overview stops.
    for (const slot of ITINERARY_SLOTS_IN_ORDER) {
      const match = prioList.find((m) => m.itinerary_slot === slot && !usedIds.has(m.id))
      if (match) {
        stops.push(match)
        usedIds.add(match.id)
      }
    }
    // Pass 2: remaining prioritized overview stops up to 4.
    for (const m of prioList) {
      if (stops.length >= 4) break
      if (!usedIds.has(m.id)) {
        stops.push(m)
        usedIds.add(m.id)
      }
    }
    // Pass 3: fill unused itinerary slots from other open matching-category venues.
    const usedSlots = new Set(stops.map((m) => m.itinerary_slot))
    for (const slot of ITINERARY_SLOTS_IN_ORDER) {
      if (stops.length >= 4) break
      if (usedSlots.has(slot)) continue
      const match = otherList.find((m) => m.itinerary_slot === slot && !usedIds.has(m.id))
      if (match) {
        stops.push(match)
        usedIds.add(match.id)
        usedSlots.add(slot)
      }
    }
    // Pass 4: fill remaining seats in deterministic catalogue order.
    for (const m of otherList) {
      if (stops.length >= 4) break
      if (!usedIds.has(m.id)) {
        stops.push(m)
        usedIds.add(m.id)
      }
    }
  }

  stops.sort((a, b) => {
    const slotDiff = SLOT_ORDER[a.itinerary_slot] - SLOT_ORDER[b.itinerary_slot]
    if (slotDiff !== 0) return slotDiff
    return (catIndex.get(a.id) ?? 9999) - (catIndex.get(b.id) ?? 9999)
  })
  return stops.slice(0, 4)
}

export function buildManualItinerary(
  citySlug: string,
  selectedCategories: readonly RewardsCanonicalCategoryId[] = [],
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant[] {
  return selectItineraryStops(
    citySlug,
    selectedCategories,
    'saturday',
    [],
    catalog.merchants,
    false,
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
  mode: 'nearby' | 'itinerary',
): string {
  const raw =
    mode === 'itinerary'
      ? merchant.fallback_hours_by_day.saturday
      : merchant.fallback_hours_by_day.weekday
  if (raw.toLowerCase() === 'closed') {
    return mode === 'itinerary' ? 'Typical Saturday hours: Closed' : 'Typical Mon–Fri hours: Closed'
  }
  return mode === 'itinerary'
    ? `Typical Saturday hours: ${raw}`
    : `Typical Mon–Fri hours: ${raw}`
}

export function resolveDisplayedHours(
  merchant: RewardsMerchant,
  live: RewardsItemState | undefined,
  mode: 'nearby' | 'itinerary',
): string {
  if (!live) {
    return formatTypicalHours(merchant, mode)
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
