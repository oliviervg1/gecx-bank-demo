// Deterministic formatter for assistant chat messages: explicit paragraphs, explicit bullet
// or numbered lists, inline **bold** spans, and exact-boundary known-venue highlighting.

import { REWARDS_CATALOG } from '../data/rewardsCatalog'

export interface FormattedListItem {
  lead?: string
  body: string
}

export interface InlineTextSegment {
  text: string
  bold?: boolean
}

export type AssistantMessageBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; items: FormattedListItem[] }

const BULLET_LINE_RE = /^(?:[-•*]|(?:\d+[.)]))\s+(.*)$/
const BOLD_LEAD_RE =
  /^\*\*([^\s*\n](?:[^*\n]{0,58}[^\s*\n])?)\*\*(?:(?:(?::|,)\s+|\s+[—–-]\s+)(.+)|\s+for\s+(.+)|\s+(\(.+))?$/
const STOP_LEAD_RE = /^(Stop\s+\d+(?:\s*\([^)]{1,24}\))?)\s*:\s*(.+)$/
const PLAIN_COLON_LEAD_RE = /^([^.:;!?,\n]{2,48}):\s+(.+)$/
const WORD_CHAR_RE = /[\p{L}\p{N}]/u

const SINGLE_TITLE_WORD_RE = /^[A-Z][a-z]+$/

interface VenueMatcher {
  regex: RegExp
  exactCaseNames: Map<string, string>
}

function buildVenueMatcher(names: readonly string[]): VenueMatcher | null {
  const unique = new Map<string, string>()
  const exactCaseNames = new Map<string, string>()
  for (const raw of names) {
    const trimmed = raw.trim()
    if (!trimmed) continue
    const lower = trimmed.toLowerCase()
    if (!unique.has(lower)) {
      unique.set(lower, trimmed)
    }
    // Single ordinary TitleCase words (e.g. "Root", "Village") keep exact casing so lowercase
    // prose words like "root cause" or "local village" are never highlighted falsely.
    if (SINGLE_TITLE_WORD_RE.test(trimmed)) {
      exactCaseNames.set(lower, trimmed)
    }
  }
  const sorted = Array.from(unique.values()).sort((a, b) => b.length - a.length)
  if (sorted.length === 0) return null
  const escaped = sorted.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  return {
    regex: new RegExp(escaped.join('|'), 'gi'),
    exactCaseNames,
  }
}

const DEFAULT_VENUE_MATCHER: VenueMatcher | null = buildVenueMatcher(
  REWARDS_CATALOG.merchants.map((m) => m.name),
)

interface BoldSpan {
  start: number
  end: number
  contentStart: number
  contentEnd: number
}

function findInlineBoldSpans(text: string): BoldSpan[] {
  if (!text || !text.includes('**')) return []
  const spans: BoldSpan[] = []
  let cursor = 0

  while (cursor < text.length) {
    const openIdx = text.indexOf('**', cursor)
    if (openIdx === -1) break
    const contentStart = openIdx + 2
    const firstChar = text.charAt(contentStart)
    if (!firstChar || firstChar === '*' || firstChar === '\n' || /\s/.test(firstChar)) {
      cursor = contentStart
      continue
    }
    const closeIdx = text.indexOf('**', contentStart)
    if (closeIdx === -1) break
    const lastChar = text.charAt(closeIdx - 1)
    const slice = text.slice(contentStart, closeIdx)
    if (closeIdx > contentStart && !/\s/.test(lastChar) && lastChar !== '*' && !slice.includes('\n')) {
      spans.push({ start: openIdx, end: closeIdx + 2, contentStart, contentEnd: closeIdx })
      cursor = closeIdx + 2
    } else {
      cursor = contentStart
    }
  }
  return spans
}

