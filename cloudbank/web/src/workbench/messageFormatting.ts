// Minimal deterministic formatter for assistant chat messages: explicit paragraphs,
// explicit bullet or numbered lists, and inline **bold** spans.

export interface InlineTextSegment {
  text: string
  bold?: boolean
}

export type AssistantMessageBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; items: string[] }

const BULLET_LINE_RE = /^(?:[-•*]|(?:\d+[.)]))\s+(.*)$/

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

export function parseInlineTextSegments(text: string): InlineTextSegment[] {
  if (!text) return []
  const spans = findInlineBoldSpans(text)
  if (spans.length === 0) return [{ text }]

  const segments: InlineTextSegment[] = []
  let cursor = 0
  for (const span of spans) {
    if (span.start > cursor) {
      segments.push({ text: text.slice(cursor, span.start) })
    }
    segments.push({ text: text.slice(span.contentStart, span.contentEnd), bold: true })
    cursor = span.end
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor) })
  }
  return segments
}

export function parseAssistantMessageBlocks(rawText: string): AssistantMessageBlock[] {
  const text = rawText.replace(/\r\n?/g, '\n').trim()
  if (!text) return []

  const blocks: AssistantMessageBlock[] = []
  const paragraphLines: string[] = []
  let listItems: string[] = []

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
      listItems.push(bulletMatch[1]!.trim())
    } else {
      flushList()
      paragraphLines.push(line)
    }
  }
  flushParagraph()
  flushList()
  return blocks
}
