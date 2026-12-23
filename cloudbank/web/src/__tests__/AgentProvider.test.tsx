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
    location,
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
      <span data-testid="loc-status">{location?.kind ?? 'unchanged'}</span>
      <span data-testid="loc-grant-id">{location?.kind === 'set' ? location.grantId : ''}</span>
      <span data-testid="loc-pending">{locationRequestPending ? 'true' : 'false'}</span>
      <span data-testid="loc-error">{locationError ?? ''}</span>
      <span data-testid="rewards-live">{view.rewards.hasLiveAgentData ? 'true' : 'false'}</span>
      <span data-testid="rewards-area">{view.rewards.areaLabel}</span>
      <span data-testid="rewards-sources-count">{view.rewards.mapsSources.length}</span>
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

  it('preserves grantId and queued text/PTT across CLOSING-before-onclose gap (F18), invalidates in-flight geolocation on replacement ready while retaining same-ID and initial requests (F17), and invalidates on proxy location errors & expiry', async () => {
    vi.useFakeTimers()
    const spy = installWebSocketSpy()
    const origGeo = navigator.geolocation
    const origMedia = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    const origWorkletNode = globalThis.AudioWorkletNode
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
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      createMediaStreamSource = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() }))
      close = vi.fn().mockResolvedValue(undefined)
    }
    ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = class {
      port = { onmessage: null as ((e: MessageEvent) => void) | null, postMessage: vi.fn() }
      disconnect = vi.fn()
    }
    const pendingCallbacks: Array<{
      success: PositionCallback
      error?: PositionErrorCallback | null
    }> = []
    const getCurrentPosition = vi.fn(
      (success: PositionCallback, error?: PositionErrorCallback | null) => {
        pendingCallbacks.push({ success, error })
      },
    )
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: { getCurrentPosition },
    })
    try {
      renderWithProviders()

      // F17 (initial pre-ready opt-in control): geolocation request started during initial connecting
      // keeps loc-pending truthful across initial ready and binds/sends cleanly when resolved after ready.
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-init' })
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.success({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('false')
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('1')
      expect(JSON.parse(spy.instances[0]!.sent[1]!)).toEqual({
        type: 'location',
        lat: 53.4824,
        lng: -2.2356,
        grantId: 1,
      })

      // F17 (same-ID resume control): update requested during GoAway connecting stays pending across
      // same-ID ready and sends updated grant once callback resolves.
      act(() => {
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-init' })
      })
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      act(() => {
        spy.instances[1]!.openFromServer()
        spy.instances[1]!.deliver({ type: 'ready', sessionId: 'sess-init' })
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.success({
          coords: { latitude: 53.4831, longitude: -2.2361 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('false')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('2')
      expect(JSON.parse(spy.instances[1]!.sent[spy.instances[1]!.sent.length - 1]!)).toEqual({
        type: 'location',
        lat: 53.4831,
        lng: -2.2361,
        grantId: 2,
      })

      // F17 (replacement session invalidation): pending geolocation request started during GoAway
      // connecting to sess-init MUST clear pending UI and discard both late success and late error
      // when server returns replacement session sess-r3 (same connectionEpoch!).
      act(() => {
        spy.instances[1]!.deliver({ type: 'go_away', sessionId: 'sess-init' })
      })
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      const lateReplaceReq = pendingCallbacks[pendingCallbacks.length - 1]!
      expect(screen.getByTestId('loc-pending').textContent).toBe('true')
      act(() => {
        spy.instances[2]!.openFromServer()
        spy.instances[2]!.deliver({ type: 'ready', sessionId: 'sess-r3' })
      })
      expect(screen.getByTestId('loc-pending').textContent).toBe('false')
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
      act(() => {
        lateReplaceReq.success({
          coords: { latitude: 53.484, longitude: -2.237 },
        } as GeolocationPosition)
        lateReplaceReq.error?.({
          code: 1,
          message: 'User denied geolocation',
        } as GeolocationPositionError)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('unchanged')
      expect(screen.getByTestId('loc-error').textContent).toBe('')
      expect(
        spy.instances[2]!.sent.map((raw) => JSON.parse(raw)).filter((f) => f.type === 'location'),
      ).toEqual([])

      // F18: Real CLOSING -> onclose gap: socket enters CLOSING, user sets location, then submits text
      // BEFORE closeFromServer() fires -> runtime detects non-open socket, transitions through normal
      // WS_CLOSED reconnect, and replays location(grantId:3) FIRST then Ping WITHOUT dropping the turn!
      spy.instances[2]!.setReadyState(2)
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.success({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('set')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('3')

      // Deliberately submit text BEFORE closeFromServer()!
      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      act(() => {
        vi.advanceTimersByTime(1000)
      })
      const sockResumedText = spy.instances[3]!
      act(() => {
        sockResumedText.openFromServer()
        sockResumedText.deliver({ type: 'ready', sessionId: 'sess-r3' })
      })
      const r1Frames = sockResumedText.sent.map((raw) => JSON.parse(raw))
      expect(r1Frames[1]).toEqual({
        type: 'location',
        lat: 53.4824,
        lng: -2.2356,
        grantId: 3,
      })
      expect(r1Frames[2]).toEqual({ type: 'text', text: 'Ping' })

      // Same CLOSING-before-onclose gap for PTT_PRESS after clear-location: queues capture cleanly
      // and replays null-pair revocation before capture starts!
      act(() => {
        sockResumedText.deliver({ type: 'turn_complete', turnIndex: 1 })
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
      sockResumedText.setReadyState(2)
      act(() => {
        fireEvent.click(screen.getByText('clear-location'))
      })
      act(() => {
        fireEvent.click(screen.getByText('begin-talking'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      act(() => {
        vi.advanceTimersByTime(1000)
      })
      const sockResumedPtt = spy.instances[4]!
      await act(async () => {
        sockResumedPtt.openFromServer()
        sockResumedPtt.deliver({ type: 'ready', sessionId: 'sess-r3' })
        await Promise.resolve()
        await Promise.resolve()
      })
      const r2Frames = sockResumedPtt.sent.map((raw) => JSON.parse(raw))
      expect(r2Frames[1]).toEqual({ type: 'location', lat: null, lng: null })
      // F22: prove the queued PTT_PRESS action survived reconnect and started mic capture after revoke!
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      expect(getUserMedia).toHaveBeenCalledTimes(1)

      // Verify proxy location rejection & session expiry invalidation
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.success({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      const grantBeforeError = screen.getByTestId('loc-grant-id').textContent
      expect(Number(grantBeforeError)).toBeGreaterThan(3)
      act(() => {
        sockResumedPtt.deliver({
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
      // Proxy location rejection (field='location'/'lat'/'lng'/'grantId') fails closed on local grant & live rewards,
      // retaining 'revoked' and sending an idempotent null-pair clear upstream.
      act(() => {
        sockResumedPtt.deliver({
          type: 'error',
          field: 'location',
          message: 'Invalid location payload.',
        })
      })
      expect(screen.getByTestId('loc-status').textContent).toBe('revoked')
      expect(screen.getByTestId('loc-grant-id').textContent).toBe('')
      expect(screen.getByTestId('loc-error').textContent).toMatch(/Invalid location payload/i)
      expect(screen.getByTestId('rewards-live').textContent).toBe('false')
      expect(screen.getByTestId('rewards-area').textContent).toBe('')
      expect(sockResumedPtt.sent[sockResumedPtt.sent.length - 1]).toBe(
        JSON.stringify({ type: 'location', lat: null, lng: null }),
      )

      // Re-grant and verify session expiry also invalidates live rewards and clears grantId
      act(() => {
        fireEvent.click(screen.getByText('use-location'))
      })
      act(() => {
        pendingCallbacks[pendingCallbacks.length - 1]?.success({
          coords: { latitude: 53.4824, longitude: -2.2356 },
        } as GeolocationPosition)
      })
      act(() => {
        sockResumedPtt.deliver({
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
        sockResumedPtt.deliver({ type: 'session_expired', message: 'Expired' })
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
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMedia,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
      ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = origWorkletNode
      spy.restore()
    }
  })

  it('barge-in text and PTT during deferred GoAway after transport close resume once without looping and queue exactly one action (F21)', async () => {
    const spy = installWebSocketSpy()
    const origMedia = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    const origWorkletNode = globalThis.AudioWorkletNode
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
    const createdSources: Array<{
      start: ReturnType<typeof vi.fn>
      stop: ReturnType<typeof vi.fn>
    }> = []
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      state = 'running'
      currentTime = 0
      sampleRate = 24000
      destination = {}
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      createMediaStreamSource = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() }))
      createBuffer = vi.fn(() => ({
        duration: 1,
        copyToChannel: vi.fn(),
        getChannelData: () => new Float32Array(24000),
      }))
      createBufferSource = vi.fn(() => {
        const src = {
          buffer: null,
          onended: null as (() => void) | null,
          connect: vi.fn(),
          start: vi.fn(),
          stop: vi.fn(),
          disconnect: vi.fn(),
        }
        createdSources.push(src)
        return src
      })
      resume = vi.fn().mockResolvedValue(undefined)
      close = vi.fn().mockResolvedValue(undefined)
    }
    ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = class {
      port = { onmessage: null as ((e: MessageEvent) => void) | null, postMessage: vi.fn() }
      disconnect = vi.fn()
    }
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    try {
      renderWithProviders()
      act(() => {
        spy.instances[0]!.openFromServer()
        spy.instances[0]!.deliver({ type: 'ready', sessionId: 'sess-ga-barge' })
      })

      // 1. Audio playing -> GoAway defers reconnect -> transport closes before playback drains ->
      //    user submits text: MUST NOT loop, MUST stop active audio source, MUST open exactly 1 resume socket, and MUST send Ping once!
      act(() => {
        spy.instances[0]!.deliver({ type: 'audio', data: 'AAAA' })
        spy.instances[0]!.deliver({ type: 'go_away', sessionId: 'sess-ga-barge' })
        spy.instances[0]!.closeFromServer()
      })
      expect(screen.getByTestId('phase').textContent).toBe('agentSpeaking')
      expect(spy.instances).toHaveLength(1)
      expect(createdSources).toHaveLength(1)
      expect(createdSources[0]!.start).toHaveBeenCalledTimes(1)
      expect(createdSources[0]!.stop).not.toHaveBeenCalled()

      act(() => {
        fireEvent.click(screen.getByText('send-text'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      expect(createdSources[0]!.stop).toHaveBeenCalledTimes(1)
      expect(spy.instances).toHaveLength(2)

      const sock2 = spy.instances[1]!
      act(() => {
        sock2.openFromServer()
        sock2.deliver({ type: 'ready', sessionId: 'sess-ga-barge' })
      })
      expect(screen.getByTestId('phase').textContent).toBe('thinking')
      const sock2Frames = sock2.sent.map((raw) => JSON.parse(raw))
      expect(sock2Frames[0]).toMatchObject({ type: 'start', sessionId: 'sess-ga-barge' })
      expect(sock2Frames.filter((f) => f.type === 'text')).toEqual([{ type: 'text', text: 'Ping' }])

      // 2. Audio playing -> GoAway defers reconnect -> transport closes before playback drains ->
      //    user presses PTT: MUST NOT loop, MUST stop active audio source, MUST open exactly 1 resume socket, and MUST start mic capture!
      act(() => {
        sock2.deliver({ type: 'audio', data: 'AAAA' })
        sock2.deliver({ type: 'go_away', sessionId: 'sess-ga-barge' })
        sock2.closeFromServer()
      })
      expect(screen.getByTestId('phase').textContent).toBe('agentSpeaking')
      expect(spy.instances).toHaveLength(2)
      expect(createdSources).toHaveLength(2)
      expect(createdSources[1]!.start).toHaveBeenCalledTimes(1)
      expect(createdSources[1]!.stop).not.toHaveBeenCalled()

      await act(async () => {
        fireEvent.click(screen.getByText('begin-talking'))
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      expect(createdSources[1]!.stop).toHaveBeenCalledTimes(1)
      expect(spy.instances).toHaveLength(3)

      const sock3 = spy.instances[2]!
      await act(async () => {
        sock3.openFromServer()
        sock3.deliver({ type: 'ready', sessionId: 'sess-ga-barge' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      expect(getUserMedia).toHaveBeenCalledTimes(1)
      expect(JSON.parse(sock3.sent[0]!)).toMatchObject({
        type: 'start',
        sessionId: 'sess-ga-barge',
      })
      expect(warnSpy).not.toHaveBeenCalled()
    } finally {
      warnSpy.mockRestore()
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMedia,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
      ;(globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = origWorkletNode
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
