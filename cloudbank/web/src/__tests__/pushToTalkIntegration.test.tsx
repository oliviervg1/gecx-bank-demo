// End-to-end voice floor and microphone transmission invariants through AgentProvider.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, act, fireEvent, cleanup } from '@testing-library/react'
import {
  AgentProvider,
  PTT_MIC_IDLE_RELEASE_MS,
  useAgent,
} from '../agent/AgentProvider'
import { MAX_LATCH_MS } from '../agent/useHoldToTalk'
import { BankingViewStateProvider } from '../agent/BankingViewStateProvider'
import { ConciergePill, ConciergeVoiceControls } from '../components/ConciergePill'
import { PersonaProvider } from '../personas/PersonaProvider'
import { installWebSocketSpy, type FakeSocketInstance } from './testHelpers'

interface FakeTrack {
  enabled: boolean
  stop: ReturnType<typeof vi.fn>
  addEventListener: ReturnType<typeof vi.fn>
  removeEventListener: ReturnType<typeof vi.fn>
}
let tracks: FakeTrack[] = []
let workletPort: {
  onmessage:
    | ((e: { data: Float32Array | { type: 'flushed'; samples: Float32Array } }) => void)
    | null
} | null = null
let sockets: FakeSocketInstance[] = []
let restoreWS: (() => void) | null = null
let audioContextsCreated = 0

const originals = {
  AudioContext: globalThis.AudioContext,
  AudioWorkletNode: (globalThis as Record<string, unknown>).AudioWorkletNode,
  mediaDevices: navigator.mediaDevices,
}

beforeEach(() => {
  tracks = [
    { enabled: true, stop: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn() },
  ]
  workletPort = null
  sockets = []
  audioContextsCreated = 0

  class CtxStub {
    currentTime = 0
    state = 'running'
    destination = {}
    audioWorklet = { addModule: () => Promise.resolve() }
    constructor(_o?: unknown) {
      audioContextsCreated += 1
    }
    createMediaStreamSource() {
      return { connect() {}, disconnect() {} }
    }
    createBuffer(_c: number, length: number) {
      return { length, duration: length / 24000, copyToChannel() {} }
    }
    createBufferSource() {
      return { buffer: null, onended: null, connect() {}, start() {}, stop() {} }
    }
    resume() {
      return Promise.resolve()
    }
    close() {
      return Promise.resolve()
    }
  }
  class WorkletNodeStub {
    port: {
      onmessage:
        | ((e: { data: Float32Array | { type: 'flushed'; samples: Float32Array } }) => void)
        | null
      postMessage: (msg: unknown) => void
    }
    constructor() {
      const selfPort: WorkletNodeStub['port'] = {
        onmessage: null,
        postMessage: vi.fn((msg: unknown) => {
          if (typeof msg === 'object' && msg !== null && (msg as { type?: string }).type === 'flush') {
            selfPort.onmessage?.({ data: { type: 'flushed', samples: new Float32Array(0) } })
          }
        }),
      }
      this.port = selfPort
      workletPort = selfPort
    }
    disconnect() {}
  }
  ;(globalThis as Record<string, unknown>).AudioContext = CtxStub
  ;(globalThis as Record<string, unknown>).AudioWorkletNode = WorkletNodeStub
  const wsSpy = installWebSocketSpy()
  sockets = wsSpy.instances
  restoreWS = wsSpy.restore
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: () => {
        const streamTracks = tracks
        return Promise.resolve({
          getTracks: () => streamTracks,
          getAudioTracks: () => streamTracks,
        })
      },
    },
  })
  Object.assign(HTMLElement.prototype, {
    setPointerCapture: vi.fn(),
    releasePointerCapture: vi.fn(),
  })
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  cleanup()
  ;(globalThis as Record<string, unknown>).AudioContext = originals.AudioContext
  ;(globalThis as Record<string, unknown>).AudioWorkletNode = originals.AudioWorkletNode
  restoreWS?.()
  restoreWS = null
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: originals.mediaDevices,
  })
  window.history.replaceState({}, '', '/')
})

function Probe() {
  const a = useAgent()
  return (
    <div>
      <span data-testid="phase">{a.phase}</span>
      <span data-testid="ptt">{String(a.pushToTalk)}</span>
      <ConciergePill />
      <button data-testid="begin" onClick={() => void a.beginTalking()}>
        begin
      </button>
      <button data-testid="end" onClick={a.endTalking}>
        end
      </button>
      <button data-testid="stop" onClick={a.stopMic}>
        stop
      </button>
      <button data-testid="submit-text" onClick={() => a.submitText('Show my balance')}>
        submit-text
      </button>
    </div>
  )
}

