// State, event, effect types and shared pure helpers for the BidiRunSession state machine.

import type {
  PersonaId,
  ServerMsg,
  ServerSearchSuggestionsMsg,
  UiViewStatePayload,
} from './protocol'

export const THINKING_WATCHDOG_MS = 15_000
export const WS_CONNECT_TIMEOUT_MS = 10_000
export const MAX_RESUME_ATTEMPTS = 3
export const RESUME_BACKOFF_DELAYS_MS = [250, 500, 1000] as const

export type InputMode = 'ptt' | 'continuous'

export type SessionPhase =
  | 'disconnected'
  | 'connecting'
  | 'ready'
  | 'capturing'
  | 'thinking'
  | 'agentSpeaking'
  | 'drainingFarewell'
  | 'paused'
  | 'ended'
  | 'error'

export type LocationStatus = 'unchanged' | 'set' | 'revoked'

export interface ConversationTurn {
  id: string
  role: 'user' | 'assistant'
  text: string
  partial: boolean
  interrupted: boolean
  hadAudio?: boolean
  searchSuggestions?: ServerSearchSuggestionsMsg
}

export type PendingPostConnectAction =
  | { kind: 'capture' }
  | { kind: 'text'; text: string }
  | null

export interface SessionMachineState {
  phase: SessionPhase
  persona: PersonaId
  inputMode: InputMode
  micActive: boolean
  hasCapturedAudioInTurn: boolean
  currentTurnHadAudio: boolean
  locationStatus: LocationStatus
  locationCoords: { lat: number; lng: number } | null
  locationSessionId: string | null
  locationGrantSeq: number
  locationGrantId: number | null
  locationSyncAttempts: number
  pendingLocationSync: boolean
  locationRequestPending: boolean
  locationError: string | null
  connectionEpoch: number
  playbackEpoch: number
  sessionId: string | null
  resumeSessionId: string | null
  resumeAttempts: number
  seenUiSeqKey: { sessionId: string; maxSeq: number }
  playerActive: boolean
  turnCompletedWhileSpeaking: boolean
  pendingGoAwaySessionId: string | null
  pendingPostConnect: PendingPostConnectAction
  userHasFloor: boolean
  micDenied: boolean
  authExpired: boolean
  errorMessage: string | null
  sessionExpiredMessage: string | null
  turns: ConversationTurn[]
  activeAgentName: string
  latestUiState: UiViewStatePayload | null
  latestUiTier: 1 | 2 | 3 | null
}

export type SessionEffect =
  | {
      type: 'OPEN_WS'
      epoch: number
      persona: PersonaId
      sessionId: string | null
      lastUiSeq?: number
    }
  | { type: 'CLOSE_WS' }
  | { type: 'SCHEDULE_RECONNECT'; epoch: number; attempt: number; baseDelayMs: number }
  | { type: 'CLEAR_RECONNECT_TIMER' }
  | { type: 'START_MIC_CAPTURE' }
  | { type: 'UNMUTE_MIC' }
  | { type: 'FLUSH_MIC_AND_SEND_SILENCE' }
  | { type: 'STOP_TRAILING_SILENCE' }
  | { type: 'STOP_MIC_CAPTURE' }
  | { type: 'ENQUEUE_AUDIO'; data: string; playbackEpoch: number }
  | { type: 'FLUSH_PLAYER' }
  | { type: 'SEND_CLIENT_TEXT'; text: string }
  | { type: 'SEND_CLIENT_LOCATION'; lat: null; lng: null }
  | { type: 'SEND_CLIENT_LOCATION'; lat: number; lng: number; grantId: number }
  | { type: 'APPLY_UI_STATE'; state: UiViewStatePayload; tier: 1 | 2 | 3 }
  | { type: 'RESET_UI_FOR_PERSONA'; persona: PersonaId }
  | { type: 'START_THINKING_WATCHDOG'; epoch: number; timeoutMs: number }
  | { type: 'CLEAR_THINKING_WATCHDOG' }

