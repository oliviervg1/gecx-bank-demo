// Typed loader and pure display helpers over shared/rewards_merchants.json.
// Live itinerary planning and walking routes are computed exclusively by assist_rewards + Google Maps MCP.

import rawRewardsCatalog from '../../../shared/rewards_merchants.json'
import {
  isAllowedGoogleMapsUrl,
  type PersonaId,
  type RewardsCanonicalCategoryId,
  type RewardsItemState,
  type RewardsItineraryRole,
  type RewardsTravelMode,
} from '../agent/protocol'
import { formatPence } from '../util/currency'
import { halfUp } from '../util/savingsMath'

export type { RewardsItineraryRole }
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
  pronunciation_hint?: string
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

const MANUAL_SLOT_ORDER: Record<RewardsItinerarySlot, number> = {
  morning: 0,
  late_morning: 1,
  lunch: 2,
  afternoon: 3,
}

const VALID_CANONICAL_SET = new Set<string>(REWARDS_CANONICAL_CATEGORIES)

export function getRewardsCategoryLabel(category: 'all' | RewardsCanonicalCategoryId): string {
  if (category === 'all') return 'All'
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

/**
 * Filter a city's matching merchants to venues open on `dayKey`, ordered cleanly by
 * static `itinerary_slot` for manual browsing before asking the Concierge to plan a live route.
 */
export function getOpenMerchantsForCity(
  citySlug: string,
  categories: readonly RewardsCanonicalCategoryId[] = [],
  catalog: RewardsCatalog = REWARDS_CATALOG,
  dayKey: RewardsDayKey = 'weekday',
): RewardsMerchant[] {
  return getMerchantsForCity(citySlug, categories, catalog)
    .filter((m) => m.fallback_hours_by_day[dayKey].trim().toLowerCase() !== 'closed')
    .sort((a, b) => MANUAL_SLOT_ORDER[a.itinerary_slot] - MANUAL_SLOT_ORDER[b.itinerary_slot])
}

export function joinNaturalList(items: readonly string[]): string {
  if (items.length === 0) return ''
  if (items.length === 1) return items[0]!
  if (items.length === 2) return `${items[0]!} and ${items[1]!}`
  return `${items.slice(0, -1).join(', ')}, and ${items[items.length - 1]!}`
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
 * matching proxy/polyline_utils.py (_format_coord_3dp) on positive and negative half ties.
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
 * matching proxy/polyline_utils.py (_quantize_coord_3dp).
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
  if (live?.maps_uri && isAllowedGoogleMapsUrl(live.maps_uri)) {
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