async function mount() {
  await act(async () => {
    render(
      <PersonaProvider>
        <BankingViewStateProvider>
          <AgentProvider>
            <Probe />
          </AgentProvider>
        </BankingViewStateProvider>
      </PersonaProvider>,
    )
    await Promise.resolve()
  })
  const ws = sockets[sockets.length - 1]!
  await act(async () => {
    ws.open()
    ws.deliver({ type: 'ready', sessionId: 'sess-ptt' })
    await Promise.resolve()
  })
  return ws
}

function sentSilence(ws: FakeSocketInstance): boolean {
  const before = ws.sent.length
  act(() => {
    workletPort?.onmessage?.({ data: new Float32Array(160).fill(0.5) })
  })
  const frames = ws.sent
    .slice(before)
    .map((s) => JSON.parse(s) as { type: string; data?: string })
    .filter((m) => m.type === 'audio')
  if (frames.length === 0) return true
  const bytes = Uint8Array.from(atob(frames[0]!.data!), (c) => c.charCodeAt(0))
  return new Int16Array(bytes.buffer).every((v) => v === 0)
}

describe('push-to-talk over the wire', () => {
  it('is on by default and lazily defers AudioContext creation until user gesture or playback', async () => {
    await mount()
    expect(screen.getByTestId('ptt').textContent).toBe('true')
    expect(audioContextsCreated).toBe(0)
  })

  it('sends silence before the presenter holds', async () => {
    const ws = await mount()
    await act(async () => {
      fireEvent.click(screen.getByTestId('begin'))
      await Promise.resolve()
      await Promise.resolve()
    })
    await act(async () => {
      fireEvent.click(screen.getByTestId('end'))
      await Promise.resolve()
    })
    expect(sentSilence(ws)).toBe(true)
  })

  it('sends real audio while held, goes silent on release, and releases hardware mic tracks after PTT idle window', async () => {
    vi.useFakeTimers()
    try {
      const ws = await mount()
      await act(async () => {
        fireEvent.click(screen.getByTestId('begin'))
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      expect(tracks[0]!.enabled).toBe(true)
      expect(sentSilence(ws)).toBe(false)

      await act(async () => {
        fireEvent.click(screen.getByTestId('end'))
        await Promise.resolve()
      })
      expect(tracks[0]!.enabled).toBe(false)
      expect(sentSilence(ws)).toBe(true)
      expect(screen.getByTestId('phase').textContent).toBe('thinking')

      await act(async () => {
        vi.advanceTimersByTime(PTT_MIC_IDLE_RELEASE_MS + 100)
      })
      expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('returns to ready instead of freezing in thinking when blur/release fires while getUserMedia prompt is pending', async () => {
    let resolveGum!: (stream: unknown) => void
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: () =>
          new Promise((resolve) => {
            resolveGum = resolve
          }),
      },
    })

    await mount()
    await act(async () => {
      fireEvent.click(screen.getByTestId('begin'))
      // Simulate immediate window.blur from browser permission prompt BEFORE getUserMedia resolves!
      fireEvent.click(screen.getByTestId('end'))
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('ready')

    // When the user later clicks Allow on the dialog, orphaned stream tracks are stopped immediately.
    await act(async () => {
      resolveGum({ getTracks: () => tracks, getAudioTracks: () => tracks })
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('ready')
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
  })

  it('half-duplex: mutes mic when agent replies after release, and barge-in survives in-flight chunks', async () => {
    const ws = await mount()
    await act(async () => {
      ws.deliver({ type: 'audio', data: 'AAAA' })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('agentSpeaking')

    await act(async () => {
      fireEvent.click(screen.getByTestId('begin'))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')

    await act(async () => {
      ws.deliver({ type: 'audio', data: 'AAAA' })
      ws.deliver({ type: 'audio', data: 'AAAA' })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')
    expect(sentSilence(ws)).toBe(false)
  })

  it('stops active keyboard-latched PTT mic before sending text so non-silent PCM never leaks while thinking (F8)', async () => {
    const ws = await mount()
    const pill = screen.getByRole('button', { name: 'Hold to talk' })

    // Keyboard Enter (detail === 0) latches PTT capture open
    await act(async () => {
      fireEvent.click(pill, { detail: 0 })
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')
    expect(sentSilence(ws)).toBe(false)

    // Submitting text while latched MUST stop hardware mic before sending text frame
    const beforeSubmit = ws.sent.length
    await act(async () => {
      fireEvent.click(screen.getByTestId('submit-text'))
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('thinking')
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
    const sentAfter = ws.sent.slice(beforeSubmit).map((s) => JSON.parse(s) as { type: string; text?: string })
    expect(sentAfter).toEqual([{ type: 'text', text: 'Show my balance' }])

    // Even if a late worklet tick arrives while phase === 'thinking', zero audio frames escape
    const countBeforeLateTick = ws.sent.length
    act(() => {
      workletPort?.onmessage?.({ data: new Float32Array(160).fill(0.7) })
    })
    expect(ws.sent.length).toBe(countBeforeLateTick)
  })

  it('preserves real pill hold across paused -> connecting -> ready and cancels queued capture if released early (F9)', async () => {
    const ws1 = await mount()
    // Idle expiry pauses session
    await act(async () => {
      ws1.deliver({ type: 'session_expired', message: 'Session paused due to inactivity' })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('paused')

    // Case A: press from paused, keep holding through connecting -> ready -> capture starts!
    const pill = screen.getByRole('button', { name: /Session paused/i })
    await act(async () => {
      fireEvent.pointerDown(pill, { pointerId: 10, button: 0 })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('connecting')
    const ws2 = sockets[sockets.length - 1]!
    await act(async () => {
      ws2.open()
      ws2.deliver({ type: 'ready', sessionId: 'sess-resumed-hold' })
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')
    expect(sentSilence(ws2)).toBe(false)

    await act(async () => {
      fireEvent.pointerUp(pill, { pointerId: 10, button: 0 })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('thinking')

    // Case B: pause again, press from paused, release BEFORE ready -> capture NEVER starts!
    await act(async () => {
      ws2.deliver({ type: 'session_expired', message: 'Session paused due to inactivity' })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('paused')
    const pausedPill = screen.getByRole('button', { name: /Session paused/i })
    await act(async () => {
      fireEvent.pointerDown(pausedPill, { pointerId: 11, button: 0 })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('connecting')
    await act(async () => {
      fireEvent.pointerUp(pausedPill, { pointerId: 11, button: 0 })
      await Promise.resolve()
    })
    const ws3 = sockets[sockets.length - 1]!
    await act(async () => {
      ws3.open()
      ws3.deliver({ type: 'ready', sessionId: 'sess-released-early' })
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('ready')
  })

  it('cancels keyboard-latched capture across go_away on blur or second Enter and preserves original 60s latch deadline on uninterrupted resume (F14)', async () => {
    vi.useFakeTimers()
    try {
      const ws1 = await mount()
      const pill = screen.getByRole('button', { name: 'Hold to talk' })

      // 1. Keyboard latch -> go_away -> window blur during connecting -> ready MUST NOT reopen mic!
      await act(async () => {
        fireEvent.click(pill, { detail: 0 })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')

      await act(async () => {
        ws1.deliver({ type: 'go_away', sessionId: 'sess-ptt' })
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')

      await act(async () => {
        fireEvent.blur(window)
        await Promise.resolve()
      })
      const ws2 = sockets[sockets.length - 1]!
      await act(async () => {
        ws2.open()
        ws2.deliver({ type: 'ready', sessionId: 'sess-ptt' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')

      // 2. Keyboard latch -> go_away -> second Enter during connecting -> ready MUST NOT reopen mic!
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Hold to talk' }), { detail: 0 })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      await act(async () => {
        ws2.deliver({ type: 'go_away', sessionId: 'sess-ptt' })
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')
      const cancelBtn = screen.getByRole('button', { name: 'Connecting… · Cancel microphone' })
      expect(cancelBtn).not.toHaveAttribute('aria-disabled')
      await act(async () => {
        fireEvent.click(cancelBtn, { detail: 0 })
        await Promise.resolve()
      })
      // Once cancelled while still connecting, pill reverts to ordinary disabled Connecting… button
      const ordinaryConnectingBtn = screen.getByRole('button', { name: 'Connecting…' })
      expect(ordinaryConnectingBtn).toHaveAttribute('aria-disabled', 'true')
      const ws3 = sockets[sockets.length - 1]!
      await act(async () => {
        ws3.open()
        ws3.deliver({ type: 'ready', sessionId: 'sess-ptt' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')

      // 3. Uninterrupted keyboard latch -> 40s elapsed -> go_away -> ready retains original 60s deadline (fires at +20s, not +60s)!
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Hold to talk' }), { detail: 0 })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')

      await act(async () => {
        vi.advanceTimersByTime(40_000)
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')

      await act(async () => {
        ws3.deliver({ type: 'go_away', sessionId: 'sess-ptt' })
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('connecting')

      const ws4 = sockets[sockets.length - 1]!
      await act(async () => {
        ws4.open()
        ws4.deliver({ type: 'ready', sessionId: 'sess-ptt' })
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')

      // Advancing remaining 20s + 100ms hits the original 60s latch cap (not reset to another 60s!)
      await act(async () => {
        vi.advanceTimersByTime(MAX_LATCH_MS - 40_000 + 100)
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).not.toBe('capturing')
    } finally {
      vi.useRealTimers()
    }
  })

  it('stops lengthy agent playback via the header Stop button, suppresses late chunks until turn_complete, restores focus, and plays the next turn', async () => {
    await act(async () => {
      render(
        <PersonaProvider>
          <BankingViewStateProvider>
            <AgentProvider>
              <ConciergeVoiceControls />
            </AgentProvider>
          </BankingViewStateProvider>
        </PersonaProvider>,
      )
    })

    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-stop-btn-int' })
    })
    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()

    await act(async () => {
      ws.deliver({ type: 'text', text: 'First long sentence.', partial: true })
      ws.deliver({ type: 'audio', data: 'AAAAAA==' })
    })
    const stopBtn = screen.getByRole('button', { name: 'Stop speaking' })
    expect(screen.getByRole('button', { name: 'Speaking' })).toBeInTheDocument()

    stopBtn.focus()
    expect(stopBtn).toHaveFocus()
    await act(async () => {
      fireEvent.click(stopBtn)
    })

    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()
    const pill = screen.getByRole('button', { name: 'Hold to talk' })
    expect(pill).toHaveFocus()

    // Late audio from the stopped turn stays silent and does not re-show Stop.
    await act(async () => {
      ws.deliver({ type: 'audio', data: 'BBBBBB==' })
    })
    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()
    expect(screen.getByRole('button', { name: 'Hold to talk' })).toBeInTheDocument()

    // Once turn_complete closes the stopped turn, the next spoken turn plays normally.
    await act(async () => {
      ws.deliver({ type: 'turn_complete', turnIndex: 1 })
      ws.deliver({ type: 'text', text: 'Next turn reply.', partial: false })
      ws.deliver({ type: 'audio', data: 'CCCCCC==' })
    })
    expect(screen.getByTestId('stop-speaking-button')).toBeInTheDocument()
  })
})

describe('?ptt=0: continuous listening mode round-trip', () => {
  it('mutes during agent speech, returns to listening after PLAYER_DRAINED, and stops cleanly on stopMic', async () => {
    vi.useFakeTimers()
    try {
      window.history.replaceState({}, '', '/?ptt=0')
      const ws = await mount()
      expect(screen.getByTestId('ptt').textContent).toBe('false')

      await act(async () => {
        fireEvent.click(screen.getByTestId('begin'))
        await Promise.resolve()
        await Promise.resolve()
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      expect(sentSilence(ws)).toBe(false)

      // Agent starts speaking -> half-duplex mute engages.
      await act(async () => {
        ws.deliver({ type: 'audio', data: 'AAAA' })
        ws.deliver({ type: 'turn_complete', turnIndex: 1 })
      })
      expect(screen.getByTestId('phase').textContent).toBe('agentSpeaking')
      expect(sentSilence(ws)).toBe(true)

      // Player finishes draining -> continuous mode returns to capturing, NOT ready!
      await act(async () => {
        vi.advanceTimersByTime(300)
      })
      expect(screen.getByTestId('phase').textContent).toBe('capturing')
      expect(sentSilence(ws)).toBe(false)

      // Clicking stopMic turns off the microphone cleanly.
      await act(async () => {
        fireEvent.click(screen.getByTestId('stop'))
      })
      expect(screen.getByTestId('phase').textContent).toBe('ready')
      expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the real ConciergePill interactive to stop continuous mic while thinking after text submit, sending no further PCM and not rearming', async () => {
    window.history.replaceState({}, '', '/?ptt=0')
    const ws = await mount()

    // Start continuous listening via the real ConciergePill.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Talk to concierge' }))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')

    // Submit text while listening -> phase moves to thinking while continuous mic remains armed.
    await act(async () => {
      fireEvent.click(screen.getByTestId('submit-text'))
    })
    expect(screen.getByTestId('phase').textContent).toBe('thinking')

    const stopPill = screen.getByRole('button', { name: 'Thinking… · Stop mic' })
    expect(stopPill).not.toHaveAttribute('aria-disabled')
    expect(stopPill).toHaveAttribute('aria-pressed', 'true')

    // Clicking the real pill stops microphone capture immediately during thinking.
    await act(async () => {
      fireEvent.click(stopPill)
    })
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)

    // Subsequent worklet PCM frames send nothing upstream.
    const sentBefore = ws.sent.length
    act(() => {
      workletPort?.onmessage?.({ data: new Float32Array(160).fill(0.5) })
    })
    expect(ws.sent.length).toBe(sentBefore)

    // Completing the turn returns to ready rather than rearming continuous capture.
    await act(async () => {
      ws.deliver({ type: 'turn_complete', turnIndex: 1 })
    })
    expect(screen.getByTestId('phase').textContent).toBe('ready')
    expect(screen.getByRole('button', { name: 'Talk to concierge' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })

  it('clears stale micDenied when retrying via the real pill during a typed audio reply and lets the user stop capture cleanly', async () => {
    window.history.replaceState({}, '', '/?ptt=0')
    let micAttempt = 0
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: () => {
          micAttempt += 1
          if (micAttempt === 1) {
            return Promise.reject(Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }))
          }
          const streamTracks = tracks
          return Promise.resolve({
            getTracks: () => streamTracks,
            getAudioTracks: () => streamTracks,
          })
        },
      },
    })

    const ws = await mount()

    // 1. First mic attempt fails -> pill shows "Microphone off" while socket stays live.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Talk to concierge' }))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByRole('button', { name: 'Microphone off' })).toBeInTheDocument()

    // 2. User submits text over the live socket and receives audio -> phase is agentSpeaking with stale micDenied.
    await act(async () => {
      fireEvent.click(screen.getByTestId('submit-text'))
      ws.deliver({ type: 'audio', data: 'AAAA' })
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('agentSpeaking')

    // 3. User retries via the "Microphone off" pill during audio playback and grants permission -> pill flips to interactive "Listening".
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Microphone off' }))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('capturing')
    const listeningPill = screen.getByRole('button', { name: 'Listening' })
    expect(listeningPill).not.toHaveAttribute('aria-disabled')
    expect(listeningPill).toHaveAttribute('aria-pressed', 'true')

    // 4. Clicking the real "Listening" pill stops capture and blocks further PCM frames.
    await act(async () => {
      fireEvent.click(listeningPill)
      await Promise.resolve()
    })
    expect(screen.getByTestId('phase').textContent).toBe('ready')
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
    const sentBefore = ws.sent.length
    act(() => {
      workletPort?.onmessage?.({ data: new Float32Array(160).fill(0.5) })
    })
    expect(ws.sent.length).toBe(sentBefore)
  })

  it('stops lengthy speech via the header Stop button in ?ptt=0 continuous mode while keeping Listening armed and resuming mic frames', async () => {
    window.history.replaceState({}, '', '/?ptt=0')
    await act(async () => {
      render(
        <PersonaProvider>
          <BankingViewStateProvider>
            <AgentProvider>
              <ConciergeVoiceControls />
            </AgentProvider>
          </BankingViewStateProvider>
        </PersonaProvider>,
      )
    })

    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-stop-btn-cont' })
    })

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Talk to concierge' }))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(screen.getByRole('button', { name: 'Listening' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )

    await act(async () => {
      ws.deliver({ type: 'text', text: 'Long continuous reply.', partial: true })
      ws.deliver({ type: 'audio', data: 'AAAAAA==' })
    })
    const stopBtn = screen.getByRole('button', { name: 'Stop speaking' })
    await act(async () => {
      fireEvent.click(stopBtn)
    })

    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()
    expect(screen.getByRole('button', { name: 'Listening' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(tracks[0]!.enabled).toBe(true)

    const sentBefore = ws.sent.length
    act(() => {
      workletPort?.onmessage?.({ data: new Float32Array(160).fill(0.5) })
    })
    expect(ws.sent.length).toBeGreaterThan(sentBefore)
  })
})
