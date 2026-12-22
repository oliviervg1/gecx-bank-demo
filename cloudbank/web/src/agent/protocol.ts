// Browser-to-proxy WebSocket wire protocol.
// Validated against cloudbank/shared/ws_protocol.schema.json in both Vitest and Pytest.

import type { SpendCategory } from '../data/fixture'
import type { SpendingPeriod } from '../util/demoClock'

export const MAX_AUDIO_B64_LEN = 87_384
export const MAX_CLIENT_TEXT_CHARS = 8_192
export const CLIENT_PROTOCOL_VERSION = 2

export type PersonaId = 'chloe' | 'david' | 'tom' | 'sarah'
export type TimeOfDay = 'morning' | 'afternoon' | 'evening'

export type UiPageId = 'home' | 'spending' | 'savings' | 'mortgage' | 'rewards' | 'profile'
export type UiSpendingViewId = 'overview' | 'category' | 'vendor' | 'trend' | 'subscriptions'
export type UiMortgageSubviewId = 'overview' | 'overpay' | 'rates'
export type WireAnomalyStatus = 'confirmed' | 'unrecognised'

export type RewardsViewId = 'nearby' | 'itinerary'
export type RewardsCanonicalCategoryId =
  | 'coffee_and_bakery'
  | 'dining'
  | 'food_markets'
  | 'shops'
  | 'florists'
  | 'wellness'
  | 'activities'
export type RewardsCategoryId = 'all' | 'food_and_drink' | RewardsCanonicalCategoryId
export type RewardsLocationSource = 'spoken' | 'browser' | 'persona'
export type RewardsTravelMode = 'WALK' | 'DRIVE'
export type RewardsDistanceStatus = 'live' | 'approximate'
export type RewardsHoursStatus = 'verified' | 'unverified' | 'closed'
export type RewardsItineraryRole = 'morning' | 'late_morning' | 'lunch' | 'afternoon' | 'dinner'
export type RewardsPrecipType = 'rain' | 'snow' | 'sleet' | 'hail' | 'precipitation'
export type MapsSourceKind = 'place' | 'route' | 'weather'

export interface RewardsItemState {
  distance_meters: number
  duration_minutes: number
  distance_status: RewardsDistanceStatus
  hours_text: string
  hours_status: RewardsHoursStatus
  maps_uri?: string
  itinerary_role?: RewardsItineraryRole
}

export interface RewardsItineraryLegState {
  from_id: string
  to_id: string
  distance_meters: number
  duration_minutes: number
  distance_status: RewardsDistanceStatus
  encoded_polyline?: string
}

export interface RewardsArrivalLegState {
  to_id: string
  distance_meters: number
  duration_minutes: number
  distance_status: RewardsDistanceStatus
  encoded_polyline?: string
}

export interface RewardsOriginCoords {
  lat: number
  lng: number
}

export interface RewardsWeatherState {
  summary: string
  temp_c: number
  rain_chance_pct: number
  precip_type?: RewardsPrecipType
  is_daily_high?: boolean
  date_label: string
  indoor_hint: string
}

export interface MapsSourceItem {
  title: string
  uri: string
  kind: MapsSourceKind
}

export interface UiViewStatePayload {
  seq: number
  page: UiPageId
  view?: UiSpendingViewId
  period?: SpendingPeriod
  category?: SpendCategory | string
  vendor?: string
  highlight_vendor?: string
  anomaly_status?: WireAnomalyStatus
  anomaly_by_vendor?: Record<string, WireAnomalyStatus>
  extra_monthly_pence?: number
  custom_target_pence?: number
  subview?: UiMortgageSubviewId
  monthly_overpayment_pence?: number
  lump_sum_overpayment_pence?: number
  rewards_view?: RewardsViewId
  rewards_category?: RewardsCategoryId
  rewards_categories?: RewardsCanonicalCategoryId[]
  rewards_city?: string
  rewards_area_label?: string
  rewards_location_source?: RewardsLocationSource
  rewards_location_grant_id?: number
  rewards_origin_coords?: RewardsOriginCoords
  rewards_travel_mode?: RewardsTravelMode
  rewards_sample_offers?: boolean
  rewards_out_of_area_note?: string
  rewards_merchant_ids?: string[]
  rewards_selected_merchant_id?: string
  rewards_items?: Record<string, RewardsItemState>
  rewards_itinerary_legs?: RewardsItineraryLegState[]
  rewards_arrival_leg?: RewardsArrivalLegState
  rewards_weather?: RewardsWeatherState
  maps_sources?: MapsSourceItem[]
}

