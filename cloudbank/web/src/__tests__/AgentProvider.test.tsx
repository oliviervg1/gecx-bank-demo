import { StrictMode } from 'react'
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, act, fireEvent, cleanup } from '@testing-library/react'
import { AgentProvider, useAgent } from '../agent/AgentProvider'
import {
  BankingViewStateProvider,
  useBankingViewState,
} from '../agent/BankingViewStateProvider'
import { PersonaProvider, usePersona } from '../personas/PersonaProvider'

interface FakeSocketInstance {
  url: string
  sent: string[]
  readyState: number
  setReadyState: (next: number) => void
  setThrowOnSend: (shouldThrow: boolean) => void
  setThrowOnLocationSend: (shouldThrow: boolean) => void
  openFromServer: () => void
  deliver: (msg: Record<string, unknown>) => void
  closeFromServer: () => void
}

function installWebSocketSpy() {
  const instances: FakeSocketInstance[] = []
  class FakeSocket {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSING = 2
    static readonly CLOSED = 3
    readyState = FakeSocket.CONNECTING
    throwOnSend = false
    throwOnLocationSend = false
    onopen: (() => void) | null = null
    onclose: (() => void) | null = null
    onerror: (() => void) | null = null
    onmessage: ((e: MessageEvent) => void) | null = null
    sent: string[] = []
    constructor(public url: string) {
      const readState = () => this.readyState
      instances.push({
        url,
        sent: this.sent,
        get readyState() {
          return readState()
        },
        setReadyState: (next: number) => {
          this.readyState = next
        },
        setThrowOnSend: (shouldThrow: boolean) => {
          this.throwOnSend = shouldThrow
        },
        setThrowOnLocationSend: (shouldThrow: boolean) => {
          this.throwOnLocationSend = shouldThrow
        },
        openFromServer: () => {
          this.readyState = FakeSocket.OPEN
          this.onopen?.()
        },
        deliver: (msg) => {
          this.onmessage?.({ data: JSON.stringify(msg) } as MessageEvent)
        },
        closeFromServer: () => {
          if (this.readyState === FakeSocket.CLOSED) return
          this.readyState = FakeSocket.CLOSED
          this.onclose?.()
        },
      })
    }
    send(data: string): void {
      if (this.throwOnSend) {
        throw new Error('Simulated broken socket send')
      }
      if (this.throwOnLocationSend && JSON.parse(data).type === 'location') {
        throw new Error('Simulated broken location send')
      }
      this.sent.push(data)
    }
    close(): void {
      if (this.readyState === FakeSocket.CLOSED) return
      this.readyState = FakeSocket.CLOSED
      this.onclose?.()
    }
  }
  const Orig = globalThis.WebSocket
  ;(globalThis as unknown as { WebSocket: typeof FakeSocket }).WebSocket = FakeSocket
  return {
    instances,
    restore: () => {
      ;(globalThis as unknown as { WebSocket: typeof WebSocket }).WebSocket = Orig
    },
  }
}

function Probe() {
  const {
    phase,
    authExpired,
    authMode,
    errorMessage,
    locationStatus,
    locationGrantId,
    locationRequestPending,
    locationError,
    requestBrowserLocation,
    clearBrowserLocation,
    reconnect,
    reloadPage,
    disconnect,
    beginTalking,
    submitText,
  } = useAgent()
  const { setPersona } = usePersona()
  const view = useBankingViewState()
  return (
    <div>
      <span data-testid="phase">{phase}</span>
      <span data-testid="auth-expired">{authExpired ? 'true' : 'false'}</span>
      <span data-testid="auth-mode">{authMode ?? 'none'}</span>
      <span data-testid="error">{errorMessage ?? ''}</span>
      <span data-testid="loc-status">{locationStatus}</span>
      <span data-testid="loc-grant-id">{locationGrantId ?? ''}</span>
      <span data-testid="loc-pending">{locationRequestPending ? 'true' : 'false'}</span>
      <span data-testid="loc-error">{locationError ?? ''}</span>
      <span data-testid="rewards-live">{view.rewardsHasLiveAgentData ? 'true' : 'false'}</span>
      <span data-testid="rewards-area">{view.rewardsAreaLabel}</span>
      <span data-testid="rewards-sources-count">{view.rewardsMapsSources.length}</span>
      <button onClick={requestBrowserLocation}>use-location</button>
      <button onClick={clearBrowserLocation}>clear-location</button>
      <button onClick={() => void beginTalking()}>begin-talking</button>
      <button onClick={reconnect}>reconnect</button>
      <button onClick={() => reloadPage?.()}>reload-page</button>
      <button onClick={() => disconnect()}>disconnect</button>
      <button onClick={() => disconnect({ clearTurns: true })}>sign-out</button>
      <button onClick={() => setPersona('david')}>switch-david</button>
      <button onClick={() => submitText('Ping')}>send-text</button>
    </div>
  )
}

function renderWithProviders(strict = false, onReloadPage?: () => void) {
  const tree = (
    <PersonaProvider initialDemoDate="2026-11-24">
      <BankingViewStateProvider>
        <AgentProvider onReloadPage={onReloadPage}>
          <Probe />
        </AgentProvider>
      </BankingViewStateProvider>
    </PersonaProvider>
  )
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree)
}

beforeEach(() => {
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/')
})

