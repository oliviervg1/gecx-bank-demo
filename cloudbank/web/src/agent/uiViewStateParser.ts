// Strict schema-aligned validator for server ui_view_state payloads.
// Matches cloudbank/shared/ui_view_state.schema.json without runtime eval/new Function
// so production index.html can enforce strict `script-src 'self'` CSP.

import type { SpendingPeriod } from '../util/demoClock'
import type {
  MapsSourceItem,
  MapsSourceKind,
  RewardsArrivalLegState,
  RewardsCanonicalCategoryId,
  RewardsDistanceStatus,
  RewardsHoursStatus,
  RewardsItemState,
  RewardsItineraryLegState,
  RewardsItineraryRole,
  RewardsLocationSource,
  RewardsOriginCoords,
  RewardsPrecipType,
  RewardsTravelMode,
  RewardsViewId,
  RewardsWeatherState,
  UiMortgageSubviewId,
  UiPageId,
  UiSpendingViewId,
  UiViewStatePayload,
  WireAnomalyStatus,
} from './protocol'

const VALID_UI_PAGES = new Set<UiPageId>([
  'home',
  'spending',
  'savings',
  'mortgage',
  'rewards',
  'profile',
])
const VALID_UI_VIEWS = new Set<UiSpendingViewId>([
  'overview',
  'category',
  'vendor',
  'trend',
  'subscriptions',
])
const VALID_UI_PERIODS = new Set<SpendingPeriod>(['this_month', 'last_month', 'two_months_ago'])
const VALID_UI_CATEGORIES = new Set<string>([
  'groceries',
  'coffee_shops',
  'eating_out',
  'subscriptions',
  'transport',
  'shopping',
  'bills',
  'entertainment',
])
const VALID_UI_SUBVIEWS = new Set<UiMortgageSubviewId>(['overview', 'overpay', 'rates'])
const VALID_ANOMALY_STATUSES = new Set<WireAnomalyStatus>(['confirmed', 'unrecognised'])
const VALID_REWARDS_VIEWS = new Set<RewardsViewId>(['nearby', 'itinerary'])
const VALID_REWARDS_CANONICAL_CATEGORIES = new Set<RewardsCanonicalCategoryId>([
  'coffee_and_bakery',
  'dining',
  'food_markets',
  'shops',
  'florists',
  'wellness',
  'activities',
])
const VALID_REWARDS_LOCATION_SOURCES = new Set<RewardsLocationSource>([
  'spoken',
  'browser',
  'persona',
])
const VALID_REWARDS_TRAVEL_MODES = new Set<RewardsTravelMode>(['WALK', 'DRIVE'])
const VALID_REWARDS_DISTANCE_STATUSES = new Set<RewardsDistanceStatus>(['live', 'approximate'])
const VALID_REWARDS_HOURS_STATUSES = new Set<RewardsHoursStatus>([
  'verified',
  'unverified',
  'closed',
])
const VALID_REWARDS_ITINERARY_ROLES = new Set<RewardsItineraryRole>([
  'morning',
  'late_morning',
  'lunch',
  'afternoon',
  'dinner',
])
const VALID_REWARDS_PRECIP_TYPES = new Set<RewardsPrecipType>([
  'rain',
  'snow',
  'sleet',
  'hail',
  'precipitation',
])
const VALID_MAPS_SOURCE_KINDS = new Set<MapsSourceKind>(['place', 'route', 'weather'])