export interface ClientStartMsg {
  type: 'start'
  persona: PersonaId
  timeOfDay?: TimeOfDay
  demoDate?: string
  sessionId?: string | null
  lastUiSeq?: number | null
  clientVersion?: number
}

export interface ClientLocationMsg {
  type: 'location'
  lat: number | null
  lng: number | null
  resetOverride?: boolean
  grantId?: number | null
}

export type ClientMsg =
  | ClientStartMsg
  | { type: 'audio'; data: string }
  | { type: 'text'; text: string }
  | ClientLocationMsg
  | { type: 'stop' }

export interface ServerReadyMsg {
  type: 'ready'
  sessionId: string
}

export interface ServerTranscriptMsg {
  type: 'transcript'
  text: string
  isFinal: boolean
}

export interface ServerTextMsg {
  type: 'text'
  text: string
  partial: boolean
}

export interface ServerAudioMsg {
  type: 'audio'
  data: string
}

export interface ServerUiStateMsg {
  type: 'ui_state'
  state: UiViewStatePayload
  tier: 1 | 2 | 3
}

export interface ServerTurnDiagnosticsMsg {
  type: 'turn_diagnostics'
  turnIndex?: number
  agentTransfers: Array<Record<string, unknown>>
}

export interface ServerSearchSuggestionsMsg {
  type: 'search_suggestions'
  htmls: string[]
  webSearchQueries: string[]
  citations: Array<Record<string, unknown>>
}

export interface ServerTurnCompleteMsg {
  type: 'turn_complete'
  turnIndex?: number
}

export interface ServerGoAwayMsg {
  type: 'go_away'
  sessionId: string
}

export interface ServerSessionExpiredMsg {
  type: 'session_expired'
  message: string
}

export interface ServerInterruptMsg {
  type: 'interrupt'
}

export interface ServerEndMsg {
  type: 'end'
}

export interface ServerErrorMsg {
  type: 'error'
  message: string
  field?: string
}

