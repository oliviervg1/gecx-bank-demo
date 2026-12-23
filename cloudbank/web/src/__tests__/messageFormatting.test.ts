import { describe, it, expect } from 'vitest'
import {
  parseAssistantMessageBlocks,
  parseInlineTextSegments,
  stripInlineBoldMarkers,
} from '../workbench/messageFormatting'

describe('parseAssistantMessageBlocks', () => {
  it('parses explicit multi-line bullet and numbered lists alongside paragraphs cleanly', () => {
    const raw = [
      'Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday:',
      '- **UNITOM** (Northern Quarter): 10% off design books and prints, a 1-minute walk.',
      '- **Frog Flowers** (Northern Quarter): 10% off seasonal bouquets and plants, a 2-minute walk.',
      '',
      '1. Check hours in the Rewards panel.',
      '2) Ask for a walking itinerary.',
      '',
      'This uses Google Maps data; source links are in the Rewards panel.',
    ].join('\n')

    expect(parseAssistantMessageBlocks(raw)).toEqual([
      {
        kind: 'paragraph',
        text: 'Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday:',
      },
      {
        kind: 'list',
        items: [
          '**UNITOM** (Northern Quarter): 10% off design books and prints, a 1-minute walk.',
          '**Frog Flowers** (Northern Quarter): 10% off seasonal bouquets and plants, a 2-minute walk.',
        ],
      },
      {
        kind: 'list',
        items: [
          'Check hours in the Rewards panel.',
          'Ask for a walking itinerary.',
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel.',
      },
    ])
  })

  it('keeps single-paragraph spoken prose intact without heuristic semicolon or comma list splitting', () => {
    const nearbyProse =
      "Near Northern Quarter, Manchester today: Evelyn's Cafe Bar, open ten till ten, for 15% off brunch; Foundation Coffee House for 12% cashback; and Siop Shop for a free doughnut."

    expect(parseAssistantMessageBlocks(nearbyProse)).toEqual([
      { kind: 'paragraph', text: nearbyProse },
    ])
  })
})

describe('parseInlineTextSegments & stripInlineBoldMarkers', () => {
  it('parses inline **bold** spans safely while leaving unclosed, empty, or multiline markers literal', () => {
    expect(parseInlineTextSegments('Your balance is **£4,250.75** and **£4,850**.')).toEqual([
      { text: 'Your balance is ' },
      { text: '£4,250.75', bold: true },
      { text: ' and ' },
      { text: '£4,850', bold: true },
      { text: '.' },
    ])
    expect(stripInlineBoldMarkers('Your balance is **£4,250.75** and **£4,850**.')).toBe(
      'Your balance is £4,250.75 and £4,850.',
    )
    expect(parseInlineTextSegments('Plain text without markers')).toEqual([
      { text: 'Plain text without markers' },
    ])
    expect(parseInlineTextSegments('Unclosed **bold and ** ** markers')).toEqual([
      { text: 'Unclosed **bold and ** ** markers' },
    ])
    expect(parseInlineTextSegments('Unclosed **bold text')).toEqual([
      { text: 'Unclosed **bold text' },
    ])
    expect(parseInlineTextSegments('Empty ** ** markers')).toEqual([
      { text: 'Empty ** ** markers' },
    ])
    expect(parseInlineTextSegments('Line one **unclosed\nline two **valid** text')).toEqual([
      { text: 'Line one **unclosed\nline two ' },
      { text: 'valid', bold: true },
      { text: ' text' },
    ])
    expect(parseInlineTextSegments('Trailing **bad **good** end')).toEqual([
      { text: 'Trailing **bad ' },
      { text: 'good', bold: true },
      { text: ' end' },
    ])
  })
})
