// Pure deterministic reducer and public barrel for BidiRunSession voice and text lifecycle.

import { reduceServerMessage } from './sessionServerReducer'
import { markActiveAssistantInterrupted } from './sessionTurns'
import {
  MAX_RESUME_ATTEMPTS,
  RESUME_BACKOFF_DELAYS_MS,
  THINKING_WATCHDOG_MS,
  WS_CONNECT_TIMEOUT_MS,
  buildOpenWsEffect,
  clearBrowserDerivedUiState,
  clearLocationConsentFields,
  computeReconnectDelayMs,
  createInitialSessionState,
  finishAgentTurnPhase,
  hasLiveSessionConnection,
  type ConversationTurn,
  type InputMode,
  type LocationConsent,
  type PendingPostConnectAction,
  type SessionEffect,
  type SessionEvent,
  type SessionMachineState,
  type SessionPhase,
  type TransitionResult,
} from './sessionTypes'

export {
  MAX_RESUME_ATTEMPTS,
  RESUME_BACKOFF_DELAYS_MS,
  THINKING_WATCHDOG_MS,
  WS_CONNECT_TIMEOUT_MS,
  computeReconnectDelayMs,
  createInitialSessionState,
  type ConversationTurn,
  type InputMode,
  type LocationConsent,
  type PendingPostConnectAction,
  type SessionEffect,
  type SessionEvent,
  type SessionMachineState,
  type SessionPhase,
  type TransitionResult,
}

function resumeDeferredGoAwayWithAction(
  state: SessionMachineState,
  resumeId: string,
  pendingPostConnect: NonNullable<PendingPostConnectAction>,
  turns: ConversationTurn[],
  micActive: boolean,
): TransitionResult {
  const nextEpoch = state.connectionEpoch + 1
  return {
    state: {
      ...state,
      phase: 'connecting',
      micActive,
      hasCapturedAudioInTurn: false,
      currentTurnHadAudio: false,
      locationRequestPending: false,
      connectionEpoch: nextEpoch,
      playbackEpoch: state.playbackEpoch + 1,
      resumeSessionId: resumeId,
      resumeAttempts: 0,
      playerActive: false,
      turnCompletedWhileSpeaking: false,
      pendingGoAwaySessionId: null,
      pendingPostConnect,
      userHasFloor: false,
      micDenied: false,
      errorMessage: null,
      turns,
    },
    effects: [
      { type: 'CLEAR_RECONNECT_TIMER' },
      { type: 'CLEAR_THINKING_WATCHDOG' },
      { type: 'STOP_TRAILING_SILENCE' },
      { type: 'STOP_MIC_CAPTURE' },
      { type: 'FLUSH_PLAYER' },
      { type: 'CLOSE_WS' },
      buildOpenWsEffect(nextEpoch, state.persona, resumeId, state.seenUiSeqKey),
    ],
  }
}