const ALLOWED_UI_STATE_KEYS = new Set<string>([
  'seq',
  'page',
  'view',
  'period',
  'category',
  'vendor',
  'highlight_vendor',
  'anomaly_status',
  'anomaly_by_vendor',
  'extra_monthly_pence',
  'custom_target_pence',
  'subview',
  'monthly_overpayment_pence',
  'lump_sum_overpayment_pence',
  'rewards_view',
  'rewards_categories',
  'rewards_city',
  'rewards_area_label',
  'rewards_location_source',
  'rewards_location_grant_id',
  'rewards_origin_coords',
  'rewards_travel_mode',
  'rewards_sample_offers',
  'rewards_out_of_area_note',
  'rewards_merchant_ids',
  'rewards_selected_merchant_id',
  'rewards_items',
  'rewards_itinerary_legs',
  'rewards_arrival_leg',
  'rewards_weather',
  'maps_sources',
])
const ALLOWED_REWARDS_ARRIVAL_LEG_KEYS = new Set<string>([
  'to_id',
  'distance_meters',
  'duration_minutes',
  'distance_status',
  'encoded_polyline',
])
const ALLOWED_REWARDS_ORIGIN_COORDS_KEYS = new Set<string>(['lat', 'lng'])
const ALLOWED_REWARDS_ITEM_KEYS = new Set<string>([
  'distance_meters',
  'duration_minutes',
  'distance_status',
  'hours_text',
  'hours_status',
  'maps_uri',
  'itinerary_role',
])
const ALLOWED_REWARDS_LEG_KEYS = new Set<string>([
  'from_id',
  'to_id',
  'distance_meters',
  'duration_minutes',
  'distance_status',
  'encoded_polyline',
])
const ALLOWED_REWARDS_WEATHER_KEYS = new Set<string>([
  'summary',
  'temp_c',
  'rain_chance_pct',
  'precip_type',
  'is_daily_high',
  'date_label',
  'indoor_hint',
])
const ALLOWED_MAPS_SOURCE_KEYS = new Set<string>(['title', 'uri', 'kind'])

// Matches forbidden angle brackets and ASCII control characters per ui_view_state.schema.json.
// eslint-disable-next-line no-control-regex
const FORBIDDEN_TEXT_CHAR_RE = /[<>\u0000-\u001f\u007f]/
// eslint-disable-next-line no-control-regex
const MAPS_URI_FORBIDDEN_RE = /(?:\.\.|%2[eE]|\\|[<>\s\u0000-\u001f\u007f])/
const SAFE_MERCHANT_ID_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SAFE_POLYLINE_RE = /^[?-~]{2,1800}$/
const MAX_PENCE = 1_000_000_000

export function isPlainObject(val: unknown): val is Record<string, unknown> {
  return typeof val === 'object' && val !== null && !Array.isArray(val)
}

function assertAllowedKeys(
  obj: Record<string, unknown>,
  allowed: ReadonlySet<string>,
  label: string,
): void {
  for (const key of Object.keys(obj)) {
    if (!allowed.has(key)) {
      throw new Error(`ui_state frame: unexpected ${label}property ${key}`)
    }
  }
}

function parseEnum<T extends string>(
  val: unknown,
  allowed: ReadonlySet<T>,
  field: string,
): T {
  if (typeof val !== 'string' || !allowed.has(val as T)) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  return val as T
}

function parseSafeString(val: unknown, field: string, maxLen: number): string {
  if (
    typeof val !== 'string' ||
    val.length < 1 ||
    val.length > maxLen ||
    FORBIDDEN_TEXT_CHAR_RE.test(val)
  ) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  return val
}

function parseSafeMerchantId(val: unknown, field: string): string {
  if (
    typeof val !== 'string' ||
    val.length < 3 ||
    val.length > 48 ||
    !SAFE_MERCHANT_ID_RE.test(val)
  ) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  return val
}

function parseBoundedInt(val: unknown, field: string, min: number, max: number): number {
  if (typeof val !== 'number' || !Number.isFinite(val) || !Number.isInteger(val)) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  if (val < min || val > max) {
    throw new Error(`ui_state frame: out-of-range ${field}`)
  }
  return val
}

function parseBoundedFloat(val: unknown, field: string, min: number, max: number): number {
  if (typeof val !== 'number' || !Number.isFinite(val) || val < min || val > max) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  return val
}

