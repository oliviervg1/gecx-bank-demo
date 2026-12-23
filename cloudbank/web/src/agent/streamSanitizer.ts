// Defense-in-depth browser sanitizer stripping internal diagnosis notes, Composite v2 inline
// audio/stage tags, and platform envelopes while preserving model, acronym, and brand casing.

import compositeV2Tags from '../../../shared/composite_v2_tags.json'

const PLATFORM_ENVELOPE_RE =
  /<\s*(?:state_update|context|event)\b[^>]*>[\s\S]*?<\s*\/\s*(?:state_update|context|event)\s*>/gi
const CLOSED_UNTRUSTED_SNIPPET_RE =
  /<\s*untrusted_web_snippet\b[^>]*>[\s\S]*?<\s*\/\s*untrusted_web_snippet\s*>/gi
const UNCLOSED_UNTRUSTED_SNIPPET_RE = /<\s*untrusted_web_snippet\b[^>]*>[\s\S]*$/gi
const ORPHAN_UNTRUSTED_SNIPPET_CLOSE_RE = /<\s*\/\s*untrusted_web_snippet\s*>/gi
const PROSODY_OR_BREAK_TAG_RE = /<\s*\/?\s*(?:prosody|break)\b[^>]*>/gi
const AGENT_TOKEN_RE = /\{@AGENT:\s*[a-zA-Z0-9_]+\}/gi

// Canonical Composite v2 inline vocal-delivery, emotion, paralinguistic, and pause vocabulary
// shared with `audit_agent.py` and `proxy/src/proxy/relay.py` (`shared/composite_v2_tags.json`).
export const COMPOSITE_AUDIO_TAG_WORDS: ReadonlySet<string> = new Set(compositeV2Tags.words)

const CANDIDATE_ANGLE_TAG_RE =
  /(?<![A-Za-z0-9])<\/?\s*([a-zA-Z][a-zA-Z-]*(?:\s+[a-zA-Z][a-zA-Z-]*){0,4})\s*\/?>(?![A-Za-z0-9])/g

export interface SanitizeProseOptions {
  preserveEdgeNewlines?: boolean
}

/**
 * Strips `[Diagnosis context: ...]` blocks using bracket-depth scanning so nested `[...]`
 * substrings inside a diagnosis note never terminate stripping prematurely.
 */
export function stripDiagnosisBlocks(input: string): string {
  const lower = input.toLowerCase()
  const marker = '[diagnosis context:'
  let cursor = 0
  let out = ''

  while (cursor < input.length) {
    const start = lower.indexOf(marker, cursor)
    if (start === -1) {
      out += input.slice(cursor)
      break
    }
    out += input.slice(cursor, start)
    let depth = 0
    let idx = start
    while (idx < input.length) {
      const ch = input.charAt(idx)
      if (ch === '[') {
        depth += 1
      } else if (ch === ']') {
        depth -= 1
        if (depth === 0) {
          idx += 1
          break
        }
      }
      idx += 1
    }
    out += ' '
    cursor = idx
  }

  return out
}

function stripCompositeAudioTags(input: string): string {
  return input.replace(CANDIDATE_ANGLE_TAG_RE, (fullMatch: string, innerWords: string) => {
    const words = innerWords
      .trim()
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean)
    if (words.length === 0) return fullMatch
    const isCompositeStageTag = words.every((w) => COMPOSITE_AUDIO_TAG_WORDS.has(w))
    return isCompositeStageTag ? ' ' : fullMatch
  })
}

function capEdgeNewlines(count: number): string {
  if (count >= 2) return '\n\n'
  if (count === 1) return '\n'
  return ''
}

function normalizeProseWhitespace(text: string, preserveEdgeNewlines: boolean = false): string {
  const normalized = text.replace(/\r\n?/g, '\n')
  const lines = normalized.split('\n')
  const out: string[] = []
  let blankPending = false
  let leadingEmpty = 0
  let trailingEmpty = 0
  let seenContent = false

  for (const rawLine of lines) {
    const line = rawLine.replace(/[ \t\f\v]+/g, ' ').trim()
    if (!line) {
      if (!seenContent) {
        leadingEmpty += 1
      } else {
        trailingEmpty += 1
        blankPending = true
      }
      continue
    }
    seenContent = true
    trailingEmpty = 0
    if (blankPending) {
      out.push('')
      blankPending = false
    }
    out.push(line)
  }

  if (out.length === 0) {
    if (!preserveEdgeNewlines) return ''
    const newlineCount = normalized.split('\n').length - 1
    return capEdgeNewlines(newlineCount)
  }

  const inner = out.join('\n')
  if (!preserveEdgeNewlines) return inner
  return `${capEdgeNewlines(leadingEmpty)}${inner}${capEdgeNewlines(trailingEmpty)}`
}

export function sanitizeAgentProse(raw: string, options?: SanitizeProseOptions): string {
  if (!raw) return ''

  const withoutEnvelopes = raw
    .replace(PLATFORM_ENVELOPE_RE, ' ')
    .replace(CLOSED_UNTRUSTED_SNIPPET_RE, ' ')
    .replace(UNCLOSED_UNTRUSTED_SNIPPET_RE, ' ')
    .replace(ORPHAN_UNTRUSTED_SNIPPET_CLOSE_RE, ' ')
  const withoutDiagnosis = stripDiagnosisBlocks(withoutEnvelopes)
  return normalizeProseWhitespace(
    stripCompositeAudioTags(withoutDiagnosis.replace(PROSODY_OR_BREAK_TAG_RE, ' ')).replace(
      AGENT_TOKEN_RE,
      ' ',
    ),
    Boolean(options?.preserveEdgeNewlines),
  )
}
