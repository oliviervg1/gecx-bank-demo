// Pure deterministic reducer and effect descriptors for BidiRunSession voice and text lifecycle.

import { getFixture } from '../data/fixture'
import type {
  MapsSourceItem,
  PersonaId,
  ServerMsg,
  ServerSearchSuggestionsMsg,
  ServerTurnDiagnosticsMsg,
  UiViewStatePayload,
} from './protocol'
import { sanitizeAgentProse } from './streamSanitizer'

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
  mapsSources?: MapsSourceItem[]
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
  currentResponseHasAssistantTurn: boolean
  pendingMapsSources: MapsSourceItem[] | null
  locationStatus: LocationStatus
  locationCoords: { lat: number; lng: number } | null
  locationSessionId: string | null
  locationGrantSeq: number
  locationGrantId: number | null
  locationSyncAttempts: number
  pendingLocationSync: boolean
  pendingLocationResetOverride: boolean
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
  | {
      type: 'SEND_CLIENT_LOCATION'
      lat: number | null
      lng: number | null
      resetOverride?: boolean
    }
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
  | { type: 'LOCATION_SET'; lat: number; lng: number; resetOverride: boolean }
  | { type: 'LOCATION_CLEARED' }
  | { type: 'LOCATION_SYNC_SUCCEEDED' }
  | {
      type: 'LOCATION_SYNC_FAILED'
      resetOverride?: boolean
      suppressedAction?: PendingPostConnectAction
    }
  | { type: 'LOCATION_REQUEST_FAILED'; message: string; permissionDenied?: boolean }
  | { type: 'SERVER_MESSAGE'; epoch: number; msg: ServerMsg }
  | { type: 'WS_CLOSED'; epoch: number; reason?: string }
  | { type: 'AUTH_SESSION_EXPIRED' }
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
    currentResponseHasAssistantTurn: false,
    pendingMapsSources: null,
    locationStatus: 'unchanged',
    locationCoords: null,
    locationSessionId: null,
    locationGrantSeq: 0,
    locationGrantId: null,
    locationSyncAttempts: 0,
    pendingLocationSync: false,
    pendingLocationResetOverride: false,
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
    turns: [],
    activeAgentName: 'root_agent',
    latestUiState: null,
    latestUiTier: null,
  }
}