function validateGoogleMapsUrlBase(rawUrl: unknown): string | null {
  if (typeof rawUrl !== 'string' || rawUrl.length < 24 || rawUrl.length > 512) return null
  if (MAPS_URI_FORBIDDEN_RE.test(rawUrl) || !rawUrl.startsWith('https://')) return null

  let parsed: URL
  try {
    parsed = new URL(rawUrl)
  } catch {
    return null
  }
  if (
    parsed.protocol !== 'https:' ||
    parsed.username !== '' ||
    parsed.password !== '' ||
    parsed.port !== ''
  ) {
    return null
  }
  const host = parsed.hostname
  if (!host || host.endsWith('.')) return null
  // Require exact lowercase host without explicit :443 or userinfo in the raw authority.
  const authority = rawUrl.slice('https://'.length).split(/[/?#]/, 1)[0] ?? ''
  if (authority !== host) return null

  let decodedPath: string
  try {
    decodedPath = decodeURIComponent(parsed.pathname)
  } catch {
    return null
  }
  if (decodedPath.includes('\\')) return null
  if (parsed.pathname.split('/').includes('..') || decodedPath.split('/').includes('..')) {
    return null
  }
  return host
}

export function isAllowedMapsLinkUrl(rawUrl: unknown): rawUrl is string {
  const host = validateGoogleMapsUrlBase(rawUrl)
  if (!host || typeof rawUrl !== 'string') return false
  if (host === 'maps.google.com') {
    return rawUrl.startsWith('https://maps.google.com/') || rawUrl.startsWith('https://maps.google.com?')
  }
  if (host === 'www.google.com') {
    return (
      rawUrl === 'https://www.google.com/maps' ||
      rawUrl.startsWith('https://www.google.com/maps/') ||
      rawUrl.startsWith('https://www.google.com/maps?')
    )
  }
  if (host === 'maps.app.goo.gl') {
    return rawUrl.startsWith('https://maps.app.goo.gl/') || rawUrl.startsWith('https://maps.app.goo.gl?')
  }
  return false
}

export function isAllowedMapsAttributionUrl(rawUrl: unknown): rawUrl is string {
  const host = validateGoogleMapsUrlBase(rawUrl)
  if (!host || typeof rawUrl !== 'string') return false
  if (host === 'maps.google.com') {
    return rawUrl.startsWith('https://maps.google.com/') || rawUrl.startsWith('https://maps.google.com?')
  }
  if (host === 'www.google.com') {
    return (
      rawUrl === 'https://www.google.com/maps' ||
      rawUrl.startsWith('https://www.google.com/maps/') ||
      rawUrl.startsWith('https://www.google.com/maps?') ||
      rawUrl.startsWith('https://www.google.com/search?')
    )
  }
  if (host === 'maps.app.goo.gl') {
    return rawUrl.startsWith('https://maps.app.goo.gl/')
  }
  return false
}

function parseRewardsItems(raw: unknown): Record<string, RewardsItemState> {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid rewards_items')
  }
  const entries = Object.entries(raw)
  if (entries.length > 6) {
    throw new Error('ui_state frame: too many rewards_items')
  }
  const out: Record<string, RewardsItemState> = {}
  for (const [midKey, itemVal] of entries) {
    const safeMid = parseSafeMerchantId(midKey, 'rewards_items')
    if (!isPlainObject(itemVal)) {
      throw new Error('ui_state frame: invalid rewards_items entry')
    }
    assertAllowedKeys(itemVal, ALLOWED_REWARDS_ITEM_KEYS, 'rewards_items ')
    const parsedItem: RewardsItemState = {
      distance_meters: parseBoundedInt(itemVal.distance_meters, 'distance_meters', 0, 500_000),
      duration_minutes: parseBoundedInt(itemVal.duration_minutes, 'duration_minutes', 0, 1440),
      distance_status: parseEnum(
        itemVal.distance_status,
        VALID_REWARDS_DISTANCE_STATUSES,
        'rewards_items distance_status',
      ),
      hours_text: parseSafeString(itemVal.hours_text, 'hours_text', 80),
      hours_status: parseEnum(
        itemVal.hours_status,
        VALID_REWARDS_HOURS_STATUSES,
        'rewards_items hours_status',
      ),
    }
    if (itemVal.maps_uri !== undefined) {
      if (!isAllowedMapsLinkUrl(itemVal.maps_uri)) {
        throw new Error('ui_state frame: invalid rewards_items maps_uri')
      }
      parsedItem.maps_uri = itemVal.maps_uri
    }
    if (itemVal.itinerary_role !== undefined) {
      parsedItem.itinerary_role = parseEnum(
        itemVal.itinerary_role,
        VALID_REWARDS_ITINERARY_ROLES,
        'rewards_items itinerary_role',
      )
    }
    out[safeMid] = parsedItem
  }
  return out
}

interface CommonRewardsLegFields {
  distance_meters: number
  duration_minutes: number
  distance_status: RewardsDistanceStatus
  encoded_polyline?: string
}

function parseCommonRewardsLegFields(
  raw: unknown,
  allowedKeys: ReadonlySet<string>,
  label: string,
): { obj: Record<string, unknown>; common: CommonRewardsLegFields } {
  if (!isPlainObject(raw)) {
    throw new Error(`ui_state frame: invalid ${label}`)
  }
  assertAllowedKeys(raw, allowedKeys, `${label} `)
  const common: CommonRewardsLegFields = {
    distance_meters: parseBoundedInt(raw.distance_meters, `${label}.distance_meters`, 0, 500_000),
    duration_minutes: parseBoundedInt(raw.duration_minutes, `${label}.duration_minutes`, 0, 1440),
    distance_status: parseEnum(
      raw.distance_status,
      VALID_REWARDS_DISTANCE_STATUSES,
      `${label} distance_status`,
    ),
  }
  if (raw.encoded_polyline !== undefined) {
    if (typeof raw.encoded_polyline !== 'string' || !SAFE_POLYLINE_RE.test(raw.encoded_polyline)) {
      throw new Error(`ui_state frame: invalid ${label} encoded_polyline`)
    }
    common.encoded_polyline = raw.encoded_polyline
  }
  return { obj: raw, common }
}

function parseRewardsItineraryLegs(raw: unknown): RewardsItineraryLegState[] {
  if (!Array.isArray(raw) || raw.length > 5) {
    throw new Error('ui_state frame: invalid rewards_itinerary_legs')
  }
  return raw.map((legVal) => {
    const { obj, common } = parseCommonRewardsLegFields(
      legVal,
      ALLOWED_REWARDS_LEG_KEYS,
      'rewards_itinerary_legs',
    )
    return {
      from_id: parseSafeMerchantId(obj.from_id, 'from_id'),
      to_id: parseSafeMerchantId(obj.to_id, 'to_id'),
      ...common,
    }
  })
}

function parseRewardsArrivalLeg(raw: unknown): RewardsArrivalLegState {
  const { obj, common } = parseCommonRewardsLegFields(
    raw,
    ALLOWED_REWARDS_ARRIVAL_LEG_KEYS,
    'rewards_arrival_leg',
  )
  return {
    to_id: parseSafeMerchantId(obj.to_id, 'rewards_arrival_leg.to_id'),
    ...common,
  }
}

function parseRewardsOriginCoords(raw: unknown): RewardsOriginCoords {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid rewards_origin_coords')
  }
  assertAllowedKeys(raw, ALLOWED_REWARDS_ORIGIN_COORDS_KEYS, 'rewards_origin_coords ')
  return {
    lat: parseBoundedFloat(raw.lat, 'rewards_origin_coords.lat', -90, 90),
    lng: parseBoundedFloat(raw.lng, 'rewards_origin_coords.lng', -180, 180),
  }
}

