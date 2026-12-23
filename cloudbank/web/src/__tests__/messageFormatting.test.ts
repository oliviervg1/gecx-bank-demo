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
      '- UNITOM (Northern Quarter): 10% off design books and prints, a 1-minute walk, open 10:00-18:00.',
      '- Frog Flowers (Northern Quarter): 10% off seasonal bouquets and plants, a 2-minute walk, open 10:00-17:00.',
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
          {
            lead: 'UNITOM (Northern Quarter)',
            body: '10% off design books and prints, a 1-minute walk, open 10:00-18:00.',
          },
          {
            lead: 'Frog Flowers (Northern Quarter)',
            body: '10% off seasonal bouquets and plants, a 2-minute walk, open 10:00-17:00.',
          },
        ],
      },
      {
        kind: 'list',
        items: [
          { body: 'Check hours in the Rewards panel.' },
          { body: 'Ask for a walking itinerary.' },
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
      "Near Northern Quarter, Manchester today: Evelyn's Cafe Bar, open ten till ten, for 15% off brunch; Foundation Coffee House for 12% cashback; and Siop Shop for a free doughnut. This uses Google Maps data; full hours and source links are in the Rewards panel."

    expect(parseAssistantMessageBlocks(nearbyProse)).toEqual([
      { kind: 'paragraph', text: nearbyProse },
    ])
  })

  it('extracts clean bold, Stop N (Role), and short colon leads in explicit bullets while preserving signed amounts and prose', () => {
    const bullets = [
      'Summary:',
      "- **Evelyn's Cafe Bar**: 15% off brunch and lunch dishes",
      '- **Foundation Coffee House** for 12% cashback on artisan coffee',
      '- **Siop Shop** (Free doughnut with any speciality coffee)',
      '- Stop 1 (Morning): **Siop Shop** (Free doughnut)',
      '- Stop 2 (Late morning): UNITOM (15% off design books)',
      '- **Current account** -£50.00',
      '- **Current account: £50** available',
      '- Balance: £100',
      '- Ask me for a breakdown of your spending.',
    ].join('\n')

    expect(parseAssistantMessageBlocks(bullets)).toEqual([
      { kind: 'paragraph', text: 'Summary:' },
      {
        kind: 'list',
        items: [
          { lead: "Evelyn's Cafe Bar", body: '15% off brunch and lunch dishes' },
          { lead: 'Foundation Coffee House', body: 'for 12% cashback on artisan coffee' },
          { lead: 'Siop Shop', body: '(Free doughnut with any speciality coffee)' },
          { lead: 'Stop 1 (Morning): Siop Shop', body: '(Free doughnut)' },
          { lead: 'Stop 2 (Late morning): UNITOM', body: '(15% off design books)' },
          { body: '**Current account** -£50.00' },
          { body: '**Current account: £50** available' },
          { lead: 'Balance', body: '£100' },
          { body: 'Ask me for a breakdown of your spending.' },
        ],
      },
    ])
  })
})

describe('parseInlineTextSegments & stripInlineBoldMarkers', () => {
  it('parses inline **bold** spans safely while leaving unclosed, empty, or multiline markers literal', () => {
    expect(parseInlineTextSegments('Your balance is **£4,250.75** and **£4,850**.', [])).toEqual([
      { text: 'Your balance is ' },
      { text: '£4,250.75', bold: true },
      { text: ' and ' },
      { text: '£4,850', bold: true },
      { text: '.' },
    ])
    expect(stripInlineBoldMarkers('Your balance is **£4,250.75** and **£4,850**.')).toBe(
      'Your balance is £4,250.75 and £4,850.',
    )
    expect(parseInlineTextSegments('Plain text without markers', [])).toEqual([
      { text: 'Plain text without markers' },
    ])
    expect(parseInlineTextSegments('Unclosed **bold and ** ** markers', [])).toEqual([
      { text: 'Unclosed **bold and ** ** markers' },
    ])
    expect(parseInlineTextSegments('Unclosed **bold text', [])).toEqual([
      { text: 'Unclosed **bold text' },
    ])
    expect(parseInlineTextSegments('Empty ** ** markers', [])).toEqual([
      { text: 'Empty ** ** markers' },
    ])
    expect(parseInlineTextSegments('Line one **unclosed\nline two **valid** text', [])).toEqual([
      { text: 'Line one **unclosed\nline two ' },
      { text: 'valid', bold: true },
      { text: ' text' },
    ])
    expect(parseInlineTextSegments('Trailing **bad **good** end', [])).toEqual([
      { text: 'Trailing **bad ' },
      { text: 'good', bold: true },
      { text: ' end' },
    ])
  })

  it('highlights known catalog venue names case-insensitively for multi-word and brand names while preserving single-word ordinary prose guards', () => {
    const nearbyProse =
      "Near Northern Quarter today: Evelyn's Cafe Bar for 15% off brunch; UNITOM (also spoken as Unitom or unitom) for 15% off books; home manchester for cinema; evelyn's cafe bar again; no. 1 harbourside for lunch; gay's the word for books; and siop shop for a free doughnut."
    const boldedNearby = parseInlineTextSegments(nearbyProse)
      .filter((s) => s.bold)
      .map((s) => s.text)
    expect(boldedNearby).toEqual([
      "Evelyn's Cafe Bar",
      'UNITOM',
      'Unitom',
      'unitom',
      'home manchester',
      "evelyn's cafe bar",
      'no. 1 harbourside',
      "gay's the word",
      'siop shop',
    ])

    const itineraryProse =
      'Your 4-stop Manchester walk for Saturday: morning at Foundation Coffee House; late morning at UNITOM; afternoon at Siop Shop and Piccadilly Records.'
    const boldedItin = parseInlineTextSegments(itineraryProse)
      .filter((s) => s.bold)
      .map((s) => s.text)
    expect(boldedItin).toEqual([
      'Foundation Coffee House',
      'UNITOM',
      'Siop Shop',
      'Piccadilly Records',
    ])
  })

  it('avoids false positives on lowercase ordinary English words and word substrings while supporting custom pilot catalogues', () => {
    const ordinaryProse =
      'Check the root cause in your local village account before visiting Siop Shopper or Subunitom.'
    expect(parseInlineTextSegments(ordinaryProse).filter((s) => s.bold)).toEqual([])

    // Exact catalog casing for Root and Village still bolds when genuinely named as venues
    const namedVenues = 'Try Root in Bristol or Village in Leeds.'
    expect(
      parseInlineTextSegments(namedVenues)
        .filter((s) => s.bold)
        .map((s) => s.text),
    ).toEqual(['Root', 'Village'])

    // Custom pilot catalogue injection works cleanly alongside explicit **bold**
    const customSegs = parseInlineTextSegments('Visit Cairn Roasters for **15% off** espresso.', [
      'Cairn Roasters',
    ])
    expect(customSegs).toEqual([
      { text: 'Visit ' },
      { text: 'Cairn Roasters', bold: true },
      { text: ' for ' },
      { text: '15% off', bold: true },
      { text: ' espresso.' },
    ])
  })
})
