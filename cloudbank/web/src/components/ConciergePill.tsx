import { useEffect, useRef, type ReactNode, type Ref } from 'react'
import { Sparkles, MicOff, RefreshCw, AudioLines, Mic, PauseCircle, Square } from 'lucide-react'
import { useAgent } from '../agent/AgentProvider'
import type { SessionPhase } from '../agent/sessionMachine'
import { useHoldToTalk } from '../agent/useHoldToTalk'

interface Visual {
  label: string
  tooltip: string
  icon: ReactNode
  className: string
  onClick: (() => void) | null
}

interface VisualInput {
  phase: SessionPhase
  micDenied: boolean
  micActive: boolean
  authExpired: boolean
  pushToTalk: boolean
  captureQueued: boolean
  beginTalking: () => void
  stopMic: () => void
  reconnect: () => void
  reloadPage: () => void
}

const PTT_HOLD_TOOLTIP =
  'Press and hold to talk, or focus and press Enter or Space to start and again to stop'

function visualFor({
  phase,
  micDenied,
  micActive,
  authExpired,
  pushToTalk,
  captureQueued,
  beginTalking,
  stopMic,
  reconnect,
  reloadPage,
}: VisualInput): Visual {
  if (phase === 'connecting') {
    if (pushToTalk && captureQueued) {
      return {
        label: 'Connecting… · Cancel microphone',
        tooltip: 'Press Enter or Space, or release button, to cancel the queued microphone',
        icon: (
          <Mic
            size={16}
            aria-hidden="true"
            className="animate-pulse motion-reduce:animate-none"
          />
        ),
        className: 'bg-brand-gold text-brand-text',
        onClick: null,
      }
    }
    return {
      label: 'Connecting…',
      tooltip: 'Connecting to concierge…',
      icon: (
        <Sparkles
          size={16}
          aria-hidden="true"
          className="animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white opacity-80',
      onClick: null,
    }
  }
  if (phase === 'paused') {
    return {
      label: pushToTalk ? 'Session paused · Hold to talk' : 'Session paused · Resume',
      tooltip: pushToTalk
        ? 'Press and hold to resume, or focus and press Enter or Space to start and again to stop'
        : 'Select to resume your concierge session',
      icon: <PauseCircle size={16} aria-hidden="true" className="text-brand-gold-text" />,
      className: 'bg-white border border-brand-border-strong text-brand-text',
      onClick: pushToTalk ? null : reconnect,
    }
  }
  if (phase === 'error' && authExpired) {
    return {
      label: 'Reload page',
      tooltip: 'Reload the page to sign in again',
      icon: <RefreshCw size={16} aria-hidden="true" />,
      className:
        'bg-white border border-brand-border-strong text-brand-text hover:border-brand-green',
      onClick: reloadPage,
    }
  }
  if (phase === 'drainingFarewell') {
    return {
      label: 'Speaking',
      tooltip: pushToTalk ? PTT_HOLD_TOOLTIP : 'Ending concierge session…',
      icon: (
        <span
          aria-hidden="true"
          className="inline-block w-2 h-2 rounded-full bg-brand-gold animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: null,
    }
  }
  if (micDenied) {
    return {
      label: 'Microphone off',
      tooltip: pushToTalk
        ? 'Allow microphone access in your browser, then hold to talk'
        : 'Allow microphone access in your browser to talk',
      icon: <MicOff size={16} aria-hidden="true" />,
      className: 'bg-white border border-brand-border-strong text-brand-muted',
      onClick: pushToTalk ? null : beginTalking,
    }
  }
  if (phase === 'error') {
    return {
      label: 'Reconnect',
      tooltip: 'Select Reconnect to start a new concierge session',
      icon: <RefreshCw size={16} aria-hidden="true" />,
      className:
        'bg-white border border-brand-border-strong text-brand-text hover:border-brand-green',
      onClick: reconnect,
    }
  }
  if (phase === 'capturing') {
    if (pushToTalk) {
      return {
        label: 'Release to send',
        tooltip: 'Release button, or press Enter or Space again to send',
        icon: (
          <Mic
            size={16}
            aria-hidden="true"
            className="animate-pulse motion-reduce:animate-none"
          />
        ),
        className: 'bg-brand-gold text-brand-text',
        onClick: null,
      }
    }
    return {
      label: 'Listening',
      tooltip: 'Select to stop listening',
      icon: (
        <AudioLines
          size={16}
          aria-hidden="true"
          className="animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: stopMic,
    }
  }
  if (phase === 'thinking') {
    if (!pushToTalk && micActive) {
      return {
        label: 'Thinking… · Stop mic',
        tooltip: 'Microphone is active. Select to stop listening',
        icon: (
          <Sparkles
            size={16}
            aria-hidden="true"
            className="text-brand-gold animate-pulse motion-reduce:animate-none"
          />
        ),
        className: 'bg-brand-green text-white',
        onClick: stopMic,
      }
    }
    return {
      label: 'Thinking…',
      tooltip: pushToTalk ? PTT_HOLD_TOOLTIP : 'Waiting for concierge response',
      icon: (
        <Sparkles
          size={16}
          aria-hidden="true"
          className="text-brand-gold animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: null,
    }
  }
  if (phase === 'agentSpeaking') {
    return {
      label: 'Speaking',
      tooltip: pushToTalk
        ? PTT_HOLD_TOOLTIP
        : micActive
          ? 'Select to stop listening'
          : 'Select to stop speaking',
      icon: (
        <span
          aria-hidden="true"
          className="inline-block w-2 h-2 rounded-full bg-brand-gold animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: pushToTalk ? null : stopMic,
    }
  }
  return {
    label: pushToTalk ? 'Hold to talk' : 'Talk to concierge',
    tooltip: pushToTalk ? PTT_HOLD_TOOLTIP : 'Select to start listening',
    icon: <Sparkles size={16} aria-hidden="true" className="text-brand-gold" />,
    className: 'bg-brand-green text-white',
    onClick: pushToTalk ? null : beginTalking,
  }
}

export interface ConciergePillProps {
  buttonRef?: Ref<HTMLButtonElement>
}

export function ConciergePill({ buttonRef }: ConciergePillProps = {}) {
  const agent = useAgent()
  const { phase, micDenied, micActive, authExpired, pushToTalk, captureQueued } = agent
  const isCapturing = phase === 'capturing'
  const isCaptureActive = isCapturing || captureQueued
  const holdSessionActive = pushToTalk && !(phase === 'error' && !micDenied)
  const holdCanStart = holdSessionActive && phase !== 'connecting'
  const isCancellableConnecting = holdSessionActive && phase === 'connecting' && captureQueued

  const hold = useHoldToTalk({
    enabled: holdSessionActive,
    canStart: holdCanStart,
    interrupted: micDenied || phase === 'paused' || phase === 'ended',
    onBegin: agent.beginTalking,
    onEnd: agent.endTalking,
    allowClickToggle: true,
    isCapturing: isCaptureActive,
  })

  const v = visualFor({
    phase,
    micDenied,
    micActive,
    authExpired,
    pushToTalk,
    captureQueued,
    beginTalking: () => {
      void agent.beginTalking()
    },
    stopMic: agent.stopMic,
    reconnect: agent.reconnect,
    reloadPage: agent.reloadPage,
  })

  const { onClick: holdClick, ...pointerHoldProps } = hold
  const effectiveOnClick = holdSessionActive ? holdClick : (v.onClick ?? undefined)
  const isInactive =
    !holdCanStart && !isCancellableConnecting && (holdSessionActive || effectiveOnClick === undefined)
  const isPressed = pushToTalk ? isCapturing : isCapturing || micActive
  const exposePressedState =
    holdCanStart ||
    (!pushToTalk &&
      !isInactive &&
      phase !== 'connecting' &&
      phase !== 'error' &&
      phase !== 'paused')

  return (
    <button
      ref={buttonRef}
      type="button"
      data-concierge-pill="true"
      aria-pressed={exposePressedState ? isPressed : undefined}
      aria-disabled={isInactive ? true : undefined}
      onKeyDown={(e) => {
        // Ignore auto-repeated Enter/Space keydowns (for example if the user held Enter
        // slightly past the OS repeat delay when stopping speech and focus moved here).
        if ((e.key === 'Enter' || e.key === ' ') && e.repeat) {
          e.preventDefault()
        }
      }}
      onClick={(e) => {
        if (holdSessionActive) {
          holdClick?.(e)
          return
        }
        if (isInactive) {
          e.preventDefault()
          return
        }
        effectiveOnClick?.(e)
      }}
      style={holdSessionActive ? { touchAction: 'none' } : undefined}
      title={v.tooltip}
      {...(holdSessionActive ? pointerHoldProps : {})}
      className={
        'min-h-9 inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full ' +
        'text-[0.8125rem] font-semibold leading-none transition-colors select-none ' +
        v.className
      }
    >
      {v.icon}
      <span>{v.label}</span>
    </button>
  )
}

export function ConciergeVoiceControls() {
  const { phase, stopSpeaking } = useAgent()
  const pillRef = useRef<HTMLButtonElement>(null)
  const stopButtonRef = useRef<HTMLButtonElement>(null)
  const stopHasFocusRef = useRef(false)
  const restoreFocusToPillRef = useRef(false)
  const canStop = phase === 'agentSpeaking' || phase === 'drainingFarewell'

  useEffect(() => {
    if (!canStop && (restoreFocusToPillRef.current || stopHasFocusRef.current)) {
      restoreFocusToPillRef.current = false
      stopHasFocusRef.current = false
      pillRef.current?.focus()
    }
  }, [canStop])

  function handleStopSpeaking() {
    if (
      typeof document !== 'undefined' &&
      stopButtonRef.current !== null &&
      stopButtonRef.current.contains(document.activeElement)
    ) {
      restoreFocusToPillRef.current = true
    }
    stopSpeaking()
  }

  return (
    <div className="inline-flex items-center gap-1.5">
      <ConciergePill buttonRef={pillRef} />
      {canStop && (
        <button
          ref={stopButtonRef}
          type="button"
          data-testid="stop-speaking-button"
          aria-label="Stop speaking"
          title="Stop the concierge from speaking"
          onFocus={() => {
            stopHasFocusRef.current = true
          }}
          onBlur={() => {
            stopHasFocusRef.current = false
          }}
          onClick={handleStopSpeaking}
          className={
            'min-h-9 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full ' +
            'border border-brand-danger bg-white text-brand-danger ' +
            'text-[0.8125rem] font-semibold leading-none transition-colors ' +
            'hover:bg-[#fef2f2]'
          }
        >
          <Square size={12} aria-hidden="true" className="fill-current" />
          <span>Stop</span>
        </button>
      )}
    </div>
  )
}
