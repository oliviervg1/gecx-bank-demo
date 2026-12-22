import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'
import {
  MAX_AUDIO_B64_LEN,
  MAX_CLIENT_TEXT_CHARS,
  parseServerMsg,
  serializeClientMsg,
  type PersonaId,
  type ServerMsg,
  type UiViewStatePayload,
} from './protocol'
import {
  createAudioCapture,
  createAudioPlayer,
  type AudioCapture,
  type AudioPlayer,
} from './audio'
import {
  WS_CONNECT_TIMEOUT_MS,
  computeReconnectDelayMs,
  createInitialSessionState,
  reduceSessionMachine,
  type ConversationTurn,
  type LocationStatus,
  type PendingPostConnectAction,
  type SessionEffect,
  type SessionEvent,
  type SessionMachineState,
  type SessionPhase,
} from './sessionMachine'
import { usePersona } from '../personas/PersonaProvider'
import { buildClientStart } from './sessionVariables'
import { readPushToTalkFromLocation } from './pushToTalk'
import { useBankingViewState } from './BankingViewStateProvider'

export const PTT_MIC_IDLE_RELEASE_MS = 5_000

export type ConnState = 'idle' | 'connecting' | 'ready' | 'error'
export type MicState = 'idle' | 'listening' | 'held' | 'speaking' | 'muted'
export type AuthMode = 'local' | 'token' | 'iam' | 'gcip'

export function parseAuthMode(raw: unknown): AuthMode | null {
  if (raw === 'local' || raw === 'token' || raw === 'iam' || raw === 'gcip') {
    return raw
  }
  return null
}

export function getIapSignOutHref(authMode: AuthMode | null | undefined): string | null {
  if (authMode === 'gcip') return '/?gcp-iap-mode=GCIP_SIGNOUT'
  if (authMode === 'iam') return '/?gcp-iap-mode=CLEAR_LOGIN_COOKIE'
  return null
}

export interface AgentContextValue {
  phase: SessionPhase
  connState: ConnState
  micState: MicState
  sessionId: string | null
  turns: ConversationTurn[]
  activeAgentName: string
  latestUiState: UiViewStatePayload | null
  latestUiTier: 1 | 2 | 3 | null
  transcript: string | null
  agentText: string | null
  errorMessage: string | null
  micDenied: boolean
  authExpired?: boolean
  authMode?: AuthMode | null
  pushToTalk: boolean
  locationStatus?: LocationStatus
  locationCoords?: { lat: number; lng: number } | null
  locationGrantId?: number | null
  locationRequestPending?: boolean
  locationError?: string | null
  requestBrowserLocation?: () => void
  clearBrowserLocation?: () => void
  spacebarShortcutEnabled?: boolean
  setSpacebarShortcutEnabled?: (enabled: boolean) => void
  beginTalking: () => Promise<void>
  endTalking: () => void
  startMic: () => Promise<void>
  stopMic: () => void
  submitText: (text: string) => void
  reconnect: () => void
  reloadPage?: () => void
  disconnect: (opts?: { clearTurns?: boolean }) => void
}

export const AgentContext = createContext<AgentContextValue | null>(null)

const PROXY_URL =
  (import.meta as ImportMeta & { env: Record<string, string> }).env.VITE_PROXY_URL ||
  (typeof window !== 'undefined'
    ? `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws/agent`
    : 'ws://127.0.0.1:8765/ws/agent')

interface RuntimeCallbacks {
  applyServerUiState: (payload: UiViewStatePayload) => void
  resetUiState: () => void
  invalidateLiveRewardsForLocationChange: () => void
}

interface RuntimeSnapshot {
  machine: SessionMachineState
  authMode: AuthMode | null
}

interface SessionRuntime {
  subscribe: (listener: () => void) => () => void
  getSnapshot: () => RuntimeSnapshot
  pushToTalk: boolean
  mount: () => () => void
  syncExternalConfig: (
    persona: PersonaId,
    demoDate: string,
    callbacks: RuntimeCallbacks,
  ) => void
  unlockAudioOnGesture: () => void
  requestBrowserLocation: () => void
  clearBrowserLocation: () => void
  dispatch: (event: SessionEvent) => void
  awaitPendingCapture: () => Promise<void>
}

function isGeolocationPermissionDenied(err: GeolocationPositionError | unknown): boolean {
  if (typeof err === 'object' && err !== null && 'code' in err) {
    if ((err as { code?: unknown }).code === 1) {
      return true
    }
  }
  if (err instanceof Error) {
    return (
      err.name === 'NotAllowedError' ||
      err.name === 'PermissionDeniedError' ||
      err.name === 'SecurityError'
    )
  }
  return false
}

