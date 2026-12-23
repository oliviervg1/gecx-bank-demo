// Server-to-browser WebSocket message reducer for the BidiRunSession state machine.

import type { ServerMsg, ServerTurnDiagnosticsMsg } from './protocol'
import {
  appendOrUpdateAssistantText,
  appendOrUpdateUserTranscript,
  attachSearchSuggestions,
  finalizeOpenTurns,
  markActiveAssistantInterrupted,
  markLatestAssistantHadAudio,
} from './sessionTurns'
import {
  THINKING_WATCHDOG_MS,
  buildOpenWsEffect,
  clearBrowserDerivedUiState,
  clearLocationConsentFields,
  finishAgentTurnPhase,
  type LocationConsent,
  type SessionEffect,
  type SessionMachineState,
  type SessionPhase,
  type TransitionResult,
} from './sessionTypes'

const LOCATION_ERROR_FIELDS = new Set(['location', 'lat', 'lng', 'grantId'])

function inferActiveAgentFromDiagnostics(
  current: string,
  diag: ServerTurnDiagnosticsMsg,
): string {
  let active = current
  for (const xfer of diag.agentTransfers) {
    const rawTarget = String(
      xfer.targetAgent ?? xfer.target_agent ?? xfer.displayName ?? xfer.display_name ?? '',
    )
    const tail = rawTarget.split('/').filter(Boolean).pop()
    if (tail) active = tail
  }
  return active
}

