import { useMemo } from 'react'
import { ExternalLink } from 'lucide-react'
import type { ServerSearchSuggestionsMsg } from '../agent/protocol'
import type { CustomerSnapshot } from '../data/fixture'
import {
  parseAssistantMessageBlocks,
  parseInlineTextSegments,
} from './messageFormatting'

export function buildStarterPrompts(fixture: CustomerSnapshot): string[] {
  const { mortgage, savings } = fixture.accounts
  if (!mortgage) {
    return [
      'Give me a quick look at my spending this month.',
      'How much could I borrow for my first home?',
      `When will I reach my ${savings.goal_name} target?`,
      'What local rewards are available?',
      'Help me plan a local high street walking itinerary.',
    ]
  }

  const anomSub = fixture.transactions.find(
    (t) => t.month_offset === 0 && t.is_anomaly && t.category === 'subscriptions',
  )
  const extraWholePounds = anomSub
    ? Math.max(10, Math.round(anomSub.amount_pence / 100))
    : 45
  const remainingAllowance = Math.max(
    0,
    mortgage.annual_overpayment_allowance_pence - mortgage.overpaid_this_year_pence,
  )
  const mortgageOverpayPrompt =
    remainingAllowance < 500_000
      ? 'What happens if I overpay my mortgage by £400 a month?'
      : 'What would overpaying my mortgage by £200 a month save me?'

  return [
    'Give me a quick look at my spending this month.',
    `Show me what putting £${extraWholePounds} a month extra into savings does.`,
    mortgageOverpayPrompt,
    'What local rewards are available?',
    'Help me plan a local high street walking itinerary.',
  ]
}

function isSafeHttpUrl(raw: unknown): raw is string {
  if (typeof raw !== 'string') return false
  try {
    const parsed = new URL(raw)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:'
  } catch {
    return false
  }
}

export function buildSandboxedSuggestionDoc(htmlSnippet: string): string {
  return [
    '<!doctype html>',
    '<html lang="en-GB"><head><meta charset="utf-8">',
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data: https:; form-action \'none\';">',
    '<base target="_blank">',
    '<style>html,body{margin:0;padding:4px 6px;font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.35;background:#ffffff;color:#141413;}</style>',
    '</head><body>',
    htmlSnippet,
    '</body></html>',
  ].join('')
}

const GENERIC_DOMAIN_PARTS = new Set([
  'com',
  'co',
  'uk',
  'org',
  'net',
  'gov',
  'help',
  'support',
  'www',
  'app',
])

const VIDEO_HOSTS = new Set(['youtube.com', 'm.youtube.com', 'youtu.be'])

export function selectTopCitations(
  citations: Array<Record<string, unknown>>,
  turnText: string,
): Array<{ href: string; label: string }> {
  const turnWords = new Set(turnText.toLowerCase().match(/[a-z0-9]{3,}/g) ?? [])
  const candidates: Array<{
    href: string
    label: string
    domain: string
    rank: number
    idx: number
  }> = []

  citations.forEach((cit, idx) => {
    const rawHref = cit.uri ?? cit.url
    if (!isSafeHttpUrl(rawHref)) return
    const parsed = new URL(rawHref)
    const domain = parsed.hostname.toLowerCase().replace(/^www\./, '')
    const domainTokens = domain
      .split('.')
      .filter((part) => part.length >= 3 && !GENERIC_DOMAIN_PARTS.has(part))
    const matchesVendor = domainTokens.some((tok) => turnWords.has(tok))
    const isVideo = VIDEO_HOSTS.has(domain)
    const rank = matchesVendor ? 0 : isVideo ? 2 : 1
    candidates.push({
      href: rawHref,
      label: String(cit.title || domain),
      domain,
      rank,
      idx,
    })
  })

  candidates.sort((a, b) => (a.rank !== b.rank ? a.rank - b.rank : a.idx - b.idx))

  const seenDomains = new Set<string>()
  const picked: Array<{ href: string; label: string }> = []
  for (const cand of candidates) {
    if (seenDomains.has(cand.domain)) continue
    seenDomains.add(cand.domain)
    picked.push({ href: cand.href, label: cand.label })
    if (picked.length >= 3) break
  }
  return picked
}

