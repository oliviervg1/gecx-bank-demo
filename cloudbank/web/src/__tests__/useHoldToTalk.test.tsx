import { describe, it, expect, vi, beforeEach, afterEach, type Mock } from 'vitest'
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react'
import { useHoldToTalk, MAX_HOLD_MS, MAX_LATCH_MS } from '../agent/useHoldToTalk'

function Probe({
  enabled = true,
  canStart = true,
  allowClickToggle = false,
  isCapturing = false,
  onBegin,
  onEnd,
}: {
  enabled?: boolean
  canStart?: boolean
  allowClickToggle?: boolean
  isCapturing?: boolean
  onBegin: () => void
  onEnd: () => void
}) {
  const hold = useHoldToTalk({
    enabled,
    canStart,
    allowClickToggle,
    isCapturing,
    onBegin,
    onEnd,
  })
  return (
    <button data-testid="pill" data-concierge-pill="true" {...hold}>
      hold
    </button>
  )
}

let onBegin: Mock<() => void>
let onEnd: Mock<() => void>

beforeEach(() => {
  onBegin = vi.fn<() => void>()
  onEnd = vi.fn<() => void>()
  Object.assign(HTMLElement.prototype, {
    setPointerCapture: vi.fn(),
    releasePointerCapture: vi.fn(),
  })
})
afterEach(() => cleanup())

function pill() {
  return screen.getByTestId('pill')
}

describe('pointer press-and-hold', () => {
  it('begins on primary pointerdown, ends on matching pointerup, ignores non-matching pointerId, and never restarts on trailing pointer click', () => {
    render(<Probe allowClickToggle onBegin={onBegin} onEnd={onEnd} />)
    fireEvent.pointerDown(pill(), { pointerId: 1, button: 0 })
    expect(onBegin).toHaveBeenCalledTimes(1)
    expect(onEnd).not.toHaveBeenCalled()

    // Second finger pointerDown / pointerUp / pointerCancel must NOT hijack or end pointer 1's hold.
    fireEvent.pointerDown(pill(), { pointerId: 2, button: 0 })
    fireEvent.pointerUp(pill(), { pointerId: 2, button: 0 })
    fireEvent.pointerCancel(pill(), { pointerId: 2 })
    expect(onBegin).toHaveBeenCalledTimes(1)
    expect(onEnd).not.toHaveBeenCalled()

    fireEvent.pointerUp(pill(), { pointerId: 1, button: 0 })
    expect(onEnd).toHaveBeenCalledTimes(1)
    // Browser synthesizes a mouse click (detail: 1) after pointerUp; must NEVER toggle capture.
    fireEvent.click(pill(), { detail: 1 })
    expect(onBegin).toHaveBeenCalledTimes(1)
  })

  it('ignores right-click and middle-click pointerdown so context menus never lock the mic open', () => {
    render(<Probe onBegin={onBegin} onEnd={onEnd} />)
    fireEvent.pointerDown(pill(), { pointerId: 1, pointerType: 'mouse', button: 2 })
    fireEvent.pointerDown(pill(), { pointerId: 2, pointerType: 'mouse', button: 1 })
    expect(onBegin).not.toHaveBeenCalled()
  })

  it('ends on matching pointercancel when dragged off the pill and respects enabled=false / canStart=false', () => {
    const { rerender } = render(<Probe onBegin={onBegin} onEnd={onEnd} />)
    fireEvent.pointerDown(pill(), { pointerId: 1 })
    fireEvent.pointerCancel(pill(), { pointerId: 1 })
    expect(onEnd).toHaveBeenCalledTimes(1)

    // canStart=false blocks NEW presses while keeping an active gesture releasable (e.g. paused -> connecting)
    fireEvent.pointerDown(pill(), { pointerId: 3 })
    expect(onBegin).toHaveBeenCalledTimes(2)
    rerender(<Probe enabled canStart={false} onBegin={onBegin} onEnd={onEnd} />)
    fireEvent.pointerUp(pill(), { pointerId: 3 })
    expect(onEnd).toHaveBeenCalledTimes(2)

    fireEvent.pointerDown(pill(), { pointerId: 4 })
    fireEvent.click(pill(), { detail: 0 })
    expect(onBegin).toHaveBeenCalledTimes(2)

    rerender(<Probe enabled={false} onBegin={onBegin} onEnd={onEnd} />)
    fireEvent.pointerDown(pill(), { pointerId: 5 })
    fireEvent.pointerUp(pill(), { pointerId: 5 })
    expect(onBegin).toHaveBeenCalledTimes(2)
  })

  it('releases mouse-chord primary button release and lostPointerCapture once with no double release (F33)', () => {
    render(<Probe onBegin={onBegin} onEnd={onEnd} />)

    // 1. Mouse chord with pointerMove: primary down -> secondary down -> primary released (buttons=2) -> final secondary pointerup (button=2)
    fireEvent.pointerDown(pill(), { pointerId: 10, pointerType: 'mouse', button: 0, buttons: 1 })
    expect(onBegin).toHaveBeenCalledTimes(1)
    fireEvent.pointerMove(pill(), { pointerId: 10, pointerType: 'mouse', buttons: 3 })
    expect(onEnd).not.toHaveBeenCalled()
    fireEvent.pointerMove(pill(), { pointerId: 10, pointerType: 'mouse', buttons: 2 })
    expect(onEnd).toHaveBeenCalledTimes(1)
    fireEvent.pointerUp(pill(), { pointerId: 10, pointerType: 'mouse', button: 2, buttons: 0 })
    expect(onEnd).toHaveBeenCalledTimes(1)

    // 2. Mouse chord without intervening move: primary down -> secondary pointerup (button=2) on matching pointerId releases once
    fireEvent.pointerDown(pill(), { pointerId: 11, pointerType: 'mouse', button: 0, buttons: 1 })
    expect(onBegin).toHaveBeenCalledTimes(2)
    fireEvent.pointerUp(pill(), { pointerId: 11, pointerType: 'mouse', button: 2, buttons: 0 })
    expect(onEnd).toHaveBeenCalledTimes(2)
    fireEvent.lostPointerCapture(pill(), { pointerId: 11 })
    expect(onEnd).toHaveBeenCalledTimes(2)

    // 3. lostPointerCapture on matching pointerId releases once and ignores trailing pointerUp
    fireEvent.pointerDown(pill(), { pointerId: 12, pointerType: 'mouse', button: 0, buttons: 1 })
    expect(onBegin).toHaveBeenCalledTimes(3)
    fireEvent.lostPointerCapture(pill(), { pointerId: 12 })
    expect(onEnd).toHaveBeenCalledTimes(3)
    fireEvent.pointerUp(pill(), { pointerId: 12, pointerType: 'mouse', button: 0, buttons: 0 })
    expect(onEnd).toHaveBeenCalledTimes(3)
  })
})