function classifyGeolocationError(err: GeolocationPositionError | unknown): string {
  if (typeof err === 'object' && err !== null && 'code' in err) {
    const code = (err as { code?: unknown }).code
    if (code === 1) {
      return 'Location access was denied. You can still browse any city or ask by postcode.'
    }
    if (code === 2) {
      return 'Location could not be determined right now. You can browse by city or postcode.'
    }
    if (code === 3) {
      return 'Location request timed out. Try again or pick a city below.'
    }
  }
  return 'Unable to read your location right now. You can pick a city or ask by postcode.'
}

function classifyMicCaptureError(err: unknown): string {
  const errName = err instanceof Error ? err.name : ''
  const errMsg = err instanceof Error ? err.message : String(err)
  if (
    errName === 'NotAllowedError' ||
    errName === 'PermissionDeniedError' ||
    errName === 'SecurityError'
  ) {
    return 'Microphone access denied. Allow microphone access and hold to retry.'
  }
  if (errName === 'NotFoundError' || errName === 'DevicesNotFoundError') {
    return 'No microphone detected. Connect a microphone and hold to retry.'
  }
  if (errName === 'NotReadableError' || errName === 'TrackStartError') {
    return 'Microphone is busy in another application. Hold to retry.'
  }
  return `Audio capture failed (${errMsg}). Hold to retry.`
}

