import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ConciergePill, ConciergeVoiceControls } from '../components/ConciergePill'
import { AgentContext, type AgentContextValue } from '../agent/AgentProvider'
import { makeStubAgent } from './testHelpers'

function makeAgent(overrides: Partial<AgentContextValue> = {}): AgentContextValue {
  return makeStubAgent({ sessionId: 'sess-1', pushToTalk: false, ...overrides })
}

function withAgent(value: AgentContextValue) {
  return (
    <AgentContext value={value}>
      <ConciergePill />
    </AgentContext>
  )
}

describe('ConciergePill', () => {
  beforeEach(() => {
    Object.assign(HTMLElement.prototype, {
      setPointerCapture: vi.fn(),
      releasePointerCapture: vi.fn(),
    })
  })

  it('shows "Talk to concierge" in continuous mode and calls beginTalking on click', () => {
    const v = makeAgent({ pushToTalk: false })
    render(withAgent(v))
    expect(screen.getByText('Talk to concierge')).toBeInTheDocument()
    const pill = screen.getByRole('button')
    expect(pill).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(pill)
    expect(v.beginTalking).toHaveBeenCalled()
  })

  it('shows "Session paused · Hold to talk" on idle expiry (phase="paused") and holds cleanly', () => {
    const v = makeAgent({ pushToTalk: true, phase: 'paused' })
    render(withAgent(v))
    expect(screen.getByText('Session paused · Hold to talk')).toBeInTheDocument()
    const pill = screen.getByRole('button')
    fireEvent.pointerDown(pill, { pointerId: 1 })
    expect(v.beginTalking).toHaveBeenCalledTimes(1)
  })

  it('supports accessible Click / Enter toggle-to-talk with aria-pressed in push-to-talk mode without nested aria-live', () => {
    const vReady = makeAgent({ pushToTalk: true, phase: 'ready' })
    const { rerender } = render(withAgent(vReady))
    const pill = screen.getByRole('button', { name: 'Hold to talk' })
    expect(pill).toHaveAttribute('aria-pressed', 'false')
    expect(pill.querySelector('[aria-live]')).toBeNull()

    // Synthetic click (screen reader / Enter / switch control) starts capture.
    fireEvent.click(pill, { detail: 0 })
    expect(vReady.beginTalking).toHaveBeenCalledTimes(1)

    const vCapturing = makeAgent({
      pushToTalk: true,
      phase: 'capturing',
    })
    rerender(withAgent(vCapturing))
    const activePill = screen.getByRole('button', { name: 'Release to send' })
    expect(activePill).toHaveAttribute('aria-pressed', 'true')

    // Second synthetic click ends capture cleanly.
    fireEvent.click(activePill, { detail: 0 })
    expect(vCapturing.endTalking).toHaveBeenCalledTimes(1)
  })

  it('prevents auto-repeated Enter and Space keydowns from accidentally activating the mic pill while preserving fresh presses', () => {
    for (const pushToTalk of [true, false]) {
      const beginTalking = vi.fn().mockResolvedValue(undefined)
      const { unmount } = render(
        withAgent(makeAgent({ pushToTalk, phase: 'ready', beginTalking })),
      )
      const pill = screen.getByRole('button')

      const repeatEnter = new KeyboardEvent('keydown', {
        key: 'Enter',
        repeat: true,
        bubbles: true,
        cancelable: true,
      })
      pill.dispatchEvent(repeatEnter)
      expect(repeatEnter.defaultPrevented).toBe(true)

      const repeatSpace = new KeyboardEvent('keydown', {
        key: ' ',
        repeat: true,
        bubbles: true,
        cancelable: true,
      })
      pill.dispatchEvent(repeatSpace)
      expect(repeatSpace.defaultPrevented).toBe(true)

      const freshEnter = new KeyboardEvent('keydown', {
        key: 'Enter',
        repeat: false,
        bubbles: true,
        cancelable: true,
      })
      pill.dispatchEvent(freshEnter)
      expect(freshEnter.defaultPrevented).toBe(false)
      unmount()
    }
  })

  it('allows holding during agentSpeaking for deliberate barge-in while ignoring pointer clicks', () => {
    const v = makeAgent({ pushToTalk: true, phase: 'agentSpeaking' })
    render(withAgent(v))
    expect(screen.getByText('Speaking')).toBeInTheDocument()
    const pill = screen.getByRole('button')
    fireEvent.click(pill, { detail: 1 })
    expect(v.stopMic).not.toHaveBeenCalled()
    expect(v.beginTalking).not.toHaveBeenCalled()
    fireEvent.pointerDown(pill, { pointerId: 1, button: 0 })
    expect(v.beginTalking).toHaveBeenCalledTimes(1)
  })

  it('uses aria-disabled instead of native disabled while connecting so keyboard focus is never dropped', () => {
    const v = makeAgent({ pushToTalk: true, phase: 'connecting' })
    render(withAgent(v))
    const pill = screen.getByRole('button', { name: 'Connecting…' })
    expect(pill).not.toBeDisabled()
    expect(pill).toHaveAttribute('aria-disabled', 'true')
    expect(pill).toHaveAttribute('title', 'Connecting to concierge…')
    pill.focus()
    expect(pill).toHaveFocus()
    fireEvent.pointerDown(pill, { pointerId: 1 })
    fireEvent.click(pill)
    expect(v.beginTalking).not.toHaveBeenCalled()
  })

  it('shows "Reconnect" on transport error without arming mic capture on pointerDown', () => {
    const v = makeAgent({ pushToTalk: true, phase: 'error', micDenied: false })
    render(withAgent(v))
    const pill = screen.getByRole('button', { name: 'Reconnect' })
    fireEvent.pointerDown(pill, { pointerId: 1 })
    expect(v.beginTalking).not.toHaveBeenCalled()
    fireEvent.click(pill)
    expect(v.reconnect).toHaveBeenCalledTimes(1)
  })

  it('shows "Reload page" and calls reloadPage when authExpired is true', () => {
    const reloadPage = vi.fn()
    const v = makeAgent({
      pushToTalk: true,
      phase: 'error',
      authExpired: true,
      reloadPage,
    })
    render(withAgent(v))
    const pill = screen.getByRole('button', { name: 'Reload page' })
    expect(pill).toHaveAttribute('title', 'Reload the page to sign in again')
    fireEvent.click(pill)
    expect(reloadPage).toHaveBeenCalledTimes(1)
    expect(v.reconnect).not.toHaveBeenCalled()
  })

  it('uses plain executive tooltip copy instead of leaking raw errorMessage on hover', () => {
    const { rerender } = render(
      withAgent(
        makeAgent({
          pushToTalk: false,
          phase: 'error',
          errorMessage:
            'Connection error. Check that the localhost proxy is running on port 8080. upstream closed (1006)',
        }),
      ),
    )
    const pill = screen.getByRole('button')
    expect(pill).toHaveAttribute('title', 'Select Reconnect to start a new concierge session')
    expect(pill.getAttribute('title')).not.toContain('8080')
    expect(pill.getAttribute('title')).not.toContain('1006')
    expect(pill.getAttribute('title')).not.toContain('proxy')

    rerender(
      withAgent(
        makeAgent({
          pushToTalk: true,
          phase: 'error',
          micDenied: true,
          errorMessage: 'Audio capture failed (NotAllowedError: Permission denied). Hold to retry.',
        }),
      ),
    )
    expect(screen.getByText('Microphone off')).toBeInTheDocument()
    expect(pill).toHaveAttribute(
      'title',
      'Allow microphone access in your browser, then hold to talk',
    )
    expect(pill.getAttribute('title')).not.toContain('NotAllowedError')
  })

  it('gives paused priority over micDenied for both label and tooltip in PTT and continuous modes', () => {
    const { rerender } = render(
      withAgent(makeAgent({ pushToTalk: true, phase: 'paused', micDenied: true })),
    )
    const pill = screen.getByRole('button', { name: 'Session paused · Hold to talk' })
    expect(pill).toHaveAttribute(
      'title',
      'Press and hold to resume, or focus and press Enter or Space to start and again to stop',
    )

    rerender(withAgent(makeAgent({ pushToTalk: false, phase: 'paused', micDenied: true })))
    const contPill = screen.getByRole('button', { name: 'Session paused · Resume' })
    expect(contPill).toHaveAttribute('title', 'Select to resume your concierge session')
  })

  it('exposes continuous-mode stop control and pressed state while thinking with micActive, and passive state when unarmed', () => {
    const stopMic = vi.fn()
    const { rerender } = render(
      withAgent(makeAgent({ pushToTalk: false, phase: 'thinking', micActive: true, stopMic })),
    )
    const armedPill = screen.getByRole('button', { name: 'Thinking… · Stop mic' })
    expect(armedPill).not.toHaveAttribute('aria-disabled')
    expect(armedPill).toHaveAttribute('aria-pressed', 'true')
    expect(armedPill).toHaveAttribute('title', 'Microphone is active. Select to stop listening')
    fireEvent.click(armedPill)
    expect(stopMic).toHaveBeenCalledTimes(1)

    rerender(
      withAgent(makeAgent({ pushToTalk: false, phase: 'thinking', micActive: false, stopMic })),
    )
    const passivePill = screen.getByRole('button', { name: 'Thinking…' })
    expect(passivePill).toHaveAttribute('aria-disabled', 'true')
    expect(passivePill).not.toHaveAttribute('aria-pressed')
    expect(passivePill).toHaveAttribute('title', 'Waiting for concierge response')
  })

  it('keeps drainingFarewell passive in continuous mode while preserving PTT barge-in (F6)', () => {
    const stopMic = vi.fn()
    const beginTalking = vi.fn().mockResolvedValue(undefined)
    const { rerender } = render(
      withAgent(makeAgent({ pushToTalk: false, phase: 'drainingFarewell', stopMic })),
    )
    const contFarewell = screen.getByRole('button', { name: 'Speaking' })
    expect(contFarewell).toHaveAttribute('aria-disabled', 'true')
    expect(contFarewell).not.toHaveAttribute('aria-pressed')
    expect(contFarewell).toHaveAttribute('title', 'Ending concierge session…')
    fireEvent.click(contFarewell)
    expect(stopMic).not.toHaveBeenCalled()

    rerender(withAgent(makeAgent({ pushToTalk: true, phase: 'drainingFarewell', beginTalking })))
    const pttFarewell = screen.getByRole('button', { name: 'Speaking' })
    expect(pttFarewell).not.toHaveAttribute('aria-disabled')
    fireEvent.pointerDown(pttFarewell, { pointerId: 1, button: 0 })
    expect(beginTalking).toHaveBeenCalledTimes(1)

    // drainingFarewell must also take priority over stale micDenied so continuous farewell stays passive
    rerender(
      withAgent(makeAgent({ pushToTalk: false, phase: 'drainingFarewell', micDenied: true, beginTalking })),
    )
    const deniedFarewell = screen.getByRole('button', { name: 'Speaking' })
    expect(deniedFarewell).toHaveAttribute('aria-disabled', 'true')
    expect(deniedFarewell).toHaveAttribute('title', 'Ending concierge session…')
    fireEvent.click(deniedFarewell)
    expect(beginTalking).toHaveBeenCalledTimes(1)
  })
})