function reducePttPress(state: SessionMachineState): TransitionResult {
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
      return {
        state: {
          ...state,
          phase: 'capturing',
          micActive: true,
          hasCapturedAudioInTurn: false,
          currentTurnHadAudio: false,
          micDenied: false,
          errorMessage: null,
          sessionExpiredMessage: null,
          userHasFloor: false,
        },
        effects: [{ type: 'START_MIC_CAPTURE' }],
      }
    }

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
        micActive: true,
        hasCapturedAudioInTurn: false,
        currentTurnHadAudio: false,
        locationRequestPending: false,
        connectionEpoch: nextEpoch,
        playbackEpoch: state.playbackEpoch + 1,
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
        sessionExpiredMessage: null,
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

  // Deliberate barge-in while a GoAway reconnect is deferred behind TTS playback:
  // stop/flush playback and transition once into the pending resume with capture queued.
  if (state.pendingGoAwaySessionId) {
    return resumeDeferredGoAwayWithAction(
      state,
      state.pendingGoAwaySessionId,
      { kind: 'capture' },
      markActiveAssistantInterrupted(state.turns),
      true,
    )
  }

  // Deliberate barge-in during agentSpeaking flushes player, bumps playbackEpoch, and claims floor.
  if (state.phase === 'agentSpeaking') {
    return {
      state: {
        ...state,
        phase: 'capturing',
        micActive: true,
        hasCapturedAudioInTurn: false,
        currentTurnHadAudio: false,
        playbackEpoch: state.playbackEpoch + 1,
        playerActive: false,
        turnCompletedWhileSpeaking: false,
        userHasFloor: true,
        turns: markActiveAssistantInterrupted(state.turns),
      },
      effects: [
        { type: 'CLEAR_THINKING_WATCHDOG' },
        { type: 'FLUSH_PLAYER' },
        { type: 'START_MIC_CAPTURE' },
      ],
    }
  }

  // Pressing PTT during `thinking` claims the floor so arriving audio cannot mute the user.
  if (state.phase === 'thinking') {
    return {
      state: {
        ...state,
        phase: 'capturing',
        micActive: true,
        hasCapturedAudioInTurn: false,
        currentTurnHadAudio: false,
        playbackEpoch: state.playbackEpoch + 1,
        playerActive: false,
        turnCompletedWhileSpeaking: false,
        userHasFloor: true,
        micDenied: false,
        errorMessage: null,
      },
      effects: [
        { type: 'CLEAR_THINKING_WATCHDOG' },
        { type: 'STOP_TRAILING_SILENCE' },
        { type: 'START_MIC_CAPTURE' },
      ],
    }
  }

  return {
    state: {
      ...state,
      phase: 'capturing',
      micActive: true,
      hasCapturedAudioInTurn: false,
      currentTurnHadAudio: false,
      userHasFloor: false,
      micDenied: false,
      errorMessage: null,
    },
    effects: [{ type: 'CLEAR_THINKING_WATCHDOG' }, { type: 'START_MIC_CAPTURE' }],
  }
}

function reduceTextSubmit(state: SessionMachineState, rawText: string): TransitionResult {
  const clean = rawText.trim()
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
        locationRequestPending: false,
        connectionEpoch: nextEpoch,
        playbackEpoch: state.playbackEpoch + 1,
        sessionId: null,
        resumeSessionId: null,
        resumeAttempts: 0,
        pendingGoAwaySessionId: null,
        playerActive: false,
        pendingPostConnect: { kind: 'text', text: clean },
        userHasFloor: false,
        authExpired: false,
        errorMessage: null,
        sessionExpiredMessage: null,
        micDenied: false,
        turns: updatedTurns,
      },
      effects,
    }
  }

  if (state.phase === 'connecting') {
    const cancelPendingPtt =
      state.inputMode === 'ptt' &&
      (state.micActive || state.pendingPostConnect?.kind === 'capture')
    return {
      state: {
        ...state,
        micActive: cancelPendingPtt ? false : state.micActive,
        hasCapturedAudioInTurn: false,
        userHasFloor: cancelPendingPtt ? false : state.userHasFloor,
        currentTurnHadAudio: false,
        pendingPostConnect: { kind: 'text', text: clean },
        turns: updatedTurns,
      },
      effects: cancelPendingPtt ? [{ type: 'STOP_MIC_CAPTURE' }] : [],
    }
  }

  // Deliberate text barge-in while a GoAway reconnect is deferred behind TTS playback:
  // stop/flush playback and transition once into the pending resume with this text queued.
  if (state.pendingGoAwaySessionId) {
    const cancelPtt = state.inputMode === 'ptt' && state.micActive
    return resumeDeferredGoAwayWithAction(
      state,
      state.pendingGoAwaySessionId,
      { kind: 'text', text: clean },
      updatedTurns,
      cancelPtt ? false : state.micActive,
    )
  }

  const stopActivePtt =
    state.inputMode === 'ptt' && (state.phase === 'capturing' || state.micActive)
  const effects: SessionEffect[] = [{ type: 'STOP_TRAILING_SILENCE' }]
  if (stopActivePtt) {
    effects.push({ type: 'STOP_MIC_CAPTURE' })
  }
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
      micActive: stopActivePtt ? false : state.micActive,
      hasCapturedAudioInTurn: false,
      currentTurnHadAudio: false,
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