describe('AgentProvider (sessionMachine integration)', () => {
  it('opens a single WebSocket under React StrictMode and sends the lean server-owned start frame', () => {
    const spy = installWebSocketSpy()
    try {
      renderWithProviders(true)

      expect(spy.instances).toHaveLength(1)
      act(() => {
        spy.instances[0]!.openFromServer()
      })

      const startFrame = JSON.parse(spy.instances[0]!.sent[0]!) as Record<string, unknown>
      expect(startFrame.type).toBe('start')
      expect(startFrame.persona).toBe('chloe')
      expect(startFrame.demoDate).toBe('2026-11-24')
      expect(['morning', 'afternoon', 'evening']).toContain(startFrame.timeOfDay)
      expect(startFrame).not.toHaveProperty('variables')
      expect(startFrame).not.toHaveProperty('sessionId')
    } finally {
      spy.restore()
    }
  })

  it('reconnects with sessionId + lastUiSeq on ServerGoAway and transient WS_CLOSED, and omits sessionId on manual reconnect', () => {
    const spy = installWebSocketSpy()
    vi.useFakeTimers()
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'live-42' })
        spy.instances[0]!.deliver({
          type: 'ui_state',
          state: { seq: 4, page: 'savings', extra_monthly_pence: 4500 },
        })
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')

      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'live-42' })
      })
      expect(spy.instances).toHaveLength(2)
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'live-42' })
      })
      const resumedStart = JSON.parse(spy.instances[1]!.sent[0]!) as Record<string, unknown>
      expect(resumedStart.sessionId).toBe('live-42')
      expect(resumedStart.lastUiSeq).toBe(4)

      // Transient WS_CLOSED in ready schedules backoff reconnect with sessionId='live-42'!
      act(() => {
        spy.instances[1]!.closeFromServer()
        vi.advanceTimersByTime(400)
      })
      expect(spy.instances).toHaveLength(3)
      act(() => {
        spy.instances[2]!.openFromServer()
        spy.instances[2]!.deliver({ type: 'ready', sessionId: 'live-42' })
      })
      expect(JSON.parse(spy.instances[2]!.sent[0]!).sessionId).toBe('live-42')

      act(() => {
        fireEvent.click(screen.getByText('reconnect'))
      })
      expect(spy.instances).toHaveLength(4)
      act(() => {
        spy.instances[3]!.openFromServer()
      })
      expect(JSON.parse(spy.instances[3]!.sent[0]!)).not.toHaveProperty('sessionId')
    } finally {
      vi.useRealTimers()
      spy.restore()
    }
  })

  it('applies bounded exponential backoff (max 3 resume attempts) and 10,000ms connect timeout without infinite storm', () => {
    const spy = installWebSocketSpy()
    vi.useFakeTimers()
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'live-backoff' })
      })

      // Initial GoAway opens socket #2 immediately.
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'live-backoff' })
      })
      expect(spy.instances).toHaveLength(2)

      // Socket #2 closes before ready -> backs off (attempt 1: ~250ms) instead of immediate loop!
      act(() => {
        spy.instances[1]!.closeFromServer()
      })
      expect(spy.instances).toHaveLength(2)

      act(() => {
        vi.advanceTimersByTime(400)
      })
      expect(spy.instances).toHaveLength(3)

      // Socket #3 closes -> attempt 2 (~500ms)
      act(() => {
        spy.instances[2]!.closeFromServer()
        vi.advanceTimersByTime(700)
      })
      expect(spy.instances).toHaveLength(4)

      // Socket #4 closes -> attempt 3 (~1000ms)
      act(() => {
        spy.instances[3]!.closeFromServer()
        vi.advanceTimersByTime(1400)
      })
      expect(spy.instances).toHaveLength(5)

      // Socket #5 stalls in CONNECTING for 10,000ms -> connect timeout fires -> max attempts reached -> error!
      act(() => {
        vi.advanceTimersByTime(10_000)
      })
      expect(screen.getByTestId('phase').textContent).toBe('error')
      expect(spy.instances).toHaveLength(5)
    } finally {
      vi.useRealTimers()
      spy.restore()
    }
  })

  it('transitions cleanly on session_expired, disconnect, and PERSONA_SWITCH', () => {
    const spy = installWebSocketSpy()
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 's1' })
        spy.instances[0]!.deliver({ type: 'session_expired', message: 'paused' })
      })
      expect(screen.getByTestId('phase').textContent).toBe('paused')

      act(() => {
        fireEvent.click(screen.getByText('switch-david'))
      })
      expect(spy.instances).toHaveLength(2)
      act(() => {
        spy.instances[1]!.openFromServer()
      })
      const davidStart = JSON.parse(spy.instances[1]!.sent[0]!) as Record<string, unknown>
      expect(davidStart.persona).toBe('david')
      expect(davidStart).not.toHaveProperty('variables')

      act(() => {
        fireEvent.click(screen.getByText('disconnect'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('disconnected')
    } finally {
      spy.restore()
    }
  })

  it('enforces the exact 15,000ms thinking watchdog timer', () => {
    const spy = installWebSocketSpy()
    vi.useFakeTimers()
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 's-watchdog' })
      })
      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('thinking')

      act(() => {
        vi.advanceTimersByTime(14_999)
      })
      expect(screen.getByTestId('phase').textContent).toBe('thinking')

      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
    } finally {
      vi.useRealTimers()
      spy.restore()
    }
  })

  it.each([
    ['401 Unauthorized', { status: 401, ok: false, type: 'basic' }],
    ['403 Forbidden', { status: 403, ok: false, type: 'basic' }],
    ['opaqueredirect', { status: 0, ok: false, type: 'opaqueredirect' }],
  ])(
    'probes /api/auth/ping on pre-ready WS close and halts reconnects with reload prompt on %s',
    async (_label, probeResp) => {
      const spy = installWebSocketSpy()
      const origFetch = globalThis.fetch
      const reloadSpy = vi.fn()
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce({
          status: 200,
          ok: true,
          type: 'basic',
          json: () => Promise.resolve({ authenticated: true, auth_mode: 'gcip' }),
        } as Response)
        .mockResolvedValue(probeResp as Response)
      globalThis.fetch = fetchMock as unknown as typeof fetch
      vi.useFakeTimers()
      try {
        renderWithProviders(false, reloadSpy)
        await act(async () => {
          await Promise.resolve()
          await Promise.resolve()
        })
        expect(screen.getByTestId('auth-mode').textContent).toBe('gcip')

        act(() => {
          spy.instances[0]!.openFromServer()
          spy.instances[0]!.deliver({ type: 'ready', sessionId: 'live-iap' })
        })

        // Simulate GoAway -> resume socket closes before ready because IAP session expired
        act(() => {
          spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'live-iap' })
        })
        expect(spy.instances).toHaveLength(2)

        await act(async () => {
          spy.instances[1]!.closeFromServer()
          await Promise.resolve()
        })

        expect(fetchMock).toHaveBeenLastCalledWith(
          '/api/auth/ping',
          expect.objectContaining({
            method: 'GET',
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
            redirect: 'manual',
            cache: 'no-store',
          }),
        )
        expect(screen.getByTestId('phase').textContent).toBe('error')
        expect(screen.getByTestId('auth-expired').textContent).toBe('true')
        expect(screen.getByTestId('auth-mode').textContent).toBe('gcip')
        expect(screen.getByTestId('error').textContent).toContain('Reload the page')
        expect(screen.getByTestId('error').textContent).not.toContain('localhost proxy')

        // Advancing timers MUST NOT trigger any further reconnect attempts
        act(() => {
          vi.advanceTimersByTime(5_000)
        })
        expect(spy.instances).toHaveLength(2)

        fireEvent.click(screen.getByText('reload-page'))
        expect(reloadSpy).toHaveBeenCalledTimes(1)
      } finally {
        vi.useRealTimers()
        globalThis.fetch = origFetch
        spy.restore()
      }
    },
  )

  it('enforces opt-in geolocation, replays set/revoke before queued text on verified resume, and discards late callbacks after revoke or persona switch', () => {
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const pendingCallbacks: PositionCallback[] = []
    const getCurrentPosition = vi.fn((success: PositionCallback) => {
      pendingCallbacks.push(success)
    })
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: { getCurrentPosition },
    })
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-geo' })
      })

      // 1. Zero automatic geolocation call on startup!
      expect(getCurrentPosition).not.toHaveBeenCalled()
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')

      // 2. Explicit click sends location with monotonic grantId (no resetOverride)
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      expect(getCurrentPosition).toHaveBeenCalledTimes(1)
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(JSON.parse(spy.instances[0]!.sent[1]!)).toEqual({
        type: 'location',
        lat: 53.4824,
        lng: -2.2356,
        grantId: 1,
      })

      // 3. GoAway verified resume replays the exact same grantId before queued text!
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-geo' })
      })
      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'sess-geo' })
      })
      const resumedFrames = spy.instances[1]!.sent.map((raw) => JSON.parse(raw))
      expect(resumedFrames[0].type).toBe('start')
      expect(resumedFrames[1]).toEqual({
        type: 'location',
        lat: 53.4824,
        lng: -2.2356,
        grantId: 1,
      })
      expect(resumedFrames[2]).toEqual({ type: 'text', text: 'Ping' })

      // 4. Clear while disconnected queues revocation and replays {lat: null, lng: null} BEFORE queued text on next ready
      act(() => {
        spy.instances[1]!.deliver({ type: 'go_away', sessionId: 'sess-geo' })
      })
      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
        fireEvent.click(screen.getByText('send-text'))
      })
      act(() => {
        spy.instances[2]!.openFromServer()
        spy.instances[2]!.deliver({ type: 'ready', sessionId: 'sess-geo' })
      })
      const revokeResumeFrames = spy.instances[2]!.sent.map((raw) => JSON.parse(raw))
      expect(revokeResumeFrames[1]).toEqual({ type: 'location', lat: null, lng: null })
      expect(revokeResumeFrames[2]).toEqual({ type: 'text', text: 'Ping' })

      // 5. Late geolocation callback arriving AFTER clear or persona switch is discarded!
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      const staleAfterClear = pendingCallbacks[pendingCallbacks.length - 1]
      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
      })
      act(() => {
        staleAfterClear?.({
          coords: { latitude: 51.5128, longitude: -0.1322 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('revoked')

      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      const staleAfterPersonaSwitch = pendingCallbacks[pendingCallbacks.length - 1]
      act(() => {
        fireEvent.click(screen.getByText('switch-david'))
      })
      act(() => {
        staleAfterPersonaSwitch?.({
          coords: { latitude: 51.5128, longitude: -0.1322 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
    } finally {
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      spy.restore()
    }
  })

  it('handles closing-socket revoke replay (F1), replacement/expired session consent reset (F2), and GoAway/sync-throw geolocation recovery (F3)', async () => {
    vi.useFakeTimers()
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const pendingCallbacks: PositionCallback[] = []
    let throwOnNextGeo = false
    const getCurrentPosition = vi.fn((success: PositionCallback) => {
      if (throwOnNextGeo) {
        throwOnNextGeo = false
        throw new Error('Geolocation API blocked synchronously')
      }
      pendingCallbacks.push(success)
    })
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: { getCurrentPosition },
    })
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-edge' })
      })

      // F1: Rapid set -> closing socket -> clear fails send -> socket closes -> same-ID resume replays revoke BEFORE queued text
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')

      // Socket enters CLOSING right before clear-location runs
      spy.instances[0]!.setReadyState(2)
      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
      })
      // Revoke failed on closing socket (was NOT pushed to sent[2])
      expect(spy.instances[0]!.sent).toHaveLength(2)

      // Socket closes -> reconnect timer fires -> queued text submitted while connecting -> verified resume sends revoke FIRST
      act(() => {
        spy.instances[0]!.closeFromServer()
        fireEvent.click(screen.getByText('send-text'))
        vi.advanceTimersByTime(1000)
      })
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'sess-edge' })
      })
      const recoveredFrames = spy.instances[1]!.sent.map((raw) => JSON.parse(raw))
      expect(recoveredFrames[1]).toEqual({ type: 'location', lat: null, lng: null })
      expect(recoveredFrames[2]).toEqual({ type: 'text', text: 'Ping' })

      // F3: GoAway while geolocation permission prompt is pending clears loc-pending, discards stale callback, and allows retry
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      const staleBeforeGoAway = pendingCallbacks[pendingCallbacks.length - 1]
      act(() => {
        spy.instances[1]!.deliver({ type: 'go_away', sessionId: 'sess-edge' })
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('false')
      act(() => {
        spy.instances[2]!.openFromServer()
        spy.instances[2]!.deliver({ type: 'ready', sessionId: 'sess-edge' })
      })
      act(() => {
        staleBeforeGoAway?.({
          coords: { latitude: 53.48, longitude: -2.24 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('revoked')

      // Retry after GoAway succeeds cleanly
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')

      // F2: Replacement sessionId NEVER replays old coordinates and clears consent
      act(() => {
        spy.instances[2]!.deliver({ type: 'go_away', sessionId: 'sess-edge' })
      })
      act(() => {
        spy.instances[3]!.openFromServer()
        spy.instances[3]!.deliver({ type: 'ready', sessionId: 'sess-new-replacement' })
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
      const replacementLocFrames = spy.instances[3]!.sent
        .map((raw) => JSON.parse(raw))
        .filter((f) => f.type === 'location')
      expect(replacementLocFrames).toEqual([])

      // F3: Synchronous browser API throw resets pending state and sets error message
      throwOnNextGeo = true
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('false')
      expect(screen.getByTestId('loc-error').textContent).not.toBe('')

      // F2 (Final Sweep): Replacement session with NO active location grant MUST ignore
      // browser-derived live-panel updates while still consuming seq and keeping rewardsMapsSources empty!
      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 1,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'stale browser area',
            rewards_location_source: 'browser',
            rewards_location_grant_id: 99,
            rewards_merchant_ids: ['manchester-takks'],
            maps_sources: [
              {
                title: 'Takk on Google Maps',
                uri: 'https://maps.google.com/?cid=101',
                kind: 'place',
              },
            ],
          },
        })
        spy.instances[3]!.deliver({
          type: 'text',
          text: 'Here are nearby offers.',
          partial: false,
        })
        spy.instances[3]!.deliver({ type: 'turn_complete', turnIndex: 1 })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
      expect(screen.getByTestId('rewards-sources-count').textContent).toBe('0')

      // Spoken rewards update without a browser grant STILL updates the live panel cleanly.
      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 2,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'Clifton, Bristol',
            rewards_location_source: 'spoken',
            rewards_merchant_ids: ['bristol-primrose-cafe'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      expect(screen.getByTestId('rewards-area').textContent).toBe('Clifton, Bristol')

      // With an active browser grant on the current session, browser-derived live updates apply,
      // clearing invalidates the panel, and delayed post-clear browser frames are ignored without repopulating rewardsMapsSources.
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')

      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 3,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'your shared location',
            rewards_location_source: 'browser',
            rewards_location_grant_id: Number(screen.getByTestId('loc-grant-id').textContent),
            rewards_merchant_ids: ['manchester-takks'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      expect(screen.getByTestId('rewards-area').textContent).toBe('your shared location')

      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')

      // Delayed in-flight pre-clear browser frame arriving AFTER revoke MUST NOT re-enable the live panel,
      // MUST still consume seq=4, and MUST retain its historical turn's maps_sources!
      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 4,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'delayed pre-clear location',
            rewards_location_source: 'browser',
            rewards_location_grant_id: 3,
            rewards_merchant_ids: ['manchester-takks'],
            maps_sources: [
              {
                title: 'Delayed Source on Google Maps',
                uri: 'https://maps.google.com/?cid=102',
                kind: 'place',
              },
            ],
          },
        })
        spy.instances[3]!.deliver({
          type: 'text',
          text: 'Delayed response.',
          partial: false,
        })
        spy.instances[3]!.deliver({ type: 'turn_complete', turnIndex: 2 })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
      expect(screen.getByTestId('rewards-sources-count').textContent).toBe('0')

      // Duplicate seq=4 (even if mutated to persona) is ignored because seq=4 was already consumed!
      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 4,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'Northern Quarter, Manchester',
            rewards_location_source: 'persona',
            rewards_merchant_ids: ['manchester-takks'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')

      // Fresh seq=5 with persona source applies normally after revoke (including left-panel sources).
      act(() => {
        spy.instances[3]!.deliver({
          type: 'ui_state',
          state: {
            seq: 5,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'Northern Quarter, Manchester',
            rewards_location_source: 'persona',
            rewards_merchant_ids: ['manchester-takks'],
            maps_sources: [
              {
                title: 'Takk on Google Maps',
                uri: 'https://maps.google.com/?cid=103',
                kind: 'place',
              },
            ],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      expect(screen.getByTestId('rewards-area').textContent).toBe('Northern Quarter, Manchester')
      expect(screen.getByTestId('rewards-sources-count').textContent).toBe('1')
    } finally {
      vi.useRealTimers()
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      spy.restore()
    }
  })

  it('revokes an active grant on PERMISSION_DENIED refresh (replaying null clear on same-ID resume without stale coords) while preserving grant on temporary timeout (Final Sweep F1)', () => {
    vi.useFakeTimers()
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const pendingSuccess: PositionCallback[] = []
    const pendingError: PositionErrorCallback[] = []
    const getCurrentPosition = vi.fn(
      (success: PositionCallback, error?: PositionErrorCallback) => {
        pendingSuccess.push(success)
        if (error) pendingError.push(error)
      },
    )
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: { getCurrentPosition },
    })
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-perm' })
      })

      // 1. Grant initial browser location and apply live browser rewards panel
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingSuccess[pendingSuccess.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('1')
      act(() => {
        spy.instances[0]!.deliver({
          type: 'ui_state',
          state: {
            seq: 1,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'your shared location',
            rewards_location_source: 'browser',
            rewards_location_grant_id: Number(screen.getByTestId('loc-grant-id').textContent),
            rewards_merchant_ids: ['manchester-takks'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')

      // 2. Temporary timeout (code === 3) on refresh MUST preserve the existing grant and live panel
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingError[pendingError.length - 1]?.({
          code: 3,
          message: 'Timeout',
          PERMISSION_DENIED: 1,
          POSITION_UNAVAILABLE: 2,
          TIMEOUT: 3,
        } as GeolocationPositionError)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('1')
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      expect(screen.getByTestId('loc-error').textContent).toMatch(/timed out/i)

      // 3. Explicit PERMISSION_DENIED (code === 1) on refresh MUST revoke grant, clear live panel,
      // and queue/send null clear before next turn across same-ID resume with ZERO stale coords!
      spy.instances[0]!.setReadyState(2) // force send failure so revoke must survive to same-ID resume
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingError[pendingError.length - 1]?.({
          code: 1,
          message: 'User denied Geolocation',
          PERMISSION_DENIED: 1,
          POSITION_UNAVAILABLE: 2,
          TIMEOUT: 3,
        } as GeolocationPositionError)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('revoked')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
      expect(screen.getByTestId('loc-error').textContent).toMatch(/access was denied/i)

      // Socket drops -> user sends text -> same-ID resume sends {lat: null, lng: null} FIRST, NEVER stale coords!
      act(() => {
        spy.instances[0]!.closeFromServer()
        fireEvent.click(screen.getByText('send-text'))
        vi.advanceTimersByTime(1000)
      })
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'sess-perm' })
      })
      const resumeFrames = spy.instances[1]!.sent.map((raw) => JSON.parse(raw))
      expect(resumeFrames[1]).toEqual({ type: 'location', lat: null, lng: null })
      expect(resumeFrames[2]).toEqual({ type: 'text', text: 'Ping' })
      expect(
        resumeFrames.filter((f) => f.type === 'location' && f.lat !== null),
      ).toEqual([])
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
    } finally {
      vi.useRealTimers()
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      spy.restore()
    }
  })

  it('preserves grantId on CLOSING initial set (F1), recovers suppressed text and capture on failed ready send (F2), invalidates on expiry & proxy location errors (F3)', () => {
    vi.useFakeTimers()
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const pendingCallbacks: PositionCallback[] = []
    const getCurrentPosition = vi.fn((success: PositionCallback) => {
      pendingCallbacks.push(success)
    })
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: { getCurrentPosition },
    })
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-r3' })
      })

      // F1: Socket is CLOSING during explicit initial set -> grantId MUST survive to same-ID resume before text!
      spy.instances[0]!.setReadyState(2)
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('1')

      // F2: Submitting text while ready and send fails on pending location MUST NOT lose the message;
      // it transitions cleanly to connecting, schedules reconnect, and sends location(grantId:1) THEN text!
      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      act(() => {
        vi.advanceTimersByTime(1000)
      })
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'sess-r3' })
      })
      const r1Frames = spy.instances[1]!.sent.map((raw) => JSON.parse(raw))
      expect(r1Frames[1]).toEqual({
        type: 'location',
        lat: 53.4824,
        lng: -2.2356,
        grantId: 1,
      })
      expect(r1Frames[2]).toEqual({ type: 'text', text: 'Ping' })

      // Finish turn back to ready, then test failed location send on PTT_PRESS (capture) during ready
      act(() => {
        spy.instances[1]!.deliver({ type: 'turn_complete', turnIndex: 1 })
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
      spy.instances[1]!.setThrowOnSend(true)
      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
      })
      act(() => {
        fireEvent.click(screen.getByText('begin-talking'))
      })
      // Must NOT stay stuck in capturing with no mic; transitions cleanly to connecting for recovery
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      act(() => {
        vi.advanceTimersByTime(1000)
      })
      act(() => {
        spy.instances[2]!.openFromServer()
        spy.instances[2]!.deliver({ type: 'ready', sessionId: 'sess-r3' })
      })
      const r2Frames = spy.instances[2]!.sent.map((raw) => JSON.parse(raw))
      expect(r2Frames[1]).toEqual({ type: 'location', lat: null, lng: null })

      // F3: Session expiry while live browser-derived rewards panel is active invalidates live rewards and clears grantId
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      const grantBeforeExpiry = screen.getByTestId('loc-grant-id').textContent
      expect(Number(grantBeforeExpiry)).toBeGreaterThan(1)
      act(() => {
        spy.instances[2]!.deliver({
          type: 'ui_state',
          state: {
            seq: 1,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'your shared location',
            rewards_location_source: 'browser',
            rewards_location_grant_id: Number(screen.getByTestId('loc-grant-id').textContent),
            rewards_merchant_ids: ['manchester-takks'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      // F3b: Proxy location rejection (field='location'/'lat'/'lng'/'grantId') fails closed on local grant & live rewards,
      // retaining 'revoked' and sending an idempotent null-pair clear upstream.
      act(() => {
        spy.instances[2]!.deliver({
          type: 'error',
          field: 'location',
          message: 'Too many location updates; please wait a moment and try again.',
        })
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('revoked')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
      expect(screen.getByTestId('loc-error').textContent).toMatch(/Too many location updates/i)
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
      expect(spy.instances[2]!.sent[spy.instances[2]!.sent.length - 1]).toBe(
        JSON.stringify({ type: 'location', lat: null, lng: null }),
      )

      // Re-grant and verify session expiry also invalidates live rewards and clears grantId
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      act(() => {
        spy.instances[2]!.deliver({
          type: 'ui_state',
          state: {
            seq: 2,
            page: 'rewards',
            rewards_view: 'nearby',
            rewards_area_label: 'your shared location',
            rewards_location_source: 'browser',
            rewards_location_grant_id: Number(screen.getByTestId('loc-grant-id').textContent),
            rewards_merchant_ids: ['manchester-takks'],
          },
        })
      })
      expect(screen.getByTestId('rewards-live').textContent).toBe('true')
      act(() => {
        spy.instances[2]!.deliver({ type: 'session_expired', message: 'Expired' })
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
    } finally {
      vi.useRealTimers()
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      spy.restore()
    }
  })

  it.each([
    ['500 Internal Server Error', () => Promise.resolve({ status: 500, ok: false, type: 'basic' } as Response)],
    ['503 Service Unavailable', () => Promise.resolve({ status: 503, ok: false, type: 'basic' } as Response)],
    ['404 Not Found', () => Promise.resolve({ status: 404, ok: false, type: 'basic' } as Response)],
    ['network error', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])(
    'does NOT trigger AUTH_SESSION_EXPIRED when /api/auth/ping returns %s',
    async (_label, makeProbeResult) => {
      const spy = installWebSocketSpy()
      const origFetch = globalThis.fetch
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce({
          status: 200,
          ok: true,
          type: 'basic',
          json: () => Promise.resolve({ authenticated: true, auth_mode: 'local' }),
        } as Response)
        .mockImplementation(() => makeProbeResult())
      globalThis.fetch = fetchMock as unknown as typeof fetch
      vi.useFakeTimers()
      try {
        renderWithProviders()
        await act(async () => {
          await Promise.resolve()
          await Promise.resolve()
        })
        expect(screen.getByTestId('auth-mode').textContent).toBe('local')

        await act(async () => {
          spy.instances[0]!.closeFromServer()
          await Promise.resolve()
          await Promise.resolve()
        })

        expect(screen.getByTestId('auth-expired').textContent).toBe('false')
      } finally {
        vi.useRealTimers()
        globalThis.fetch = origFetch
        spy.restore()
      }
    },
  )

  it('ignores a delayed 401 expiry probe from an older connection epoch after manual reconnect or persona switch', async () => {
    const spy = installWebSocketSpy()
    const origFetch = globalThis.fetch
    let resolveDelayedProbe: ((resp: Response) => void) | null = null
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        type: 'basic',
        json: () => Promise.resolve({ authenticated: true, auth_mode: 'gcip' }),
      } as Response)
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveDelayedProbe = resolve
          }),
      )
    globalThis.fetch = fetchMock as unknown as typeof fetch

    try {
      renderWithProviders()
      await act(async () => {
        await Promise.resolve()
        await Promise.resolve()
      })

      // Socket #1 closes pre-ready -> launches delayed /api/auth/ping expiry probe
      act(() => {
        spy.instances[0]!.closeFromServer()
      })
      expect(resolveDelayedProbe).not.toBeNull()

      // User switches persona (opens Socket #2 in connecting state with a new connectionEpoch)
      act(() => {
        fireEvent.click(screen.getByText('switch-david'))
      })
      expect(spy.instances).toHaveLength(2)
      expect(screen.getByTestId('phase').textContent).toBe('connecting')

      // Old delayed 401 probe resolves AFTER Socket #2 started connecting -> MUST NOT expire Socket #2!
      await act(async () => {
        resolveDelayedProbe?.({ status: 401, ok: false, type: 'basic' } as Response)
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('auth-expired').textContent).toBe('false')
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      expect(spy.instances[1]!.readyState).toBe(0)

      // Socket #2 completes ready cleanly
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'live-david-new' })
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
    } finally {
      globalThis.fetch = origFetch
      spy.restore()
    }
  })

  it('caps repeated ready->location-send failures with zero infinite reconnects and clears GPS consent (F1)', () => {
    vi.useFakeTimers()
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const pendingCallbacks: PositionCallback[] = []
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: vi.fn((success: PositionCallback) => {
          pendingCallbacks.push(success)
        }),
      },
    })
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-loop' })
      })
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')

      // Trigger GoAway + queued text; then let start/ready succeed on every attempt while location send always throws!
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-loop' })
        fireEvent.click(screen.getByText('send-text'))
      })
      for (let i = 1; i <= 4; i++) {
        const sock = spy.instances[i]!
        expect(sock).toBeDefined()
        sock.setThrowOnLocationSend(true)
        act(() => {
          sock.openFromServer()
          sock.deliver({ type: 'ready', sessionId: 'sess-loop' })
        })
        if (i < 4) {
          expect(screen.getByTestId('phase').textContent).toBe('connecting')
          act(() => {
            vi.advanceTimersByTime(1500)
          })
        }
      }
      // After 3 retries (4th failure), session enters error, clears GPS consent, and schedules zero more reconnects!
      expect(screen.getByTestId('phase').textContent).toBe('error')
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
      const countAtExhaustion = spy.instances.length
      act(() => {
        vi.advanceTimersByTime(10_000)
      })
      expect(spy.instances).toHaveLength(countAtExhaustion)
    } finally {
      vi.useRealTimers()
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      spy.restore()
    }
  })

  it('gates continuous-mode PCM audio until verified ready + location replay (F2) and recreates capture after queued text turn_complete (F3)', async () => {
    window.history.replaceState({}, '', '/?ptt=0')
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const origMedia = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    const origWorkletNode = globalThis.AudioWorkletNode

    const workletNodes: Array<{
      port: { onmessage: ((e: MessageEvent) => void) | null; postMessage: ReturnType<typeof vi.fn> }
      disconnect: ReturnType<typeof vi.fn>
    }> = []
    const getUserMedia = vi.fn().mockImplementation(async () => ({
      getTracks: () => [
        { stop: vi.fn(), enabled: true, addEventListener: vi.fn(), removeEventListener: vi.fn() },
      ],
      getAudioTracks: () => [
        { stop: vi.fn(), enabled: true, addEventListener: vi.fn(), removeEventListener: vi.fn() },
      ],
    }))
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia },
    })
    const pendingGeoCallbacks: PositionCallback[] = []
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: vi.fn((success: PositionCallback) => {
          pendingGeoCallbacks.push(success)
        }),
      },
    })
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      createMediaStreamSource = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() }))
      close = vi.fn().mockResolvedValue(undefined)
    }
    ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = class {
      port = { onmessage: null as ((e: MessageEvent) => void) | null, postMessage: vi.fn() }
      disconnect = vi.fn()
      constructor() {
        workletNodes.push(this)
      }
    }

    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-cont-pcm' })
      })

      // Start continuous mic capture + set browser location
      await act(async () => {
        fireEvent.click(screen.getByText('begin-talking'))
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(workletNodes).toHaveLength(1)
      expect(screen.getByTestId('phase').textContent).toBe('capturing')

      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingGeoCallbacks[pendingGeoCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })

      // F2: GoAway -> revoke while connecting -> replacement socket opens ->
      // fire stale PCM callback BEFORE ServerReady -> ONLY `start` may be sent until ServerReady + revoke!
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-cont-pcm' })
        fireEvent.click(screen.getByText('clear-location'))
      })
      const sock2 = spy.instances[1]!
      act(() => {
        sock2.openFromServer()
        workletNodes[0]!.port.onmessage?.({
          data: new Float32Array(160).fill(0.25),
        } as MessageEvent)
      })
      expect(sock2.sent.map((raw) => JSON.parse(raw).type)).toEqual(['start'])

      // Now queue text before ServerReady -> on ServerReady, revoke goes FIRST, text SECOND;
      // and on turn_complete, continuous capture is ACTUALLY recreated (F3) and streams PCM!
      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      act(() => {
        sock2.deliver({ type: 'ready', sessionId: 'sess-cont-pcm' })
      })
      expect(sock2.sent.map((raw) => JSON.parse(raw).type)).toEqual([
        'start',
        'location',
        'text',
      ])
      expect(JSON.parse(sock2.sent[1]!)).toEqual({ type: 'location', lat: null, lng: null })

      await act(async () => {
        sock2.deliver({ type: 'text', text: 'Done.', partial: false })
        sock2.deliver({ type: 'turn_complete', turnIndex: 1 })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      // F3: New AudioWorkletNode capture was recreated after turn_complete!
      expect(workletNodes).toHaveLength(2)
      act(() => {
        workletNodes[1]!.port.onmessage?.({
          data: new Float32Array(160).fill(0.25),
        } as MessageEvent)
      })
      expect(sock2.sent.map((raw) => JSON.parse(raw).type)).toEqual([
        'start',
        'location',
        'text',
        'audio',
      ])
    } finally {
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMedia,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
      ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = origWorkletNode
      spy.restore()
    }
  })

  it('prevents a slower earlier /api/auth/ping JSON body from overwriting a newer auth_mode', async () => {
    const spy = installWebSocketSpy()
    const origFetch = globalThis.fetch
    let resolveMountJson: ((body: unknown) => void) | null = null
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        type: 'basic',
        json: () =>
          new Promise((resolve) => {
            resolveMountJson = resolve
          }),
      } as Response)
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        type: 'basic',
        json: () => Promise.resolve({ authenticated: true, auth_mode: 'gcip' }),
      } as Response)
    globalThis.fetch = fetchMock as unknown as typeof fetch

    try {
      renderWithProviders()
      await act(async () => {
        await Promise.resolve()
      })
      // Second probe triggered by pre-ready close finishes first with auth_mode='gcip'
      await act(async () => {
        spy.instances[0]!.closeFromServer()
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('auth-mode').textContent).toBe('gcip')

      // Older mount JSON resolves later with stale auth_mode='iam' -> MUST NOT overwrite 'gcip'
      await act(async () => {
        resolveMountJson?.({ authenticated: true, auth_mode: 'iam' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('auth-mode').textContent).toBe('gcip')
    } finally {
      globalThis.fetch = origFetch
      spy.restore()
    }
  })

  it('recovers PCM streaming on the same open socket after a transient location replay error during bare ready', async () => {
    window.history.replaceState({}, '', '/')
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const origMedia = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    const origWorkletNode = globalThis.AudioWorkletNode

    const workletNodes: Array<{
      port: { onmessage: ((e: MessageEvent) => void) | null; postMessage: ReturnType<typeof vi.fn> }
      disconnect: ReturnType<typeof vi.fn>
    }> = []
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockImplementation(async () => ({
          getTracks: () => [
            {
              stop: vi.fn(),
              enabled: true,
              addEventListener: vi.fn(),
              removeEventListener: vi.fn(),
            },
          ],
          getAudioTracks: () => [
            {
              stop: vi.fn(),
              enabled: true,
              addEventListener: vi.fn(),
              removeEventListener: vi.fn(),
            },
          ],
        })),
      },
    })
    const pendingGeoCallbacks: PositionCallback[] = []
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: vi.fn((success: PositionCallback) => {
          pendingGeoCallbacks.push(success)
        }),
      },
    })
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      createMediaStreamSource = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() }))
      close = vi.fn().mockResolvedValue(undefined)
    }
    ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = class {
      port = { onmessage: null as ((e: MessageEvent) => void) | null, postMessage: vi.fn() }
      disconnect = vi.fn()
      constructor() {
        workletNodes.push(this)
      }
    }

    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-bare-retry' })
      })
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingGeoCallbacks[pendingGeoCallbacks.length - 1]?.({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })

      // Bare GoAway resume (no queued text/capture): transient throw on location replay keeps socket open
      // with readyConnectionEpoch armed while pendingLocationSync blocks PCM until retry succeeds.
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-bare-retry' })
      })
      const sock2 = spy.instances[1]!
      sock2.setThrowOnLocationSend(true)
      act(() => {
        sock2.openFromServer()
        sock2.deliver({ type: 'ready', sessionId: 'sess-bare-retry' })
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
      expect(sock2.sent.map((raw) => JSON.parse(raw).type)).toEqual(['start'])

      // Transient fault clears -> PTT_PRESS retries location on the SAME open socket and streams PCM!
      sock2.setThrowOnLocationSend(false)
      await act(async () => {
        fireEvent.click(screen.getByText('begin-talking'))
        await Promise.resolve()
        await Promise.resolve()
      })
      const node = workletNodes[workletNodes.length - 1]!
      act(() => {
        node.port.onmessage?.({
          data: new Float32Array(160).fill(0.25),
        } as MessageEvent)
      })
      expect(sock2.sent.map((raw) => JSON.parse(raw).type)).toEqual([
        'start',
        'location',
        'audio',
      ])
    } finally {
      Object.defineProperty(navigator, 'geolocation', {
        configurable: true,
        value: origGeo,
      })
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMedia,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
      ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = origWorkletNode
      spy.restore()
    }
  })

  it('retains a delayed valid mount auth_mode when a newer pre-ready probe fails with 503', async () => {
    const spy = installWebSocketSpy()
    const origFetch = globalThis.fetch
    let resolveMountJson: ((body: unknown) => void) | null = null
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        type: 'basic',
        json: () =>
          new Promise((resolve) => {
            resolveMountJson = resolve
          }),
      } as Response)
      .mockResolvedValueOnce({
        status: 503,
        ok: false,
        type: 'basic',
      } as Response)
    globalThis.fetch = fetchMock as unknown as typeof fetch

    try {
      renderWithProviders()
      await act(async () => {
        await Promise.resolve()
      })
      // Newer pre-ready probe fails with 503 (must NOT invalidate the in-flight mount probe)
      await act(async () => {
        spy.instances[0]!.closeFromServer()
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('auth-mode').textContent).toBe('none')

      // Delayed mount probe resolves with auth_mode='gcip' -> applied cleanly!
      await act(async () => {
        resolveMountJson?.({ authenticated: true, auth_mode: 'gcip' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('auth-mode').textContent).toBe('gcip')
    } finally {
      globalThis.fetch = origFetch
      spy.restore()
    }
  })
})
