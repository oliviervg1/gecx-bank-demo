// Pure conversation-turn accumulation and finalization helpers.
// Upstream stream sanitization (Composite v2 tags, diagnosis blocks, and platform envelopes)
// is owned exclusively by `cloudbank/proxy/src/proxy/relay.py`; this module normalizes
// prose whitespace while preserving intentional line and paragraph breaks.

import type { ServerSearchSuggestionsMsg } from './protocol'
import type { ConversationTurn, PendingPostConnectAction } from './sessionTypes'

function capEdgeNewlines(count: number): string {
  if (count >= 2) return '\n\n'
  if (count === 1) return '\n'
  return ''
}

export function normalizeProseWhitespace(raw: string, preserveEdgeNewlines: boolean = false): string {
  if (!raw) return ''
  const normalized = raw
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.replace(/[ \t\f\v]+/g, ' ').trim())
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
  return preserveEdgeNewlines ? normalized : normalized.replace(/^\n+|\n+$/g, '')
}

export function appendOrUpdateUserTranscript(
  turns: ConversationTurn[],
  text: string,
  isFinal: boolean,
): ConversationTurn[] {
  const clean = text.trim()
  if (!clean) return turns
  const next = [...turns]
  const last = next[next.length - 1]
  if (last && last.role === 'user' && last.partial) {
    next[next.length - 1] = { ...last, text: clean, partial: !isFinal }
    return next
  }
  next.push({
    id: `u-${next.length + 1}`,
    role: 'user',
    text: clean,
    partial: !isFinal,
    interrupted: false,
  })
  return next
}

function capNewlineBoundary(raw: string): string {
  return capEdgeNewlines((raw.match(/\n/g) ?? []).length)
}