export function SearchSuggestionsBlock({
  suggestions,
  turnText,
}: {
  suggestions: ServerSearchSuggestionsMsg
  turnText: string
}) {
  const safeCitations = useMemo(
    () => selectTopCitations(suggestions.citations, turnText),
    [suggestions.citations, turnText],
  )
  const fallbackQueries =
    suggestions.htmls.length === 0 ? suggestions.webSearchQueries : []
  const hasVisibleContent =
    suggestions.htmls.length > 0 || fallbackQueries.length > 0 || safeCitations.length > 0

  if (!hasVisibleContent) return null

  return (
    <div className="mt-2.5 space-y-1.5" data-testid="search-suggestions-block">
      <div className="text-[0.6875rem] font-medium text-brand-muted">
        Web search results (external merchant pages — not verified by Cloudbank)
      </div>

      {suggestions.htmls.map((html, idx) => (
        <iframe
          key={`gss-html-${idx}`}
          title={`Google Search web result suggestion ${idx + 1}`}
          sandbox="allow-popups allow-popups-to-escape-sandbox"
          referrerPolicy="no-referrer"
          srcDoc={buildSandboxedSuggestionDoc(html)}
          className="w-full min-h-10 rounded-lg border border-brand-divider bg-white"
        />
      ))}

      {(fallbackQueries.length > 0 || safeCitations.length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {fallbackQueries.map((query) => (
            <a
              key={`q-${query}`}
              href={`https://www.google.com/search?q=${encodeURIComponent(query)}`}
              target="_blank"
              rel="noopener noreferrer"
              className="min-h-8 inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-brand-border-strong bg-[#faf9f6] text-[0.75rem] font-medium text-brand-text hover:border-brand-green transition-colors"
            >
              <span>{query}</span>
              <ExternalLink size={11} aria-hidden="true" className="text-brand-muted" />
            </a>
          ))}

          {safeCitations.map((cit, idx) => (
            <a
              key={`cit-${idx}-${cit.href}`}
              href={cit.href}
              target="_blank"
              rel="noopener noreferrer"
              className="min-h-8 inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-green hover:underline"
            >
              <span className="truncate max-w-[13.75rem]">{cit.label}</span>
              <ExternalLink size={11} aria-hidden="true" />
            </a>
          ))}
        </div>
      )}
    </div>
  )
}

function renderInlineFormattedText(text: string, keyPrefix: string) {
  const segments = parseInlineTextSegments(text)
  if (segments.length === 1 && !segments[0]!.bold) {
    return segments[0]!.text
  }
  return segments.map((seg, idx) =>
    seg.bold ? (
      <strong key={`${keyPrefix}-b-${idx}`} className="font-semibold text-brand-text">
        {seg.text}
      </strong>
    ) : (
      <span key={`${keyPrefix}-t-${idx}`}>{seg.text}</span>
    ),
  )
}

export function FormattedAssistantMessage({ text }: { text: string }) {
  const blocks = useMemo(() => parseAssistantMessageBlocks(text), [text])
  if (blocks.length === 0) return null

  return (
    <div className="space-y-2.5" data-testid="assistant-formatted-content">
      {blocks.map((block, blockIdx) =>
        block.kind === 'paragraph' ? (
          <p key={`p-${blockIdx}`} className="m-0">
            {renderInlineFormattedText(block.text, `p-${blockIdx}`)}
          </p>
        ) : (
          <ul key={`ul-${blockIdx}`} className="m-0 p-0 list-none space-y-2">
            {block.items.map((item, itemIdx) => (
              <li key={`li-${blockIdx}-${itemIdx}`} className="flex items-start gap-2.5">
                <span
                  aria-hidden="true"
                  className="w-1.5 h-1.5 rounded-full bg-brand-green mt-[0.55rem] shrink-0"
                />
                <span className="min-w-0">
                  {item.lead ? (
                    <>
                      <strong className="font-semibold text-brand-text">{item.lead}</strong>
                      {item.body ? (
                        <>
                          {item.body.startsWith('(') ? ' ' : ' · '}
                          {renderInlineFormattedText(item.body, `li-${blockIdx}-${itemIdx}`)}
                        </>
                      ) : null}
                    </>
                  ) : (
                    renderInlineFormattedText(item.body, `li-${blockIdx}-${itemIdx}`)
                  )}
                </span>
              </li>
            ))}
          </ul>
        ),
      )}
    </div>
  )
}
