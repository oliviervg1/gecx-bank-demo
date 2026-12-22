// Formats assistant chat messages into scannable paragraphs and bullet lists
// for both explicit multi-line responses and single-paragraph voice transcripts.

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

const MAX_LEAD_CHARS = 60
const LEAD_SCAN_WINDOW = MAX_LEAD_CHARS + 72
const OFFER_LOOKAHEAD_CHARS = 64

const BULLET_LINE_RE = /^(?:[-•*]|(?:\d+[.)]))\s+(.*)$/
const STOP_SPLIT_RE = /(?=\bStop\s+\d+(?:\s*\([^)]{1,24}\))?\s*:)/
const STOP_FIRST_RE = /(?:-\s+)?\bStop\s+1(?:\s*\([^)]{1,24}\))?\s*:/
const STOP_ONE_TEST_RE = /\bStop\s+1(?:\s*\([^)]{1,24}\))?\s*:/
const STOP_TWO_TEST_RE = /\bStop\s+2(?:\s*\([^)]{1,24}\))?\s*:/
const STOP_PREFIX_RE = /^(Stop\s+\d+(?:\s*\([^)]{1,24}\))?)\s*:\s*(.+)$/
const STOP_PAREN_VENUE_RE = /^([^(:,]{2,64}?)\s*(\(.+)$/
const MARKDOWN_BOLD_LEAD_RE =
  /^\*\*([^\s*\n](?:[^*\n]{0,58}[^\s*\n])?)\*\*(?:(?:(?::|,)\s+|\s+[—–-]\s+)(.+)|\s+for\s+(.+)|\s+(\(.+))?$/
const PAREN_COLON_PREFIX_RE = /^\([^()]{1,30}\):\s+/
const DAY_PART_PREFIX_RE =
  /^(?:(?:in\s+the|for|then)\s+)?(morning|late\s+morning|lunch|afternoon|dinner|evening)\s+at\s+(.+)$/i
const NON_TERMINAL_ABBREV_RE = /\b(?:St|Mr|Mrs|Ms|Dr|No|Rd|Ave|Sq|e\.g|i\.e)$/i
const SPACED_DASH_RE = /\s+[—–-]\s+/g
const OFFER_CONNECTOR_RE = /\s+(for|with|offers|offering|has)\s+/gi
const GROUPED_VENUE_SEP_RE = /(?:,\s+and\s+|\s+and\s+|,\s+)/gi
const OFFER_BODY_START_RE =
  /^(?:a\s+free\b|free\b|\d+(?:\.\d+)?%\s+(?:off|cashback|discount)\b|£\d+(?:\.\d{2})?\s+(?:off|cashback|discount|back)\b|2-for-1\b|two-for-one\b|2\s+for\s+1\b|buy\s+one\b|complimentary\b|half[- ]price\b|\d+\s+for\s+\d+|(?:five|ten|fifteen|twenty)\s+(?:percent|pounds?)\s+(?:off|cashback)\b)/i
const HOURS_OR_OFFER_START_RE =
  /^(?:open\b|typical\b|closed\b|a\s+free\b|free\b|\d+(?:\.\d+)?%\s+(?:off|cashback|discount)\b|£\d+(?:\.\d{2})?\s+(?:off|cashback|discount|back)\b|2-for-1\b|two-for-one\b|2\s+for\s+1\b|buy\s+one\b|complimentary\b|half[- ]price\b)/i
const UPPERCASE_START_RE = /^\p{Lu}/u
const SHORT_VENUE_NUMBER_RE = /^\d{1,3}[a-z]?$/i
const NUMBER_PREFIX_TOKEN_RE = /^(?:no\.?|number|#)$/i
const DISQUALIFYING_LEAD_NUMBER_RE =
  /[£$%]|\b\d+(?::\d|am\b|pm\b|-minute\b|\s+minutes?\b)|\b\d{4,}\b/i
const DISQUALIFYING_LEAD_PUNCT_RE = /[,;:!?]/
const TRAILING_PARENS_RE = /\s*\(([^()]{1,30})\)$/

const LEAD_CONNECTOR_WORDS = new Set([
  'a',
  'an',
  'and',
  'at',
  'by',
  'de',
  'del',
  'du',
  'in',
  'la',
  'le',
  'near',
  'of',
  'on',
  'or',
  'the',
  'to',
  '&',
])

const NON_LEAD_STARTERS = new Set([
  'ask',
  'call',
  'check',
  'choose',
  'click',
  'consider',
  'good',
  'great',
  'here',
  'ideal',
  'if',
  'it',
  'keep',
  'look',
  'move',
  'open',
  'pay',
  'perfect',
  'pick',
  'put',
  'review',
  'save',
  'see',
  'select',
  'set',
  'show',
  'speak',
  'start',
  'switch',
  'tap',
  'tell',
  'that',
  'there',
  'these',
  'this',
  'try',
  'use',
  'visit',
  'we',
  'when',
  'with',
  'you',
  'your',
])

interface InlineBoldSpan {
  start: number
  end: number
  contentStart: number
  contentEnd: number
}

interface VenueBoundaryMatch {
  matchIdx: number
  lead: string
  bodyStart: number
  kind: 'colon' | 'dash' | 'comma' | 'connector'
  bodyStartsWithOffer: boolean
}

function findInlineBoldSpans(text: string): InlineBoldSpan[] {
  if (!text || !text.includes('**')) return []

  const spans: InlineBoldSpan[] = []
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

    const contentEnd = closeIdx
    const lastChar = text.charAt(contentEnd - 1)
    let hasNewline = false
    for (let i = contentStart; i < contentEnd; i++) {
      if (text.charAt(i) === '\n') {
        hasNewline = true
        break
      }
    }
    if (contentEnd <= contentStart || hasNewline || /\s/.test(lastChar)) {
      cursor = closeIdx
      continue
    }

    spans.push({ start: openIdx, end: closeIdx + 2, contentStart, contentEnd })
    cursor = closeIdx + 2
  }

  return spans
}

function isInsideBoldSpan(offset: number, spans: readonly InlineBoldSpan[]): boolean {
  for (const span of spans) {
    if (offset > span.start && offset < span.end) return true
    if (span.start >= offset) break
  }
  return false
}

export function parseInlineTextSegments(text: string): InlineTextSegment[] {
  if (!text) return []
  const spans = findInlineBoldSpans(text)
  if (spans.length === 0) {
    return [{ text }]
  }

  const segments: InlineTextSegment[] = []
  let plainStart = 0

  for (const span of spans) {
    if (span.start > plainStart) {
      segments.push({ text: text.slice(plainStart, span.start) })
    }
    segments.push({ text: text.slice(span.contentStart, span.contentEnd), bold: true })
    plainStart = span.end
  }

  if (plainStart < text.length) {
    segments.push({ text: text.slice(plainStart) })
  }

  return segments.length > 0 ? segments : [{ text }]
}

export function stripInlineBoldMarkers(text: string): string {
  if (!text || !text.includes('**')) return text
  return parseInlineTextSegments(text)
    .map((seg) => seg.text)
    .join('')
}

function capitalizeFirst(value: string): string {
  if (!value) return value
  return value.charAt(0).toUpperCase() + value.slice(1)
}

function areProperNounTokens(raw: string, allowStarterWord: boolean = false): boolean {
  const tokens = raw.trim().split(/\s+/).filter(Boolean)
  if (tokens.length === 0 || tokens.length > 8) return false

  const first = tokens[0]!
  const firstLower = first.toLowerCase()
  if (!UPPERCASE_START_RE.test(first)) return false
  if (!allowStarterWord && NON_LEAD_STARTERS.has(firstLower)) return false

  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i]!
    if (UPPERCASE_START_RE.test(token)) continue
    if (i > 0 && LEAD_CONNECTOR_WORDS.has(token.toLowerCase())) continue
    if (
      i > 0 &&
      SHORT_VENUE_NUMBER_RE.test(token) &&
      (NUMBER_PREFIX_TOKEN_RE.test(tokens[i - 1]!) || UPPERCASE_START_RE.test(tokens[i - 1]!))
    ) {
      continue
    }
    return false
  }

  return true
}

function isProperNounLead(raw: string): boolean {
  const trimmed = raw.trim()
  if (trimmed.length < 2 || trimmed.length > MAX_LEAD_CHARS) return false
  if (trimmed.includes('http://') || trimmed.includes('https://')) return false
  if (DISQUALIFYING_LEAD_NUMBER_RE.test(trimmed)) return false
  if (DISQUALIFYING_LEAD_PUNCT_RE.test(trimmed)) return false

  const parenMatch = TRAILING_PARENS_RE.exec(trimmed)
  if (parenMatch) {
    const base = trimmed.slice(0, parenMatch.index).trim()
    const inner = parenMatch[1]!.trim()
    if (!base || !inner) return false
    return areProperNounTokens(base) && areProperNounTokens(inner, true)
  }

  return areProperNounTokens(trimmed)
}

function isColonLeadCandidate(candidate: string): boolean {
  const trimmed = candidate.trim()
  return (
    trimmed.length >= 2 &&
    trimmed.length <= MAX_LEAD_CHARS &&
    !trimmed.includes('http://') &&
    !trimmed.includes('https://') &&
    !/\d$/.test(trimmed)
  )
}

function readVisibleLookahead(source: string, bodyStartAbs: number): string {
  const raw = source
    .slice(bodyStartAbs, bodyStartAbs + OFFER_LOOKAHEAD_CHARS)
    .trimStart()
  return stripInlineBoldMarkers(raw).trimStart()
}

function findVenueSplitBoundary(
  source: string,
  startOffset: number = 0,
): VenueBoundaryMatch | null {
  const remainingLen = source.length - startOffset
  if (remainingLen < 4) return null

  // Bounded O(1) prefix scan regardless of total message length.
  const leadWindow = source.slice(startOffset, startOffset + LEAD_SCAN_WINDOW)
  const boldSpans = findInlineBoldSpans(leadWindow)
  const maxRawSepIdx = MAX_LEAD_CHARS + 8

  let best: VenueBoundaryMatch | null = null
  const consider = (candidate: VenueBoundaryMatch) => {
    if (!best || candidate.matchIdx < best.matchIdx) {
      best = candidate
    }
  }

  // 1. Colon separator: "Venue Name (Neighbourhood): details..." (skipping colons inside **...**)
  let colonSearchFrom = 0
  while (colonSearchFrom <= maxRawSepIdx) {
    const colonIdx = leadWindow.indexOf(': ', colonSearchFrom)
    if (colonIdx === -1 || colonIdx > maxRawSepIdx) break
    colonSearchFrom = colonIdx + 2
    if (colonIdx <= 1 || isInsideBoldSpan(colonIdx, boldSpans)) continue
    const candidate = stripInlineBoldMarkers(leadWindow.slice(0, colonIdx).trim())
    const bodyStart = colonIdx + 2
    if (bodyStart >= remainingLen || !isColonLeadCandidate(candidate)) continue
    const lookahead = readVisibleLookahead(source, startOffset + bodyStart)
    if (lookahead) {
      consider({
        matchIdx: colonIdx,
        lead: candidate,
        bodyStart,
        kind: 'colon',
        bodyStartsWithOffer: HOURS_OR_OFFER_START_RE.test(lookahead),
      })
      break
    }
  }

  // 2. Spaced dash separator: "Venue Name — details..." or "Venue Name - details..."
  SPACED_DASH_RE.lastIndex = 0
  let dashMatch: RegExpExecArray | null
  while ((dashMatch = SPACED_DASH_RE.exec(leadWindow)) !== null) {
    if (dashMatch.index > maxRawSepIdx) break
    if (dashMatch.index <= 1 || isInsideBoldSpan(dashMatch.index, boldSpans)) continue
    const candidate = stripInlineBoldMarkers(leadWindow.slice(0, dashMatch.index).trim())
    const bodyStart = dashMatch.index + dashMatch[0].length
    if (bodyStart >= remainingLen || !isProperNounLead(candidate)) continue
    const lookahead = readVisibleLookahead(source, startOffset + bodyStart)
    if (lookahead) {
      consider({
        matchIdx: dashMatch.index,
        lead: candidate,
        bodyStart,
        kind: 'dash',
        bodyStartsWithOffer: HOURS_OR_OFFER_START_RE.test(lookahead),
      })
      break
    }
  }

  // 3. Comma separator: "Evelyn's Cafe Bar, open ten till ten, for 15% off..."
  let commaSearchFrom = 0
  while (commaSearchFrom <= maxRawSepIdx) {
    const commaIdx = leadWindow.indexOf(', ', commaSearchFrom)
    if (commaIdx === -1 || commaIdx > maxRawSepIdx) break
    commaSearchFrom = commaIdx + 2
    if (commaIdx <= 2 || isInsideBoldSpan(commaIdx, boldSpans)) continue
    const candidate = stripInlineBoldMarkers(leadWindow.slice(0, commaIdx).trim())
    const bodyStart = commaIdx + 2
    if (bodyStart >= remainingLen || !isProperNounLead(candidate)) continue
    const lookahead = readVisibleLookahead(source, startOffset + bodyStart)
    if (lookahead) {
      consider({
        matchIdx: commaIdx,
        lead: candidate,
        bodyStart,
        kind: 'comma',
        bodyStartsWithOffer: HOURS_OR_OFFER_START_RE.test(lookahead),
      })
      break
    }
  }

  // 4. Offer-backed connector: "Foundation Coffee House for 12% cashback..."
  OFFER_CONNECTOR_RE.lastIndex = 0
  let connMatch: RegExpExecArray | null
  while ((connMatch = OFFER_CONNECTOR_RE.exec(leadWindow)) !== null) {
    if (connMatch.index > maxRawSepIdx) break
    if (connMatch.index <= 1 || isInsideBoldSpan(connMatch.index, boldSpans)) continue
    const candidate = stripInlineBoldMarkers(leadWindow.slice(0, connMatch.index).trim())
    const bodyStart = connMatch.index + connMatch[0].length
    if (bodyStart >= remainingLen || !isProperNounLead(candidate)) continue

    const lookahead = readVisibleLookahead(source, startOffset + bodyStart)
    if (!lookahead || !OFFER_BODY_START_RE.test(lookahead)) continue

    consider({
      matchIdx: connMatch.index,
      lead: candidate,
      bodyStart,
      kind: 'connector',
      bodyStartsWithOffer: true,
    })
    break
  }

  return best
}

function splitVenueLead(trimmed: string): FormattedListItem {
  const match = findVenueSplitBoundary(trimmed, 0)
  if (!match) return { body: trimmed }
  const body = trimmed.slice(match.bodyStart).trim()
  if (!body) return { body: trimmed }
  return { lead: match.lead, body }
}

function splitGroupedDayPartVenues(rawRest: string): string[] {
  const trimmed = rawRest.trim()
  if (!trimmed) return []

  let segmentStart = 0
  let currentSplit = findVenueSplitBoundary(trimmed, segmentStart)
  if (!currentSplit) return [trimmed]

  const parts: string[] = []
  GROUPED_VENUE_SEP_RE.lastIndex = segmentStart + currentSplit.bodyStart

  let sepMatch: RegExpExecArray | null
  while ((sepMatch = GROUPED_VENUE_SEP_RE.exec(trimmed)) !== null) {
    const sepIdx = sepMatch.index
    let nextNonWs = sepIdx + sepMatch[0].length
    while (nextNonWs < trimmed.length && /\s/.test(trimmed.charAt(nextNonWs))) {
      nextNonWs += 1
    }
    if (nextNonWs >= trimmed.length) break

    const afterSplit = findVenueSplitBoundary(trimmed, nextNonWs)
    const afterIsValidStop =
      afterSplit !== null &&
      ((afterSplit.kind === 'connector' && afterSplit.bodyStartsWithOffer) ||
        (afterSplit.kind === 'comma' && afterSplit.bodyStartsWithOffer))
    if (!afterIsValidStop) continue

    const segment = trimmed.slice(segmentStart, sepIdx).trim()
    if (segment) parts.push(segment)
    segmentStart = nextNonWs
    currentSplit = afterSplit
    GROUPED_VENUE_SEP_RE.lastIndex = Math.max(
      GROUPED_VENUE_SEP_RE.lastIndex,
      segmentStart + currentSplit.bodyStart,
    )
  }

  const tail = trimmed.slice(segmentStart).trim()
  if (tail) parts.push(tail)
  return parts
}

function expandItemLead(rawItem: string): FormattedListItem[] {
  const trimmed = rawItem.trim()
  if (!trimmed) return [{ body: '' }]

  // Pattern 0: Explicit Markdown bold lead with a real separator
  // ("**Evelyn's Cafe Bar**: 15% off...", "**Bundobust** — £5 off...", "**Siop Shop** (Free doughnut)",
  // or "**Foundation Coffee House** for 12% cashback..."). Signed amounts or ordinary prose like
  // "**Current account** -£50.00", "**Current account: £50** available", or "**Current account** for bills"
  // stay inline untouched.
  const mdMatch = MARKDOWN_BOLD_LEAD_RE.exec(trimmed)
  if (mdMatch) {
    const lead = mdMatch[1]!.trim()
    const sepBody = mdMatch[2]?.trim()
    const forBody = mdMatch[3]?.trim()
    const parenBody = mdMatch[4]?.trim()
    const isStandalone = sepBody === undefined && forBody === undefined && parenBody === undefined
    if (lead) {
      if (isStandalone) {
        return [{ lead, body: '' }]
      }
      if (sepBody) {
        return [{ lead, body: sepBody }]
      }
      if (forBody) {
        const visibleFor = stripInlineBoldMarkers(forBody.slice(0, OFFER_LOOKAHEAD_CHARS)).trimStart()
        if (OFFER_BODY_START_RE.test(visibleFor)) {
          return [{ lead, body: forBody }]
        }
      }
      if (parenBody && !PAREN_COLON_PREFIX_RE.test(parenBody)) {
        return [{ lead, body: parenBody }]
      }
    }
  }

  // Pattern 1: "Stop 1: No. 1 Harbourside (10% off...)", "Stop 1 (Morning): Foundation Coffee House (...)",
  // or "Stop 1: Siop Shop, 10% off..."
  const stopPrefixMatch = STOP_PREFIX_RE.exec(trimmed)
  if (stopPrefixMatch) {
    const prefix = stripInlineBoldMarkers(stopPrefixMatch[1]!.trim())
    const afterColon = stopPrefixMatch[2]!.trim()
    const afterSpans = findInlineBoldSpans(afterColon.slice(0, LEAD_SCAN_WINDOW))
    const parenVenueMatch = STOP_PAREN_VENUE_RE.exec(afterColon)
    if (parenVenueMatch) {
      const parenIdx = afterColon.indexOf('(')
      if (parenIdx === -1 || !isInsideBoldSpan(parenIdx, afterSpans)) {
        const venue = stripInlineBoldMarkers(parenVenueMatch[1]!.trim())
        const rest = parenVenueMatch[2]!.trim()
        if (venue && rest) {
          return [{ lead: `${prefix}: ${venue}`, body: rest }]
        }
      }
    }
    const venueSplit = splitVenueLead(afterColon)
    if (venueSplit.lead) {
      return [{ lead: `${prefix}: ${venueSplit.lead}`, body: venueSplit.body }]
    }
    if (isColonLeadCandidate(prefix)) {
      return [{ lead: prefix, body: afterColon }]
    }
  }

  // Pattern 2: Voice walking itinerary day-part clauses ("morning at Foundation Coffee House, open...",
  // "afternoon at Siop Shop for ... and Piccadilly Records for ...")
  const dayPartMatch = DAY_PART_PREFIX_RE.exec(trimmed)
  if (dayPartMatch) {
    const roleLabel = capitalizeFirst(dayPartMatch[1]!.replace(/\s+/g, ' ').toLowerCase())
    const venues = splitGroupedDayPartVenues(dayPartMatch[2]!)
    return venues.map((venueClause) => {
      const parsed = splitVenueLead(venueClause)
      if (parsed.lead) {
        return { lead: `${roleLabel}: ${parsed.lead}`, body: parsed.body }
      }
      return { lead: roleLabel, body: venueClause }
    })
  }

  // Pattern 3: Venue/entity lead via earliest valid ": ", spaced dash, ", ", or offer connector
  return [splitVenueLead(trimmed)]
}

function formatListItems(rawItems: string[]): FormattedListItem[] {
  const out: FormattedListItem[] = []
  for (const raw of rawItems) {
    out.push(...expandItemLead(raw))
  }
  return out.filter((item) => Boolean(item.lead || item.body))
}

function splitSentences(text: string): string[] {
  const out: string[] = []
  let start = 0
  const len = text.length
  for (let i = 0; i < len; i++) {
    const ch = text.charAt(i)
    if (ch !== '.' && ch !== '?' && ch !== '!') continue
    const next = text.charAt(i + 1)
    if (next && next !== ' ') continue
    // Do not split on common UK street/title/numbering abbreviations ("No. 1", "St. Nicholas", "Dr.")
    if (ch === '.' && NON_TERMINAL_ABBREV_RE.test(text.slice(Math.max(0, i - 6), i))) continue
    const sentence = text.slice(start, i + 1).trim()
    if (sentence) out.push(sentence)
    start = i + 1
  }
  const tail = text.slice(start).trim()
  if (tail) out.push(tail)
  return out
}

function splitFlattenedBulletTail(rawLastChunk: string): { item: string; trailing: string } {
  const sentences = splitSentences(rawLastChunk)
  if (sentences.length <= 1) {
    return { item: rawLastChunk.trim(), trailing: '' }
  }
  return {
    item: sentences[0]!.trim(),
    trailing: sentences.slice(1).join(' ').trim(),
  }
}

function formatSingleParagraphVoiceTranscript(paragraph: string): AssistantMessageBlock[] {
  // Case 1: Controller's bullet format flattened to one line ("Intro: - Item 1. - Item 2. Closing...")
  // Splits only on sentence/semicolon boundaries followed by "- " so times ("10:00-18:00"),
  // hyphenated words ("1-minute"), and money ("£8.40") remain untouched. Works for 1+ items.
  const flattenedBulletMatch = /^(.{12,180}?):\s+-\s+(.+)$/.exec(paragraph)
  if (flattenedBulletMatch) {
    const leadIn = `${flattenedBulletMatch[1]!.trim()}:`
    const rest = flattenedBulletMatch[2]!.trim()
    const rawChunks = rest
      .split(/(?<=[.;])\s+-\s+/)
      .map((chunk) => chunk.replace(/^-\s+/, '').trim())
      .filter(Boolean)
    if (rawChunks.length >= 1) {
      const { item: lastItem, trailing } = splitFlattenedBulletTail(
        rawChunks[rawChunks.length - 1]!,
      )
      const cleanedChunks = [...rawChunks.slice(0, -1), lastItem]
        .map((chunk) => chunk.replace(/;\s*$/, '').trim())
        .filter(Boolean)
      const items = formatListItems(cleanedChunks)
      if (items.length >= 1) {
        const blocks: AssistantMessageBlock[] = [
          { kind: 'paragraph', text: leadIn },
          { kind: 'list', items },
        ]
        if (trailing) {
          blocks.push(...groupLongProse(trailing))
        }
        return blocks
      }
    }
  }

  // Case 2: Inline "Stop 1: ... Stop 2: ..." or "Stop 1 (Morning): ... Stop 2 (Lunch): ..."
  // spoken itinerary (with or without stray "- " markers)
  if (STOP_ONE_TEST_RE.test(paragraph) && STOP_TWO_TEST_RE.test(paragraph)) {
    const firstStopIdx = paragraph.search(STOP_FIRST_RE)
    const leadIn = paragraph.slice(0, firstStopIdx).replace(/\s*-\s*$/, '').trim()
    const rest = paragraph.slice(firstStopIdx).replace(/^-\s+/, '').trim()
    const rawParts = rest
      .split(STOP_SPLIT_RE)
      .map((s) => s.replace(/^-\s+/, '').replace(/\s+-\s*$/, '').trim())
      .filter(Boolean)
    if (rawParts.length >= 2) {
      const blocks: AssistantMessageBlock[] = []
      if (leadIn) blocks.push({ kind: 'paragraph', text: leadIn })
      const { item: cleanLastStop, trailing } = splitFlattenedBulletTail(
        rawParts[rawParts.length - 1]!,
      )
      const cleanedStops = [...rawParts.slice(0, -1), cleanLastStop].map((item) =>
        item.replace(/[;.\s-]+$/, ''),
      )
      blocks.push({ kind: 'list', items: formatListItems(cleanedStops) })
      if (trailing) {
        blocks.push(...groupLongProse(trailing))
      }
      return blocks
    }
  }

  // Case 3: Flattened controller nearby reply without hyphens
  // ("Intro: Venue A (Area): details. Venue B (Area): details. Closing...")
  const sentences = splitSentences(paragraph)
  for (let sIdx = 0; sIdx < sentences.length; sIdx++) {
    const sentence = sentences[sIdx]!
    const introAndItem = /^(.{12,180}?):\s+([^:\n]{2,64}):\s+(.+)$/.exec(sentence)
    if (!introAndItem) continue
    const sentenceSpans = findInlineBoldSpans(sentence)
    const firstColonIdx = introAndItem[1]!.length
    const secondColonIdx = sentence.indexOf(':', firstColonIdx + 1)
    if (
      isInsideBoldSpan(firstColonIdx, sentenceSpans) ||
      (secondColonIdx !== -1 && isInsideBoldSpan(secondColonIdx, sentenceSpans))
    ) {
      continue
    }
    const leadIn = `${introAndItem[1]!.trim()}:`
    const firstLead = stripInlineBoldMarkers(introAndItem[2]!.trim())
    const firstBody = introAndItem[3]!.trim()
    // Delegate mixed colon + semicolon sentences ("Here are your rewards: Alder: 10% off; Birch: 15% off.")
    // to Case 4 so semicolon-separated items are split individually instead of swallowed as one item.
    if (!isColonLeadCandidate(firstLead) || !firstBody || firstBody.includes('; ')) continue

    const items: FormattedListItem[] = [{ lead: firstLead, body: firstBody }]
    let nextIdx = sIdx + 1
    while (nextIdx < sentences.length) {
      const candidateSentence = sentences[nextIdx]!
      const itemMatch = /^([^:\n]{2,64}):\s+(.+)$/.exec(candidateSentence)
      if (!itemMatch) break
      const candSpans = findInlineBoldSpans(candidateSentence.slice(0, LEAD_SCAN_WINDOW))
      if (isInsideBoldSpan(itemMatch[1]!.length, candSpans)) break
      const candidateLead = stripInlineBoldMarkers(itemMatch[1]!.trim())
      if (!isColonLeadCandidate(candidateLead)) break
      items.push({ lead: candidateLead, body: itemMatch[2]!.trim() })
      nextIdx += 1
    }

    const blocks: AssistantMessageBlock[] = []
    const before = sentences.slice(0, sIdx).join(' ').trim()
    blocks.push({ kind: 'paragraph', text: before ? `${before} ${leadIn}` : leadIn })
    blocks.push({ kind: 'list', items })
    const after = sentences.slice(nextIdx).join(' ').trim()
    if (after) {
      blocks.push(...groupLongProse(after))
    }
    return blocks
  }

  // Case 4: Voice transcript ending in ":" followed by semicolon-delimited venues
  // or grouped day-part stops ("Intro: A; B; and C. Follow-up?" or
  // "Your 2-stop walk today: afternoon at A for ... and B for ...")
  for (let sIdx = 0; sIdx < sentences.length; sIdx++) {
    const sentence = sentences[sIdx]!
    const colonMatch = /^(.{6,160}?):\s+(.+)$/.exec(sentence)
    if (!colonMatch) continue
    const leadIn = `${colonMatch[1]!.trim()}:`
    const listBody = colonMatch[2]!.trim()
    let rawItems: string[]
    if (listBody.includes('; ')) {
      rawItems = listBody
        .split(/;\s+/)
        .map((item, idx, arr) => {
          let cleaned = item.trim().replace(/\.$/, '')
          if (idx === arr.length - 1) {
            cleaned = cleaned.replace(/^and\s+/i, '')
          }
          return cleaned
        })
        .filter(Boolean)
    } else if (DAY_PART_PREFIX_RE.test(listBody)) {
      rawItems = [listBody.replace(/\.$/, '').trim()]
    } else {
      continue
    }

    const items = formatListItems(rawItems)
    if (items.length < 2) continue

    const blocks: AssistantMessageBlock[] = []
    const before = sentences.slice(0, sIdx).join(' ').trim()
    const introText = before ? `${before} ${leadIn}` : leadIn
    blocks.push({ kind: 'paragraph', text: introText })
    blocks.push({ kind: 'list', items })
    const after = sentences.slice(sIdx + 1).join(' ').trim()
    if (after) {
      blocks.push(...groupLongProse(after))
    }
    return blocks
  }

  return groupLongProse(paragraph)
}

function groupLongProse(text: string): AssistantMessageBlock[] {
  const sentences = splitSentences(text)
  if (sentences.length <= 3) {
    return [{ kind: 'paragraph', text }]
  }
  const blocks: AssistantMessageBlock[] = []
  for (let i = 0; i < sentences.length; i += 2) {
    blocks.push({ kind: 'paragraph', text: sentences.slice(i, i + 2).join(' ') })
  }
  return blocks
}

export function parseAssistantMessageBlocks(rawText: string): AssistantMessageBlock[] {
  const trimmed = rawText.trim()
  if (!trimmed) return []

  if (!trimmed.includes('\n')) {
    return formatSingleParagraphVoiceTranscript(trimmed)
  }

  const blocks: AssistantMessageBlock[] = []
  const lines = trimmed.split('\n')
  let paragraphLines: string[] = []
  let rawListLines: string[] = []

  const flushParagraph = () => {
    if (paragraphLines.length === 0) return
    const combined = paragraphLines.join(' ').trim()
    paragraphLines = []
    if (combined) {
      blocks.push(...formatSingleParagraphVoiceTranscript(combined))
    }
  }

  const flushList = () => {
    if (rawListLines.length === 0) return
    const items = formatListItems(rawListLines)
    rawListLines = []
    if (items.length > 0) {
      blocks.push({ kind: 'list', items })
    }
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      flushParagraph()
      flushList()
      continue
    }
    const bulletMatch = BULLET_LINE_RE.exec(line)
    if (bulletMatch) {
      flushParagraph()
      const content = bulletMatch[1]!.trim()
      if (content) {
        rawListLines.push(content)
      }
      continue
    }
    flushList()
    paragraphLines.push(line)
  }

  flushParagraph()
  flushList()
  return blocks
}