export function reduceServerMessage(
  state: SessionMachineState,
  msg: ServerMsg,
): TransitionResult {
  switch (msg.type) {
    case 'ready': {
      // Preserve seenUiSeqKey.maxSeq on verified same-ID resume;
      // reset on brand-new or replacement session IDs.
      const isSameSessionResume =
        state.seenUiSeqKey.sessionId !== '' && state.seenUiSeqKey.sessionId === msg.sessionId
      const seenUiSeqKey = isSameSessionResume
        ? state.seenUiSeqKey
        : { sessionId: msg.sessionId, maxSeq: 0 }

      // Scope location consent strictly to the active session:
      // 1. Unbound pre-ready opt-in (`sessionId === null`) or verified same-session resume
      //    binds/replays active coords before queued text/audio.
      // 2. Verified same-session resume idempotently replays revocation (`lat=null, lng=null`)
      //    before queued text/audio.
      // 3. Replacement session ID clears prior session's consent, pending geolocation UI, and
      //    never replays old coords.
      const expectedSid = state.sessionId ?? state.resumeSessionId
      const isReplacementSession = expectedSid !== null && expectedSid !== msg.sessionId
      const nextRequestPending = isReplacementSession ? false : state.locationRequestPending
      const locationEffects: SessionEffect[] = []
      let locationPatch: {
        location: LocationConsent
        locationRequestPending: boolean
        locationError: string | null
      }
      if (
        state.location.kind === 'set' &&
        (state.location.sessionId === null || state.location.sessionId === msg.sessionId)
      ) {
        locationEffects.push({
          type: 'SEND_CLIENT_LOCATION',
          lat: state.location.coords.lat,
          lng: state.location.coords.lng,
          grantId: state.location.grantId,
        })
        locationPatch = {
          location: { ...state.location, sessionId: msg.sessionId },
          locationRequestPending: nextRequestPending,
          locationError: null,
        }
      } else if (state.location.kind === 'revoked' && state.location.sessionId === msg.sessionId) {
        locationEffects.push({ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null })
        locationPatch = {
          location: state.location,
          locationRequestPending: nextRequestPending,
          locationError: null,
        }
      } else if (state.location.kind !== 'unchanged') {
        locationPatch = {
          ...clearLocationConsentFields(),
          locationRequestPending: nextRequestPending,
        }
      } else {
        locationPatch = {
          ...clearLocationConsentFields(),
          locationRequestPending: nextRequestPending,
          locationError: isReplacementSession ? null : state.locationError,
        }
      }

      const uiStatePatch =
        locationPatch.location.kind === 'set'
          ? { latestUiState: state.latestUiState }
          : clearBrowserDerivedUiState(state)

      const baseReadyState = {
        ...state,
        hasCapturedAudioInTurn: false,
        currentTurnHadAudio: false,
        ...locationPatch,
        ...uiStatePatch,
        sessionId: msg.sessionId,
        resumeSessionId: null,
        resumeAttempts: 0,
        pendingGoAwaySessionId: null,
        seenUiSeqKey,
        authExpired: false,
        errorMessage: null,
        sessionExpiredMessage: null,
      }

      const pending = state.pendingPostConnect
      if (pending?.kind === 'text') {
        return {
          state: {
            ...baseReadyState,
            phase: 'thinking',
            pendingPostConnect: null,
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
      if (pending?.kind === 'capture' || (state.inputMode === 'continuous' && state.micActive)) {
        return {
          state: {
            ...baseReadyState,
            phase: 'capturing',
            micActive: true,
            pendingPostConnect: null,
          },
          effects: [...locationEffects, { type: 'START_MIC_CAPTURE' }],
        }
      }
      return {
        state: {
          ...baseReadyState,
          phase: 'ready',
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
      const nextTurns = appendOrUpdateAssistantText(
        state.turns,
        msg.text,
        msg.partial,
        state.currentTurnHadAudio,
      )
      if (nextTurns === state.turns) {
        return { state, effects: [] }
      }
      return {
        state: {
          ...state,
          turns: nextTurns,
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
      const seq = msg.state.seq
      if (typeof seq !== 'number' || !Number.isInteger(seq)) {
        return { state, effects }
      }
      const currentSession = state.sessionId ?? ''
      const maxSeen =
        state.seenUiSeqKey.sessionId === currentSession ? state.seenUiSeqKey.maxSeq : 0

      if (seq < 1 || seq <= maxSeen) {
        return { state, effects }
      }

      const hasMatchingActiveLocationGrant =
        state.location.kind === 'set' &&
        state.sessionId !== null &&
        state.location.sessionId === state.sessionId &&
        msg.state.rewards_location_grant_id === state.location.grantId

      // Gate browser-sourced ui_state strictly on an active matching grant,
      // consuming seq without applying UI state or mutating activeAgentName.
      if (msg.state.rewards_location_source === 'browser' && !hasMatchingActiveLocationGrant) {
        return {
          state: {
            ...state,
            seenUiSeqKey: { sessionId: currentSession, maxSeq: seq },
          },
          effects,
        }
      }

      effects.push({ type: 'APPLY_UI_STATE', state: msg.state })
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

      return {
        state: {
          ...state,
          seenUiSeqKey: { sessionId: currentSession, maxSeq: seq },
          latestUiState: msg.state,
          activeAgentName: inferredAgent,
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
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          pendingGoAwaySessionId: null,
          playerActive: false,
          userHasFloor: false,
          errorMessage: null,
          sessionExpiredMessage: msg.message.trim() || null,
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
            ...clearLocationConsentFields(),
            ...clearBrowserDerivedUiState(state),
            resumeSessionId: null,
            resumeAttempts: 0,
            pendingGoAwaySessionId: null,
            sessionExpiredMessage: null,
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
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          pendingGoAwaySessionId: null,
          playerActive: false,
          userHasFloor: false,
          sessionExpiredMessage: null,
        },
        effects,
      }
    }

    case 'error': {
      const isLocationFieldError =
        msg.field !== undefined && LOCATION_ERROR_FIELDS.has(msg.field)
      if (isLocationFieldError && state.sessionId !== null) {
        // Live location rejection is not an end-of-turn signal: keep any in-flight capture,
        // thinking watchdog, or TTS playback intact while failing closed on browser consent
        // and sending an idempotent null-pair revocation upstream (and retaining `'revoked'`
        // for same-ID resume in case a newer grant raced ahead of this delayed error).
        return {
          state: {
            ...state,
            ...clearLocationConsentFields(),
            ...clearBrowserDerivedUiState(state),
            location: { kind: 'revoked', sessionId: state.sessionId },
            locationError: msg.message,
          },
          effects: [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }],
        }
      }
      if (state.sessionId !== null && (state.phase === 'thinking' || Boolean(msg.field))) {
        const { nextPhase, extraEffects } = finishAgentTurnPhase(state)
        return {
          state: {
            ...state,
            phase: nextPhase,
            hasCapturedAudioInTurn: false,
            currentTurnHadAudio: false,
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
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
          locationError: isLocationFieldError ? msg.message : null,
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          pendingGoAwaySessionId: null,
          playerActive: false,
          userHasFloor: false,
          errorMessage: msg.message,
          sessionExpiredMessage: null,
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
