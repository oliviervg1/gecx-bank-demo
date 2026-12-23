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
import { MAX_CLIENT_TEXT_CHARS, type UiViewStatePayload } from './protocol'
import type {
  ConversationTurn,
  LocationStatus,
  SessionPhase,
} from './sessionMachine'
import {
  PTT_MIC_IDLE_RELEASE_MS,
  createSessionRuntime,
  getIapSignOutHref,
  parseAuthMode,
  type AuthMode,
  type SessionRuntime,
} from './sessionRuntime'
import { usePersona } from '../personas/PersonaProvider'
import { useBankingViewState } from './BankingViewStateProvider'

export { PTT_MIC_IDLE_RELEASE_MS, getIapSignOutHref, parseAuthMode, type AuthMode }

export interface AgentContextValue {
  phase: SessionPhase
  sessionId: string | null
  turns: ConversationTurn[]
  activeAgentName: string
  latestUiState: UiViewStatePayload | null
  errorMessage: string | null
  sessionExpiredMessage?: string | null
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
  stopMic: () => void
  submitText: (text: string) => void
  reconnect: () => void
  reloadPage?: () => void
  disconnect: (opts?: { clearTurns?: boolean }) => void
}

export const AgentContext = createContext<AgentContextValue | null>(null)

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
  }, [
    runtime,
    persona,
    demoDate,
    applyServerUiState,
    resetUiState,
    invalidateLiveRewardsForLocationChange,
  ])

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

  const value = useMemo<AgentContextValue>(
    () => ({
      phase: machineState.phase,
      sessionId: machineState.sessionId,
      turns: machineState.turns,
      activeAgentName: machineState.activeAgentName,
      latestUiState: machineState.latestUiState,
      errorMessage: machineState.errorMessage,
      sessionExpiredMessage: machineState.sessionExpiredMessage,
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
      stopMic,
      submitText,
      reconnect,
      reloadPage,
      disconnect,
    }),
    [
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
