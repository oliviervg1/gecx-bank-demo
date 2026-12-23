// Lightweight CSP-safe runtime guard for server ui_view_state payloads.
// Full scalar/enum JSON Schema validation runs server-side in cloudbank/proxy/src/proxy/relay.py
// against cloudbank/shared/ui_view_state.schema.json; this module enforces structural container
// shapes, browser location privacy invariants, and Google Maps href allowlisting without
// runtime eval/new Function under strict `script-src 'self'` CSP.

import type { RewardsLocationSource, UiPageId, UiViewStatePayload } from './protocol'

const VALID_UI_PAGES = new Set<UiPageId>([
  'home',
  'spending',
  'savings',
  'mortgage',
  'rewards',
  'profile',
])

const VALID_REWARDS_LOCATION_SOURCES = new Set<RewardsLocationSource>([
  'spoken',
  'browser',
  'persona',
])

// Matches traversal, percent-encoded dot/backslash, whitespace, angle brackets, and ASCII controls.
// eslint-disable-next-line no-control-regex
const MAPS_URI_FORBIDDEN_RE = /(?:\.\.|%2[eE]|%5[cC]|\\|[<>\s\u0000-\u001f\u007f])/
const MAPS_LINK_PREFIX_RE =
  /^https:\/\/(?:maps\.google\.com(?:\/|\?)|www\.google\.com\/maps(?:$|\/|\?)|maps\.app\.goo\.gl\/[^\s#/?])/
const MAPS_ATTRIBUTION_PREFIX_RE =
  /^https:\/\/(?:maps\.google\.com(?:\/|\?)|www\.google\.com\/maps(?:$|\/|\?)|maps\.app\.goo\.gl\/[^\s#/?]|www\.google\.com\/search\?[^\s#])/

export function isPlainObject(val: unknown): val is Record<string, unknown> {
  return typeof val === 'object' && val !== null && !Array.isArray(val)
}

export function isAllowedGoogleMapsUrl(
  rawUrl: unknown,
  opts: { allowSearch?: boolean } = {},
): rawUrl is string {
  if (typeof rawUrl !== 'string' || rawUrl.length < 24 || rawUrl.length > 512) return false
  if (MAPS_URI_FORBIDDEN_RE.test(rawUrl)) return false
  const prefixRe = opts.allowSearch ? MAPS_ATTRIBUTION_PREFIX_RE : MAPS_LINK_PREFIX_RE
  if (!prefixRe.test(rawUrl)) return false

  let parsed: URL
  try {
    parsed = new URL(rawUrl)
  } catch {
    return false
  }
  if (
    parsed.protocol !== 'https:' ||
    parsed.username !== '' ||
    parsed.password !== '' ||
    parsed.port !== ''
  ) {
    return false
  }
  const host = parsed.hostname
  const authority = rawUrl.slice('https://'.length).split(/[/?#]/, 1)[0] ?? ''
  return Boolean(host) && !host.endsWith('.') && authority === host
}

function isPositiveBoundedInt(val: unknown, max: number): val is number {
  return typeof val === 'number' && Number.isInteger(val) && val >= 1 && val <= max
}

function isStringArray(val: unknown): val is string[] {
  return Array.isArray(val) && val.every((item) => typeof item === 'string')
}

export function parseUiViewStatePayload(raw: unknown): UiViewStatePayload {
  if (!isPlainObject(raw)) {
    throw new Error('ui_state frame: invalid state')
  }
  if (typeof raw.page !== 'string' || !VALID_UI_PAGES.has(raw.page as UiPageId)) {
    throw new Error('ui_state frame: invalid page')
  }
  if (!isPositiveBoundedInt(raw.seq, 1_000_000)) {
    throw new Error('ui_state frame: invalid seq')
  }

  // Enforce explicit location source enum and browser location privacy invariants.
  let source: RewardsLocationSource | undefined
  if (raw.rewards_location_source !== undefined) {
    if (
      typeof raw.rewards_location_source !== 'string' ||
      !VALID_REWARDS_LOCATION_SOURCES.has(raw.rewards_location_source as RewardsLocationSource)
    ) {
      throw new Error('ui_state frame: invalid rewards_location_source')
    }
    source = raw.rewards_location_source as RewardsLocationSource
  }

  if (source === 'browser') {
    if (!isPositiveBoundedInt(raw.rewards_location_grant_id, 1_000_000)) {
      throw new Error(
        'ui_state frame: browser rewards_location_source requires rewards_location_grant_id',
      )
    }
    if (raw.rewards_origin_coords !== undefined) {
      throw new Error(
        'ui_state frame: rewards_origin_coords is forbidden when rewards_location_source is browser',
      )
    }
  } else if (raw.rewards_location_grant_id !== undefined) {
    throw new Error(
      'ui_state frame: rewards_location_grant_id is only permitted when rewards_location_source is browser',
    )
  }
  if (raw.rewards_origin_coords !== undefined) {
    if (source !== 'spoken' && source !== 'persona') {
      throw new Error(
        'ui_state frame: rewards_origin_coords requires explicit non-browser rewards_location_source',
      )
    }
    if (!isPlainObject(raw.rewards_origin_coords)) {
      throw new Error('ui_state frame: invalid rewards_origin_coords')
    }
  }
  if (raw.rewards_arrival_leg !== undefined) {
    if (source === undefined) {
      throw new Error(
        'ui_state frame: rewards_arrival_leg requires explicit rewards_location_source',
      )
    }
    if (!isPlainObject(raw.rewards_arrival_leg)) {
      throw new Error('ui_state frame: invalid rewards_arrival_leg')
    }
  }

  // Verify container shapes iterated or rendered directly by UI components; detailed scalar
  // bounds and enum validation are enforced server-side by relay.py against ui_view_state.schema.json.
  if (raw.anomaly_by_vendor !== undefined && !isPlainObject(raw.anomaly_by_vendor)) {
    throw new Error('ui_state frame: invalid anomaly_by_vendor')
  }
  if (raw.rewards_categories !== undefined && !isStringArray(raw.rewards_categories)) {
    throw new Error('ui_state frame: invalid rewards_categories')
  }
  if (raw.rewards_merchant_ids !== undefined && !isStringArray(raw.rewards_merchant_ids)) {
    throw new Error('ui_state frame: invalid rewards_merchant_ids')
  }
  if (
    raw.rewards_itinerary_legs !== undefined &&
    (!Array.isArray(raw.rewards_itinerary_legs) || !raw.rewards_itinerary_legs.every(isPlainObject))
  ) {
    throw new Error('ui_state frame: invalid rewards_itinerary_legs')
  }
  if (raw.rewards_weather !== undefined && !isPlainObject(raw.rewards_weather)) {
    throw new Error('ui_state frame: invalid rewards_weather')
  }
  if (raw.rewards_items !== undefined) {
    if (!isPlainObject(raw.rewards_items)) {
      throw new Error('ui_state frame: invalid rewards_items')
    }
    for (const item of Object.values(raw.rewards_items)) {
      if (!isPlainObject(item)) {
        throw new Error('ui_state frame: invalid rewards_items entry')
      }
      if (item.maps_uri !== undefined && !isAllowedGoogleMapsUrl(item.maps_uri)) {
        throw new Error('ui_state frame: invalid rewards_items maps_uri')
      }
    }
  }
  if (raw.maps_sources !== undefined) {
    if (!Array.isArray(raw.maps_sources)) {
      throw new Error('ui_state frame: invalid maps_sources')
    }
    for (const item of raw.maps_sources) {
      if (
        !isPlainObject(item) ||
        typeof item.title !== 'string' ||
        !isAllowedGoogleMapsUrl(item.uri, { allowSearch: true })
      ) {
        throw new Error('ui_state frame: invalid maps_sources entry')
      }
    }
  }

  return raw as unknown as UiViewStatePayload
}