describe('ConciergeVoiceControls (Stop speaking button)', () => {
  function withVoiceControls(value: AgentContextValue) {
    return (
      <AgentContext value={value}>
        <ConciergeVoiceControls />
      </AgentContext>
    )
  }

  it.each([
    'disconnected',
    'connecting',
    'ready',
    'capturing',
    'thinking',
    'paused',
    'ended',
    'error',
  ] as const)('hides the Stop button when phase=%s', (phase) => {
    render(withVoiceControls(makeAgent({ pushToTalk: true, phase })))
    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()
  })

  it.each([
    { pushToTalk: true, phase: 'agentSpeaking' as const },
    { pushToTalk: false, phase: 'agentSpeaking' as const },
    { pushToTalk: true, phase: 'drainingFarewell' as const },
    { pushToTalk: false, phase: 'drainingFarewell' as const },
  ])(
    'shows an accessible Stop button in pushToTalk=$pushToTalk when phase=$phase and calls stopSpeaking on click',
    ({ pushToTalk, phase }) => {
      const stopSpeaking = vi.fn()
      const stopMic = vi.fn()
      const beginTalking = vi.fn().mockResolvedValue(undefined)
      render(
        withVoiceControls(
          makeAgent({ pushToTalk, phase, stopSpeaking, stopMic, beginTalking }),
        ),
      )

      const stopBtn = screen.getByRole('button', { name: 'Stop speaking' })
      expect(stopBtn).toHaveAttribute('data-testid', 'stop-speaking-button')
      expect(stopBtn).toHaveTextContent('Stop')
      expect(stopBtn).toHaveAttribute('title', 'Stop the concierge from speaking')
      expect(stopBtn.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')

      fireEvent.click(stopBtn)
      expect(stopSpeaking).toHaveBeenCalledTimes(1)
      expect(stopMic).not.toHaveBeenCalled()
      expect(beginTalking).not.toHaveBeenCalled()
    },
  )

  it('restores keyboard focus to the adjacent concierge pill when Stop disappears after activation, without stealing focus when unfocused', () => {
    const stopSpeaking = vi.fn()
    const { rerender } = render(
      withVoiceControls(makeAgent({ pushToTalk: true, phase: 'agentSpeaking', stopSpeaking })),
    )

    const stopBtn = screen.getByTestId('stop-speaking-button')
    stopBtn.focus()
    expect(stopBtn).toHaveFocus()
    fireEvent.click(stopBtn)
    expect(stopSpeaking).toHaveBeenCalledTimes(1)

    rerender(withVoiceControls(makeAgent({ pushToTalk: true, phase: 'ready', stopSpeaking })))
    expect(screen.queryByTestId('stop-speaking-button')).toBeNull()
    expect(screen.getByRole('button', { name: 'Hold to talk' })).toHaveFocus()

    // Also restores focus if speech ends naturally while Stop holds keyboard focus.
    rerender(withVoiceControls(makeAgent({ pushToTalk: true, phase: 'agentSpeaking', stopSpeaking })))
    const focusedStop = screen.getByTestId('stop-speaking-button')
    focusedStop.focus()
    expect(focusedStop).toHaveFocus()
    rerender(withVoiceControls(makeAgent({ pushToTalk: true, phase: 'ready', stopSpeaking })))
    expect(screen.getByRole('button', { name: 'Hold to talk' })).toHaveFocus()

    // When Stop is clicked without holding focus (e.g. Safari pointer click), do not steal focus from another element.
    const externalInput = document.createElement('input')
    document.body.appendChild(externalInput)
    try {
      rerender(
        withVoiceControls(makeAgent({ pushToTalk: true, phase: 'agentSpeaking', stopSpeaking })),
      )
      externalInput.focus()
      expect(externalInput).toHaveFocus()
      fireEvent.click(screen.getByTestId('stop-speaking-button'))
      rerender(withVoiceControls(makeAgent({ pushToTalk: true, phase: 'ready', stopSpeaking })))
      expect(externalInput).toHaveFocus()
    } finally {
      externalInput.remove()
    }
  })
})