export type SessionEvent =
  | { type: 'CONNECT_REQUESTED' }
  | { type: 'DISCONNECT_REQUESTED'; clearTurns?: boolean }
  | { type: 'PERSONA_SWITCH'; persona: PersonaId }
  | { type: 'PTT_PRESS' }
  | { type: 'PTT_RELEASE' }
  | { type: 'MIC_CAPTURE_ACTIVE' }
  | { type: 'MIC_DEVICE_ENDED' }
  | { type: 'STOP_MIC_ONLY' }
  | { type: 'MIC_DENIED'; message?: string }
  | { type: 'CLIENT_TEXT_SUBMIT'; text: string }
  | { type: 'LOCATION_REQUEST_STARTED' }
  | { type: 'LOCATION_SET'; lat: number; lng: number }
  | { type: 'LOCATION_CLEARED' }
  | { type: 'LOCATION_SYNC_SUCCEEDED' }
  | { type: 'LOCATION_SYNC_FAILED'; suppressedAction?: PendingPostConnectAction }
  | { type: 'LOCATION_REQUEST_FAILED'; message: string; permissionDenied?: boolean }
  | { type: 'SERVER_MESSAGE'; epoch: number; msg: ServerMsg }
  | { type: 'WS_CLOSED'; epoch: number; reason?: string }
  | { type: 'AUTH_SESSION_EXPIRED'; epoch?: number }
  | { type: 'RECONNECT_TIMER_FIRED'; epoch: number }
  | { type: 'PLAYER_DRAINED'; playbackEpoch: number }
  | { type: 'THINKING_WATCHDOG_FIRED'; epoch: number }

export interface TransitionResult {
  state: SessionMachineState
  effects: SessionEffect[]
}

export function computeReconnectDelayMs(
  attempt: number,
  random: () => number = Math.random,
): number {
  const idx = Math.max(0, Math.min(RESUME_BACKOFF_DELAYS_MS.length - 1, attempt - 1))
  const base = RESUME_BACKOFF_DELAYS_MS[idx] ?? 1000
  const jitterFactor = 0.85 + Math.max(0, Math.min(1, random())) * 0.3
  return Math.max(50, Math.trunc(base * jitterFactor))
}

export function createInitialSessionState(
  persona: PersonaId = 'chloe',
  inputMode: InputMode = 'ptt',
): SessionMachineState {
  return {
    phase: 'disconnected',
    persona,
    inputMode,
    micActive: false,
    hasCapturedAudioInTurn: false,
    currentTurnHadAudio: false,
    locationStatus: 'unchanged',
    locationCoords: null,
    locationSessionId: null,
    locationGrantSeq: 0,
    locationGrantId: null,
    locationSyncAttempts: 0,
    pendingLocationSync: false,
    locationRequestPending: false,
    locationError: null,
    connectionEpoch: 0,
    playbackEpoch: 0,
    sessionId: null,
    resumeSessionId: null,
    resumeAttempts: 0,
    seenUiSeqKey: { sessionId: '', maxSeq: 0 },
    playerActive: false,
    turnCompletedWhileSpeaking: false,
    pendingGoAwaySessionId: null,
    pendingPostConnect: null,
    userHasFloor: false,
    micDenied: false,
    authExpired: false,
    errorMessage: null,
    sessionExpiredMessage: null,
    turns: [],
    activeAgentName: 'root_agent',
    latestUiState: null,
    latestUiTier: null,
  }
}

export function buildOpenWsEffect(
  epoch: number,
  persona: PersonaId,
  sessionId: string | null,
  seenUiSeqKey: { sessionId: string; maxSeq: number },
): SessionEffect {
  if (sessionId && seenUiSeqKey.sessionId === sessionId && seenUiSeqKey.maxSeq > 0) {
    return {
      type: 'OPEN_WS',
      epoch,
      persona,
      sessionId,
      lastUiSeq: seenUiSeqKey.maxSeq,
    }
  }
  return {
    type: 'OPEN_WS',
    epoch,
    persona,
    sessionId,
  }
}

export function finishAgentTurnPhase(state: SessionMachineState): {
  nextPhase: SessionPhase
  extraEffects: SessionEffect[]
} {
  if (state.inputMode === 'continuous' && state.micActive) {
    return {
      nextPhase: 'capturing',
      extraEffects: [{ type: 'UNMUTE_MIC' }],
    }
  }
  return {
    nextPhase: 'ready',
    extraEffects: [],
  }
}

export function clearLocationConsentFields() {
  return {
    locationStatus: 'unchanged' as const,
    locationCoords: null,
    locationSessionId: null,
    locationGrantId: null,
    locationSyncAttempts: 0,
    pendingLocationSync: false,
    locationRequestPending: false,
    locationError: null,
  }
}

export function clearBrowserDerivedUiState(state: SessionMachineState): {
  latestUiState: UiViewStatePayload | null
  latestUiTier: 1 | 2 | 3 | null
} {
  if (state.latestUiState?.rewards_location_source === 'browser') {
    return { latestUiState: null, latestUiTier: null }
  }
  return {
    latestUiState: state.latestUiState,
    latestUiTier: state.latestUiTier,
  }
}

export function hasLiveSessionConnection(state: SessionMachineState): boolean {
  return (
    state.phase === 'ready' ||
    state.phase === 'capturing' ||
    state.phase === 'thinking' ||
    state.phase === 'agentSpeaking' ||
    (state.phase === 'error' && state.micDenied && state.sessionId !== null)
  )
}
