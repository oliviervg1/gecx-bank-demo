import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  AlertCircle,
  MicOff,
  PauseCircle,
  RefreshCw,
  Send,
  Sparkles,
} from 'lucide-react'
import { useAgent, type AgentContextValue } from '../agent/AgentProvider'
import { IapSignOutLink } from '../components/IapSignOutLink'
import { MAX_CLIENT_TEXT_CHARS } from '../agent/protocol'
import type { SessionPhase } from '../agent/sessionMachine'
import { useFixture } from '../data/useFixture'
import { prefersReducedMotion } from '../util/motion'
import { stripInlineBoldMarkers } from './messageFormatting'
import {
  FormattedAssistantMessage,
  SearchSuggestionsBlock,
  buildStarterPrompts,
} from './ConciergeMessage'

const SPECIALIST_LABELS: Record<string, string> = {
  everyday_banking_agent: 'Everyday Banking',
  savings_agent: 'Savings',
  mortgage_agent: 'Mortgages',
  rewards_agent: 'Local Rewards',
}

function resolveSpecialistLabel(activeAgentName: string): string | null {
  return SPECIALIST_LABELS[activeAgentName] ?? null
}

function formatPausedDescription(expiredMessage: string | null, pushToTalk: boolean): string {
  const continueHint = pushToTalk
    ? 'Press and hold the voice button above, focus it and press Enter or Space twice, or ask a question below to continue.'
    : 'Select the voice button above or ask a question below to continue.'
  if (expiredMessage) {
    const normalized = expiredMessage.replace(/[.!?]+$/, '')
    return `${normalized}. ${continueHint}`
  }
  return `Your concierge session paused after a quiet period. ${continueHint}`
}

function describePoliteSessionStatus(phase: SessionPhase, pushToTalk: boolean): string {
  switch (phase) {
    case 'capturing':
      return pushToTalk
        ? 'Microphone active. Release the button, or press Enter or Space again to send.'
        : 'Listening.'
    case 'thinking':
      return 'Thinking…'
    case 'paused':
      return 'Concierge session paused.'
    case 'ended':
      return 'Concierge session ended.'
    default:
      return ''
  }
}

interface StarterPromptListProps {
  prompts: readonly string[]
  disabled: boolean
  onSelect: (prompt: string) => void
}

function StarterPromptList({ prompts, disabled, onSelect }: StarterPromptListProps) {
  return (
    <div className="mt-5 w-full space-y-2">
      {prompts.map((prompt) => (
        <button
          key={prompt}
          type="button"
          disabled={disabled}
          onClick={() => onSelect(prompt)}
          className="min-h-10 w-full text-left px-3.5 py-2.5 rounded-xl border border-brand-border-strong bg-[#faf9f6] text-[0.84375rem] text-brand-text hover:bg-white hover:border-brand-green transition-colors disabled:opacity-50"
        >
          {prompt}
        </button>
      ))}
    </div>
  )
}

interface ConciergeNotice {
  testId: string
  role: 'status' | 'alert'
  heading: string
  headingClass: string
  body: string
  icon: ReactNode
  wide?: boolean
  showStarterPrompts?: boolean
  action?: { label: string; onClick: () => void; showSignOut: boolean }
}

function resolveConciergeNotice(
  agent: AgentContextValue,
  isEmpty: boolean,
): ConciergeNotice | null {
  if (
    agent.micDenied &&
    !(agent.phase === 'error' && agent.sessionId === null) &&
    agent.phase !== 'paused'
  ) {
    return {
      testId: isEmpty ? 'concierge-mic-blocked-state' : 'concierge-mic-blocked-banner',
      role: 'status',
      heading: 'Microphone access is off',
      headingClass: 'text-brand-muted',
      body: isEmpty
        ? 'Allow microphone access in your browser to speak, or choose a question or type below to continue.'
        : 'Microphone access is off. Allow microphone access in your browser to speak, or type your question below.',
      icon: <MicOff size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />,
      wide: true,
      showStarterPrompts: true,
    }
  }
  if (agent.phase === 'paused') {
    return {
      testId: isEmpty ? 'concierge-paused-state' : 'concierge-paused-banner',
      role: 'status',
      heading: 'Session paused',
      headingClass: 'text-brand-gold-text',
      body: formatPausedDescription(agent.sessionExpiredMessage?.trim() || null, agent.pushToTalk),
      icon: (
        <PauseCircle size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />
      ),
    }
  }
  if (agent.phase === 'error') {
    return {
      testId: isEmpty ? 'concierge-unavailable-state' : 'concierge-error-banner',
      role: 'alert',
      heading: agent.authExpired ? 'Session expired' : 'Concierge connection unavailable',
      headingClass: 'text-brand-muted',
      body: agent.authExpired
        ? isEmpty
          ? 'Your sign-in session has expired. Reload the page to sign in again.'
          : 'Your sign-in session has expired. Reload the page to continue.'
        : isEmpty
          ? "We couldn't reach the concierge. Select Reconnect to try again."
          : "We couldn't reach the concierge. Select Reconnect to continue.",
      icon: <AlertCircle size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />,
      action: {
        label: agent.authExpired ? 'Reload page' : 'Reconnect',
        onClick: agent.authExpired ? agent.reloadPage : agent.reconnect,
        showSignOut: agent.authExpired,
      },
    }
  }
  return null
}