function createSessionRuntime(
  initialPersona: PersonaId,
  initialDemoDate: string,
  initialCallbacks: RuntimeCallbacks,
): SessionRuntime {
  const pushToTalk = readPushToTalkFromLocation()
  let state: SessionMachineState = createInitialSessionState(
    initialPersona,
    pushToTalk ? 'ptt' : 'continuous',
  )
  let authMode: AuthMode | null = null
  let snapshot: RuntimeSnapshot = { machine: state, authMode }
  let demoDate = initialDemoDate
  let callbacks = initialCallbacks
  const listeners = new Set<() => void>()

  let ws: WebSocket | null = null
  let connectTimeoutTimer: number | null = null
  let reconnectTimer: number | null = null
  let pttIdleReleaseTimer: number | null = null
  let capture: AudioCapture | null = null
  let captureInitPromise: Promise<AudioCapture | null> | null = null
  let captureAbortController: AbortController | null = null
  let captureEpoch = 0
  let pendingCaptureStart: Promise<void> = Promise.resolve()
  let player: AudioPlayer | null = null
  let watchdogTimer: number | null = null
  let unmountTimer: number | null = null
  let geoRequestSeq = 0
  let readyConnectionEpoch = -1
  let authModeProbeAbort: AbortController | null = null
  let authModeProbeStarted = false
  let authModeReqSeq = 0
  let lastAppliedAuthModeSeq = 0
  let authExpiryProbeAbort: AbortController | null = null
  let isMounted = false

  // FIFO event queue eliminates re-entrant dispatch interleaving when synchronous
  // socket/audio effects emit follow-up events inside runEffect.
  const eventQueue: SessionEvent[] = []
  let isDispatching = false

  function updateSnapshotAndNotify() {
    snapshot = { machine: state, authMode }
    for (const listener of listeners) {
      listener()
    }
  }

  function applyValidatedAuthMode(mode: AuthMode, reqSeq: number) {
    lastAppliedAuthModeSeq = reqSeq
    if (mode !== authMode) {
      authMode = mode
      updateSnapshotAndNotify()
    }
  }

  function clearWatchdog() {
    if (watchdogTimer !== null) {
      clearTimeout(watchdogTimer)
      watchdogTimer = null
    }
  }

  function clearConnectTimeout() {
    if (connectTimeoutTimer !== null) {
      clearTimeout(connectTimeoutTimer)
      connectTimeoutTimer = null
    }
  }

  function clearReconnectTimer() {
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
  }

  function clearPttIdleReleaseTimer() {
    if (pttIdleReleaseTimer !== null) {
      clearTimeout(pttIdleReleaseTimer)
      pttIdleReleaseTimer = null
    }
  }

  function clearAuthModeProbe() {
    if (authModeProbeAbort !== null) {
      authModeProbeAbort.abort()
      authModeProbeAbort = null
    }
  }

  function clearAuthExpiryProbe() {
    if (authExpiryProbeAbort !== null) {
      authExpiryProbeAbort.abort()
      authExpiryProbeAbort = null
    }
  }

  function fetchAuthPing(signal: AbortSignal): Promise<Response> {
    return fetch('/api/auth/ping', {
      method: 'GET',
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
      credentials: 'same-origin',
      redirect: 'manual',
      cache: 'no-store',
      signal,
    })
  }

  async function applyAuthModeFromResponse(
    resp: Response,
    signal: AbortSignal,
    reqSeq: number,
  ): Promise<void> {
    if (!resp.ok || typeof resp.json !== 'function') return
    try {
      const payload: unknown = await resp.json()
      if (signal.aborted || !isMounted || reqSeq < lastAppliedAuthModeSeq) return
      if (payload && typeof payload === 'object' && 'auth_mode' in payload) {
        const parsed = parseAuthMode((payload as { auth_mode?: unknown }).auth_mode)
        if (parsed !== null) {
          applyValidatedAuthMode(parsed, reqSeq)
        }
      }
    } catch {
      // Ignore non-JSON bodies cleanly.
    }
  }

  function probeAuthModeOnMount() {
    if (authModeProbeStarted || typeof fetch !== 'function') return
    authModeProbeStarted = true
    clearAuthModeProbe()
    const ctrl = new AbortController()
    const reqSeq = ++authModeReqSeq
    authModeProbeAbort = ctrl
    void (async () => {
      try {
        const resp = await fetchAuthPing(ctrl.signal)
        if (ctrl.signal.aborted || !isMounted) return
        await applyAuthModeFromResponse(resp, ctrl.signal, reqSeq)
      } catch {
        // Ignore transient startup probe errors.
      } finally {
        if (authModeProbeAbort === ctrl) {
          authModeProbeAbort = null
        }
      }
    })()
  }

  function probeAuthSessionExpiry(expectedEpoch: number) {
    if (typeof fetch !== 'function') return
    clearAuthExpiryProbe()
    const ctrl = new AbortController()
    const reqSeq = ++authModeReqSeq
    authExpiryProbeAbort = ctrl
    void (async () => {
      try {
        const resp = await fetchAuthPing(ctrl.signal)
        if (ctrl.signal.aborted || !isMounted) return
        if (
          resp.status === 401 ||
          resp.status === 403 ||
          resp.type === 'opaqueredirect'
        ) {
          if (state.connectionEpoch === expectedEpoch) {
            dispatch({ type: 'AUTH_SESSION_EXPIRED', epoch: expectedEpoch })
          }
          return
        }
        await applyAuthModeFromResponse(resp, ctrl.signal, reqSeq)
      } catch {
        // Ignore network errors (never treat unreachable local server as auth expiry).
      } finally {
        if (authExpiryProbeAbort === ctrl) {
          authExpiryProbeAbort = null
        }
      }
    })()
  }

  function schedulePttIdleHardwareRelease() {
    if (!pushToTalk) return
    clearPttIdleReleaseTimer()
    pttIdleReleaseTimer = window.setTimeout(() => {
      pttIdleReleaseTimer = null
      if (state.phase !== 'capturing') {
        abortAndStopCapture()
      }
    }, PTT_MIC_IDLE_RELEASE_MS)
  }

  function abortAndStopCapture() {
    clearPttIdleReleaseTimer()
    captureEpoch += 1
    if (captureAbortController) {
      captureAbortController.abort()
      captureAbortController = null
    }
    capture?.stop()
    capture = null
    captureInitPromise = null
  }

  function ensurePlayer(): AudioPlayer | null {
    if (player) return player
    if (typeof AudioContext === 'undefined') return null
    try {
      player = createAudioPlayer({
        onIdle: () => {
          dispatch({ type: 'PLAYER_DRAINED', playbackEpoch: state.playbackEpoch })
        },
        onError: (err) => {
          console.warn('[Cloudbank Concierge] Audio playback error:', err.message)
        },
      })
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err)
      console.warn('[Cloudbank Concierge] Unable to initialize Web Audio playback:', detail)
      player = null
    }
    return player
  }

  async function ensureCaptureAndStart(): Promise<void> {
    clearPttIdleReleaseTimer()
    const requestedEpoch = captureEpoch
    try {
      if (!capture) {
        if (!captureInitPromise) {
          const abortCtrl = new AbortController()
          captureAbortController = abortCtrl
          captureInitPromise = createAudioCapture(
            (b64) => {
              if (!b64 || b64.length > MAX_AUDIO_B64_LEN) return
              // Gate PCM frames strictly on a verified ready session epoch with zero pending location sync.
              const isVerifiedReadySocket =
                readyConnectionEpoch === state.connectionEpoch &&
                !state.pendingLocationSync &&
                (state.phase === 'capturing' || state.phase === 'thinking')
              if (!isVerifiedReadySocket) return
              if (state.phase === 'capturing' && !state.hasCapturedAudioInTurn) {
                dispatch({ type: 'MIC_CAPTURE_ACTIVE' })
              }
              if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send(serializeClientMsg({ type: 'audio', data: b64 }))
              }
            },
            {
              startMuted: pushToTalk,
              signal: abortCtrl.signal,
              onEnded: () => {
                if (requestedEpoch === captureEpoch) {
                  capture = null
                  captureInitPromise = null
                  dispatch({ type: 'MIC_DEVICE_ENDED' })
                }
              },
            },
          )
            .then((created) => {
              if (requestedEpoch !== captureEpoch || abortCtrl.signal.aborted) {
                created.stop()
                return null
              }
              capture = created
              captureInitPromise = null
              captureAbortController = null
              return created
            })
            .catch((err) => {
              if (captureAbortController === abortCtrl) {
                captureAbortController = null
              }
              captureInitPromise = null
              throw err
            })
        }
        const created = await captureInitPromise
        if (!created) return
      }
      const activeCapture = capture
      if (!activeCapture || requestedEpoch !== captureEpoch) {
        activeCapture?.stop()
        return
      }
      if (state.phase !== 'capturing') {
        activeCapture.setMuted(true)
        schedulePttIdleHardwareRelease()
        return
      }
      await activeCapture.start()
      if (requestedEpoch !== captureEpoch) {
        activeCapture.stop()
        return
      }
      if (state.phase === 'capturing') {
        activeCapture.setMuted(false)
        dispatch({ type: 'MIC_CAPTURE_ACTIVE' })
      }
    } catch (err) {
      if (requestedEpoch !== captureEpoch) return
      if (err instanceof Error && err.name === 'AbortError') return
      dispatch({
        type: 'MIC_DENIED',
        message: classifyMicCaptureError(err),
      })
    }
  }

  function closeActiveSocket() {
    clearConnectTimeout()
    readyConnectionEpoch = -1
    if (!ws) return
    const active = ws
    ws = null
    active.onopen = null
    active.onmessage = null
    active.onerror = null
    active.onclose = null
    try {
      if (active.readyState === WebSocket.OPEN) {
        active.send(serializeClientMsg({ type: 'stop' }))
      }
      active.close()
    } catch {
      // Socket already closing/closed.
    }
  }

  function runEffect(effect: SessionEffect) {
    switch (effect.type) {
      case 'OPEN_WS': {
        clearAuthExpiryProbe()
        closeActiveSocket()
        const epoch = effect.epoch
        const targetPersona = effect.persona
        const resumeId = effect.sessionId
        const lastUiSeq = effect.lastUiSeq
        let lastErrorReason: string | undefined
        let didReceiveReady = false

        let socket: WebSocket
        try {
          socket = new WebSocket(PROXY_URL)
        } catch {
          dispatch({
            type: 'WS_CLOSED',
            epoch,
            reason: 'Unable to open concierge connection.',
          })
          return
        }
        ws = socket

        connectTimeoutTimer = window.setTimeout(() => {
          connectTimeoutTimer = null
          if (ws === socket && epoch === state.connectionEpoch && state.phase === 'connecting') {
            ws = null
            socket.onopen = null
            socket.onmessage = null
            socket.onerror = null
            socket.onclose = null
            try {
              socket.close()
            } catch {
              // Ignore close errors on stalled socket.
            }
            dispatch({
              type: 'WS_CLOSED',
              epoch,
              reason: 'Connection timed out while connecting to the concierge service.',
            })
            if (!didReceiveReady && isMounted) {
              probeAuthSessionExpiry(state.connectionEpoch)
            }
          }
        }, WS_CONNECT_TIMEOUT_MS)

        socket.onopen = () => {
          if (epoch !== state.connectionEpoch) return
          const startMsg = buildClientStart(targetPersona, {
            demoDate,
            sessionId: resumeId,
            lastUiSeq,
          })
          socket.send(serializeClientMsg(startMsg))
        }

        socket.onmessage = (ev: MessageEvent) => {
          if (epoch !== state.connectionEpoch) return
          let msg: ServerMsg
          try {
            msg = parseServerMsg(String(ev.data))
          } catch {
            return
          }
          if (msg.type === 'ready') {
            didReceiveReady = true
            clearConnectTimeout()
            clearAuthExpiryProbe()
          }
          dispatch({ type: 'SERVER_MESSAGE', epoch, msg })
        }

        socket.onerror = () => {
          lastErrorReason = 'Connection error. Unable to reach the concierge service.'
        }

        socket.onclose = () => {
          clearConnectTimeout()
          if (ws === socket) {
            ws = null
          }
          dispatch({ type: 'WS_CLOSED', epoch, reason: lastErrorReason })
          if (!didReceiveReady && isMounted) {
            probeAuthSessionExpiry(state.connectionEpoch)
          }
        }
        break
      }

      case 'CLOSE_WS': {
        clearAuthExpiryProbe()
        closeActiveSocket()
        break
      }

      case 'SCHEDULE_RECONNECT': {
        clearReconnectTimer()
        const ep = effect.epoch
        const delayMs = computeReconnectDelayMs(effect.attempt)
        reconnectTimer = window.setTimeout(() => {
          reconnectTimer = null
          dispatch({ type: 'RECONNECT_TIMER_FIRED', epoch: ep })
        }, delayMs)
        break
      }

      case 'CLEAR_RECONNECT_TIMER': {
        clearReconnectTimer()
        break
      }

      case 'START_MIC_CAPTURE': {
        pendingCaptureStart = ensureCaptureAndStart()
        break
      }

      case 'UNMUTE_MIC': {
        clearPttIdleReleaseTimer()
        if (state.phase === 'capturing') {
          if (capture) {
            capture.setMuted(false)
          } else {
            pendingCaptureStart = ensureCaptureAndStart()
          }
        }
        break
      }

      case 'FLUSH_MIC_AND_SEND_SILENCE': {
        if (pushToTalk) {
          capture?.flushAndSendTrailingSilence()
          schedulePttIdleHardwareRelease()
        }
        break
      }

      case 'STOP_TRAILING_SILENCE': {
        capture?.notifyServerReaction()
        break
      }

      case 'STOP_MIC_CAPTURE': {
        abortAndStopCapture()
        break
      }

      case 'ENQUEUE_AUDIO': {
        if (effect.playbackEpoch !== state.playbackEpoch) break
        // Half-duplex echo protection: mute microphone while agent TTS plays.
        capture?.setMuted(true)
        const p = ensurePlayer()
        if (p) {
          p.enqueue(effect.data)
        } else {
          const ep = effect.playbackEpoch
          queueMicrotask(() => {
            dispatch({ type: 'PLAYER_DRAINED', playbackEpoch: ep })
          })
        }
        break
      }

      case 'FLUSH_PLAYER': {
        player?.flush()
        if (state.phase === 'capturing') {
          capture?.setMuted(false)
        }
        break
      }

      case 'SEND_CLIENT_TEXT': {
        if (ws && ws.readyState === WebSocket.OPEN) {
          const clampedText = effect.text.slice(0, MAX_CLIENT_TEXT_CHARS)
          ws.send(serializeClientMsg({ type: 'text', text: clampedText }))
        }
        break
      }

      case 'SEND_CLIENT_LOCATION': {
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          return false
        }
        try {
          ws.send(
            serializeClientMsg({
              type: 'location',
              lat: effect.lat,
              lng: effect.lng,
              ...(effect.resetOverride !== undefined
                ? { resetOverride: effect.resetOverride }
                : {}),
              ...(effect.grantId !== undefined ? { grantId: effect.grantId } : {}),
            }),
          )
        } catch {
          return false
        }
        break
      }

      case 'APPLY_UI_STATE': {
        callbacks.applyServerUiState(effect.state)
        break
      }

      case 'RESET_UI_FOR_PERSONA': {
        callbacks.resetUiState()
        break
      }

      case 'START_THINKING_WATCHDOG': {
        clearWatchdog()
        const ep = effect.epoch
        watchdogTimer = window.setTimeout(() => {
          watchdogTimer = null
          dispatch({ type: 'THINKING_WATCHDOG_FIRED', epoch: ep })
        }, effect.timeoutMs)
        break
      }

      case 'CLEAR_THINKING_WATCHDOG': {
        clearWatchdog()
        break
      }
    }
  }

  function dispatch(event: SessionEvent) {
    eventQueue.push(event)
    if (isDispatching) return
    isDispatching = true
    try {
      while (eventQueue.length > 0) {
        const nextEvent = eventQueue.shift()
        if (!nextEvent) continue
        const prev = state
        const result = reduceSessionMachine(prev, nextEvent)
        state = result.state
        if (state.errorMessage && state.errorMessage !== prev.errorMessage) {
          console.warn('[Cloudbank Concierge]', state.errorMessage)
        }
        if (state !== prev) {
          // Invalidate any in-flight geolocation callback on connection epoch changes or
          // transitions into a terminated phase (never on repeated updates while already idle).
          const isTerminatedPhase = (s: SessionMachineState) =>
            s.phase === 'disconnected' ||
            s.phase === 'paused' ||
            s.phase === 'ended' ||
            s.phase === 'drainingFarewell' ||
            (s.phase === 'error' && s.sessionId === null)
          if (
            state.connectionEpoch !== prev.connectionEpoch ||
            (!isTerminatedPhase(prev) && isTerminatedPhase(state))
          ) {
            geoRequestSeq += 1
          }
          // Invalidate browser-derived live rewards view whenever a location grant ends
          // (expiry, session end, sign-out, replacement session ID, or explicit revocation).
          if (
            prev.locationStatus === 'set' &&
            state.locationStatus !== 'set' &&
            nextEvent.type !== 'LOCATION_CLEARED'
          ) {
            callbacks.invalidateLiveRewardsForLocationChange()
          }
          updateSnapshotAndNotify()
        }
        let locationSyncFailedInBatch = false
        let locationSyncSucceededInBatch = false
        let failedResetOverride = false
        let suppressedAction: PendingPostConnectAction = null
        for (const eff of result.effects) {
          if (locationSyncFailedInBatch) {
            if (eff.type === 'SEND_CLIENT_TEXT') {
              suppressedAction = { kind: 'text', text: eff.text }
              continue
            }
            if (eff.type === 'START_MIC_CAPTURE') {
              suppressedAction = { kind: 'capture' }
              continue
            }
            if (eff.type === 'START_THINKING_WATCHDOG') {
              continue
            }
          }
          const ok = runEffect(eff)
          if (eff.type === 'SEND_CLIENT_LOCATION') {
            if (ok === false) {
              locationSyncFailedInBatch = true
              failedResetOverride = Boolean(eff.resetOverride)
            } else {
              locationSyncSucceededInBatch = true
            }
          }
        }
        if (nextEvent.type === 'SERVER_MESSAGE' && nextEvent.msg.type === 'ready') {
          readyConnectionEpoch = state.connectionEpoch
        }
        if (locationSyncSucceededInBatch && state.locationSyncAttempts > 0) {
          eventQueue.push({ type: 'LOCATION_SYNC_SUCCEEDED' })
        }
        if (locationSyncFailedInBatch) {
          eventQueue.push({
            type: 'LOCATION_SYNC_FAILED',
            resetOverride: failedResetOverride,
            ...(suppressedAction ? { suppressedAction } : {}),
          })
        }
      }
    } finally {
      isDispatching = false
    }
  }

  function requestBrowserLocation() {
    if (
      typeof navigator === 'undefined' ||
      !navigator.geolocation ||
      typeof navigator.geolocation.getCurrentPosition !== 'function'
    ) {
      dispatch({
        type: 'LOCATION_REQUEST_FAILED',
        message: 'Location sharing is not supported in this browser.',
      })
      return
    }
    const requestId = ++geoRequestSeq
    const capturedEpoch = state.connectionEpoch
    const capturedPersona = state.persona
    dispatch({ type: 'LOCATION_REQUEST_STARTED' })

    try {
      navigator.geolocation.getCurrentPosition(
        (position) => {
          // Discard stale callbacks after unmount, revocation, sign-out, reconnect epoch change, or persona switch.
          if (
            !isMounted ||
            requestId !== geoRequestSeq ||
            state.persona !== capturedPersona ||
            state.connectionEpoch !== capturedEpoch
          ) {
            return
          }
          const lat = position.coords.latitude
          const lng = position.coords.longitude
          if (
            typeof lat !== 'number' ||
            typeof lng !== 'number' ||
            !Number.isFinite(lat) ||
            !Number.isFinite(lng) ||
            lat < -90 ||
            lat > 90 ||
            lng < -180 ||
            lng > 180
          ) {
            dispatch({
              type: 'LOCATION_REQUEST_FAILED',
              message:
                'Browser returned invalid coordinates. You can pick a city or ask by postcode.',
            })
            return
          }
          callbacks.invalidateLiveRewardsForLocationChange()
          dispatch({ type: 'LOCATION_SET', lat, lng, resetOverride: true })
        },
        (err) => {
          if (
            !isMounted ||
            requestId !== geoRequestSeq ||
            state.persona !== capturedPersona ||
            state.connectionEpoch !== capturedEpoch
          ) {
            return
          }
          dispatch({
            type: 'LOCATION_REQUEST_FAILED',
            message: classifyGeolocationError(err),
            permissionDenied: isGeolocationPermissionDenied(err),
          })
        },
        { enableHighAccuracy: false, timeout: 8_000, maximumAge: 60_000 },
      )
    } catch (err) {
      if (requestId === geoRequestSeq) {
        dispatch({
          type: 'LOCATION_REQUEST_FAILED',
          message: classifyGeolocationError(err),
          permissionDenied: isGeolocationPermissionDenied(err),
        })
      }
    }
  }

  function clearBrowserLocation() {
    geoRequestSeq += 1
    callbacks.invalidateLiveRewardsForLocationChange()
    dispatch({ type: 'LOCATION_CLEARED' })
  }

  function destroy() {
    geoRequestSeq += 1
    clearReconnectTimer()
    clearWatchdog()
    clearPttIdleReleaseTimer()
    clearAuthModeProbe()
    clearAuthExpiryProbe()
    closeActiveSocket()
    abortAndStopCapture()
    player?.close()
    player = null
  }

  return {
    pushToTalk,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getSnapshot() {
      return snapshot
    },
    mount() {
      isMounted = true
      if (unmountTimer !== null) {
        clearTimeout(unmountTimer)
        unmountTimer = null
      }
      probeAuthModeOnMount()
      dispatch({ type: 'CONNECT_REQUESTED' })
      return () => {
        isMounted = false
        // Defer full teardown by one macrotask so React StrictMode's immediate
        // remount reuses the single in-flight WebSocket.
        unmountTimer = window.setTimeout(() => {
          unmountTimer = null
          if (!isMounted) {
            destroy()
          }
        }, 0)
      }
    },
    syncExternalConfig(
      nextPersona: PersonaId,
      nextDemoDate: string,
      nextCallbacks: RuntimeCallbacks,
    ) {
      const dateChanged = demoDate !== nextDemoDate
      demoDate = nextDemoDate
      callbacks = nextCallbacks
      if (nextPersona !== state.persona || dateChanged) {
        geoRequestSeq += 1
        dispatch({ type: 'PERSONA_SWITCH', persona: nextPersona })
      }
    },
    unlockAudioOnGesture() {
      ensurePlayer()?.unlock()
    },
    requestBrowserLocation,
    clearBrowserLocation,
    dispatch(event: SessionEvent) {
      if (event.type === 'DISCONNECT_REQUESTED' && event.clearTurns) {
        geoRequestSeq += 1
      }
      dispatch(event)
    },
    awaitPendingCapture() {
      return pendingCaptureStart
    },
  }
}

