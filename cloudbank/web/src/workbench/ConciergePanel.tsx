import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  AlertCircle,
  Keyboard,
  MicOff,
  PauseCircle,
  RefreshCw,
  Send,
  Sparkles,
} from 'lucide-react'
import { useAgent } from '../agent/AgentProvider'
import { IapSignOutLink } from '../components/IapSignOutLink'
import { MAX_CLIENT_TEXT_CHARS } from '../agent/protocol'
import type { SessionPhase } from '../agent/sessionMachine'
import { useFixture } from '../data/useFixture'
import { prefersReducedMotion } from '../util/motion'
import { stripInlineBoldMarkers } from './messageFormatting'
import {
  FormattedAssistantMessage,
  SearchSuggestionsBlock,
  buildSandboxedSuggestionDoc,
  buildStarterPrompts,
  selectTopCitations,
} from './ConciergeMessage'

export { buildSandboxedSuggestionDoc, buildStarterPrompts, selectTopCitations }

function resolveSpecialistLabel(activeAgentName: string, latestPage?: string): string | null {
  if (activeAgentName === 'everyday_banking_agent' || latestPage === 'spending') {
    return 'Everyday Banking'
  }
  if (activeAgentName === 'savings_agent' || latestPage === 'savings') {
    return 'Savings'
  }
  if (activeAgentName === 'mortgage_agent' || latestPage === 'mortgage') {
    return 'Mortgages'
  }
  if (activeAgentName === 'rewards_agent' || latestPage === 'rewards') {
    return 'Local Rewards'
  }
  return null
}

function isReloadUpgradePrompt(message: string | null | undefined): boolean {
  return Boolean(message && /\b(?:reload|refresh|newer version)\b/i.test(message))
}

function formatPausedDescription(
  expiredMessage: string | null,
  pushToTalk: boolean,
): { isReloadPrompt: boolean; text: string } {
  if (isReloadUpgradePrompt(expiredMessage) && expiredMessage) {
    return { isReloadPrompt: true, text: expiredMessage }
  }
  const continueHint = pushToTalk
    ? 'Hold or select the voice button above, or ask a question below to continue.'
    : 'Select the voice button above or ask a question below to continue.'
  if (expiredMessage) {
    const normalized = expiredMessage.replace(/[.!?]+$/, '')
    return { isReloadPrompt: false, text: `${normalized}. ${continueHint}` }
  }
  return {
    isReloadPrompt: false,
    text: `Your concierge session paused after a quiet period. ${continueHint}`,
  }
}