function parseRewardsCategories(raw: unknown): RewardsCanonicalCategoryId[] {
  if (!Array.isArray(raw) || raw.length > 7) {
    throw new Error('ui_state frame: invalid rewards_categories')
  }
  const seen = new Set<RewardsCanonicalCategoryId>()
  const out: RewardsCanonicalCategoryId[] = []
  for (const item of raw) {
    const slug = parseEnum(item, VALID_REWARDS_CANONICAL_CATEGORIES, 'rewards_categories item')
    if (seen.has(slug)) {
      throw new Error('ui_state frame: duplicate rewards_categories item')
    }
    seen.add(slug)
    out.push(slug)
  }
  return out
}

function parseRewardsWeather(raw: unknown): RewardsWeatherState {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid rewards_weather')
  }
  assertAllowedKeys(raw, ALLOWED_REWARDS_WEATHER_KEYS, 'rewards_weather ')
  const parsed: RewardsWeatherState = {
    summary: parseSafeString(raw.summary, 'rewards_weather.summary', 80),
    temp_c: parseBoundedInt(raw.temp_c, 'rewards_weather.temp_c', -40, 60),
    rain_chance_pct: parseBoundedInt(raw.rain_chance_pct, 'rewards_weather.rain_chance_pct', 0, 100),
    date_label: parseSafeString(raw.date_label, 'rewards_weather.date_label', 40),
    indoor_hint: parseSafeString(raw.indoor_hint, 'rewards_weather.indoor_hint', 120),
  }
  if (raw.precip_type !== undefined) {
    parsed.precip_type = parseEnum(
      raw.precip_type,
      VALID_REWARDS_PRECIP_TYPES,
      'rewards_weather.precip_type',
    )
  }
  if (raw.is_daily_high !== undefined) {
    if (typeof raw.is_daily_high !== 'boolean') {
      throw new Error('ui_state frame: invalid rewards_weather.is_daily_high')
    }
    parsed.is_daily_high = raw.is_daily_high
  }
  return parsed
}

