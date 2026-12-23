// Browser-to-proxy WebSocket wire protocol.
// Validated against cloudbank/shared/ws_protocol.schema.json in both Vitest and Pytest.

import type { SpendCategory } from '../data/fixture'
import type { SpendingPeriod } from '../util/demoClock'
import {
  isAllowedGoogleMapsUrl,
  isPlainObject,
  parseUiViewStatePayload,
} from './uiViewStateParser'

export { isAllowedGoogleMapsUrl, parseUiViewStatePayload }

export const MAX_AUDIO_B64_LEN = 87_384
export const MAX_CLIENT_TEXT_CHARS = 8_192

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
}

export type ClientLocationMsg =
  | { type: 'location'; lat: null; lng: null; grantId?: null }
  | { type: 'location'; lat: number; lng: number; grantId: number }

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
      return { type: 'ui_state', state: parseUiViewStatePayload(parsed.state) }
    }
    case 'turn_diagnostics': {
      const agentTransfers = Array.isArray(parsed.agentTransfers)
        ? parsed.agentTransfers.filter(isPlainObject)
        : []
      const out: ServerTurnDiagnosticsMsg = { type: 'turn_diagnostics', agentTransfers }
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
    if (msg.timeOfDay !== undefined) startPayload.timeOfDay = msg.timeOfDay
    if (msg.demoDate !== undefined) startPayload.demoDate = msg.demoDate
    if (typeof msg.sessionId === 'string' && msg.sessionId.length > 0) {
      startPayload.sessionId = msg.sessionId
    }
    if (typeof msg.lastUiSeq === 'number' && Number.isFinite(msg.lastUiSeq) && msg.lastUiSeq >= 0) {
      startPayload.lastUiSeq = Math.trunc(msg.lastUiSeq)
    }
    return JSON.stringify(startPayload)
  }
  if (msg.type === 'location') {
    return msg.lat === null || msg.lng === null
      ? JSON.stringify({ type: 'location', lat: null, lng: null })
      : JSON.stringify({ type: 'location', lat: msg.lat, lng: msg.lng, grantId: msg.grantId })
  }
  return JSON.stringify(msg)
}
