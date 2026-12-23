import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createAudioCapture, SILENCE_100MS_B64 } from '../agent/audio'
import {
  createPcmCaptureProcessorClass,
  type AudioWorkletProcessorLike,
} from '../agent/pcmCaptureWorklet'

interface FakeTrack {
  enabled: boolean
  stop: ReturnType<typeof vi.fn>
  endedListeners: Set<() => void>
  addEventListener: (type: string, cb: () => void) => void
  removeEventListener: (type: string, cb: () => void) => void
  fireEnded: () => void
}

function createFakeTrack(): FakeTrack {
  const endedListeners = new Set<() => void>()
  return {
    enabled: true,
    stop: vi.fn(),
    endedListeners,
    addEventListener(type: string, cb: () => void) {
      if (type === 'ended') endedListeners.add(cb)
    },
    removeEventListener(type: string, cb: () => void) {
      if (type === 'ended') endedListeners.delete(cb)
    },
    fireEnded() {
      for (const cb of [...endedListeners]) cb()
    },
  }
}
let tracks: FakeTrack[] = []
let lastAudioContextOptions: unknown = 'UNSET'
let contextClosed = false
let mediaSourceThrow: Error | null = null
let workletPort: {
  onmessage:
    | ((e: { data: Float32Array | { type: 'flushed'; samples: Float32Array } }) => void)
    | null
  postMessage: ReturnType<typeof vi.fn>
} | null = null

const originals = {
  AudioContext: globalThis.AudioContext,
  AudioWorkletNode: (globalThis as Record<string, unknown>).AudioWorkletNode,
  mediaDevices: navigator.mediaDevices,
}

beforeEach(() => {
  tracks = [createFakeTrack()]
  lastAudioContextOptions = 'UNSET'
  contextClosed = false
  mediaSourceThrow = null
  workletPort = null

  class CaptureContextStub {
    state = 'running'
    sampleRate = 48000
    audioWorklet = { addModule: () => Promise.resolve() }
    constructor(opts?: unknown) {
      lastAudioContextOptions = opts
    }
    createMediaStreamSource() {
      if (mediaSourceThrow) throw mediaSourceThrow
      return { connect() {}, disconnect() {} }
    }
    resume() {
      return Promise.resolve()
    }
    close() {
      contextClosed = true
      return Promise.resolve()
    }
  }
  class WorkletNodeStub {
    port = {
      onmessage: null as
        | ((e: { data: Float32Array | { type: 'flushed'; samples: Float32Array } }) => void)
        | null,
      postMessage: vi.fn(),
    }
    constructor(_ctx: unknown, _name: string) {
      workletPort = this.port
    }
    disconnect() {}
  }
  ;(globalThis as Record<string, unknown>).AudioContext = CaptureContextStub
  ;(globalThis as Record<string, unknown>).AudioWorkletNode = WorkletNodeStub
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: () =>
        Promise.resolve({ getTracks: () => tracks, getAudioTracks: () => tracks }),
    },
  })
})

afterEach(() => {
  ;(globalThis as Record<string, unknown>).AudioContext = originals.AudioContext
  ;(globalThis as Record<string, unknown>).AudioWorkletNode = originals.AudioWorkletNode
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: originals.mediaDevices,
  })
})

function decode(b64: string): Int16Array {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
  return new Int16Array(bytes.buffer)
}