function buildOpenWsEffect(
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

function finishAgentTurnPhase(state: SessionMachineState): {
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

function appendOrUpdateUserTranscript(
  turns: ConversationTurn[],
  text: string,
  isFinal: boolean,
): ConversationTurn[] {
  const clean = text.trim()
  if (!clean) return turns
  const next = [...turns]
  const last = next[next.length - 1]
  if (last && last.role === 'user' && last.partial) {
    next[next.length - 1] = { ...last, text: clean, partial: !isFinal }
    return next
  }
  next.push({
    id: `u-${next.length + 1}`,
    role: 'user',
    text: clean,
    partial: !isFinal,
    interrupted: false,
  })
  return next
}

function appendOrUpdateAssistantText(
  turns: ConversationTurn[],
  rawText: string,
  partial: boolean,
  persona: PersonaId,
  hadAudio: boolean = false,
): ConversationTurn[] {
  const clean = sanitizeAgentProse(rawText, getFixture(persona))
  if (!clean) return turns
  const next = [...turns]
  const last = next[next.length - 1]
  if (last && last.role === 'assistant' && !last.interrupted && last.partial) {
    const mergedHadAudio = Boolean(last.hadAudio || hadAudio)
    if (
      !last.text ||
      clean.startsWith(last.text) ||
      clean.toLowerCase().startsWith(last.text.toLowerCase())
    ) {
      next[next.length - 1] = {
        ...last,
        text: clean,
        partial,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }
    if (last.text === clean || (!partial && clean.length >= 16 && last.text.endsWith(clean))) {
      next[next.length - 1] = {
        ...last,
        partial,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }
    const isNumericContinuation =
      (/[0-9£$€]$/.test(last.text) && /^[0-9]/.test(clean)) ||
      (/[0-9]$/.test(last.text) && /^[.,][0-9]/.test(clean))
    const needsSpace =
      !isNumericContinuation &&
      !/\s$/.test(last.text) &&
      !/^[,.;:!?)%\]]/.test(clean)
    next[next.length - 1] = {
      ...last,
      text: `${last.text}${needsSpace ? ' ' : ''}${clean}`,
      partial,
      ...(mergedHadAudio ? { hadAudio: true } : {}),
    }
    return next
  }
  if (last && last.role === 'assistant' && !last.interrupted && last.text === clean) {
    const mergedHadAudio = Boolean(last.hadAudio || hadAudio)
    next[next.length - 1] = {
      ...last,
      partial,
      ...(mergedHadAudio ? { hadAudio: true } : {}),
    }
    return next
  }
  next.push({
    id: `a-${next.length + 1}`,
    role: 'assistant',
    text: clean,
    partial,
    interrupted: false,
    ...(hadAudio ? { hadAudio: true } : {}),
  })
  return next
}

function markLatestAssistantHadAudio(turns: ConversationTurn[]): ConversationTurn[] {
  for (let i = turns.length - 1; i >= 0; i--) {
    const item = turns[i]
    if (!item) continue
    if (item.role === 'user') break
    if (item.role === 'assistant' && !item.interrupted) {
      if (item.hadAudio) return turns
      const next = [...turns]
      next[i] = { ...item, hadAudio: true }
      return next
    }
  }
  return turns
}

function finalizeOpenTurns(
  turns: ConversationTurn[],
  preserveUserPartial: boolean = false,
): ConversationTurn[] {
  if (turns.length === 0 || !turns.some((t) => t.partial)) return turns
  return turns.map((t) => {
    if (!t.partial) return t
    if (preserveUserPartial && t.role === 'user') return t
    return { ...t, partial: false }
  })
}

function markActiveAssistantInterrupted(turns: ConversationTurn[]): ConversationTurn[] {
  if (turns.length === 0) return turns
  const next = [...turns]
  for (let i = next.length - 1; i >= 0; i--) {
    const item = next[i]
    if (item && item.role === 'assistant') {
      next[i] = { ...item, interrupted: true, partial: false }
      break
    }
  }
  return next
}

function attachSearchSuggestions(
  turns: ConversationTurn[],
  suggestions: ServerSearchSuggestionsMsg,
  hadAudio: boolean,
): ConversationTurn[] {
  const next = [...turns]
  for (let i = next.length - 1; i >= 0; i--) {
    const item = next[i]
    if (item && item.role === 'assistant') {
      next[i] = {
        ...item,
        searchSuggestions: suggestions,
        ...(item.hadAudio || hadAudio ? { hadAudio: true } : {}),
      }
      return next
    }
  }
  next.push({
    id: `a-${next.length + 1}`,
    role: 'assistant',
    text: '',
    partial: true,
    interrupted: false,
    ...(hadAudio ? { hadAudio: true } : {}),
    searchSuggestions: suggestions,
  })
  return next
}

function attachMapsSourcesToLatestAssistant(
  turns: ConversationTurn[],
  sources: MapsSourceItem[],
): ConversationTurn[] {
  if (sources.length === 0) return turns
  const next = [...turns]
  for (let i = next.length - 1; i >= 0; i--) {
    const item = next[i]
    if (!item) continue
    if (item.role === 'user') break
    if (item.role === 'assistant') {
      next[i] = { ...item, mapsSources: sources }
      return next
    }
  }
  return turns
}

function clearLocationConsentFields() {
  return {
    locationStatus: 'unchanged' as const,
    locationCoords: null,
    locationSessionId: null,
    locationGrantId: null,
    locationSyncAttempts: 0,
    pendingLocationSync: false,
    pendingLocationResetOverride: false,
    locationRequestPending: false,
    locationError: null,
  }
}

function hasLiveSessionConnection(state: SessionMachineState): boolean {
  return (
    state.phase === 'ready' ||
    state.phase === 'capturing' ||
    state.phase === 'thinking' ||
    state.phase === 'agentSpeaking' ||
    (state.phase === 'error' && state.micDenied && state.sessionId !== null)
  )
}

function buildPendingLocationSyncEffect(state: SessionMachineState): {
  effects: SessionEffect[]
  nextPendingSync: boolean
  nextPendingReset: boolean
} {
  if (!state.pendingLocationSync) {
    return {
      effects: [],
      nextPendingSync: false,
      nextPendingReset: state.pendingLocationResetOverride,
    }
  }
  if (state.locationStatus === 'set' && state.locationCoords) {
    return {
      effects: [
        {
          type: 'SEND_CLIENT_LOCATION',
          lat: state.locationCoords.lat,
          lng: state.locationCoords.lng,
          resetOverride: state.pendingLocationResetOverride,
        },
      ],
      nextPendingSync: false,
      nextPendingReset: false,
    }
  }
  if (state.locationStatus === 'revoked') {
    return {
      effects: [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }],
      nextPendingSync: false,
      nextPendingReset: false,
    }
  }
  return { effects: [], nextPendingSync: false, nextPendingReset: false }
}

function fatalLocationSyncTransition(state: SessionMachineState): TransitionResult {
  return {
    state: {
      ...state,
      phase: 'error',
      micActive: false,
      hasCapturedAudioInTurn: false,
      currentResponseHasAssistantTurn: false,
      pendingMapsSources: null,
      ...clearLocationConsentFields(),
      sessionId: null,
      resumeSessionId: null,
      resumeAttempts: 0,
      playerActive: false,
      pendingPostConnect: null,
      userHasFloor: false,
      errorMessage:
        'Connection lost while updating location. Select Reconnect to try again.',
    },
    effects: [
      { type: 'CLEAR_RECONNECT_TIMER' },
      { type: 'CLEAR_THINKING_WATCHDOG' },
      { type: 'STOP_TRAILING_SILENCE' },
      { type: 'STOP_MIC_CAPTURE' },
      { type: 'CLOSE_WS' },
    ],
  }
}

function inferActiveAgentFromDiagnostics(
  current: string,
  diag: ServerTurnDiagnosticsMsg,
): string {
  let active = current
  for (const xfer of diag.agentTransfers) {
    const rawTarget = String(
      xfer.targetAgent ?? xfer.target_agent ?? xfer.displayName ?? xfer.agent ?? '',
    )
    const tail = rawTarget.split('/').filter(Boolean).pop()
    if (tail) active = tail
  }
  return active
}

export function reduceSessionMachine(
  state: SessionMachineState,
  event: SessionEvent,
): TransitionResult {
  switch (event.type) {
    case 'CONNECT_REQUESTED': {
      if (
        state.phase === 'connecting' ||
        state.phase === 'ready' ||
        state.phase === 'capturing' ||
        state.phase === 'thinking' ||
        state.phase === 'agentSpeaking'
      ) {
        return { state, effects: [] }
      }
      const nextEpoch = state.connectionEpoch + 1
      const sessionIdToJoin = state.resumeSessionId
      return {
        state: {
          ...state,
          phase: 'connecting',
          connectionEpoch: nextEpoch,
          locationRequestPending: false,
          resumeAttempts: 0,
          authExpired: false,
          errorMessage: null,
          micDenied: false,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          buildOpenWsEffect(nextEpoch, state.persona, sessionIdToJoin, state.seenUiSeqKey),
        ],
      }
    }

    case 'DISCONNECT_REQUESTED': {
      const nextEpoch = state.connectionEpoch + 1
      return {
        state: {
          ...state,
          phase: 'disconnected',
          micActive: false,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          connectionEpoch: nextEpoch,
          playbackEpoch: state.playbackEpoch + 1,
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          seenUiSeqKey: { sessionId: '', maxSeq: 0 },
          playerActive: false,
          turnCompletedWhileSpeaking: false,
          pendingGoAwaySessionId: null,
          pendingPostConnect: null,
          userHasFloor: false,
          ...(event.clearTurns
            ? {
                turns: [],
                activeAgentName: 'root_agent',
                latestUiState: null,
                latestUiTier: null,
                errorMessage: null,
                micDenied: false,
                authExpired: false,
              }
            : {}),
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'FLUSH_PLAYER' },
          { type: 'CLOSE_WS' },
        ],
      }
    }

    case 'PERSONA_SWITCH': {
      if (event.persona === state.persona && state.phase === 'ready' && state.turns.length === 0) {
        return { state, effects: [] }
      }
      const nextEpoch = state.connectionEpoch + 1
      const nextPlaybackEpoch = state.playbackEpoch + 1
      return {
        state: {
          ...createInitialSessionState(event.persona, state.inputMode),
          phase: 'connecting',
          locationGrantSeq: state.locationGrantSeq,
          connectionEpoch: nextEpoch,
          playbackEpoch: nextPlaybackEpoch,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'FLUSH_PLAYER' },
          { type: 'CLOSE_WS' },
          { type: 'RESET_UI_FOR_PERSONA', persona: event.persona },
          {
            type: 'OPEN_WS',
            epoch: nextEpoch,
            persona: event.persona,
            sessionId: null,
          },
        ],
      }
    }

    case 'PTT_PRESS': {
      if (state.phase === 'capturing') {
        return { state, effects: [] }
      }

      if (
        state.phase === 'disconnected' ||
        state.phase === 'ended' ||
        state.phase === 'paused' ||
        state.phase === 'drainingFarewell' ||
        state.phase === 'error'
      ) {
        if (state.phase === 'error' && state.micDenied && state.sessionId !== null) {
          const pendingLoc = buildPendingLocationSyncEffect(state)
          return {
            state: {
              ...state,
              phase: 'capturing',
              micActive: true,
              hasCapturedAudioInTurn: false,
              currentTurnHadAudio: false,
              currentResponseHasAssistantTurn: false,
              pendingMapsSources: null,
              pendingLocationSync: pendingLoc.nextPendingSync,
              pendingLocationResetOverride: pendingLoc.nextPendingReset,
              micDenied: false,
              errorMessage: null,
              userHasFloor: false,
            },
            effects: [...pendingLoc.effects, { type: 'START_MIC_CAPTURE' }],
          }
        }

        const nextEpoch = state.connectionEpoch + 1
        const nextPlayback = state.playbackEpoch + 1
        const effects: SessionEffect[] = [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'FLUSH_PLAYER' },
        ]
        if (state.phase === 'drainingFarewell') {
          effects.push({ type: 'CLOSE_WS' })
        }
        effects.push({
          type: 'OPEN_WS',
          epoch: nextEpoch,
          persona: state.persona,
          sessionId: null,
        })
        return {
          state: {
            ...state,
            phase: 'connecting',
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            locationRequestPending: false,
            connectionEpoch: nextEpoch,
            playbackEpoch: nextPlayback,
            sessionId: null,
            resumeSessionId: null,
            resumeAttempts: 0,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            pendingGoAwaySessionId: null,
            pendingPostConnect: { kind: 'capture' },
            userHasFloor: false,
            micDenied: false,
            authExpired: false,
            errorMessage: null,
          },
          effects,
        }
      }

      if (state.phase === 'connecting') {
        return {
          state: {
            ...state,
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            pendingPostConnect: { kind: 'capture' },
            userHasFloor: false,
          },
          effects: [],
        }
      }

      // Deliberate barge-in during agentSpeaking flushes player, bumps playbackEpoch, and claims floor.
      if (state.phase === 'agentSpeaking') {
        const pendingLoc = buildPendingLocationSyncEffect(state)
        return {
          state: {
            ...state,
            phase: 'capturing',
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            pendingLocationSync: pendingLoc.nextPendingSync,
            pendingLocationResetOverride: pendingLoc.nextPendingReset,
            playbackEpoch: state.playbackEpoch + 1,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            userHasFloor: true,
            turns: markActiveAssistantInterrupted(state.turns),
          },
          effects: [
            ...pendingLoc.effects,
            { type: 'CLEAR_THINKING_WATCHDOG' },
            { type: 'FLUSH_PLAYER' },
            { type: 'START_MIC_CAPTURE' },
          ],
        }
      }

      // Pressing PTT during `thinking` immediately claims the floor and bumps playbackEpoch so
      // an arriving audio chunk from the previous turn cannot mute the user's held utterance.
      if (state.phase === 'thinking') {
        const pendingLoc = buildPendingLocationSyncEffect(state)
        return {
          state: {
            ...state,
            phase: 'capturing',
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            pendingLocationSync: pendingLoc.nextPendingSync,
            pendingLocationResetOverride: pendingLoc.nextPendingReset,
            playbackEpoch: state.playbackEpoch + 1,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            userHasFloor: true,
            micDenied: false,
            errorMessage: null,
          },
          effects: [
            ...pendingLoc.effects,
            { type: 'CLEAR_THINKING_WATCHDOG' },
            { type: 'STOP_TRAILING_SILENCE' },
            { type: 'START_MIC_CAPTURE' },
          ],
        }
      }

      // Ready -> start capturing immediately.
      const pendingLoc = buildPendingLocationSyncEffect(state)
      return {
        state: {
          ...state,
          phase: 'capturing',
          micActive: true,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          pendingLocationSync: pendingLoc.nextPendingSync,
          pendingLocationResetOverride: pendingLoc.nextPendingReset,
          userHasFloor: false,
          micDenied: false,
          errorMessage: null,
        },
        effects: [
          ...pendingLoc.effects,
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'START_MIC_CAPTURE' },
        ],
      }
    }

    case 'MIC_CAPTURE_ACTIVE': {
      if (state.phase !== 'capturing' || state.hasCapturedAudioInTurn) {
        return { state, effects: [] }
      }
      return {
        state: {
          ...state,
          hasCapturedAudioInTurn: true,
        },
        effects: [],
      }
    }

    case 'MIC_DEVICE_ENDED': {
      if (state.phase === 'capturing') {
        return {
          state: {
            ...state,
            phase: 'ready',
            micActive: false,
            hasCapturedAudioInTurn: false,
            userHasFloor: false,
          },
          effects: [{ type: 'STOP_MIC_CAPTURE' }],
        }
      }
      return {
        state: {
          ...state,
          micActive: false,
          hasCapturedAudioInTurn: false,
          userHasFloor: false,
        },
        effects: [{ type: 'STOP_MIC_CAPTURE' }],
      }
    }

    case 'PTT_RELEASE': {
      if (state.inputMode === 'continuous') {
        return { state, effects: [] }
      }
      if (state.phase === 'connecting' && state.pendingPostConnect?.kind === 'capture') {
        return {
          state: {
            ...state,
            micActive: false,
            hasCapturedAudioInTurn: false,
            pendingPostConnect: null,
            userHasFloor: false,
          },
          effects: [{ type: 'STOP_MIC_CAPTURE' }],
        }
      }
      if (state.phase !== 'capturing') {
        return {
          state: {
            ...state,
            micActive: false,
            hasCapturedAudioInTurn: false,
            userHasFloor: false,
          },
          effects: [],
        }
      }
      // Guard first-time getUserMedia permission dialogs: if blur/pointercancel releases PTT
      // before microphone capture became active, return cleanly to ready instead of freezing
      // on "Thinking…" for 15 seconds.
      if (!state.hasCapturedAudioInTurn) {
        return {
          state: {
            ...state,
            phase: 'ready',
            micActive: false,
            hasCapturedAudioInTurn: false,
            userHasFloor: false,
          },
          effects: [{ type: 'STOP_MIC_CAPTURE' }],
        }
      }
      return {
        state: {
          ...state,
          phase: 'thinking',
          micActive: false,
          hasCapturedAudioInTurn: false,
          userHasFloor: false,
        },
        effects: [
          { type: 'FLUSH_MIC_AND_SEND_SILENCE' },
          {
            type: 'START_THINKING_WATCHDOG',
            epoch: state.connectionEpoch,
            timeoutMs: THINKING_WATCHDOG_MS,
          },
        ],
      }
    }

    case 'STOP_MIC_ONLY': {
      if (state.phase === 'capturing') {
        return {
          state: {
            ...state,
            phase: 'ready',
            micActive: false,
            hasCapturedAudioInTurn: false,
            userHasFloor: false,
          },
          effects: [{ type: 'STOP_MIC_CAPTURE' }],
        }
      }
      if (state.phase === 'agentSpeaking' && state.inputMode === 'continuous') {
        return {
          state: {
            ...state,
            phase: 'ready',
            micActive: false,
            hasCapturedAudioInTurn: false,
            userHasFloor: false,
            playbackEpoch: state.playbackEpoch + 1,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            turns: markActiveAssistantInterrupted(state.turns),
          },
          effects: [{ type: 'FLUSH_PLAYER' }, { type: 'STOP_MIC_CAPTURE' }],
        }
      }
      return {
        state: { ...state, micActive: false, hasCapturedAudioInTurn: false, userHasFloor: false },
        effects: [{ type: 'STOP_MIC_CAPTURE' }],
      }
    }

    case 'MIC_DENIED': {
      return {
        state: {
          ...state,
          phase: 'error',
          micActive: false,
          hasCapturedAudioInTurn: false,
          micDenied: true,
          userHasFloor: false,
          errorMessage:
            event.message ??
            'Microphone access denied. Allow microphone access and press Hold to talk again.',
        },
        effects: [{ type: 'CLEAR_THINKING_WATCHDOG' }, { type: 'STOP_MIC_CAPTURE' }],
      }
    }

    case 'CLIENT_TEXT_SUBMIT': {
      const clean = event.text.trim()
      if (!clean) return { state, effects: [] }

      const updatedTurns: ConversationTurn[] = [
        ...(state.phase === 'agentSpeaking'
          ? markActiveAssistantInterrupted(state.turns)
          : state.turns),
        {
          id: `u-${state.turns.length + 1}`,
          role: 'user',
          text: clean,
          partial: false,
          interrupted: false,
        },
      ]

      if (
        state.phase === 'disconnected' ||
        state.phase === 'ended' ||
        state.phase === 'paused' ||
        state.phase === 'drainingFarewell' ||
        (state.phase === 'error' && state.sessionId === null)
      ) {
        const nextEpoch = state.connectionEpoch + 1
        const effects: SessionEffect[] = [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'FLUSH_PLAYER' },
        ]
        if (state.phase === 'drainingFarewell') {
          effects.push({ type: 'CLOSE_WS' })
        }
        effects.push({
          type: 'OPEN_WS',
          epoch: nextEpoch,
          persona: state.persona,
          sessionId: null,
        })
        return {
          state: {
            ...state,
            phase: 'connecting',
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            locationRequestPending: false,
            connectionEpoch: nextEpoch,
            playbackEpoch: state.playbackEpoch + 1,
            sessionId: null,
            resumeSessionId: null,
            resumeAttempts: 0,
            playerActive: false,
            pendingPostConnect: { kind: 'text', text: clean },
            userHasFloor: false,
            authExpired: false,
            errorMessage: null,
            micDenied: false,
            turns: updatedTurns,
          },
          effects,
        }
      }

      if (state.phase === 'connecting') {
        return {
          state: {
            ...state,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            pendingPostConnect: { kind: 'text', text: clean },
            turns: updatedTurns,
          },
          effects: [],
        }
      }

      const pendingLoc = buildPendingLocationSyncEffect(state)
      const effects: SessionEffect[] = [...pendingLoc.effects, { type: 'STOP_TRAILING_SILENCE' }]
      let nextPlaybackEpoch = state.playbackEpoch
      if (state.phase === 'agentSpeaking') {
        nextPlaybackEpoch += 1
        effects.push({ type: 'FLUSH_PLAYER' })
      }
      effects.push({ type: 'SEND_CLIENT_TEXT', text: clean })
      effects.push({
        type: 'START_THINKING_WATCHDOG',
        epoch: state.connectionEpoch,
        timeoutMs: THINKING_WATCHDOG_MS,
      })

      return {
        state: {
          ...state,
          phase: 'thinking',
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          pendingLocationSync: pendingLoc.nextPendingSync,
          pendingLocationResetOverride: pendingLoc.nextPendingReset,
          playbackEpoch: nextPlaybackEpoch,
          playerActive: false,
          turnCompletedWhileSpeaking: false,
          userHasFloor: false,
          errorMessage: null,
          turns: updatedTurns,
        },
        effects,
      }
    }

    case 'LOCATION_REQUEST_STARTED': {
      return {
        state: {
          ...state,
          locationRequestPending: true,
          locationError: null,
        },
        effects: [],
      }
    }

    case 'LOCATION_SET': {
      const coords = { lat: event.lat, lng: event.lng }
      const connected = hasLiveSessionConnection(state)
      const activeSid = state.sessionId ?? state.resumeSessionId
      const nextGrantSeq = state.locationGrantSeq + 1
      return {
        state: {
          ...state,
          locationStatus: 'set',
          locationCoords: coords,
          locationSessionId: activeSid,
          locationGrantSeq: nextGrantSeq,
          locationGrantId: nextGrantSeq,
          locationSyncAttempts: 0,
          pendingLocationSync: !connected,
          pendingLocationResetOverride: connected ? false : event.resetOverride,
          locationRequestPending: false,
          locationError: null,
        },
        effects: connected
          ? [
              {
                type: 'SEND_CLIENT_LOCATION',
                lat: coords.lat,
                lng: coords.lng,
                resetOverride: event.resetOverride,
              },
            ]
          : [],
      }
    }

    case 'LOCATION_CLEARED': {
      const connected = hasLiveSessionConnection(state)
      const activeSid = state.sessionId ?? state.resumeSessionId ?? state.locationSessionId
      if (!connected && activeSid === null) {
        return {
          state: {
            ...state,
            ...clearLocationConsentFields(),
          },
          effects: [],
        }
      }
      return {
        state: {
          ...state,
          locationStatus: 'revoked',
          locationCoords: null,
          locationSessionId: activeSid,
          locationGrantId: null,
          locationSyncAttempts: 0,
          pendingLocationSync: !connected,
          pendingLocationResetOverride: false,
          locationRequestPending: false,
          locationError: null,
        },
        effects: connected
          ? [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }]
          : [],
      }
    }

    case 'LOCATION_SYNC_SUCCEEDED': {
      if (state.locationSyncAttempts === 0) {
        return { state, effects: [] }
      }
      return {
        state: {
          ...state,
          locationSyncAttempts: 0,
        },
        effects: [],
      }
    }

    case 'LOCATION_SYNC_FAILED': {
      if (state.locationStatus === 'unchanged') {
        return { state, effects: [] }
      }
      const nextPendingReset =
        state.locationStatus === 'set'
          ? Boolean(state.pendingLocationResetOverride || event.resetOverride)
          : false
      const nextSyncAttempts = state.locationSyncAttempts + 1
      const canRetry = state.locationSyncAttempts < MAX_RESUME_ATTEMPTS

      if (!canRetry) {
        return fatalLocationSyncTransition(state)
      }

      if (event.suppressedAction) {
        const candidateResumeId = state.resumeSessionId ?? state.sessionId
        if (candidateResumeId) {
          const baseDelayMs = RESUME_BACKOFF_DELAYS_MS[nextSyncAttempts - 1] ?? 1000
          const nextEpoch = state.connectionEpoch + 1
          return {
            state: {
              ...state,
              phase: 'connecting',
              micActive:
                event.suppressedAction.kind === 'capture' ||
                (state.inputMode === 'continuous' && state.micActive),
              hasCapturedAudioInTurn: false,
              locationRequestPending: false,
              locationSyncAttempts: nextSyncAttempts,
              pendingLocationSync: true,
              pendingLocationResetOverride: nextPendingReset,
              connectionEpoch: nextEpoch,
              resumeSessionId: candidateResumeId,
              resumeAttempts: nextSyncAttempts,
              playerActive: false,
              turnCompletedWhileSpeaking: false,
              pendingGoAwaySessionId: null,
              pendingPostConnect: event.suppressedAction,
              userHasFloor: false,
            },
            effects: [
              { type: 'CLEAR_RECONNECT_TIMER' },
              { type: 'CLEAR_THINKING_WATCHDOG' },
              { type: 'STOP_TRAILING_SILENCE' },
              { type: 'STOP_MIC_CAPTURE' },
              { type: 'CLOSE_WS' },
              {
                type: 'SCHEDULE_RECONNECT',
                epoch: nextEpoch,
                attempt: nextSyncAttempts,
                baseDelayMs,
              },
            ],
          }
        }
        return fatalLocationSyncTransition(state)
      }

      return {
        state: {
          ...state,
          locationSyncAttempts: nextSyncAttempts,
          pendingLocationSync: true,
          pendingLocationResetOverride: nextPendingReset,
        },
        effects: [],
      }
    }

    case 'LOCATION_REQUEST_FAILED': {
      const hadActiveGrant =
        state.locationStatus === 'set' ||
        state.locationCoords !== null ||
        state.locationGrantId !== null
      if (event.permissionDenied && hadActiveGrant) {
        const connected = hasLiveSessionConnection(state)
        const activeSid = state.sessionId ?? state.resumeSessionId ?? state.locationSessionId
        if (!connected && activeSid === null) {
          return {
            state: {
              ...state,
              ...clearLocationConsentFields(),
              locationError: event.message,
            },
            effects: [],
          }
        }
        return {
          state: {
            ...state,
            locationStatus: 'revoked',
            locationCoords: null,
            locationSessionId: activeSid,
            locationGrantId: null,
            locationSyncAttempts: 0,
            pendingLocationSync: !connected,
            pendingLocationResetOverride: false,
            locationRequestPending: false,
            locationError: event.message,
          },
          effects: connected
            ? [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }]
            : [],
        }
      }
      return {
        state: {
          ...state,
          locationRequestPending: false,
          locationError: event.message,
        },
        effects: [],
      }
    }

    case 'SERVER_MESSAGE': {
      if (event.epoch !== state.connectionEpoch) {
        return { state, effects: [] }
      }
      return reduceServerMessage(state, event.msg)
    }

    case 'PLAYER_DRAINED': {
      if (event.playbackEpoch !== state.playbackEpoch) {
        return { state, effects: [] }
      }

      if (state.phase === 'drainingFarewell') {
        return {
          state: {
            ...state,
            phase: 'ended',
            micActive: false,
            hasCapturedAudioInTurn: false,
            playerActive: false,
            sessionId: null,
            resumeSessionId: null,
            resumeAttempts: 0,
            ...clearLocationConsentFields(),
          },
          effects: [{ type: 'CLOSE_WS' }],
        }
      }

      if (state.pendingGoAwaySessionId) {
        const nextEpoch = state.connectionEpoch + 1
        const resumeId = state.pendingGoAwaySessionId
        return {
          state: {
            ...state,
            phase: 'connecting',
            connectionEpoch: nextEpoch,
            locationRequestPending: false,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            pendingGoAwaySessionId: null,
            resumeSessionId: resumeId,
            resumeAttempts: 0,
            pendingPostConnect: state.pendingPostConnect,
          },
          effects: [
            { type: 'CLEAR_RECONNECT_TIMER' },
            { type: 'STOP_MIC_CAPTURE' },
            { type: 'CLOSE_WS' },
            buildOpenWsEffect(nextEpoch, state.persona, resumeId, state.seenUiSeqKey),
          ],
        }
      }

      if (state.phase === 'agentSpeaking') {
        if (!state.turnCompletedWhileSpeaking) {
          return {
            state: {
              ...state,
              playerActive: false,
            },
            effects: [],
          }
        }
        const { nextPhase, extraEffects } = finishAgentTurnPhase(state)
        return {
          state: {
            ...state,
            phase: nextPhase,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
          },
          effects: extraEffects,
        }
      }

      return { state: { ...state, playerActive: false }, effects: [] }
    }

    case 'THINKING_WATCHDOG_FIRED': {
      if (event.epoch !== state.connectionEpoch || state.phase !== 'thinking') {
        return { state, effects: [] }
      }
      const { nextPhase, extraEffects } = finishAgentTurnPhase(state)
      return {
        state: {
          ...state,
          phase: nextPhase,
        },
        effects: [{ type: 'STOP_TRAILING_SILENCE' }, ...extraEffects],
      }
    }

    case 'RECONNECT_TIMER_FIRED': {
      if (
        event.epoch !== state.connectionEpoch ||
        state.phase !== 'connecting' ||
        state.resumeSessionId === null
      ) {
        return { state, effects: [] }
      }
      return {
        state,
        effects: [
          buildOpenWsEffect(
            state.connectionEpoch,
            state.persona,
            state.resumeSessionId,
            state.seenUiSeqKey,
          ),
        ],
      }
    }

    case 'WS_CLOSED': {
      if (event.epoch !== state.connectionEpoch) {
        return { state, effects: [] }
      }
      if (
        state.phase === 'ended' ||
        state.phase === 'drainingFarewell' ||
        state.phase === 'paused' ||
        state.phase === 'disconnected'
      ) {
        return { state, effects: [{ type: 'STOP_MIC_CAPTURE' }] }
      }
      if (state.pendingGoAwaySessionId && state.playerActive) {
        return { state, effects: [{ type: 'STOP_MIC_CAPTURE' }] }
      }

      const candidateResumeId =
        state.resumeSessionId ??
        ((state.phase === 'ready' ||
          state.phase === 'thinking' ||
          state.phase === 'agentSpeaking') &&
        state.sessionId !== null
          ? state.sessionId
          : null)

      if (candidateResumeId && state.resumeAttempts < MAX_RESUME_ATTEMPTS) {
        const attempt = state.resumeAttempts + 1
        const baseDelayMs = RESUME_BACKOFF_DELAYS_MS[attempt - 1] ?? 1000
        const nextEpoch = state.connectionEpoch + 1
        return {
          state: {
            ...state,
            phase: 'connecting',
            micActive: state.inputMode === 'continuous' ? state.micActive : false,
            hasCapturedAudioInTurn: false,
            locationRequestPending: false,
            connectionEpoch: nextEpoch,
            resumeSessionId: candidateResumeId,
            resumeAttempts: attempt,
            playerActive: false,
            turnCompletedWhileSpeaking: false,
            pendingGoAwaySessionId: null,
            userHasFloor: false,
          },
          effects: [
            { type: 'CLEAR_THINKING_WATCHDOG' },
            { type: 'STOP_TRAILING_SILENCE' },
            { type: 'STOP_MIC_CAPTURE' },
            {
              type: 'SCHEDULE_RECONNECT',
              epoch: nextEpoch,
              attempt,
              baseDelayMs,
            },
          ],
        }
      }
      return {
        state: {
          ...state,
          phase: 'error',
          micActive: false,
          hasCapturedAudioInTurn: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          userHasFloor: false,
          errorMessage:
            state.errorMessage ??
            event.reason ??
            'Connection lost. Unable to reach the concierge service.',
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
        ],
      }
    }

    case 'AUTH_SESSION_EXPIRED': {
      if (
        state.phase !== 'connecting' &&
        !(state.phase === 'error' && state.sessionId === null)
      ) {
        return { state, effects: [] }
      }
      const nextEpoch = state.connectionEpoch + 1
      return {
        state: {
          ...state,
          phase: 'error',
          authExpired: true,
          micActive: false,
          micDenied: false,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          connectionEpoch: nextEpoch,
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          pendingGoAwaySessionId: null,
          pendingPostConnect: null,
          userHasFloor: false,
          errorMessage:
            'Your sign-in session has expired. Reload the page to sign in again.',
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'CLOSE_WS' },
        ],
      }
    }
  }
}