function parseMapsSources(raw: unknown): MapsSourceItem[] {
  if (!Array.isArray(raw) || raw.length > 16) {
    throw new Error('ui_state frame: invalid maps_sources')
  }
  return raw.map((item) => {
    if (!isPlainObject(item)) {
      throw new Error('ui_state frame: invalid maps_sources entry')
    }
    assertAllowedKeys(item, ALLOWED_MAPS_SOURCE_KEYS, 'maps_sources ')
    if (!isAllowedMapsAttributionUrl(item.uri)) {
      throw new Error('ui_state frame: invalid maps_sources uri')
    }
    return {
      title: parseSafeString(item.title, 'maps_sources.title', 120),
      uri: item.uri,
      kind: parseEnum(item.kind, VALID_MAPS_SOURCE_KINDS, 'maps_sources kind'),
    }
  })
}

export function parseUiViewStatePayload(raw: unknown): UiViewStatePayload {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid state')
  }
  assertAllowedKeys(raw, ALLOWED_UI_STATE_KEYS, '')
  const page = parseEnum(raw.page, VALID_UI_PAGES, 'state')
  const seq = parseBoundedInt(raw.seq, 'seq', 1, 1_000_000)

  const out: UiViewStatePayload = { seq, page }

  if (raw.view !== undefined) {
    out.view = parseEnum(raw.view, VALID_UI_VIEWS, 'view')
  }
  if (raw.period !== undefined) {
    out.period = parseEnum(raw.period, VALID_UI_PERIODS, 'period')
  }
  if (raw.category !== undefined) {
    out.category = parseEnum(raw.category, VALID_UI_CATEGORIES, 'category')
  }
  if (raw.vendor !== undefined) {
    out.vendor = parseSafeString(raw.vendor, 'vendor', 120)
  }
  if (raw.highlight_vendor !== undefined) {
    out.highlight_vendor = parseSafeString(raw.highlight_vendor, 'highlight_vendor', 120)
  }
  if (raw.anomaly_status !== undefined) {
    out.anomaly_status = parseEnum(raw.anomaly_status, VALID_ANOMALY_STATUSES, 'anomaly_status')
  }
  if (raw.anomaly_by_vendor !== undefined) {
    if (!isPlainObject(raw.anomaly_by_vendor)) {
      throw new Error('ui_state frame: invalid anomaly_by_vendor')
    }
    const byVendor: Record<string, WireAnomalyStatus> = {}
    for (const [vendorKey, statusVal] of Object.entries(raw.anomaly_by_vendor)) {
      byVendor[parseSafeString(vendorKey, 'anomaly_by_vendor', 120)] = parseEnum(
        statusVal,
        VALID_ANOMALY_STATUSES,
        'anomaly_by_vendor status',
      )
    }
    out.anomaly_by_vendor = byVendor
  }
  if (raw.extra_monthly_pence !== undefined) {
    out.extra_monthly_pence = parseBoundedInt(
      raw.extra_monthly_pence,
      'extra_monthly_pence',
      0,
      MAX_PENCE,
    )
  }
  if (raw.custom_target_pence !== undefined) {
    out.custom_target_pence = parseBoundedInt(
      raw.custom_target_pence,
      'custom_target_pence',
      0,
      MAX_PENCE,
    )
  }
  if (raw.subview !== undefined) {
    out.subview = parseEnum(raw.subview, VALID_UI_SUBVIEWS, 'subview')
  }
  if (raw.monthly_overpayment_pence !== undefined) {
    out.monthly_overpayment_pence = parseBoundedInt(
      raw.monthly_overpayment_pence,
      'monthly_overpayment_pence',
      0,
      MAX_PENCE,
    )
  }
  if (raw.lump_sum_overpayment_pence !== undefined) {
    out.lump_sum_overpayment_pence = parseBoundedInt(
      raw.lump_sum_overpayment_pence,
      'lump_sum_overpayment_pence',
      0,
      MAX_PENCE,
    )
  }
  if (raw.rewards_view !== undefined) {
    out.rewards_view = parseEnum(raw.rewards_view, VALID_REWARDS_VIEWS, 'rewards_view')
  }
  if (raw.rewards_categories !== undefined) {
    out.rewards_categories = parseRewardsCategories(raw.rewards_categories)
  }
  if (raw.rewards_city !== undefined) {
    out.rewards_city = parseSafeString(raw.rewards_city, 'rewards_city', 60)
  }
  if (raw.rewards_area_label !== undefined) {
    out.rewards_area_label = parseSafeString(raw.rewards_area_label, 'rewards_area_label', 120)
  }
  if (raw.rewards_location_source !== undefined) {
    out.rewards_location_source = parseEnum(
      raw.rewards_location_source,
      VALID_REWARDS_LOCATION_SOURCES,
      'rewards_location_source',
    )
  }
  if (raw.rewards_location_grant_id !== undefined) {
    out.rewards_location_grant_id = parseBoundedInt(
      raw.rewards_location_grant_id,
      'rewards_location_grant_id',
      1,
      1_000_000,
    )
  }
  if (raw.rewards_origin_coords !== undefined) {
    out.rewards_origin_coords = parseRewardsOriginCoords(raw.rewards_origin_coords)
  }
  if (raw.rewards_travel_mode !== undefined) {
    out.rewards_travel_mode = parseEnum(
      raw.rewards_travel_mode,
      VALID_REWARDS_TRAVEL_MODES,
      'rewards_travel_mode',
    )
  }
  if (raw.rewards_sample_offers !== undefined) {
    if (typeof raw.rewards_sample_offers !== 'boolean') {
      throw new Error('ui_state frame: invalid rewards_sample_offers')
    }
    out.rewards_sample_offers = raw.rewards_sample_offers
  }
  if (raw.rewards_out_of_area_note !== undefined) {
    out.rewards_out_of_area_note = parseSafeString(
      raw.rewards_out_of_area_note,
      'rewards_out_of_area_note',
      180,
    )
  }
  if (raw.rewards_merchant_ids !== undefined) {
    if (!Array.isArray(raw.rewards_merchant_ids) || raw.rewards_merchant_ids.length > 6) {
      throw new Error('ui_state frame: invalid rewards_merchant_ids')
    }
    out.rewards_merchant_ids = raw.rewards_merchant_ids.map((id) =>
      parseSafeMerchantId(id, 'rewards_merchant_ids'),
    )
  }
  if (raw.rewards_selected_merchant_id !== undefined) {
    out.rewards_selected_merchant_id = parseSafeMerchantId(
      raw.rewards_selected_merchant_id,
      'rewards_selected_merchant_id',
    )
  }
  if (raw.rewards_items !== undefined) {
    out.rewards_items = parseRewardsItems(raw.rewards_items)
  }
  if (raw.rewards_itinerary_legs !== undefined) {
    out.rewards_itinerary_legs = parseRewardsItineraryLegs(raw.rewards_itinerary_legs)
  }
  if (raw.rewards_arrival_leg !== undefined) {
    out.rewards_arrival_leg = parseRewardsArrivalLeg(raw.rewards_arrival_leg)
  }
  if (raw.rewards_weather !== undefined) {
    out.rewards_weather = parseRewardsWeather(raw.rewards_weather)
  }
  if (raw.maps_sources !== undefined) {
    out.maps_sources = parseMapsSources(raw.maps_sources)
  }

  // Cross-field privacy & grant correlation invariants matching ui_view_state.schema.json.
  if (out.rewards_location_source === 'browser') {
    if (out.rewards_location_grant_id === undefined) {
      throw new Error(
        'ui_state frame: browser rewards_location_source requires rewards_location_grant_id',
      )
    }
    if (out.rewards_origin_coords !== undefined) {
      throw new Error(
        'ui_state frame: rewards_origin_coords is forbidden when rewards_location_source is browser',
      )
    }
  } else if (out.rewards_location_grant_id !== undefined) {
    throw new Error(
      'ui_state frame: rewards_location_grant_id is only permitted when rewards_location_source is browser',
    )
  }
  if (out.rewards_origin_coords !== undefined && out.rewards_location_source === undefined) {
    throw new Error(
      'ui_state frame: rewards_origin_coords requires explicit non-browser rewards_location_source',
    )
  }
  if (out.rewards_arrival_leg !== undefined && out.rewards_location_source === undefined) {
    throw new Error(
      'ui_state frame: rewards_arrival_leg requires explicit rewards_location_source',
    )
  }

  return out
}