describe('createAudioCapture: hardware-rate context, bundled TS worklet, abort leak guard, track ended, and flush ordering', () => {
  it('creates AudioContext at native hardware rate and cleans up stream/context if createMediaStreamSource throws', async () => {
    const sent: string[] = []
    const cap = await createAudioCapture((b64) => sent.push(b64), { startMuted: true })
    expect(lastAudioContextOptions).toBeUndefined()
    expect(cap.isMuted()).toBe(true)
    cap.stop()

    tracks = [createFakeTrack()]
    contextClosed = false
    mediaSourceThrow = new Error('Connecting AudioNodes from AudioContexts with different sample-rate')
    await expect(createAudioCapture(() => {})).rejects.toThrow(/different sample-rate/)
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
    expect(contextClosed).toBe(true)
  })

  it('invokes onEnded and closes capture cleanly when a microphone hardware track ends unexpectedly', async () => {
    const onEnded = vi.fn()
    await createAudioCapture(() => {}, { onEnded })
    expect(tracks[0]!.endedListeners.size).toBe(1)
    tracks[0]!.fireEnded()
    expect(onEnded).toHaveBeenCalledTimes(1)
    expect(tracks[0]!.endedListeners.size).toBe(0)
    expect(contextClosed).toBe(true)
  })

  it('stops tracks immediately if AbortSignal aborts while getUserMedia is pending (zero mic leak)', async () => {
    let resolveGum!: (v: unknown) => void
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: () =>
          new Promise((resolve) => {
            resolveGum = resolve
          }),
      },
    })

    const abortCtrl = new AbortController()
    const pending = createAudioCapture(() => {}, { signal: abortCtrl.signal })
    abortCtrl.abort()
    resolveGum({ getTracks: () => tracks, getAudioTracks: () => tracks })

    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(tracks[0]!.stop).toHaveBeenCalledTimes(1)
  })

  it('48,000 Hz AudioContext + bundled TS PcmCaptureProcessor yields exact 1,600-sample 16 kHz PCM16 frames with transferable buffers', async () => {
    let realProcessor: AudioWorkletProcessorLike | null = null
    const transfers: Array<Transferable[] | undefined> = []

    class RealWorkletNodeStub {
      port = {
        onmessage: null as
          | ((e: { data: Float32Array | { type: 'flushed'; samples: Float32Array } }) => void)
          | null,
        postMessage: (msg: unknown) => {
          realProcessor?.port.onmessage?.({ data: msg })
        },
      }
      constructor() {
        const selfPort = this.port
        class BaseAudioWorkletProcessor implements AudioWorkletProcessorLike {
          port = {
            onmessage: null as ((ev: { data: unknown }) => void) | null,
            postMessage: (
              data: unknown,
              transfer?: Transferable[],
            ) => {
              transfers.push(transfer)
              selfPort.onmessage?.({
                data: data as Float32Array | { type: 'flushed'; samples: Float32Array },
              })
            },
          }
          process(): boolean {
            return true
          }
        }
        const Ctor = createPcmCaptureProcessorClass(BaseAudioWorkletProcessor, () => 48000)
        realProcessor = new Ctor()
      }
      disconnect() {}
    }

    ;(globalThis as Record<string, unknown>).AudioWorkletNode = RealWorkletNodeStub

    const frames: string[] = []
    const cap = await createAudioCapture((b64) => frames.push(b64))
    expect(realProcessor).not.toBeNull()

    for (let i = 0; i < 9600 / 128; i++) {
      realProcessor!.process([[new Float32Array(128).fill(0.5)]])
    }

    expect(frames).toHaveLength(2)
    expect(transfers).toHaveLength(2)
    expect(transfers[0]).toHaveLength(1)
    expect(transfers[0]?.[0]).toBeInstanceOf(ArrayBuffer)
    for (const b64 of frames) {
      const pcm = decode(b64)
      expect(pcm).toHaveLength(1600)
      expect(pcm.every((v) => v === 16383)).toBe(true)
    }
    cap.stop()
  })

  it('waits for async worklet flushed tail BEFORE sending the first 100ms trailing-silence frame', async () => {
    vi.useFakeTimers()
    try {
      const sent: string[] = []
      const cap = await createAudioCapture((b64) => sent.push(b64))

      workletPort!.postMessage.mockImplementation((msg: { type?: string }) => {
        if (msg?.type === 'flush') {
          setTimeout(() => {
            workletPort!.onmessage!({
              data: { type: 'flushed', samples: new Float32Array(80).fill(0.25) },
            })
          }, 60)
        }
      })

      cap.flushAndSendTrailingSilence()
      expect(workletPort!.postMessage).toHaveBeenCalledWith({ type: 'flush' })
      expect(sent).toHaveLength(0)

      // Waiting past 25ms proves no premature fallback silence fires before the worklet flushes.
      vi.advanceTimersByTime(40)
      expect(sent).toHaveLength(0)

      vi.advanceTimersByTime(20)
      expect(sent).toHaveLength(2)
      expect(decode(sent[0]!)).toHaveLength(80)
      expect(decode(sent[0]!)[0]).toBeGreaterThan(8000)
      expect(sent[1]).toBe(SILENCE_100MS_B64)

      vi.advanceTimersByTime(300)
      expect(sent).toHaveLength(5)

      cap.notifyServerReaction()
      vi.advanceTimersByTime(3000)
      expect(sent).toHaveLength(5)
    } finally {
      vi.useRealTimers()
    }
  })
})