function reduceLocationEvent(
  state: SessionMachineState,
  event: Extract<
    SessionEvent,
    | { type: 'LOCATION_REQUEST_STARTED' }
    | { type: 'LOCATION_SET' }
    | { type: 'LOCATION_CLEARED' }
    | { type: 'LOCATION_REQUEST_FAILED' }
  >,
): TransitionResult {
  switch (event.type) {
    case 'LOCATION_REQUEST_STARTED':
      return {
        state: { ...state, locationRequestPending: true, locationError: null },
        effects: [],
      }

    case 'LOCATION_SET': {
      const coords = { lat: event.lat, lng: event.lng }
      const connected = hasLiveSessionConnection(state)
      const activeSid = state.sessionId ?? state.resumeSessionId
      const nextGrantSeq = state.locationGrantSeq + 1
      return {
        state: {
          ...state,
          ...clearBrowserDerivedUiState(state),
          location: {
            kind: 'set',
            coords,
            grantId: nextGrantSeq,
            sessionId: activeSid,
          },
          locationGrantSeq: nextGrantSeq,
          locationRequestPending: false,
          locationError: null,
        },
        effects: connected
          ? [
              {
                type: 'SEND_CLIENT_LOCATION',
                lat: coords.lat,
                lng: coords.lng,
                grantId: nextGrantSeq,
              },
            ]
          : [],
      }
    }

    case 'LOCATION_CLEARED': {
      const connected = hasLiveSessionConnection(state)
      const existingLocSid = state.location.kind === 'unchanged' ? null : state.location.sessionId
      const activeSid = state.sessionId ?? state.resumeSessionId ?? existingLocSid
      if (!connected && activeSid === null) {
        return {
          state: {
            ...state,
            ...clearLocationConsentFields(),
            ...clearBrowserDerivedUiState(state),
          },
          effects: [],
        }
      }
      return {
        state: {
          ...state,
          ...clearBrowserDerivedUiState(state),
          location:
            activeSid !== null
              ? { kind: 'revoked', sessionId: activeSid }
              : { kind: 'unchanged' },
          locationRequestPending: false,
          locationError: null,
        },
        effects: connected ? [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }] : [],
      }
    }

    case 'LOCATION_REQUEST_FAILED': {
      if (event.permissionDenied && state.location.kind === 'set') {
        const connected = hasLiveSessionConnection(state)
        const activeSid = state.sessionId ?? state.resumeSessionId ?? state.location.sessionId
        if (!connected && activeSid === null) {
          return {
            state: {
              ...state,
              ...clearLocationConsentFields(),
              ...clearBrowserDerivedUiState(state),
              locationError: event.message,
            },
            effects: [],
          }
        }
        return {
          state: {
            ...state,
            ...clearBrowserDerivedUiState(state),
            location:
              activeSid !== null
                ? { kind: 'revoked', sessionId: activeSid }
                : { kind: 'unchanged' },
            locationRequestPending: false,
            locationError: event.message,
          },
          effects: connected ? [{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }] : [],
        }
      }
      return {
        state: { ...state, locationRequestPending: false, locationError: event.message },
        effects: [],
      }
    }
  }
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
      return {
        state: {
          ...state,
          phase: 'connecting',
          connectionEpoch: nextEpoch,
          locationRequestPending: false,
          resumeAttempts: 0,
          pendingGoAwaySessionId: null,
          authExpired: false,
          errorMessage: null,
          sessionExpiredMessage: null,
          micDenied: false,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          buildOpenWsEffect(nextEpoch, state.persona, state.resumeSessionId, state.seenUiSeqKey),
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
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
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
          sessionExpiredMessage: null,
          ...(event.clearTurns
            ? {
                turns: [],
                activeAgentName: 'root_agent',
                latestUiState: null,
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
      return {
        state: {
          ...createInitialSessionState(event.persona, state.inputMode),
          phase: 'connecting',
          locationGrantSeq: state.locationGrantSeq,
          connectionEpoch: nextEpoch,
          playbackEpoch: state.playbackEpoch + 1,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
          { type: 'FLUSH_PLAYER' },
          { type: 'CLOSE_WS' },
          { type: 'RESET_UI_FOR_PERSONA', persona: event.persona },
          { type: 'OPEN_WS', epoch: nextEpoch, persona: event.persona, sessionId: null },
        ],
      }
    }

    case 'PTT_PRESS':
      return reducePttPress(state)

    case 'MIC_CAPTURE_ACTIVE':
      if (state.phase !== 'capturing' || state.hasCapturedAudioInTurn) {
        return { state, effects: [] }
      }
      return { state: { ...state, hasCapturedAudioInTurn: true }, effects: [] }

    case 'MIC_DEVICE_ENDED':
      return {
        state: {
          ...state,
          phase: state.phase === 'capturing' ? 'ready' : state.phase,
          micActive: false,
          hasCapturedAudioInTurn: false,
          userHasFloor: false,
        },
        effects: [{ type: 'STOP_MIC_CAPTURE' }],
      }

    case 'PTT_RELEASE': {
      if (state.inputMode === 'continuous') return { state, effects: [] }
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
          state: { ...state, micActive: false, hasCapturedAudioInTurn: false, userHasFloor: false },
          effects: [],
        }
      }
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

    case 'MIC_DENIED':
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

    case 'CLIENT_TEXT_SUBMIT':
      return reduceTextSubmit(state, event.text)

    case 'LOCATION_REQUEST_STARTED':
    case 'LOCATION_SET':
    case 'LOCATION_CLEARED':
    case 'LOCATION_REQUEST_FAILED':
      return reduceLocationEvent(state, event)

    case 'SERVER_MESSAGE':
      if (event.epoch !== state.connectionEpoch) return { state, effects: [] }
      return reduceServerMessage(state, event.msg)

    case 'PLAYER_DRAINED': {
      if (event.playbackEpoch !== state.playbackEpoch) return { state, effects: [] }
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
            pendingGoAwaySessionId: null,
            ...clearLocationConsentFields(),
            ...clearBrowserDerivedUiState(state),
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
          return { state: { ...state, playerActive: false }, effects: [] }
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
        state: { ...state, phase: nextPhase },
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
      if (event.epoch !== state.connectionEpoch) return { state, effects: [] }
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
            { type: 'SCHEDULE_RECONNECT', epoch: nextEpoch, attempt, baseDelayMs },
          ],
        }
      }
      return {
        state: {
          ...state,
          phase: 'error',
          micActive: false,
          hasCapturedAudioInTurn: false,
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
          sessionId: null,
          resumeSessionId: null,
          resumeAttempts: 0,
          playerActive: false,
          userHasFloor: false,
          errorMessage:
            state.errorMessage ??
            event.reason ??
            'Connection lost. Unable to reach the concierge service.',
          sessionExpiredMessage: null,
        },
        effects: [
          { type: 'CLEAR_RECONNECT_TIMER' },
          { type: 'CLEAR_THINKING_WATCHDOG' },
          { type: 'STOP_MIC_CAPTURE' },
        ],
      }
    }

    case 'AUTH_SESSION_EXPIRED': {
      if (event.epoch !== undefined && event.epoch !== state.connectionEpoch) {
        return { state, effects: [] }
      }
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
          ...clearLocationConsentFields(),
          ...clearBrowserDerivedUiState(state),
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
          sessionExpiredMessage: null,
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
