// Pure conversation-turn accumulation and finalization helpers.

import type { ServerSearchSuggestionsMsg } from './protocol'
import { sanitizeAgentProse } from './streamSanitizer'
import type { ConversationTurn } from './sessionTypes'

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
  const count = (raw.match(/\n/g) ?? []).length
  if (count >= 2) return '\n\n'
  if (count === 1) return '\n'
  return ''
}

export function appendOrUpdateAssistantText(
  turns: ConversationTurn[],
  rawText: string,
  partial: boolean,
  hadAudio: boolean = false,
): ConversationTurn[] {
  const clean = sanitizeAgentProse(rawText, { preserveEdgeNewlines: true })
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
  const next = [...turns]
  for (let i = next.length - 1; i >= 0; i--) {
    const item = next[i]
    if (item && item.role === 'assistant') {
      next[i] = { ...item, text: item.text.replace(/\n+$/, ''), interrupted: true, partial: false }
      break
    }
  }
  return next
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
