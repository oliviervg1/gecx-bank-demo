// Accessible push-to-talk input hook: pointer press-and-hold on the talk button, plus
// keyboard Enter / Space and assistive-technology activation (detail === 0) toggle-to-talk.
//
// Physical pointer presses are owned exclusively by pointer events (tracked by pointerId);
// synthetic clicks (detail === 0) exclusively drive accessible toggle-to-talk. This eliminates
// post-watchdog/post-blur click restarts and guards every stuck-mic exit path (secondary mouse
// buttons, pointer cancel, window blur, hidden tab, unmount, 30s hold cap, 60s latch cap).

import {
  useCallback,
  useEffect,
  useRef,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react'

export const MAX_HOLD_MS = 30_000
export const MAX_LATCH_MS = 60_000

interface Options {
  enabled: boolean
  canStart?: boolean
  interrupted?: boolean
  onBegin: () => void | Promise<void>
  onEnd: () => void
  allowClickToggle?: boolean
  isCapturing?: boolean
}

export interface HoldHandlers {
  onPointerDown: (e: ReactPointerEvent<HTMLElement>) => void
  onPointerMove: (e: ReactPointerEvent<HTMLElement>) => void
  onPointerUp: (e: ReactPointerEvent<HTMLElement>) => void
  onPointerCancel: (e: ReactPointerEvent<HTMLElement>) => void
  onLostPointerCapture: (e: ReactPointerEvent<HTMLElement>) => void
  onClick?: (e: ReactMouseEvent<HTMLElement>) => void
}

export function useHoldToTalk({
  enabled,
  canStart = true,
  interrupted = false,
  onBegin,
  onEnd,
  allowClickToggle = false,
  isCapturing = false,
}: Options): HoldHandlers {
  const holdingRef = useRef(false)
  const activePointerIdRef = useRef<number | null>(null)
  const wasCapturingRef = useRef(isCapturing)
  const wasInterruptedRef = useRef(interrupted)
  const watchdogRef = useRef<number | null>(null)
  const onBeginRef = useRef(onBegin)
  const onEndRef = useRef(onEnd)
  const isCapturingRef = useRef(isCapturing)

  const clearWatchdog = useCallback(() => {
    if (watchdogRef.current !== null) {
      clearTimeout(watchdogRef.current)
      watchdogRef.current = null
    }
  }, [])

  const armWatchdog = useCallback(
    (timeoutMs: number) => {
      clearWatchdog()
      watchdogRef.current = window.setTimeout(() => {
        watchdogRef.current = null
        if (holdingRef.current || isCapturingRef.current) {
          holdingRef.current = false
          activePointerIdRef.current = null
          onEndRef.current()
        }
      }, timeoutMs)
    },
    [clearWatchdog],
  )

  const release = useCallback(() => {
    activePointerIdRef.current = null
    if (!holdingRef.current && !isCapturingRef.current) return
    holdingRef.current = false
    clearWatchdog()
    onEndRef.current()
  }, [clearWatchdog])

  const press = useCallback(
    (watchdogMs: number) => {
      if (holdingRef.current) return
      holdingRef.current = true
      armWatchdog(watchdogMs)
      void onBeginRef.current()
    },
    [armWatchdog],
  )

  useEffect(() => {
    onBeginRef.current = onBegin
    onEndRef.current = onEnd
    isCapturingRef.current = isCapturing
    if (interrupted && !wasInterruptedRef.current) {
      // Clear stale pointer/gesture state when mic permission is denied or the session pauses.
      holdingRef.current = false
      activePointerIdRef.current = null
      clearWatchdog()
    } else if (wasCapturingRef.current && !isCapturing && activePointerIdRef.current === null) {
      // Capture stopped externally (e.g. text submit or turn interruption).
      holdingRef.current = false
      clearWatchdog()
    } else if (isCapturing && enabled && watchdogRef.current === null) {
      armWatchdog(MAX_LATCH_MS)
    }
    wasCapturingRef.current = isCapturing
    wasInterruptedRef.current = interrupted
  }, [onBegin, onEnd, isCapturing, interrupted, enabled, clearWatchdog, armWatchdog])

  useEffect(() => {
    if (!enabled) return
    const onBlur = () => release()
    const onVisibility = () => {
      if (document.hidden) release()
    }
    window.addEventListener('blur', onBlur)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('blur', onBlur)
      document.removeEventListener('visibilitychange', onVisibility)
      release()
    }
  }, [enabled, release])

  useEffect(() => () => clearWatchdog(), [clearWatchdog])

  const releaseMatchingPointer = (e: ReactPointerEvent<HTMLElement>) => {
    if (!enabled) return
    if (activePointerIdRef.current !== e.pointerId) return
    try {
      e.currentTarget.releasePointerCapture(e.pointerId)
    } catch {
      /* already gone */
    }
    release()
  }

  const handlers: HoldHandlers = {
    onPointerDown: (e) => {
      if (!enabled || (typeof e.button === 'number' && e.button !== 0)) return
      if (activePointerIdRef.current !== null) return
      const alreadyActive = holdingRef.current || isCapturingRef.current
      if (!alreadyActive && !canStart) return
      activePointerIdRef.current = e.pointerId
      try {
        e.currentTarget.setPointerCapture(e.pointerId)
      } catch {
        /* unsupported */
      }
      if (!alreadyActive) {
        press(MAX_HOLD_MS)
      }
    },
    onPointerMove: (e) => {
      if (!enabled) return
      if (activePointerIdRef.current !== e.pointerId) return
      // In mouse chording (primary down -> secondary down -> primary released first),
      // pointerup waits for the final button; release as soon as the primary bit clears.
      if (e.pointerType === 'mouse' && typeof e.buttons === 'number' && (e.buttons & 1) === 0) {
        releaseMatchingPointer(e)
      }
    },
    onPointerUp: releaseMatchingPointer,
    onPointerCancel: releaseMatchingPointer,
    onLostPointerCapture: releaseMatchingPointer,
  }

  if (allowClickToggle) {
    handlers.onClick = (e) => {
      // Toggle strictly on keyboard Enter / Space or assistive-tech activation (detail === 0).
      if (!enabled || e.detail !== 0) return
      if (holdingRef.current || isCapturingRef.current) {
        release()
        return
      }
      if (!canStart) return
      press(MAX_LATCH_MS)
    }
  }

  return handlers
}