export type ServerMsg =
  | ServerReadyMsg
  | ServerTranscriptMsg
  | ServerTextMsg
  | ServerAudioMsg
  | ServerUiStateMsg
  | ServerTurnDiagnosticsMsg
  | ServerSearchSuggestionsMsg
  | ServerTurnCompleteMsg
  | ServerGoAwayMsg
  | ServerSessionExpiredMsg
  | ServerInterruptMsg
  | ServerEndMsg
  | ServerErrorMsg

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
const VALID_REWARDS_CATEGORIES = new Set<RewardsCategoryId>([
  'all',
  'food_and_drink',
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
  'rewards_category',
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

// Matches forbidden angle brackets and ASCII control characters per ws_protocol.schema.json.
// eslint-disable-next-line no-control-regex
const FORBIDDEN_VENDOR_CHAR_RE = /[<>\u0000-\u001f\u007f]/
// eslint-disable-next-line no-control-regex
const MAPS_URI_FORBIDDEN_RE = /(?:\.\.|%2[eE]|\\|[<>\s\u0000-\u001f\u007f])/
const SAFE_MERCHANT_ID_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SAFE_POLYLINE_RE = /^[?-~]{2,1800}$/

function isPlainObject(val: unknown): val is Record<string, unknown> {
  return typeof val === 'object' && val !== null && !Array.isArray(val)
}

function isValidUiPage(val: unknown): val is UiPageId {
  return typeof val === 'string' && VALID_UI_PAGES.has(val as UiPageId)
}

function isValidUiView(val: unknown): val is UiSpendingViewId {
  return typeof val === 'string' && VALID_UI_VIEWS.has(val as UiSpendingViewId)
}

function isValidUiPeriod(val: unknown): val is SpendingPeriod {
  return typeof val === 'string' && VALID_UI_PERIODS.has(val as SpendingPeriod)
}

function isValidUiSubview(val: unknown): val is UiMortgageSubviewId {
  return typeof val === 'string' && VALID_UI_SUBVIEWS.has(val as UiMortgageSubviewId)
}

function isValidAnomalyStatus(val: unknown): val is WireAnomalyStatus {
  return val === 'confirmed' || val === 'unrecognised'
}

function parseBoundedPence(val: unknown, field: string): number {
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  const truncated = Math.trunc(val)
  if (truncated < 0 || truncated > 1_000_000_000) {
    throw new Error(`ui_state frame: out-of-range ${field}`)
  }
  return truncated
}

function parseSafeString(val: unknown, field: string, maxLen: number): string {
  if (
    typeof val !== 'string' ||
    val.length < 1 ||
    val.length > maxLen ||
    FORBIDDEN_VENDOR_CHAR_RE.test(val)
  ) {
    throw new Error(`ui_state frame: invalid ${field}`)
  }
  return val
}

function parseSafeVendorString(val: unknown, field: string): string {
  return parseSafeString(val, field, 120)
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

function validateGoogleMapsUrlBase(rawUrl: unknown): string | null {
  if (typeof rawUrl !== 'string') return null
  if (rawUrl.length < 24 || rawUrl.length > 512) return null
  if (MAPS_URI_FORBIDDEN_RE.test(rawUrl)) return null
  if (!rawUrl.startsWith('https://')) return null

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
    for (const k of Object.keys(itemVal)) {
      if (!ALLOWED_REWARDS_ITEM_KEYS.has(k)) {
        throw new Error(`ui_state frame: unexpected rewards_items property ${k}`)
      }
    }
    const distStatus = itemVal.distance_status
    if (
      typeof distStatus !== 'string' ||
      !VALID_REWARDS_DISTANCE_STATUSES.has(distStatus as RewardsDistanceStatus)
    ) {
      throw new Error('ui_state frame: invalid rewards_items distance_status')
    }
    const hoursStatus = itemVal.hours_status
    if (
      typeof hoursStatus !== 'string' ||
      !VALID_REWARDS_HOURS_STATUSES.has(hoursStatus as RewardsHoursStatus)
    ) {
      throw new Error('ui_state frame: invalid rewards_items hours_status')
    }
    const parsedItem: RewardsItemState = {
      distance_meters: parseBoundedInt(itemVal.distance_meters, 'distance_meters', 0, 500_000),
      duration_minutes: parseBoundedInt(itemVal.duration_minutes, 'duration_minutes', 0, 1440),
      distance_status: distStatus as RewardsDistanceStatus,
      hours_text: parseSafeString(itemVal.hours_text, 'hours_text', 80),
      hours_status: hoursStatus as RewardsHoursStatus,
    }
    if (itemVal.maps_uri !== undefined) {
      if (!isAllowedMapsLinkUrl(itemVal.maps_uri)) {
        throw new Error('ui_state frame: invalid rewards_items maps_uri')
      }
      parsedItem.maps_uri = itemVal.maps_uri
    }
    if (itemVal.itinerary_role !== undefined) {
      const roleVal = itemVal.itinerary_role
      if (
        typeof roleVal !== 'string' ||
        !VALID_REWARDS_ITINERARY_ROLES.has(roleVal as RewardsItineraryRole)
      ) {
        throw new Error('ui_state frame: invalid rewards_items itinerary_role')
      }
      parsedItem.itinerary_role = roleVal as RewardsItineraryRole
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
  allowedKeys: Set<string>,
  label: string,
): { obj: Record<string, unknown>; common: CommonRewardsLegFields } {
  if (!isPlainObject(raw)) {
    throw new Error(`ui_state frame: invalid ${label}`)
  }
  for (const k of Object.keys(raw)) {
    if (!allowedKeys.has(k)) {
      throw new Error(`ui_state frame: unexpected ${label} property ${k}`)
    }
  }
  const distStatus = raw.distance_status
  if (
    typeof distStatus !== 'string' ||
    !VALID_REWARDS_DISTANCE_STATUSES.has(distStatus as RewardsDistanceStatus)
  ) {
    throw new Error(`ui_state frame: invalid ${label} distance_status`)
  }
  const common: CommonRewardsLegFields = {
    distance_meters: parseBoundedInt(raw.distance_meters, `${label}.distance_meters`, 0, 500_000),
    duration_minutes: parseBoundedInt(raw.duration_minutes, `${label}.duration_minutes`, 0, 1440),
    distance_status: distStatus as RewardsDistanceStatus,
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
  for (const k of Object.keys(raw)) {
    if (!ALLOWED_REWARDS_ORIGIN_COORDS_KEYS.has(k)) {
      throw new Error(`ui_state frame: unexpected rewards_origin_coords property ${k}`)
    }
  }
  if (
    typeof raw.lat !== 'number' ||
    !Number.isFinite(raw.lat) ||
    raw.lat < -90 ||
    raw.lat > 90
  ) {
    throw new Error('ui_state frame: invalid rewards_origin_coords.lat')
  }
  if (
    typeof raw.lng !== 'number' ||
    !Number.isFinite(raw.lng) ||
    raw.lng < -180 ||
    raw.lng > 180
  ) {
    throw new Error('ui_state frame: invalid rewards_origin_coords.lng')
  }
  return { lat: raw.lat, lng: raw.lng }
}

function parseRewardsCategories(raw: unknown): RewardsCanonicalCategoryId[] {
  if (!Array.isArray(raw) || raw.length > 7) {
    throw new Error('ui_state frame: invalid rewards_categories')
  }
  const seen = new Set<RewardsCanonicalCategoryId>()
  const out: RewardsCanonicalCategoryId[] = []
  for (const item of raw) {
    if (
      typeof item !== 'string' ||
      !VALID_REWARDS_CANONICAL_CATEGORIES.has(item as RewardsCanonicalCategoryId)
    ) {
      throw new Error('ui_state frame: invalid rewards_categories item')
    }
    const slug = item as RewardsCanonicalCategoryId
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
  for (const k of Object.keys(raw)) {
    if (!ALLOWED_REWARDS_WEATHER_KEYS.has(k)) {
      throw new Error(`ui_state frame: unexpected rewards_weather property ${k}`)
    }
  }
  const parsed: RewardsWeatherState = {
    summary: parseSafeString(raw.summary, 'rewards_weather.summary', 80),
    temp_c: parseBoundedInt(raw.temp_c, 'rewards_weather.temp_c', -40, 60),
    rain_chance_pct: parseBoundedInt(raw.rain_chance_pct, 'rewards_weather.rain_chance_pct', 0, 100),
    date_label: parseSafeString(raw.date_label, 'rewards_weather.date_label', 40),
    indoor_hint: parseSafeString(raw.indoor_hint, 'rewards_weather.indoor_hint', 120),
  }
  if (raw.precip_type !== undefined) {
    if (
      typeof raw.precip_type !== 'string' ||
      !VALID_REWARDS_PRECIP_TYPES.has(raw.precip_type as RewardsPrecipType)
    ) {
      throw new Error('ui_state frame: invalid rewards_weather.precip_type')
    }
    parsed.precip_type = raw.precip_type as RewardsPrecipType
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
    for (const k of Object.keys(item)) {
      if (!ALLOWED_MAPS_SOURCE_KEYS.has(k)) {
        throw new Error(`ui_state frame: unexpected maps_sources property ${k}`)
      }
    }
    if (!isAllowedMapsAttributionUrl(item.uri)) {
      throw new Error('ui_state frame: invalid maps_sources uri')
    }
    if (
      typeof item.kind !== 'string' ||
      !VALID_MAPS_SOURCE_KINDS.has(item.kind as MapsSourceKind)
    ) {
      throw new Error('ui_state frame: invalid maps_sources kind')
    }
    return {
      title: parseSafeString(item.title, 'maps_sources.title', 120),
      uri: item.uri,
      kind: item.kind as MapsSourceKind,
    }
  })
}

export function parseUiViewStatePayload(raw: unknown): UiViewStatePayload {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid state')
  }
  for (const key of Object.keys(raw)) {
    if (!ALLOWED_UI_STATE_KEYS.has(key)) {
      throw new Error(`ui_state frame: unexpected property ${key}`)
    }
  }
  if (!isValidUiPage(raw.page)) {
    throw new Error('ui_state frame: invalid state')
  }
  if (typeof raw.seq !== 'number' || !Number.isFinite(raw.seq)) {
    throw new Error('ui_state frame: invalid state')
  }
  const seq = Math.trunc(raw.seq)
  if (seq < 1 || seq > 1_000_000) {
    throw new Error('ui_state frame: invalid seq')
  }

  const out: UiViewStatePayload = {
    seq,
    page: raw.page,
  }

  if (raw.view !== undefined) {
    if (!isValidUiView(raw.view)) {
      throw new Error('ui_state frame: invalid view')
    }
    out.view = raw.view
  }
  if (raw.period !== undefined) {
    if (!isValidUiPeriod(raw.period)) {
      throw new Error('ui_state frame: invalid period')
    }
    out.period = raw.period
  }
  if (raw.category !== undefined) {
    if (typeof raw.category !== 'string' || !VALID_UI_CATEGORIES.has(raw.category)) {
      throw new Error('ui_state frame: invalid category')
    }
    out.category = raw.category
  }
  if (raw.vendor !== undefined) {
    out.vendor = parseSafeVendorString(raw.vendor, 'vendor')
  }
  if (raw.highlight_vendor !== undefined) {
    out.highlight_vendor = parseSafeVendorString(raw.highlight_vendor, 'highlight_vendor')
  }
  if (raw.anomaly_status !== undefined) {
    if (!isValidAnomalyStatus(raw.anomaly_status)) {
      throw new Error('ui_state frame: invalid anomaly_status')
    }
    out.anomaly_status = raw.anomaly_status
  }
  if (raw.anomaly_by_vendor !== undefined) {
    if (!isPlainObject(raw.anomaly_by_vendor)) {
      throw new Error('ui_state frame: invalid anomaly_by_vendor')
    }
    const byVendor: Record<string, WireAnomalyStatus> = {}
    for (const [vendorKey, statusVal] of Object.entries(raw.anomaly_by_vendor)) {
      const safeKey = parseSafeVendorString(vendorKey, 'anomaly_by_vendor')
      if (!isValidAnomalyStatus(statusVal)) {
        throw new Error('ui_state frame: invalid anomaly_by_vendor status')
      }
      byVendor[safeKey] = statusVal
    }
    out.anomaly_by_vendor = byVendor
  }
  if (raw.extra_monthly_pence !== undefined) {
    out.extra_monthly_pence = parseBoundedPence(raw.extra_monthly_pence, 'extra_monthly_pence')
  }
  if (raw.custom_target_pence !== undefined) {
    out.custom_target_pence = parseBoundedPence(raw.custom_target_pence, 'custom_target_pence')
  }
  if (raw.subview !== undefined) {
    if (!isValidUiSubview(raw.subview)) {
      throw new Error('ui_state frame: invalid subview')
    }
    out.subview = raw.subview
  }
  if (raw.monthly_overpayment_pence !== undefined) {
    out.monthly_overpayment_pence = parseBoundedPence(
      raw.monthly_overpayment_pence,
      'monthly_overpayment_pence',
    )
  }
  if (raw.lump_sum_overpayment_pence !== undefined) {
    out.lump_sum_overpayment_pence = parseBoundedPence(
      raw.lump_sum_overpayment_pence,
      'lump_sum_overpayment_pence',
    )
  }
  if (raw.rewards_view !== undefined) {
    if (
      typeof raw.rewards_view !== 'string' ||
      !VALID_REWARDS_VIEWS.has(raw.rewards_view as RewardsViewId)
    ) {
      throw new Error('ui_state frame: invalid rewards_view')
    }
    out.rewards_view = raw.rewards_view as RewardsViewId
  }
  if (raw.rewards_category !== undefined) {
    if (
      typeof raw.rewards_category !== 'string' ||
      !VALID_REWARDS_CATEGORIES.has(raw.rewards_category as RewardsCategoryId)
    ) {
      throw new Error('ui_state frame: invalid rewards_category')
    }
    out.rewards_category = raw.rewards_category as RewardsCategoryId
  }
  if (raw.rewards_categories !== undefined) {
    out.rewards_categories = parseRewardsCategories(raw.rewards_categories)
  } else if (out.rewards_category !== undefined) {
    if (out.rewards_category === 'all') {
      out.rewards_categories = []
    } else if (out.rewards_category === 'food_and_drink') {
      out.rewards_categories = ['coffee_and_bakery', 'dining']
    } else {
      out.rewards_categories = [out.rewards_category]
    }
  }
  if (raw.rewards_city !== undefined) {
    out.rewards_city = parseSafeString(raw.rewards_city, 'rewards_city', 60)
  }
  if (raw.rewards_area_label !== undefined) {
    out.rewards_area_label = parseSafeString(raw.rewards_area_label, 'rewards_area_label', 120)
  }
  if (raw.rewards_location_source !== undefined) {
    if (
      typeof raw.rewards_location_source !== 'string' ||
      !VALID_REWARDS_LOCATION_SOURCES.has(raw.rewards_location_source as RewardsLocationSource)
    ) {
      throw new Error('ui_state frame: invalid rewards_location_source')
    }
    out.rewards_location_source = raw.rewards_location_source as RewardsLocationSource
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
    if (
      typeof raw.rewards_travel_mode !== 'string' ||
      !VALID_REWARDS_TRAVEL_MODES.has(raw.rewards_travel_mode as RewardsTravelMode)
    ) {
      throw new Error('ui_state frame: invalid rewards_travel_mode')
    }
    out.rewards_travel_mode = raw.rewards_travel_mode as RewardsTravelMode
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

export function parseServerMsg(raw: string): ServerMsg {
  const parsed: unknown = JSON.parse(raw)
  if (!isPlainObject(parsed) || typeof parsed.type !== 'string') {
    throw new Error('unknown server message: missing type')
  }

  switch (parsed.type) {
    case 'ready': {
      if (typeof parsed.sessionId !== 'string' || parsed.sessionId.length === 0) {
        throw new Error('ready frame: missing sessionId')
      }
      return { type: 'ready', sessionId: parsed.sessionId }
    }
    case 'audio': {
      if (typeof parsed.data !== 'string' || parsed.data.length === 0) {
        throw new Error('audio frame: missing data')
      }
      return { type: 'audio', data: parsed.data }
    }
    case 'transcript': {
      if (typeof parsed.text !== 'string') {
        throw new Error('transcript frame: missing text')
      }
      return {
        type: 'transcript',
        text: parsed.text,
        isFinal: Boolean(parsed.isFinal),
      }
    }
    case 'text': {
      if (typeof parsed.text !== 'string') {
        throw new Error('text frame: missing text')
      }
      return {
        type: 'text',
        text: parsed.text,
        partial: Boolean(parsed.partial),
      }
    }
    case 'ui_state': {
      const state = parseUiViewStatePayload(parsed.state)
      let tier: 1 | 2 | 3 = 1
      if (parsed.tier !== undefined) {
        if (parsed.tier !== 1 && parsed.tier !== 2 && parsed.tier !== 3) {
          throw new Error('ui_state frame: invalid tier')
        }
        tier = parsed.tier
      }
      return {
        type: 'ui_state',
        state,
        tier,
      }
    }
    case 'turn_diagnostics': {
      const agentTransfers = Array.isArray(parsed.agentTransfers)
        ? parsed.agentTransfers.filter(isPlainObject)
        : []
      const out: ServerTurnDiagnosticsMsg = {
        type: 'turn_diagnostics',
        agentTransfers,
      }
      if (typeof parsed.turnIndex === 'number' && Number.isInteger(parsed.turnIndex)) {
        out.turnIndex = parsed.turnIndex
      }
      return out
    }
    case 'search_suggestions': {
      return {
        type: 'search_suggestions',
        htmls: Array.isArray(parsed.htmls)
          ? parsed.htmls.filter((x): x is string => typeof x === 'string')
          : [],
        webSearchQueries: Array.isArray(parsed.webSearchQueries)
          ? parsed.webSearchQueries.filter((x): x is string => typeof x === 'string')
          : [],
        citations: Array.isArray(parsed.citations)
          ? parsed.citations.filter(isPlainObject)
          : [],
      }
    }
    case 'turn_complete': {
      const out: ServerTurnCompleteMsg = { type: 'turn_complete' }
      if (typeof parsed.turnIndex === 'number' && Number.isInteger(parsed.turnIndex)) {
        out.turnIndex = parsed.turnIndex
      }
      return out
    }
    case 'go_away': {
      if (typeof parsed.sessionId !== 'string' || parsed.sessionId.length === 0) {
        throw new Error('go_away frame: missing sessionId')
      }
      return { type: 'go_away', sessionId: parsed.sessionId }
    }
    case 'session_expired': {
      if (typeof parsed.message !== 'string') {
        throw new Error('session_expired frame: missing message')
      }
      return { type: 'session_expired', message: parsed.message }
    }
    case 'interrupt':
      return { type: 'interrupt' }
    case 'end':
      return { type: 'end' }
    case 'error': {
      if (typeof parsed.message !== 'string') {
        throw new Error('error frame: missing message')
      }
      const out: ServerErrorMsg = { type: 'error', message: parsed.message }
      if (typeof parsed.field === 'string') {
        out.field = parsed.field
      }
      return out
    }
    default:
      throw new Error(`unknown server message: ${parsed.type}`)
  }
}

export function serializeClientMsg(msg: ClientMsg): string {
  if (msg.type === 'start') {
    const startPayload: Record<string, unknown> = {
      type: 'start',
      persona: msg.persona,
    }
    if (msg.timeOfDay !== undefined) {
      startPayload.timeOfDay = msg.timeOfDay
    }
    if (msg.demoDate !== undefined) {
      startPayload.demoDate = msg.demoDate
    }
    if (typeof msg.sessionId === 'string' && msg.sessionId.length > 0) {
      startPayload.sessionId = msg.sessionId
    }
    if (typeof msg.lastUiSeq === 'number' && Number.isFinite(msg.lastUiSeq) && msg.lastUiSeq >= 0) {
      startPayload.lastUiSeq = Math.trunc(msg.lastUiSeq)
    }
    if (msg.clientVersion !== undefined) {
      if (
        typeof msg.clientVersion !== 'number' ||
        !Number.isInteger(msg.clientVersion) ||
        msg.clientVersion < 1 ||
        msg.clientVersion > 100
      ) {
        throw new Error('start frame: invalid clientVersion')
      }
      startPayload.clientVersion = msg.clientVersion
    }
    return JSON.stringify(startPayload)
  }
  if (msg.type === 'audio') {
    if (typeof msg.data !== 'string' || msg.data.length === 0 || msg.data.length > MAX_AUDIO_B64_LEN) {
      throw new Error(`audio frame: data length must be between 1 and ${MAX_AUDIO_B64_LEN}`)
    }
    return JSON.stringify(msg)
  }
  if (msg.type === 'text') {
    if (typeof msg.text !== 'string' || msg.text.length > MAX_CLIENT_TEXT_CHARS) {
      throw new Error(`text frame: text exceeds maximum length ${MAX_CLIENT_TEXT_CHARS}`)
    }
    return JSON.stringify(msg)
  }
  if (msg.type === 'location') {
    const bothNull = msg.lat === null && msg.lng === null
    const bothNumbers =
      typeof msg.lat === 'number' &&
      Number.isFinite(msg.lat) &&
      msg.lat >= -90 &&
      msg.lat <= 90 &&
      typeof msg.lng === 'number' &&
      Number.isFinite(msg.lng) &&
      msg.lng >= -180 &&
      msg.lng <= 180
    if (!bothNull && !bothNumbers) {
      throw new Error('location frame: lat and lng must both be valid coordinates or both be null')
    }
    if (bothNull && msg.grantId !== undefined && msg.grantId !== null) {
      throw new Error('location frame: grantId must be null or omitted when clearing location')
    }
    if (bothNumbers && msg.grantId !== undefined) {
      if (
        typeof msg.grantId !== 'number' ||
        !Number.isInteger(msg.grantId) ||
        msg.grantId < 1 ||
        msg.grantId > 1_000_000
      ) {
        throw new Error('location frame: invalid grantId')
      }
    }
    const locPayload: Record<string, unknown> = {
      type: 'location',
      lat: msg.lat,
      lng: msg.lng,
    }
    if (typeof msg.resetOverride === 'boolean') {
      locPayload.resetOverride = msg.resetOverride
    }
    if (bothNumbers && typeof msg.grantId === 'number') {
      locPayload.grantId = msg.grantId
    }
    return JSON.stringify(locPayload)
  }
  return JSON.stringify(msg)
}
