// Typed loader and pure helpers over shared/rewards_merchants.json.
// Never hardcodes discount percentages, city names, or venue IDs so swapping
// rewards_merchants.json to a private partner_pilot list works cleanly.

import rawRewardsCatalog from '../../../shared/rewards_merchants.json'
import {
  isAllowedMapsLinkUrl,
  type PersonaId,
  type RewardsCategoryId,
  type RewardsItemState,
  type RewardsTravelMode,
} from '../agent/protocol'

export type RewardsCatalogMode = 'sample_demo' | 'partner_pilot'
export type RewardsItinerarySlot = 'morning' | 'late_morning' | 'lunch' | 'afternoon'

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
  category: Exclude<RewardsCategoryId, 'all'>
  offer_title: string
  discount_pct: number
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

export const REWARDS_CATEGORY_OPTIONS: ReadonlyArray<{
  id: RewardsCategoryId
  label: string
}> = [
  { id: 'all', label: 'All' },
  { id: 'food_and_drink', label: 'Food & Drink' },
  { id: 'florists', label: 'Florists' },
  { id: 'shops', label: 'Shops' },
  { id: 'activities', label: 'Activities' },
]

export const ITINERARY_SLOT_LABELS: Record<RewardsItinerarySlot, string> = {
  morning: 'Morning',
  late_morning: 'Late morning',
  lunch: 'Lunch',
  afternoon: 'Afternoon',
}

const SLOT_ORDER: Record<RewardsItinerarySlot, number> = {
  morning: 0,
  late_morning: 1,
  lunch: 2,
  afternoon: 3,
}

export function getRewardsCategoryLabel(category: RewardsCategoryId): string {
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

export function resolveCitySlug(
  cityInput: string | undefined,
  fallbackPersona: PersonaId,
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
  return getDefaultCitySlugForPersona(fallbackPersona, catalog)
}

export function getMerchantById(
  id: string,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant | undefined {
  return catalog.merchants.find((m) => m.id === id)
}

export function getMerchantsForCity(
  citySlug: string,
  category: RewardsCategoryId = 'all',
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant[] {
  return catalog.merchants.filter(
    (m) => m.city === citySlug && (category === 'all' || m.category === category),
  )
}

const ITINERARY_SLOTS_IN_ORDER: readonly RewardsItinerarySlot[] = [
  'morning',
  'late_morning',
  'lunch',
  'afternoon',
]

export function buildManualItinerary(
  citySlug: string,
  catalog: RewardsCatalog = REWARDS_CATALOG,
): RewardsMerchant[] {
  const cityMerchants = getMerchantsForCity(citySlug, 'all', catalog)
  if (cityMerchants.length === 0) return []
  const saturdayOpen = cityMerchants.filter(
    (m) => m.fallback_hours_by_day.saturday.trim().toLowerCase() !== 'closed',
  )
  if (saturdayOpen.length === 0) return []

  const picked: RewardsMerchant[] = []
  const pickedIds = new Set<string>()

  // Pass 1: pick the first Saturday-open merchant in catalogue order for each distinct slot
  // (exact 1:1 parity with assist_rewards._select_itinerary_stops).
  for (const slot of ITINERARY_SLOTS_IN_ORDER) {
    if (picked.length >= 4) break
    const firstInSlot = saturdayOpen.find(
      (m) => m.itinerary_slot === slot && !pickedIds.has(m.id),
    )
    if (firstInSlot) {
      picked.push(firstInSlot)
      pickedIds.add(firstInSlot.id)
    }
  }

  // Pass 2: top up to 4 stops in catalogue order, then stable-sort by slot order.
  for (const m of saturdayOpen) {
    if (picked.length >= 4) break
    if (!pickedIds.has(m.id)) {
      picked.push(m)
      pickedIds.add(m.id)
    }
  }
  return picked.sort((a, b) => SLOT_ORDER[a.itinerary_slot] - SLOT_ORDER[b.itinerary_slot])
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

export function formatOfferSummary(
  catalog: RewardsCatalog = REWARDS_CATALOG,
  merchants: readonly RewardsMerchant[] = catalog.merchants,
): string {
  const isSample = catalog.catalog_mode === 'sample_demo'
  if (merchants.length === 0) {
    return isSample ? 'Sample local offers' : 'Local partner offers'
  }
  let minPct = Infinity
  let maxPct = -Infinity
  for (const m of merchants) {
    if (m.discount_pct < minPct) minPct = m.discount_pct
    if (m.discount_pct > maxPct) maxPct = m.discount_pct
  }
  const rateText = minPct === maxPct ? `${minPct}%` : `${minPct}–${maxPct}%`
  return isSample ? `Sample ${rateText} offers` : `${rateText} partner offers`
}

export function formatOfferBadge(merchant: RewardsMerchant): string {
  return `${merchant.discount_pct}% off`
}

export function formatOfferDetail(merchant: RewardsMerchant): string {
  return `${merchant.discount_pct}% off ${merchant.offer_title}`
}

export function estimateCombinedSavingsPence(merchants: readonly RewardsMerchant[]): number {
  let total = 0
  for (const m of merchants) {
    // Exact integer half-up rounding matching backend _half_up(typical_spend_pence * discount_pct / 100).
    total += Math.floor((m.typical_spend_pence * m.discount_pct + 50) / 100)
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