interface ConciergePanelProps {
  headingLevel?: 'h1' | 'h2'
}

export function ConciergePanel({ headingLevel = 'h2' }: ConciergePanelProps = {}) {
  const agent = useAgent()
  const fixture = useFixture()
  const [draftText, setDraftText] = useState('')
  const streamRef = useRef<HTMLDivElement>(null)
  const endSentinelRef = useRef<HTMLDivElement>(null)
  const stickToBottomRef = useRef(true)
  const prevTurnCountRef = useRef(0)

  const firstName = fixture.user.first_name
  const starterPrompts = useMemo(() => buildStarterPrompts(fixture), [fixture])
  const specialistLabel = resolveSpecialistLabel(agent.activeAgentName)
  const isEmpty = agent.turns.length === 0
  const isTextQueued = agent.textQueued
  const notice = resolveConciergeNotice(agent, isEmpty)
  const isStreaming =
    agent.phase === 'thinking' || agent.turns.some((turn) => turn.partial)
  const politePhaseAnnouncement = describePoliteSessionStatus(agent.phase, agent.pushToTalk)

  // Announce strictly finalized text-only assistant turns once. Suppress text injection
  // whenever the turn played 24 kHz WebAudio speech (`turn.hadAudio`), and alternate a
  // zero-width space on consecutive identical text-only replies so screen readers announce
  // repeated turns.
  const finalizedAssistantAnnouncement = useMemo(() => {
    let latestIdx = -1
    for (let i = agent.turns.length - 1; i >= 0; i--) {
      const turn = agent.turns[i]
      if (turn && turn.role === 'assistant' && !turn.partial && !turn.interrupted && turn.text) {
        latestIdx = i
        break
      }
    }
    if (latestIdx < 0) return ''
    const latestTurn = agent.turns[latestIdx]
    if (!latestTurn || latestTurn.hadAudio) return ''

    let textOnlyOrdinal = 0
    for (let i = 0; i <= latestIdx; i++) {
      const t = agent.turns[i]
      if (t && t.role === 'assistant' && !t.partial && !t.interrupted && t.text && !t.hadAudio) {
        textOnlyOrdinal += 1
      }
    }
    const repeatParitySuffix = textOnlyOrdinal > 1 && textOnlyOrdinal % 2 === 0 ? '\u200B' : ''
    return `Cloudbank Concierge: ${stripInlineBoldMarkers(latestTurn.text)}${repeatParitySuffix}`
  }, [agent.turns])

  useEffect(() => {
    const el = streamRef.current
    const lastTurn = agent.turns[agent.turns.length - 1]
    const userJustSubmitted =
      agent.turns.length > prevTurnCountRef.current && lastTurn?.role === 'user'
    prevTurnCountRef.current = agent.turns.length
    if (!el || agent.turns.length === 0) return

    if (userJustSubmitted || stickToBottomRef.current) {
      stickToBottomRef.current = true
      el.scrollTop = el.scrollHeight
      if (
        endSentinelRef.current &&
        typeof endSentinelRef.current.scrollIntoView === 'function'
      ) {
        endSentinelRef.current.scrollIntoView({
          block: 'end',
          behavior: userJustSubmitted && !prefersReducedMotion() ? 'smooth' : 'auto',
        })
      }
    }
  }, [agent.turns, agent.phase])

  function handleStreamScroll() {
    const el = streamRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    stickToBottomRef.current = distanceFromBottom <= 80
  }

  function handleTextSubmit(e: FormEvent) {
    e.preventDefault()
    if (isTextQueued) return
    const trimmed = draftText.trim()
    if (!trimmed) return
    agent.submitText(trimmed)
    setDraftText('')
  }

  const PanelHeadingTag = headingLevel
  const WelcomeHeadingTag = headingLevel === 'h1' ? 'h2' : 'h3'

  return (
    <section
      aria-label="Cloudbank Concierge"
      className="relative flex flex-col h-full bg-white border border-brand-divider rounded-xl overflow-hidden"
    >
      <div
        data-testid="concierge-turn-announcer"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="sr-only"
      >
        {finalizedAssistantAnnouncement}
      </div>

      <div
        data-testid="concierge-phase-announcer"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="sr-only"
      >
        {politePhaseAnnouncement}
      </div>

      {/* Clean Executive Header */}
      <div className="px-5 py-3.5 border-b border-brand-divider flex flex-wrap items-center justify-between gap-2.5 shrink-0">
        <div className="flex items-center gap-2">
          <Sparkles size={16} aria-hidden="true" className="text-brand-gold-text" />
          <PanelHeadingTag className="text-[1rem] font-bold tracking-[-0.01em] text-brand-text leading-none">
            Cloudbank Concierge
          </PanelHeadingTag>
        </div>

        <div className="flex items-center gap-2">
          {specialistLabel && (
            <span
              data-testid="active-specialist-pill"
              className="px-2.5 py-1 rounded-full border border-brand-divider bg-[#faf9f6] text-[0.75rem] font-semibold text-brand-green"
            >
              {specialistLabel}
            </span>
          )}
        </div>
      </div>

      {/* Conversation Stream / Executive Welcome */}
      <div
        ref={streamRef}
        onScroll={handleStreamScroll}
        role="log"
        aria-label="Conversation transcript"
        aria-live="off"
        aria-busy={isStreaming}
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- WCAG 2.1.1 / axe scrollable-region-focusable: keyboard users need focus to scroll the transcript when no links are rendered inside it.
        tabIndex={0}
        data-testid="conversation-stream"
        className="relative flex-1 min-h-0 overflow-y-auto px-5 py-5 space-y-4 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-brand-green"
      >
        {isEmpty && !notice ? (
          <div className="h-full flex flex-col justify-center items-start max-w-lg py-6">
            <WelcomeHeadingTag className="text-[1.375rem] font-bold tracking-[-0.02em] text-brand-text leading-tight">
              How can I help today, {firstName}?
            </WelcomeHeadingTag>
            <p className="text-[0.875rem] text-brand-muted leading-relaxed mt-1.5">
              {agent.pushToTalk ? (
                <>
                  Press and hold{' '}
                  <strong className="font-semibold text-brand-text">Hold to talk</strong> above to
                  speak, or focus it and press Enter or Space to start and again to stop. You can
                  also choose a question below.
                </>
              ) : (
                <>
                  Select{' '}
                  <strong className="font-semibold text-brand-text">Talk to concierge</strong>{' '}
                  above to start hands-free listening, or choose a question below.
                </>
              )}
            </p>
            <StarterPromptList
              prompts={starterPrompts}
              disabled={isTextQueued}
              onSelect={agent.submitText}
            />
          </div>
        ) : (
          <>
            {agent.turns.map((turn) => (
              <div
                key={turn.id}
                data-testid={`turn-${turn.role}`}
                className={
                  'flex flex-col ' + (turn.role === 'user' ? 'items-end' : 'items-start')
                }
              >
                <div className="flex items-center gap-2 mb-1 text-[0.75rem] text-brand-muted">
                  <span className="font-medium">
                    {turn.role === 'user' ? 'You' : 'Cloudbank Concierge'}
                  </span>
                </div>
                {turn.text && (
                  <div
                    className={
                      'px-4 py-3.5 rounded-xl text-[0.90625rem] leading-[1.6] ' +
                      (turn.role === 'user'
                        ? 'max-w-[88%] bg-brand-green text-white'
                        : 'max-w-[92%] bg-[#faf9f6] border border-brand-divider text-brand-text')
                    }
                  >
                    {turn.role === 'assistant' ? (
                      <FormattedAssistantMessage text={turn.text} />
                    ) : (
                      turn.text
                    )}
                  </div>
                )}
                {turn.notSent && (
                  <div
                    data-testid="turn-not-sent-note"
                    className="mt-1 text-[0.75rem] text-brand-muted"
                  >
                    Not sent. Resubmit after reconnecting.
                  </div>
                )}
                {turn.searchSuggestions && (
                  <div className="w-full max-w-[92%]">
                    <SearchSuggestionsBlock suggestions={turn.searchSuggestions} />
                  </div>
                )}
              </div>
            ))}

            {isTextQueued && (
              <div
                data-testid="concierge-queued-indicator"
                role="status"
                className="flex items-center gap-2 text-[0.8125rem] text-brand-muted"
              >
                <Sparkles
                  size={14}
                  aria-hidden="true"
                  className="text-brand-gold-text animate-pulse motion-reduce:animate-none"
                />
                <span>Connecting to concierge… your message will send once connected.</span>
              </div>
            )}

            {agent.phase === 'thinking' && (
              <div
                data-testid="concierge-thinking-indicator"
                className="flex items-center gap-2 text-[0.8125rem] text-brand-muted"
              >
                <Sparkles
                  size={14}
                  aria-hidden="true"
                  className="text-brand-gold-text animate-pulse motion-reduce:animate-none"
                />
                <span>Thinking…</span>
              </div>
            )}

            {notice &&
              (isEmpty ? (
                <div
                  data-testid={notice.testId}
                  role={notice.role}
                  className={`h-full flex flex-col justify-center items-start ${notice.wide ? 'max-w-lg' : 'max-w-md'} py-6`}
                >
                  <div
                    className={`inline-flex items-center gap-1.5 text-[0.75rem] font-semibold ${notice.headingClass} mb-2`}
                  >
                    {notice.icon}
                    <span>{notice.heading}</span>
                  </div>
                  <p className="text-[0.9375rem] text-brand-text leading-relaxed">{notice.body}</p>
                  {notice.showStarterPrompts && (
                    <StarterPromptList
                      prompts={starterPrompts}
                      disabled={isTextQueued}
                      onSelect={agent.submitText}
                    />
                  )}
                  {notice.action && (
                    <div className="mt-4 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={notice.action.onClick}
                        className="min-h-9 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-brand-border-strong bg-[#faf9f6] text-[0.8125rem] font-semibold text-brand-green hover:border-brand-green transition-colors"
                      >
                        <RefreshCw size={14} aria-hidden="true" />
                        <span>{notice.action.label}</span>
                      </button>
                      {notice.action.showSignOut && (
                        <IapSignOutLink testId="auth-expired-signout-link" variant="banner" />
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div
                  data-testid={notice.testId}
                  role={notice.role}
                  className={
                    'p-3 rounded-xl border border-brand-divider bg-[#faf9f6] text-[0.8125rem] text-brand-text flex items-center ' +
                    (notice.action ? 'justify-between gap-3' : 'gap-2.5')
                  }
                >
                  {!notice.action && notice.icon}
                  <span>{notice.body}</span>
                  {notice.action && (
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        onClick={notice.action.onClick}
                        className="min-h-8 px-2 font-semibold text-brand-green hover:underline"
                      >
                        {notice.action.label}
                      </button>
                      {notice.action.showSignOut && (
                        <IapSignOutLink testId="auth-expired-signout-link" variant="inline" />
                      )}
                    </div>
                  )}
                </div>
              ))}

            {!isEmpty && <div ref={endSentinelRef} aria-hidden="true" />}
          </>
        )}
      </div>

      {/* Bottom Input Bar */}
      <form
        onSubmit={handleTextSubmit}
        className="px-4 py-3 border-t border-brand-divider bg-white flex items-center gap-2.5 shrink-0"
      >
        <input
          type="text"
          aria-label="Ask your Cloudbank concierge"
          maxLength={MAX_CLIENT_TEXT_CHARS}
          value={draftText}
          onChange={(e) => setDraftText(e.target.value)}
          placeholder="Ask your Cloudbank concierge…"
          className="min-h-10 flex-1 px-3.5 py-2 rounded-lg border border-brand-border-strong bg-[#faf9f6] text-[0.84375rem] text-brand-text placeholder:text-brand-muted focus:bg-white focus:border-brand-green"
        />
        <button
          type="submit"
          aria-label="Send message"
          disabled={isTextQueued || !draftText.trim()}
          className="min-h-10 px-3.5 py-2 rounded-lg bg-brand-green text-white text-[0.8125rem] font-semibold inline-flex items-center gap-1.5 disabled:opacity-40 transition-opacity"
        >
          <Send size={14} aria-hidden="true" />
          <span>Send</span>
        </button>
      </form>
    </section>
  )
}
