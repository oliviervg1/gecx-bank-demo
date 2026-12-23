import type { ReactNode } from 'react'
import { Sparkles, MicOff, RefreshCw, AudioLines, Mic, PauseCircle } from 'lucide-react'
import { useAgent } from '../agent/AgentProvider'
import type { SessionPhase } from '../agent/sessionMachine'
import { useHoldToTalk } from '../agent/useHoldToTalk'

interface Visual {
  label: string
  icon: ReactNode
  className: string
  onClick: (() => void) | null
}

function visualFor(
  phase: SessionPhase,
  micDenied: boolean,
  authExpired: boolean,
  pushToTalk: boolean,
  actions: {
    beginTalking: () => void
    stopMic: () => void
    reconnect: () => void
    reloadPage: () => void
  },
): Visual {
  if (phase === 'connecting') {
    return {
      label: 'Connecting…',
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
      icon: <PauseCircle size={16} aria-hidden="true" className="text-brand-gold-text" />,
      className: 'bg-white border border-brand-border-strong text-brand-text',
      onClick: pushToTalk ? null : actions.reconnect,
    }
  }
  if (micDenied) {
    return {
      label: 'Microphone off',
      icon: <MicOff size={16} aria-hidden="true" />,
      className: 'bg-white border border-brand-border-strong text-brand-muted',
      onClick: pushToTalk ? null : actions.beginTalking,
    }
  }
  if (phase === 'error') {
    return {
      label: authExpired ? 'Reload page' : 'Reconnect',
      icon: <RefreshCw size={16} aria-hidden="true" />,
      className:
        'bg-white border border-brand-border-strong text-brand-text hover:border-brand-green',
      onClick: authExpired ? actions.reloadPage : actions.reconnect,
    }
  }
  if (phase === 'capturing') {
    if (pushToTalk) {
      return {
        label: 'Release to send',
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
      icon: (
        <AudioLines
          size={16}
          aria-hidden="true"
          className="animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: actions.stopMic,
    }
  }
  if (phase === 'thinking') {
    return {
      label: 'Thinking…',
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
  if (phase === 'agentSpeaking' || phase === 'drainingFarewell') {
    return {
      label: 'Speaking',
      icon: (
        <span
          aria-hidden="true"
          className="inline-block w-2 h-2 rounded-full bg-brand-gold animate-pulse motion-reduce:animate-none"
        />
      ),
      className: 'bg-brand-green text-white',
      onClick: pushToTalk ? null : actions.stopMic,
    }
  }
  return {
    label: pushToTalk ? 'Hold to talk' : 'Talk to concierge',
    icon: <Sparkles size={16} aria-hidden="true" className="text-brand-gold" />,
    className: 'bg-brand-green text-white',
    onClick: pushToTalk ? null : actions.beginTalking,
  }
}

function tooltipFor(
  phase: SessionPhase,
  micDenied: boolean,
  authExpired: boolean,
  pushToTalk: boolean,
  spacebarEnabled: boolean,
): string | undefined {
  if (micDenied) {
    return pushToTalk
      ? 'Allow microphone access in your browser, then hold to talk'
      : 'Allow microphone access in your browser to talk'
  }
  if (phase === 'error') {
    return authExpired
      ? 'Reload the page to sign in again'
      : 'Select Reconnect to start a new concierge session'
  }
  if (phase === 'paused') {
    return pushToTalk
      ? spacebarEnabled
        ? 'Hold or select this button, or hold the Spacebar, to resume'
        : 'Hold or select this button to resume'
      : 'Select to resume your concierge session'
  }
  if (pushToTalk) {
    return phase === 'capturing'
      ? 'Release, click, or press Enter to send'
      : spacebarEnabled
        ? 'Hold or click this button, or hold the Spacebar, to talk'
        : 'Hold or click this button to talk'
  }
  return phase === 'capturing' ? 'Select to stop listening' : 'Select to start listening'
}

export function ConciergePill() {
  const agent = useAgent()
  const phase = agent.phase
  const micDenied = agent.micDenied
  const isCapturing = phase === 'capturing'
  const spacebarEnabled = agent.spacebarShortcutEnabled ?? true
  const holdable =
    agent.pushToTalk && phase !== 'connecting' && !(phase === 'error' && !micDenied)

  const hold = useHoldToTalk({
    enabled: holdable,
    onBegin: agent.beginTalking,
    onEnd: agent.endTalking,
    allowClickToggle: true,
    isCapturing,
    canClickStart: phase !== 'agentSpeaking' && phase !== 'drainingFarewell',
    enableSpacebar: spacebarEnabled,
  })

  const authExpired = Boolean(agent.authExpired)
  const v = visualFor(phase, micDenied, authExpired, agent.pushToTalk, {
    beginTalking: () => {
      void agent.beginTalking()
    },
    stopMic: agent.stopMic,
    reconnect: agent.reconnect,
    reloadPage: () => {
      if (agent.reloadPage) {
        agent.reloadPage()
        return
      }
      window.location.reload()
    },
  })

  const { onClick: holdClick, ...pointerHoldProps } = hold
  const effectiveOnClick = holdable ? holdClick : (v.onClick ?? undefined)
  const isInactive = effectiveOnClick === undefined && !holdable
  const exposePressedState =
    holdable ||
    (!agent.pushToTalk && phase !== 'connecting' && phase !== 'error' && phase !== 'paused')

  return (
    <button
      type="button"
      data-concierge-pill="true"
      aria-pressed={exposePressedState ? isCapturing : undefined}
      aria-disabled={isInactive ? true : undefined}
      onClick={(e) => {
        if (isInactive) {
          e.preventDefault()
          return
        }
        effectiveOnClick?.(e)
      }}
      style={holdable ? { touchAction: 'none' } : undefined}
      title={tooltipFor(phase, micDenied, authExpired, agent.pushToTalk, spacebarEnabled)}
      {...(holdable ? pointerHoldProps : {})}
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