export function appendOrUpdateAssistantText(
  turns: ConversationTurn[],
  rawText: string,
  partial: boolean,
  hadAudio: boolean = false,
): ConversationTurn[] {
  const clean = normalizeProseWhitespace(rawText, true)
  if (!clean) return turns
  const core = clean.replace(/^\n+|\n+$/g, '')
  const leadNl = capNewlineBoundary(clean.slice(0, clean.length - clean.replace(/^\n+/, '').length))
  const trailNl = capNewlineBoundary(clean.slice(clean.replace(/\n+$/, '').length))

  const next = [...turns]
  const last = next[next.length - 1]
  if (last && last.role === 'assistant' && !last.interrupted && last.partial) {
    const mergedHadAudio = Boolean(last.hadAudio || hadAudio)
    const prevBase = last.text.replace(/\n+$/, '')
    const prevTrailNl = capNewlineBoundary(last.text.slice(prevBase.length))

    if (!core) {
      if (!prevBase) return turns
      if (!partial) {
        next[next.length - 1] = {
          ...last,
          text: prevBase,
          partial: false,
          ...(mergedHadAudio ? { hadAudio: true } : {}),
        }
        return next
      }
      const nextBreak = capNewlineBoundary(prevTrailNl + clean)
      next[next.length - 1] = {
        ...last,
        text: `${prevBase}${nextBreak}`,
        partial: true,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }

    if (!prevBase) {
      next[next.length - 1] = {
        ...last,
        text: partial ? `${core}${trailNl}` : core,
        partial,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }

    if (core.startsWith(prevBase) || core.toLowerCase().startsWith(prevBase.toLowerCase())) {
      next[next.length - 1] = {
        ...last,
        text: partial ? `${core}${trailNl}` : core,
        partial,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }
    if (prevBase === core || (!partial && core.length >= 16 && prevBase.endsWith(core))) {
      next[next.length - 1] = {
        ...last,
        text: partial ? last.text : prevBase,
        partial,
        ...(mergedHadAudio ? { hadAudio: true } : {}),
      }
      return next
    }

    const sepNl = capNewlineBoundary(prevTrailNl + leadNl)
    let mergedText: string
    if (sepNl) {
      mergedText = `${prevBase}${sepNl}${core}${partial ? trailNl : ''}`
    } else {
      const isNumericContinuation =
        (/[0-9£$€]$/.test(prevBase) && /^[0-9]/.test(core)) ||
        (/[0-9]$/.test(prevBase) && /^[.,][0-9]/.test(core))
      const needsSpace =
        !isNumericContinuation && !/\s$/.test(prevBase) && !/^[,.;:!?)%\]]/.test(core)
      mergedText = `${prevBase}${needsSpace ? ' ' : ''}${core}${partial ? trailNl : ''}`
    }
    next[next.length - 1] = {
      ...last,
      text: mergedText,
      partial,
      ...(mergedHadAudio ? { hadAudio: true } : {}),
    }
    return next
  }

  // Never create a blank turn from a newline-only delta outside an active partial turn.
  if (!core) return turns

  if (
    last &&
    last.role === 'assistant' &&
    !last.interrupted &&
    last.text.replace(/\n+$/, '') === core
  ) {
    const mergedHadAudio = Boolean(last.hadAudio || hadAudio)
    next[next.length - 1] = {
      ...last,
      text: partial ? last.text : core,
      partial,
      ...(mergedHadAudio ? { hadAudio: true } : {}),
    }
    return next
  }
  next.push({
    id: `a-${next.length + 1}`,
    role: 'assistant',
    text: partial ? `${core}${trailNl}` : core,
    partial,
    interrupted: false,
    ...(hadAudio ? { hadAudio: true } : {}),
  })
  return next
}

export function markLatestAssistantHadAudio(turns: ConversationTurn[]): ConversationTurn[] {
  for (let i = turns.length - 1; i >= 0; i--) {
    const item = turns[i]
    if (!item) continue
    if (item.role === 'user') break
    if (item.role === 'assistant' && !item.interrupted) {
      if (item.hadAudio) return turns
      const next = [...turns]
      next[i] = { ...item, hadAudio: true }
      return next
    }
  }
  return turns
}

export function finalizeOpenTurns(
  turns: ConversationTurn[],
  preserveUserPartial: boolean = false,
): ConversationTurn[] {
  if (turns.length === 0 || !turns.some((t) => t.partial)) return turns
  return turns.map((t) => {
    if (!t.partial) return t
    if (preserveUserPartial && t.role === 'user') return t
    return {
      ...t,
      text: t.role === 'assistant' ? t.text.replace(/\n+$/, '') : t.text,
      partial: false,
    }
  })
}

export function markActiveAssistantInterrupted(turns: ConversationTurn[]): ConversationTurn[] {
  if (turns.length === 0) return turns
  for (let i = turns.length - 1; i >= 0; i--) {
    const item = turns[i]
    if (!item) continue
    // Stop at the latest user turn so interrupting audio before text arrives never
    // mutates an earlier completed assistant reply.
    if (item.role === 'user') break
    if (item.role === 'assistant') {
      const next = [...turns]
      next[i] = { ...item, text: item.text.replace(/\n+$/, ''), interrupted: true, partial: false }
      return next
    }
  }
  return turns
}

export function markQueuedTextNotSent(
  turns: ConversationTurn[],
  pendingPostConnect: PendingPostConnectAction,
): ConversationTurn[] {
  if (pendingPostConnect?.kind !== 'text' || turns.length === 0) return turns
  for (let i = turns.length - 1; i >= 0; i--) {
    const item = turns[i]
    if (item && item.role === 'user' && item.text === pendingPostConnect.text && !item.notSent) {
      const next = [...turns]
      next[i] = { ...item, notSent: true }
      return next
    }
  }
  return turns
}

export function attachSearchSuggestions(
  turns: ConversationTurn[],
  suggestions: ServerSearchSuggestionsMsg,
  hadAudio: boolean,
): ConversationTurn[] {
  const next = [...turns]
  for (let i = next.length - 1; i >= 0; i--) {
    const item = next[i]
    if (item && item.role === 'assistant') {
      next[i] = {
        ...item,
        searchSuggestions: suggestions,
        ...(item.hadAudio || hadAudio ? { hadAudio: true } : {}),
      }
      return next
    }
  }
  next.push({
    id: `a-${next.length + 1}`,
    role: 'assistant',
    text: '',
    partial: true,
    interrupted: false,
    ...(hadAudio ? { hadAudio: true } : {}),
    searchSuggestions: suggestions,
  })
  return next
}
