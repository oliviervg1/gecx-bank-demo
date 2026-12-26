import { vi } from 'vitest'
import type { AgentContextValue } from '../agent/AgentProvider'

export function makeStubAgent(
  overrides: Partial<AgentContextValue> = {},
): AgentContextValue {
  return {
    phase: 'ready',
    sessionId: 'sess-stub',
    turns: [],
    activeAgentName: 'root_agent',
    errorMessage: null,
    sessionExpiredMessage: null,
    micDenied: false,
    micActive: false,
    captureQueued: false,
    textQueued: false,
    authExpired: false,
    authMode: null,
    pushToTalk: true,
    location: { kind: 'unchanged' },
    locationRequestPending: false,
    locationError: null,
    requestBrowserLocation: vi.fn(),
    clearBrowserLocation: vi.fn(),
    beginTalking: vi.fn().mockResolvedValue(undefined),
    endTalking: vi.fn(),
    stopMic: vi.fn(),
    stopSpeaking: vi.fn(),
    submitText: vi.fn(),
    reconnect: vi.fn(),
    reloadPage: vi.fn(),
    disconnect: vi.fn(),
    ...overrides,
  }
}

export interface FakeSocketInstance {
  url: string
  sent: string[]
  readyState: number
  setReadyState: (next: number) => void
  open: () => void
  deliver: (msg: Record<string, unknown>) => void
  close: () => void
}

export function installWebSocketSpy(): {
  instances: FakeSocketInstance[]
  restore: () => void
} {
  const instances: FakeSocketInstance[] = []

  class FakeSocket implements FakeSocketInstance {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSING = 2
    static readonly CLOSED = 3
    readyState = FakeSocket.CONNECTING
    onopen: (() => void) | null = null
    onclose: (() => void) | null = null
    onerror: (() => void) | null = null
    onmessage: ((e: MessageEvent) => void) | null = null
    sent: string[] = []

    constructor(public url: string) {
      instances.push(this)
    }

    setReadyState(next: number): void {
      this.readyState = next
    }

    open(): void {
      this.readyState = FakeSocket.OPEN
      this.onopen?.()
    }

    deliver(msg: Record<string, unknown>): void {
      this.onmessage?.({ data: JSON.stringify(msg) } as MessageEvent)
    }

    send(data: string): void {
      this.sent.push(data)
    }

    close(): void {
      if (this.readyState === FakeSocket.CLOSED) return
      this.readyState = FakeSocket.CLOSED
      this.onclose?.()
    }
  }

  const origWS = globalThis.WebSocket
  ;(globalThis as unknown as { WebSocket: typeof FakeSocket }).WebSocket = FakeSocket
  return {
    instances,
    restore: () => {
      ;(globalThis as unknown as { WebSocket: typeof WebSocket }).WebSocket = origWS
    },
  }
}
