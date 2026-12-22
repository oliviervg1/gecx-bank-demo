// Formats assistant chat messages into scannable paragraphs and bullet lists
// for both explicit multi-line responses and single-paragraph voice transcripts.

export interface FormattedListItem {
  lead?: string
  body: string
}

export type AssistantMessageBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; items: FormattedListItem[] }

const BULLET_LINE_RE = /^(?:[-•*]|(?:\d+[.)]))\s+(.*)$/
const STOP_SPLIT_RE = /(?=\bStop\s+\d+\s*:)/
const NON_TERMINAL_ABBREV_RE = /\b(?:St|Mr|Mrs|Ms|Dr|No|Rd|Ave|Sq|e\.g|i\.e)$/i

function splitItemLead(rawItem: string): FormattedListItem {
  const trimmed = rawItem.trim()
  if (!trimmed) return { body: '' }

  // Pattern 1: "Stop 1: No. 1 Harbourside (10% off...)" or "Stop 1: Siop Shop, 10% off..."
  const stopMatch = /^(Stop\s+\d+\s*:\s*[^(:,]{2,48}?)(?:\s*(\(.*)|,\s+(.+)|:\s+(.+))$/.exec(
    trimmed,
  )
  if (stopMatch) {
    const lead = stopMatch[1]!.trim()
    const rest = (stopMatch[2] ?? stopMatch[3] ?? stopMatch[4] ?? '').trim()
    if (rest) {
      return { lead, body: rest }
    }
  }

  // Pattern 2: "Venue Name (Neighbourhood): details..." (avoiding HH:MM times or URLs)
  const colonIdx = trimmed.indexOf(': ')
  if (colonIdx > 1 && colonIdx <= 60) {
    const candidate = trimmed.slice(0, colonIdx).trim()
    const rest = trimmed.slice(colonIdx + 2).trim()
    if (
      rest &&
      !candidate.includes('http://') &&
      !candidate.includes('https://') &&
      !/\d$/.test(candidate)
    ) {
      return { lead: candidate, body: rest }
    }
  }

  // Pattern 3: Voice transcript "Prince Charles Cinema in Soho, a 98-minute walk..."
  const commaIdx = trimmed.indexOf(', ')
  if (commaIdx > 2 && commaIdx <= 48) {
    const candidate = trimmed.slice(0, commaIdx).trim()
    const rest = trimmed.slice(commaIdx + 2).trim()
    if (rest && !/[0-9£$%]/.test(candidate)) {
      return { lead: candidate, body: rest }
    }
  }

  return { body: trimmed }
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

function isColonLeadCandidate(candidate: string): boolean {
  const trimmed = candidate.trim()
  return (
    trimmed.length >= 2 &&
    trimmed.length <= 60 &&
    !trimmed.includes('http://') &&
    !trimmed.includes('https://') &&
    !/\d$/.test(trimmed)
  )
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
      const items = [...rawChunks.slice(0, -1), lastItem]
        .map((chunk) => chunk.replace(/;\s*$/, '').trim())
        .filter(Boolean)
        .map(splitItemLead)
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

  // Case 2: Inline "Stop 1: ... Stop 2: ..." spoken itinerary (with or without stray "- " markers)
  if (/\bStop\s+1\s*:/.test(paragraph) && /\bStop\s+2\s*:/.test(paragraph)) {
    const firstStopIdx = paragraph.search(/(?:-\s+)?\bStop\s+1\s*:/)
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
      const stopItems = [...rawParts.slice(0, -1), cleanLastStop].map((item) =>
        splitItemLead(item.replace(/[;.\s-]+$/, '')),
      )
      blocks.push({ kind: 'list', items: stopItems })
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
    const introAndItem = /^(.{12,180}?):\s+([^:\n]{2,60}):\s+(.+)$/.exec(sentence)
    if (!introAndItem) continue
    const leadIn = `${introAndItem[1]!.trim()}:`
    const firstLead = introAndItem[2]!.trim()
    const firstBody = introAndItem[3]!.trim()
    // Delegate mixed colon + semicolon sentences ("Here are your rewards: Alder: 10% off; Birch: 15% off.")
    // to Case 4 so semicolon-separated items are split individually instead of swallowed as one item.
    if (!isColonLeadCandidate(firstLead) || !firstBody || firstBody.includes('; ')) continue

    const items: FormattedListItem[] = [{ lead: firstLead, body: firstBody }]
    let nextIdx = sIdx + 1
    while (nextIdx < sentences.length) {
      const candidateSentence = sentences[nextIdx]!
      const itemMatch = /^([^:\n]{2,60}):\s+(.+)$/.exec(candidateSentence)
      if (!itemMatch || !isColonLeadCandidate(itemMatch[1]!)) break
      items.push({ lead: itemMatch[1]!.trim(), body: itemMatch[2]!.trim() })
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

  // Case 4: Legacy voice transcript ending in ":" followed by semicolon-delimited venues ("Intro: A; B; and C. Follow-up?")
  for (let sIdx = 0; sIdx < sentences.length; sIdx++) {
    const sentence = sentences[sIdx]!
    const colonMatch = /^(.{12,140}?):\s+(.+)$/.exec(sentence)
    if (!colonMatch) continue
    const leadIn = `${colonMatch[1]!.trim()}:`
    const listBody = colonMatch[2]!.trim()
    if (!listBody.includes('; ')) continue
    const rawItems = listBody
      .split(/;\s+/)
      .map((item, idx, arr) => {
        let cleaned = item.trim().replace(/\.$/, '')
        if (idx === arr.length - 1) {
          cleaned = cleaned.replace(/^and\s+/i, '')
        }
        return cleaned
      })
      .filter(Boolean)
    if (rawItems.length < 2) continue

    const blocks: AssistantMessageBlock[] = []
    const before = sentences.slice(0, sIdx).join(' ').trim()
    const introText = before ? `${before} ${leadIn}` : leadIn
    blocks.push({ kind: 'paragraph', text: introText })
    blocks.push({ kind: 'list', items: rawItems.map(splitItemLead) })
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
  let listItems: FormattedListItem[] = []

  const flushParagraph = () => {
    if (paragraphLines.length === 0) return
    const combined = paragraphLines.join(' ').trim()
    paragraphLines = []
    if (combined) {
      blocks.push(...formatSingleParagraphVoiceTranscript(combined))
    }
  }

  const flushList = () => {
    if (listItems.length === 0) return
    blocks.push({ kind: 'list', items: listItems })
    listItems = []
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
        listItems.push(splitItemLead(content))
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