describe('accessible keyboard / synthetic click toggle-to-talk', () => {
  it('toggles capture strictly on detail === 0 (Enter/Space/AT), ignores physical clicks and global Spacebar', () => {
    render(<Probe allowClickToggle onBegin={onBegin} onEnd={onEnd} />)
    // Plain physical mouse click (detail > 0) never toggles capture
    fireEvent.click(pill(), { detail: 1 })
    expect(onBegin).not.toHaveBeenCalled()

    // Synthetic click (detail === 0 from Enter/Space/AT) toggles capture on and off
    fireEvent.click(pill(), { detail: 0 })
    expect(onBegin).toHaveBeenCalledTimes(1)
    fireEvent.click(pill(), { detail: 0 })
    expect(onEnd).toHaveBeenCalledTimes(1)

    // Global unfocused Spacebar on window does NOT trigger microphone capture
    fireEvent.keyDown(window, { code: 'Space', key: ' ' })
    expect(onBegin).toHaveBeenCalledTimes(1)
  })
})

describe('stuck-mic escape hatches', () => {
  it('releases on blur, hidden tab, unmount, 30s watchdog, and 60s latch cap without trailing click restart (F7)', () => {
    expect(MAX_LATCH_MS).toBe(60_000)
    vi.useFakeTimers()
    try {
      const { unmount } = render(
        <Probe allowClickToggle onBegin={onBegin} onEnd={onEnd} />,
      )
      // Blur release followed by pointerUp + trailing click(detail: 1) MUST NOT restart capture
      fireEvent.pointerDown(pill(), { pointerId: 1 })
      expect(onBegin).toHaveBeenCalledTimes(1)
      fireEvent.blur(window)
      expect(onEnd).toHaveBeenCalledTimes(1)
      fireEvent.pointerUp(pill(), { pointerId: 1 })
      fireEvent.click(pill(), { detail: 1 })
      expect(onBegin).toHaveBeenCalledTimes(1)

      // Visibility hidden release followed by pointerUp + trailing click MUST NOT restart capture
      fireEvent.pointerDown(pill(), { pointerId: 2 })
      expect(onBegin).toHaveBeenCalledTimes(2)
      Object.defineProperty(document, 'hidden', { configurable: true, value: true })
      fireEvent(document, new Event('visibilitychange'))
      expect(onEnd).toHaveBeenCalledTimes(2)
      Object.defineProperty(document, 'hidden', { configurable: true, value: false })
      fireEvent.pointerUp(pill(), { pointerId: 2 })
      fireEvent.click(pill(), { detail: 1 })
      expect(onBegin).toHaveBeenCalledTimes(2)

      // 30s hold watchdog -> pointerUp over button -> trailing click(detail: 1) MUST NOT restart for 60s!
      fireEvent.pointerDown(pill(), { pointerId: 3 })
      expect(onBegin).toHaveBeenCalledTimes(3)
      act(() => {
        vi.advanceTimersByTime(MAX_HOLD_MS + 100)
      })
      expect(onEnd).toHaveBeenCalledTimes(3)
      fireEvent.pointerUp(pill(), { pointerId: 3 })
      fireEvent.click(pill(), { detail: 1 })
      expect(onBegin).toHaveBeenCalledTimes(3)

      // Latched Enter/synthetic click toggle stays open at 30s and auto-releases at 60,000ms.
      fireEvent.click(pill(), { detail: 0 })
      expect(onBegin).toHaveBeenCalledTimes(4)
      act(() => {
        vi.advanceTimersByTime(MAX_HOLD_MS + 1_000)
      })
      expect(onEnd).toHaveBeenCalledTimes(3)
      act(() => {
        vi.advanceTimersByTime(MAX_LATCH_MS - MAX_HOLD_MS)
      })
      expect(onEnd).toHaveBeenCalledTimes(4)

      fireEvent.pointerDown(pill(), { pointerId: 4 })
      unmount()
      expect(onEnd).toHaveBeenCalledTimes(5)
    } finally {
      vi.useRealTimers()
    }
  })
})