function describePoliteSessionStatus(
  phase: SessionPhase,
  pushToTalk: boolean,
  expiredMessage?: string | null,
): string {
  switch (phase) {
    case 'capturing':
      return pushToTalk ? 'Microphone active. Release to send.' : 'Listening.'
    case 'thinking':
      return 'Thinking…'
    case 'paused':
      return isReloadUpgradePrompt(expiredMessage) && expiredMessage
        ? expiredMessage
        : 'Concierge session paused.'
    case 'ended':
      return 'Concierge session ended.'
    default:
      return ''
  }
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
  const specialistLabel = resolveSpecialistLabel(
    agent.activeAgentName,
    agent.latestUiState?.page,
  )
  const spacebarEnabled = agent.spacebarShortcutEnabled ?? true
  const isMicBlockedOnly =
    agent.micDenied && agent.connState !== 'error' && agent.phase !== 'paused'
  const isAuthExpired = Boolean(agent.authExpired)
  const expiredMessage = agent.sessionExpiredMessage?.trim() || null
  const pausedNotice = formatPausedDescription(expiredMessage, agent.pushToTalk)

  const handleReloadPage = () => {
    if (agent.reloadPage) {
      agent.reloadPage()
      return
    }
    window.location.reload()
  }
  const isStreaming =
    agent.phase === 'thinking' || agent.turns.some((turn) => turn.partial)
  const politePhaseAnnouncement = describePoliteSessionStatus(
    agent.phase,
    agent.pushToTalk,
    expiredMessage,
  )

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
          {agent.pushToTalk && agent.setSpacebarShortcutEnabled && (
            <button
              type="button"
              data-testid="spacebar-shortcut-toggle"
              aria-pressed={spacebarEnabled}
              onClick={() => agent.setSpacebarShortcutEnabled?.(!spacebarEnabled)}
              className={
                'min-h-8 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[0.6875rem] font-semibold transition-colors ' +
                (spacebarEnabled
                  ? 'border-brand-border-strong bg-[#faf9f6] text-brand-text hover:border-brand-green'
                  : 'border-brand-divider bg-white text-brand-muted hover:text-brand-text')
              }
            >
              <Keyboard size={12} aria-hidden="true" />
              <span>Spacebar: {spacebarEnabled ? 'On' : 'Off'}</span>
              <span className="sr-only"> (hold-to-talk shortcut)</span>
            </button>
          )}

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
        {agent.turns.length === 0 ? (
          isMicBlockedOnly ? (
            <div
              data-testid="concierge-mic-blocked-state"
              role="status"
              className="h-full flex flex-col justify-center items-start max-w-lg py-6"
            >
              <div className="inline-flex items-center gap-1.5 text-[0.75rem] font-semibold text-brand-muted mb-2">
                <MicOff size={15} aria-hidden="true" className="text-brand-gold-text" />
                <span>Microphone access is off</span>
              </div>
              <p className="text-[0.9375rem] text-brand-text leading-relaxed">
                Allow microphone access in your browser to speak, or choose a question or type below to continue.
              </p>

              <div className="mt-5 w-full space-y-2">
                {starterPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => agent.submitText(prompt)}
                    className="min-h-10 w-full text-left px-3.5 py-2.5 rounded-xl border border-brand-border-strong bg-[#faf9f6] text-[0.84375rem] text-brand-text hover:bg-white hover:border-brand-green transition-colors"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : agent.phase === 'error' ? (
            <div
              data-testid="concierge-unavailable-state"
              role="alert"
              className="h-full flex flex-col justify-center items-start max-w-md py-6"
            >
              <div className="inline-flex items-center gap-1.5 text-[0.75rem] font-semibold text-brand-muted mb-2">
                <AlertCircle size={15} aria-hidden="true" className="text-brand-gold-text" />
                <span>
                  {isAuthExpired ? 'Session expired' : 'Concierge connection unavailable'}
                </span>
              </div>
              <p className="text-[0.9375rem] text-brand-text leading-relaxed">
                {isAuthExpired
                  ? 'Your sign-in session has expired. Reload the page to sign in again.'
                  : "We couldn't reach the concierge. Select Reconnect to try again."}
              </p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={isAuthExpired ? handleReloadPage : agent.reconnect}
                  className="min-h-9 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-brand-border-strong bg-[#faf9f6] text-[0.8125rem] font-semibold text-brand-green hover:border-brand-green transition-colors"
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  <span>{isAuthExpired ? 'Reload page' : 'Reconnect'}</span>
                </button>
                {isAuthExpired && (
                  <IapSignOutLink testId="auth-expired-signout-link" variant="banner" />
                )}
              </div>
            </div>
          ) : agent.phase === 'paused' ? (
            <div
              data-testid="concierge-paused-state"
              role={pausedNotice.isReloadPrompt ? 'alert' : 'status'}
              className="h-full flex flex-col justify-center items-start max-w-md py-6"
            >
              <div className="inline-flex items-center gap-1.5 text-[0.75rem] font-semibold text-brand-gold-text mb-2">
                {pausedNotice.isReloadPrompt ? (
                  <RefreshCw size={15} aria-hidden="true" />
                ) : (
                  <PauseCircle size={15} aria-hidden="true" />
                )}
                <span>{pausedNotice.isReloadPrompt ? 'Update available' : 'Session paused'}</span>
              </div>
              <p className="text-[0.9375rem] text-brand-text leading-relaxed">
                {pausedNotice.text}
              </p>
              {pausedNotice.isReloadPrompt && (
                <div className="mt-4">
                  <button
                    type="button"
                    onClick={handleReloadPage}
                    className="min-h-9 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-brand-border-strong bg-[#faf9f6] text-[0.8125rem] font-semibold text-brand-green hover:border-brand-green transition-colors"
                  >
                    <RefreshCw size={14} aria-hidden="true" />
                    <span>Reload page</span>
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="h-full flex flex-col justify-center items-start max-w-lg py-6">
              <WelcomeHeadingTag className="text-[1.375rem] font-bold tracking-[-0.02em] text-brand-text leading-tight">
                How can I help today, {firstName}?
              </WelcomeHeadingTag>
              <p className="text-[0.875rem] text-brand-muted leading-relaxed mt-1.5">
                {agent.pushToTalk ? (
                  spacebarEnabled ? (
                    <>
                      Hold or select{' '}
                      <strong className="font-semibold text-brand-text">Hold to talk</strong>, or
                      hold the Spacebar, to speak. You can also choose a question below.
                    </>
                  ) : (
                    <>
                      Hold or select{' '}
                      <strong className="font-semibold text-brand-text">Hold to talk</strong> above
                      to speak, or choose a question below.
                    </>
                  )
                ) : (
                  <>
                    Select{' '}
                    <strong className="font-semibold text-brand-text">Talk to concierge</strong>{' '}
                    above to start hands-free listening, or choose a question below.
                  </>
                )}
              </p>

              <div className="mt-5 w-full space-y-2">
                {starterPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => agent.submitText(prompt)}
                    className="min-h-10 w-full text-left px-3.5 py-2.5 rounded-xl border border-brand-border-strong bg-[#faf9f6] text-[0.84375rem] text-brand-text hover:bg-white hover:border-brand-green transition-colors"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )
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

                {turn.searchSuggestions && (
                  <div className="w-full max-w-[92%]">
                    <SearchSuggestionsBlock
                      suggestions={turn.searchSuggestions}
                      turnText={turn.text}
                    />
                  </div>
                )}
              </div>
            ))}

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

            {isMicBlockedOnly ? (
              <div
                data-testid="concierge-mic-blocked-banner"
                role="status"
                className="p-3 rounded-xl border border-brand-divider bg-[#faf9f6] text-[0.8125rem] text-brand-text flex items-center gap-2.5"
              >
                <MicOff size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />
                <span>
                  Microphone access is off. Allow microphone access in your browser to speak, or type your question below.
                </span>
              </div>
            ) : agent.phase === 'paused' ? (
              <div
                data-testid="concierge-paused-banner"
                role={pausedNotice.isReloadPrompt ? 'alert' : 'status'}
                className="p-3 rounded-xl border border-brand-divider bg-[#faf9f6] text-[0.8125rem] text-brand-text flex items-center justify-between gap-3"
              >
                <div className="flex items-center gap-2.5">
                  {pausedNotice.isReloadPrompt ? (
                    <RefreshCw size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />
                  ) : (
                    <PauseCircle size={15} aria-hidden="true" className="text-brand-gold-text shrink-0" />
                  )}
                  <span>{pausedNotice.text}</span>
                </div>
                {pausedNotice.isReloadPrompt && (
                  <button
                    type="button"
                    onClick={handleReloadPage}
                    className="min-h-8 px-2 font-semibold text-brand-green hover:underline shrink-0"
                  >
                    Reload page
                  </button>
                )}
              </div>
            ) : (
              agent.phase === 'error' && (
                <div
                  data-testid="concierge-error-banner"
                  role="alert"
                  className="p-3 rounded-xl border border-brand-divider bg-[#faf9f6] text-[0.8125rem] text-brand-text flex items-center justify-between gap-3"
                >
                  <span>
                    {isAuthExpired
                      ? 'Your sign-in session has expired. Reload the page to continue.'
                      : "We couldn't reach the concierge. Select Reconnect to continue."}
                  </span>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={isAuthExpired ? handleReloadPage : agent.reconnect}
                      className="min-h-8 px-2 font-semibold text-brand-green hover:underline"
                    >
                      {isAuthExpired ? 'Reload page' : 'Reconnect'}
                    </button>
                    {isAuthExpired && (
                      <IapSignOutLink testId="auth-expired-signout-link" variant="inline" />
                    )}
                  </div>
                </div>
              )
            )}

            <div ref={endSentinelRef} aria-hidden="true" />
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
          disabled={!draftText.trim()}
          className="min-h-10 px-3.5 py-2 rounded-lg bg-brand-green text-white text-[0.8125rem] font-semibold inline-flex items-center gap-1.5 disabled:opacity-40 transition-opacity"
        >
          <Send size={14} aria-hidden="true" />
          <span>Send</span>
        </button>
      </form>
    </section>
  )
}