function deriveConnState(state: SessionMachineState): ConnState {
  switch (state.phase) {
    case 'connecting':
      return 'connecting'
    case 'error':
      return state.micDenied && state.sessionId !== null ? 'ready' : 'error'
    case 'ready':
    case 'capturing':
    case 'thinking':
    case 'agentSpeaking':
    case 'drainingFarewell':
      return 'ready'
    case 'disconnected':
    case 'paused':
    case 'ended':
      return 'idle'
  }
}

function deriveMicState(state: SessionMachineState, pushToTalk: boolean): MicState {
  if (state.micDenied) return 'muted'
  if (state.phase === 'capturing') return pushToTalk ? 'held' : 'listening'
  if (state.phase === 'agentSpeaking' || state.phase === 'drainingFarewell') return 'speaking'
  return 'idle'
}

function latestTurnText(turns: ConversationTurn[], role: 'user' | 'assistant'): string | null {
  for (let i = turns.length - 1; i >= 0; i--) {
    const turn = turns[i]
    if (turn && turn.role === role && turn.text) {
      return turn.text
    }
  }
  return null
}

export function AgentProvider({
  children,
  onReloadPage,
}: {
  children: ReactNode
  onReloadPage?: () => void
}) {
  const { persona, demoDate } = usePersona()
  const { applyServerUiState, resetUiState, invalidateLiveRewardsForLocationChange } =
    useBankingViewState()
  const [spacebarShortcutEnabled, setSpacebarShortcutEnabled] = useState(true)

  const [runtime] = useState<SessionRuntime>(() =>
    createSessionRuntime(persona, demoDate, {
      applyServerUiState,
      resetUiState,
      invalidateLiveRewardsForLocationChange,
    }),
  )

  const runtimeSnapshot = useSyncExternalStore(
    runtime.subscribe,
    runtime.getSnapshot,
    runtime.getSnapshot,
  )
  const machineState = runtimeSnapshot.machine
  const authMode = runtimeSnapshot.authMode

  useEffect(() => runtime.mount(), [runtime])

  useEffect(() => {
    runtime.syncExternalConfig(persona, demoDate, {
      applyServerUiState,
      resetUiState,
      invalidateLiveRewardsForLocationChange,
    })
  }, [runtime, persona, demoDate, applyServerUiState, resetUiState, invalidateLiveRewardsForLocationChange])

  const beginTalking = useCallback(async () => {
    runtime.unlockAudioOnGesture()
    runtime.dispatch({ type: 'PTT_PRESS' })
    await runtime.awaitPendingCapture()
  }, [runtime])

  const endTalking = useCallback(() => {
    if (!runtime.pushToTalk) return
    runtime.dispatch({ type: 'PTT_RELEASE' })
  }, [runtime])

  const stopMic = useCallback(() => {
    runtime.dispatch({ type: 'STOP_MIC_ONLY' })
  }, [runtime])

  const submitText = useCallback(
    (text: string) => {
      const clamped = text.slice(0, MAX_CLIENT_TEXT_CHARS)
      runtime.unlockAudioOnGesture()
      runtime.dispatch({ type: 'CLIENT_TEXT_SUBMIT', text: clamped })
    },
    [runtime],
  )

  const reconnect = useCallback(() => {
    runtime.unlockAudioOnGesture()
    runtime.dispatch({ type: 'DISCONNECT_REQUESTED' })
    runtime.dispatch({ type: 'CONNECT_REQUESTED' })
  }, [runtime])

  const reloadPage = useCallback(() => {
    if (onReloadPage) {
      onReloadPage()
      return
    }
    window.location.reload()
  }, [onReloadPage])

  const disconnect = useCallback(
    (opts?: { clearTurns?: boolean }) => {
      runtime.dispatch({ type: 'DISCONNECT_REQUESTED', clearTurns: opts?.clearTurns })
    },
    [runtime],
  )

  const requestBrowserLocation = useCallback(() => {
    runtime.requestBrowserLocation()
  }, [runtime])

  const clearBrowserLocation = useCallback(() => {
    runtime.clearBrowserLocation()
  }, [runtime])

  const value = useMemo<AgentContextValue>(() => {
    const connState = deriveConnState(machineState)
    const micState = deriveMicState(machineState, runtime.pushToTalk)
    return {
      phase: machineState.phase,
      connState,
      micState,
      sessionId: machineState.sessionId,
      turns: machineState.turns,
      activeAgentName: machineState.activeAgentName,
      latestUiState: machineState.latestUiState,
      latestUiTier: machineState.latestUiTier,
      transcript: latestTurnText(machineState.turns, 'user'),
      agentText: latestTurnText(machineState.turns, 'assistant'),
      errorMessage: machineState.errorMessage,
      micDenied: machineState.micDenied,
      authExpired: machineState.authExpired,
      authMode,
      pushToTalk: runtime.pushToTalk,
      locationStatus: machineState.locationStatus,
      locationCoords: machineState.locationCoords,
      locationGrantId: machineState.locationGrantId,
      locationRequestPending: machineState.locationRequestPending,
      locationError: machineState.locationError,
      requestBrowserLocation,
      clearBrowserLocation,
      spacebarShortcutEnabled,
      setSpacebarShortcutEnabled,
      beginTalking,
      endTalking,
      startMic: beginTalking,
      stopMic,
      submitText,
      reconnect,
      reloadPage,
      disconnect,
    }
  }, [
    machineState,
    authMode,
    runtime.pushToTalk,
    requestBrowserLocation,
    clearBrowserLocation,
    spacebarShortcutEnabled,
    beginTalking,
    endTalking,
    stopMic,
    submitText,
    reconnect,
    reloadPage,
    disconnect,
  ])

  return <AgentContext value={value}>{children}</AgentContext>
}

export function useAgent(): AgentContextValue {
  const ctx = use(AgentContext)
  if (!ctx) throw new Error('useAgent must be used within <AgentProvider>')
  return ctx
}

export function useAgentOptional(): AgentContextValue | null {
  return use(AgentContext)
}