function highlightVenuesInPlainSpan(
  text: string,
  matcher: VenueMatcher | null,
  out: InlineTextSegment[],
): void {
  if (!text) return
  if (!matcher) {
    out.push({ text })
    return
  }
  const { regex, exactCaseNames } = matcher
  regex.lastIndex = 0
  let cursor = 0
  let match: RegExpExecArray | null
  while ((match = regex.exec(text)) !== null) {
    const start = match.index
    const matched = match[0]
    const end = start + matched.length
    const prevChar = start > 0 ? text.charAt(start - 1) : ''
    const nextChar = end < text.length ? text.charAt(end) : ''
    if (WORD_CHAR_RE.test(prevChar) || WORD_CHAR_RE.test(nextChar)) {
      continue
    }
    const requiredExact = exactCaseNames.get(matched.toLowerCase())
    if (requiredExact !== undefined && matched !== requiredExact) {
      continue
    }
    if (start > cursor) {
      out.push({ text: text.slice(cursor, start) })
    }
    out.push({ text: matched, bold: true })
    cursor = end
  }
  if (cursor < text.length) {
    out.push({ text: text.slice(cursor) })
  }
}

export function stripInlineBoldMarkers(text: string): string {
  const spans = findInlineBoldSpans(text)
  if (spans.length === 0) return text
  let out = ''
  let cursor = 0
  for (const span of spans) {
    out += text.slice(cursor, span.start)
    out += text.slice(span.contentStart, span.contentEnd)
    cursor = span.end
  }
  return out + text.slice(cursor)
}

export function parseInlineTextSegments(
  text: string,
  knownVenueNames?: readonly string[],
): InlineTextSegment[] {
  if (!text) return []
  const venueMatcher = knownVenueNames
    ? buildVenueMatcher(knownVenueNames)
    : DEFAULT_VENUE_MATCHER
  const spans = findInlineBoldSpans(text)
  const segments: InlineTextSegment[] = []
  let cursor = 0

  for (const span of spans) {
    if (span.start > cursor) {
      highlightVenuesInPlainSpan(text.slice(cursor, span.start), venueMatcher, segments)
    }
    segments.push({ text: text.slice(span.contentStart, span.contentEnd), bold: true })
    cursor = span.end
  }
  if (cursor < text.length) {
    highlightVenuesInPlainSpan(text.slice(cursor), venueMatcher, segments)
  }
  return segments
}

function parseBulletItem(rawBody: string): FormattedListItem {
  const body = rawBody.trim()
  const boldMatch = BOLD_LEAD_RE.exec(body)
  if (boldMatch) {
    const lead = boldMatch[1]!.trim()
    if (boldMatch[2]) return { lead, body: boldMatch[2].trim() }
    if (boldMatch[3]) return { lead, body: `for ${boldMatch[3].trim()}` }
    if (boldMatch[4]) return { lead, body: boldMatch[4].trim() }
    return { lead, body: '' }
  }

  const stopMatch = STOP_LEAD_RE.exec(body)
  if (stopMatch) {
    const prefix = stopMatch[1]!.trim()
    const rest = stripInlineBoldMarkers(stopMatch[2]!.trim())
    const parenIdx = rest.indexOf(' (')
    if (parenIdx > 0 && parenIdx <= 64) {
      return {
        lead: `${prefix}: ${rest.slice(0, parenIdx).trim()}`,
        body: rest.slice(parenIdx + 1).trim(),
      }
    }
    return { lead: prefix, body: stopMatch[2]!.trim() }
  }

  const colonMatch = PLAIN_COLON_LEAD_RE.exec(body)
  if (colonMatch && !colonMatch[1]!.includes('**')) {
    return { lead: colonMatch[1]!.trim(), body: colonMatch[2]!.trim() }
  }

  return { body }
}

export function parseAssistantMessageBlocks(rawText: string): AssistantMessageBlock[] {
  const text = rawText.replace(/\r\n?/g, '\n').trim()
  if (!text) return []

  const blocks: AssistantMessageBlock[] = []
  const paragraphLines: string[] = []
  let listItems: FormattedListItem[] = []

  const flushParagraph = () => {
    if (paragraphLines.length === 0) return
    blocks.push({ kind: 'paragraph', text: paragraphLines.join(' ').trim() })
    paragraphLines.length = 0
  }
  const flushList = () => {
    if (listItems.length === 0) return
    blocks.push({ kind: 'list', items: listItems })
    listItems = []
  }

  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim()
    if (!line) {
      flushParagraph()
      flushList()
      continue
    }
    const bulletMatch = BULLET_LINE_RE.exec(line)
    if (bulletMatch) {
      flushParagraph()
      listItems.push(parseBulletItem(bulletMatch[1]!))
    } else {
      flushList()
      paragraphLines.push(line)
    }
  }
  flushParagraph()
  flushList()
  return blocks
}