function reduceServerMessage(
  state: SessionMachineState,
  msg: ServerMsg,
): TransitionResult {
  switch (msg.type) {
    case 'ready': {
      // Preserve seenUiSeqKey.maxSeq & in-progress response attribution on verified same-ID resume;
      // reset both on brand-new or replacement session IDs.
      const isSameSessionResume =
        state.seenUiSeqKey.sessionId !== '' && state.seenUiSeqKey.sessionId === msg.sessionId
      const seenUiSeqKey = isSameSessionResume
        ? state.seenUiSeqKey
        : { sessionId: msg.sessionId, maxSeq: 0 }
      const nextHasAssistantTurn = isSameSessionResume
        ? state.currentResponseHasAssistantTurn
        : false
      const nextPendingMapsSources = isSameSessionResume ? state.pendingMapsSources : null

      // Scope location consent strictly to the active session:
      // 1. Intentional new opt-in made while connecting (`locationSessionId === null && pendingLocationSync`)
      //    binds to `msg.sessionId` and sends immediately before queued text/audio.
      // 2. Same-session resume (`locationSessionId === msg.sessionId`) replays active coords OR
      //    idempotently replays revocation (`lat=null, lng=null`) before queued text/audio.
      // 3. Replacement session ID (`locationSessionId !== null && locationSessionId !== msg.sessionId`)
      //    clears prior session's consent and NEVER replays old coordinates.
      const locationEffects: SessionEffect[] = []
      let locationPatch: {
        locationStatus: LocationStatus
        locationCoords: { lat: number; lng: number } | null
        locationSessionId: string | null
        locationGrantId: number | null
        pendingLocationSync: boolean
        pendingLocationResetOverride: boolean
        locationRequestPending: boolean
        locationError: string | null
      }

      if (
        state.locationStatus === 'set' &&
        state.locationCoords &&
        state.locationSessionId === null &&
        state.pendingLocationSync
      ) {
        locationEffects.push({
          type: 'SEND_CLIENT_LOCATION',
          lat: state.locationCoords.lat,
          lng: state.locationCoords.lng,
          resetOverride: state.pendingLocationResetOverride,
        })
        locationPatch = {
          locationStatus: 'set',
          locationCoords: state.locationCoords,
          locationSessionId: msg.sessionId,
          locationGrantId: state.locationGrantId,
          pendingLocationSync: false,
          pendingLocationResetOverride: false,
          locationRequestPending: false,
          locationError: null,
        }
      } else if (state.locationSessionId !== null && state.locationSessionId === msg.sessionId) {
        if (state.locationStatus === 'set' && state.locationCoords) {
          locationEffects.push({
            type: 'SEND_CLIENT_LOCATION',
            lat: state.locationCoords.lat,
            lng: state.locationCoords.lng,
            resetOverride: state.pendingLocationResetOverride,
          })
          locationPatch = {
            locationStatus: 'set',
            locationCoords: state.locationCoords,
            locationSessionId: msg.sessionId,
            locationGrantId: state.locationGrantId,
            pendingLocationSync: false,
            pendingLocationResetOverride: false,
            locationRequestPending: false,
            locationError: null,
          }
        } else if (state.locationStatus === 'revoked') {
          locationEffects.push({
            type: 'SEND_CLIENT_LOCATION',
            lat: null,
            lng: null,
          })
          locationPatch = {
            locationStatus: 'revoked',
            locationCoords: null,
            locationSessionId: msg.sessionId,
            locationGrantId: null,
            pendingLocationSync: false,
            pendingLocationResetOverride: false,
            locationRequestPending: false,
            locationError: null,
          }
        } else {
          locationPatch = clearLocationConsentFields()
        }
      } else if (state.locationSessionId !== null && state.locationSessionId !== msg.sessionId) {
        locationPatch = clearLocationConsentFields()
      } else {
        locationPatch = {
          ...clearLocationConsentFields(),
          locationError: state.locationError,
        }
      }

      const pending = state.pendingPostConnect
      // Explicit queued text always takes precedence over implicit continuous-mode rearm.
      if (pending?.kind === 'text') {
        return {
          state: {
            ...state,
            phase: 'thinking',
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            ...locationPatch,
            sessionId: msg.sessionId,
            resumeSessionId: null,
            resumeAttempts: 0,
            seenUiSeqKey,
            pendingPostConnect: null,
            authExpired: false,
            errorMessage: null,
          },
          effects: [
            ...locationEffects,
            { type: 'SEND_CLIENT_TEXT', text: pending.text },
            {
              type: 'START_THINKING_WATCHDOG',
              epoch: state.connectionEpoch,
              timeoutMs: THINKING_WATCHDOG_MS,
            },
          ],
        }
      }
      if (pending?.kind === 'capture') {
        return {
          state: {
            ...state,
            phase: 'capturing',
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            ...locationPatch,
            sessionId: msg.sessionId,
            resumeSessionId: null,
            resumeAttempts: 0,
            seenUiSeqKey,
            pendingPostConnect: null,
            authExpired: false,
            errorMessage: null,
          },
          effects: [...locationEffects, { type: 'START_MIC_CAPTURE' }],
        }
      }
      // Implicit continuous-mode capture rearm preserves in-progress same-session attribution.
      if (state.inputMode === 'continuous' && state.micActive) {
        return {
          state: {
            ...state,
            phase: 'capturing',
            micActive: true,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: nextHasAssistantTurn,
            pendingMapsSources: nextPendingMapsSources,
            ...locationPatch,
            sessionId: msg.sessionId,
            resumeSessionId: null,
            resumeAttempts: 0,
            seenUiSeqKey,
            pendingPostConnect: null,
            authExpired: false,
            errorMessage: null,
          },
          effects: [...locationEffects, { type: 'START_MIC_CAPTURE' }],
        }
      }
      return {
        state: {
          ...state,
          phase: 'ready',
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: nextHasAssistantTurn,
          pendingMapsSources: nextPendingMapsSources,
          ...locationPatch,
          sessionId: msg.sessionId,
          resumeSessionId: null,
          resumeAttempts: 0,
          seenUiSeqKey,
          authExpired: false,
          errorMessage: null,
        },
        effects: locationEffects,
      }
    }

    case 'transcript': {
      const effects: SessionEffect[] = msg.isFinal ? [{ type: 'STOP_TRAILING_SILENCE' }] : []
      return {
        state: {
          ...state,
          turns: appendOrUpdateUserTranscript(state.turns, msg.text, msg.isFinal),
        },
        effects,
      }
    }

    case 'text': {
      const clean = sanitizeAgentProse(msg.text, getFixture(state.persona))
      let nextTurns = appendOrUpdateAssistantText(
        state.turns,
        msg.text,
        msg.partial,
        state.persona,
        state.currentTurnHadAudio,
      )
      const producedAssistantTurn = clean.length > 0
      let nextPendingMapsSources = state.pendingMapsSources
      if (producedAssistantTurn && nextPendingMapsSources && nextPendingMapsSources.length > 0) {
        nextTurns = attachMapsSourcesToLatestAssistant(nextTurns, nextPendingMapsSources)
        nextPendingMapsSources = null
      }
      return {
        state: {
          ...state,
          turns: nextTurns,
          currentResponseHasAssistantTurn:
            state.currentResponseHasAssistantTurn || producedAssistantTurn,
          pendingMapsSources: nextPendingMapsSources,
        },
        effects: [
          { type: 'STOP_TRAILING_SILENCE' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
        ],
      }
    }

    case 'audio': {
      if (state.userHasFloor) {
        return { state, effects: [{ type: 'STOP_TRAILING_SILENCE' }] }
      }
      const nextPhase: SessionPhase =
        state.phase === 'drainingFarewell' ? 'drainingFarewell' : 'agentSpeaking'
      return {
        state: {
          ...state,
          phase: nextPhase,
          currentTurnHadAudio: true,
          playerActive: true,
          turnCompletedWhileSpeaking: false,
          turns: markLatestAssistantHadAudio(state.turns),
        },
        effects: [
          { type: 'STOP_TRAILING_SILENCE' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'ENQUEUE_AUDIO', data: msg.data, playbackEpoch: state.playbackEpoch },
        ],
      }
    }

    case 'ui_state': {
      const effects: SessionEffect[] = [{ type: 'STOP_TRAILING_SILENCE' }]
      const rawSeq = Number(msg.state.seq)
      if (!Number.isFinite(rawSeq)) {
        return { state, effects }
      }
      const seq = Math.trunc(rawSeq)
      const currentSession = state.sessionId ?? ''
      const maxSeen =
        state.seenUiSeqKey.sessionId === currentSession ? state.seenUiSeqKey.maxSeq : 0

      if (seq < 1 || seq <= maxSeen) {
        return { state, effects }
      }

      const hasMatchingActiveLocationGrant =
        state.locationStatus === 'set' &&
        state.locationGrantId !== null &&
        state.sessionId !== null &&
        state.locationSessionId === state.sessionId
      const ignoreBrowserDerivedLivePanel =
        msg.state.page === 'rewards' &&
        msg.state.rewards_location_source === 'browser' &&
        !hasMatchingActiveLocationGrant

      if (!ignoreBrowserDerivedLivePanel) {
        effects.push({ type: 'APPLY_UI_STATE', state: { ...msg.state, seq }, tier: msg.tier })
      }
      const inferredAgent =
        msg.state.page === 'spending'
          ? 'everyday_banking_agent'
          : msg.state.page === 'savings'
            ? 'savings_agent'
            : msg.state.page === 'mortgage'
              ? 'mortgage_agent'
              : msg.state.page === 'rewards'
                ? 'rewards_agent'
                : state.activeAgentName

      const incomingSources =
        msg.state.maps_sources && msg.state.maps_sources.length > 0
          ? msg.state.maps_sources
          : null
      let nextTurns = state.turns
      let nextPendingMapsSources = state.pendingMapsSources
      if (incomingSources) {
        if (state.currentResponseHasAssistantTurn) {
          nextTurns = attachMapsSourcesToLatestAssistant(state.turns, incomingSources)
          nextPendingMapsSources = null
        } else {
          nextPendingMapsSources = incomingSources
        }
      }

      return {
        state: {
          ...state,
          seenUiSeqKey: { sessionId: currentSession, maxSeq: seq },
          latestUiState: ignoreBrowserDerivedLivePanel ? state.latestUiState : { ...msg.state, seq },
          latestUiTier: ignoreBrowserDerivedLivePanel ? state.latestUiTier : msg.tier,
          activeAgentName: inferredAgent,
          turns: nextTurns,
          pendingMapsSources: nextPendingMapsSources,
        },
        effects,
      }
    }

    case 'turn_diagnostics': {
      return {
        state: {
          ...state,
          activeAgentName: inferActiveAgentFromDiagnostics(state.activeAgentName, msg),
        },
        effects: [],
      }
    }

    case 'search_suggestions': {
      return {
        state: {
          ...state,
          turns: attachSearchSuggestions(state.turns, msg, state.currentTurnHadAudio),
        },
        effects: [],
      }
    }

    case 'turn_complete': {
      const preserveHeldUser = state.phase === 'capturing' && state.userHasFloor
      const finalizedTurns = finalizeOpenTurns(state.turns, preserveHeldUser)
      const effects: SessionEffect[] = [
        { type: 'STOP_TRAILING_SILENCE' },
        { type: 'CLEAR_THINKING_WATCHDOG' },
      ]
      if (state.phase === 'drainingFarewell') {
        return {
          state: {
            ...state,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            turns: finalizedTurns,
          },
          effects,
        }
      }
      if (state.playerActive) {
        return {
          state: {
            ...state,
            phase: 'agentSpeaking',
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            turnCompletedWhileSpeaking: true,
            turns: finalizedTurns,
          },
          effects,
        }
      }
      if (state.phase === 'capturing') {
        return {
          state: {
            ...state,
            phase: 'capturing',
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            turnCompletedWhileSpeaking: false,
            turns: finalizedTurns,
          },
          effects,
        }
      }
      const { nextPhase, extraEffects } = finishAgentTurnPhase(state)
      return {
        state: {
          ...state,
          phase: nextPhase,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          turnCompletedWhileSpeaking: false,
          turns: finalizedTurns,
        },
        effects: [...effects, ...extraEffects],
      }
    }

    case 'go_away': {
      if (state.phase === 'agentSpeaking' || state.playerActive) {
        return {
          state: {
            ...state,
            pendingGoAwaySessionId: msg.sessionId,
            resumeSessionId: msg.sessionId,
            resumeAttempts: 0,
          },
          effects: [],
        }
      }
      const nextEpoch = state.connectionEpoch + 1
      const rearmCapture =
        state.pendingPostConnect ??
        (state.phase === 'capturing' && state.inputMode !== 'continuous'
          ? ({ kind: 'capture' } as const)
          : null)
      return {
        state: {
          ...state,
          phase: 'connecting',
          hasCapturedAudioInTurn: false,
          locationRequestPending: false,
          connectionEpoch: nextEpoch,
          resumeSessionId: msg.sessionId,
          resumeAttempts: 0,
          pendingPostConnect: rearmCapture,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'CLOSE_WS' },
          buildOpenWsEffect(nextEpoch, state.persona, msg.sessionId, state.seenUiSeqKey),
        ],
      }
    }

    case 'session_expired': {
      return {
        state: {
          ...state,
          phase: 'paused',
          micActive: false,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          userHasFloor: false,
          errorMessage: null,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'CLOSE_WS' },
        ],
      }
    }

    case 'interrupt': {
      const nextPhase =
        state.phase === 'capturing'
          ? 'capturing'
          : state.inputMode === 'continuous' && state.micActive
            ? 'capturing'
            : 'ready'
      const extra: SessionEffect[] =
        nextPhase === 'capturing' && state.phase !== 'capturing' ? [{ type: 'UNMUTE_MIC' }] : []
      return {
        state: {
          ...state,
          playbackEpoch: state.playbackEpoch + 1,
          playerActive: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          turnCompletedWhileSpeaking: false,
          phase: nextPhase,
          turns: markActiveAssistantInterrupted(state.turns),
        },
        effects: [
          { type: 'STOP_TRAILING_SILENCE' },
          { type: 'FLUSH_PLAYER' },
          ...extra,
        ],
      }
    }

    case 'end': {
      const effects: SessionEffect[] = [
        { type: 'CLEAR_RECONNECT_TIMER' },
        { type: 'STOP_TRAILING_SILENCE' },
        { type: 'CLEAR_THINKING_WATCHDOG' },
        { type: 'STOP_MIC_CAPTURE' },
      ]
      if (state.playerActive) {
        return {
          state: {
            ...state,
            phase: 'drainingFarewell',
            micActive: false,
            hasCapturedAudioInTurn: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            ...clearLocationConsentFields(),
            resumeSessionId: null,
            resumeAttempts: 0,
          },
          effects,
        }
      }
      effects.push({ type: 'CLOSE_WS' })
      return {
        state: {
          ...state,
          phase: 'ended',
          micActive: false,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          userHasFloor: false,
        },
        effects,
      }
    }

    case 'error': {
      if (state.sessionId !== null && (state.phase === 'thinking' || Boolean(msg.field))) {
        const { nextPhase, extraEffects } = finishAgentTurnPhase(state)
        return {
          state: {
            ...state,
            phase: nextPhase,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
            currentResponseHasAssistantTurn: false,
            pendingMapsSources: null,
            userHasFloor: false,
            errorMessage: msg.message,
          },
          effects: [
            { type: 'STOP_TRAILING_SILENCE' },
            { type: 'CLEAR_THINKING_WATCHDOG' },
            ...extraEffects,
          ],
        }
      }
      return {
        state: {
          ...state,
          phase: 'error',
          micActive: false,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          currentResponseHasAssistantTurn: false,
          pendingMapsSources: null,
          ...clearLocationConsentFields(),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          userHasFloor: false,
          errorMessage: msg.message,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'STOP_TRAILING_SILENCE' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
        ],
      }
    }
  }
}
