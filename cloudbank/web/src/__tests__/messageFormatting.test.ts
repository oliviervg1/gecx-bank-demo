import { describe, it, expect } from 'vitest'
import { parseAssistantMessageBlocks } from '../workbench/messageFormatting'

describe('parseAssistantMessageBlocks', () => {
  it('parses explicit multi-line bullet lists and paragraphs cleanly', () => {
    const raw = [
      'Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday:',
      '- UNITOM (Northern Quarter): 10% off design books and prints, a 1-minute walk, open 10:00-18:00.',
      '- Frog Flowers (Northern Quarter): 10% off seasonal bouquets and plants, a 2-minute walk, open 10:00-17:00.',
      '',
      'This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?',
    ].join('\n')

    const blocks = parseAssistantMessageBlocks(raw)
    expect(blocks).toEqual([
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
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?',
      },
    ])
  })

  it('structures single-paragraph voice transcripts with colon + semicolon-separated venues into scannable bullets', () => {
    const transcript =
      'Near S W 6 2 W E in London, your Cloudbank local rewards open for today are: Prince Charles Cinema in Soho, a 98-minute walk, open until 23:00, for 10% off repertory film screenings; Algerian Coffee Stores in Soho, a 99-minute walk, open until 18:00, for 10% off coffee beans and espresso; and Koya Soho in Soho, a 101-minute walk, open until 22:00, for 10% off handmade udon and small plates. This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?'

    const blocks = parseAssistantMessageBlocks(transcript)
    expect(blocks).toEqual([
      {
        kind: 'paragraph',
        text: 'Near S W 6 2 W E in London, your Cloudbank local rewards open for today are:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Prince Charles Cinema in Soho',
            body: 'a 98-minute walk, open until 23:00, for 10% off repertory film screenings',
          },
          {
            lead: 'Algerian Coffee Stores in Soho',
            body: 'a 99-minute walk, open until 18:00, for 10% off coffee beans and espresso',
          },
          {
            lead: 'Koya Soho in Soho',
            body: 'a 101-minute walk, open until 22:00, for 10% off handmade udon and small plates',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?',
      },
    ])
  })

  it('structures inline Stop 1 / Stop 2 voice itineraries and preserves decimals and No. abbreviations', () => {
    const transcript =
      'Here is your Saturday local high street plan in Bristol: Stop 1: Primrose Cafe (10% off morning coffee, open 08:30-17:30); Stop 2: No. 1 Harbourside (10% off lunch, open 11:00-23:00), a 12-minute walk from Primrose Cafe. Across typical spend, you can save around £8.40 in total. Saturday weather looks dry.'

    const blocks = parseAssistantMessageBlocks(transcript)
    expect(blocks[0]).toEqual({
      kind: 'paragraph',
      text: 'Here is your Saturday local high street plan in Bristol:',
    })
    expect(blocks[1]).toEqual({
      kind: 'list',
      items: [
        {
          lead: 'Stop 1: Primrose Cafe',
          body: '(10% off morning coffee, open 08:30-17:30)',
        },
        {
          lead: 'Stop 2: No. 1 Harbourside',
          body: '(10% off lunch, open 11:00-23:00), a 12-minute walk from Primrose Cafe',
        },
      ],
    })
    expect(blocks[2]).toEqual({
      kind: 'paragraph',
      text: 'Across typical spend, you can save around £8.40 in total. Saturday weather looks dry.',
    })
  })

  it('breaks long 4+ sentence single-paragraph prose into 2-sentence paragraphs', () => {
    const prose =
      'Sentence one is £4.50 near St. Nicholas Market. Sentence two explains the balance. Sentence three gives the rate. Sentence four asks a follow-up?'
    expect(parseAssistantMessageBlocks(prose)).toEqual([
      {
        kind: 'paragraph',
        text: 'Sentence one is £4.50 near St. Nicholas Market. Sentence two explains the balance.',
      },
      { kind: 'paragraph', text: 'Sentence three gives the rate. Sentence four asks a follow-up?' },
    ])
  })

  it('handles opening times inside an intro sentence before a semicolon list', () => {
    const transcript =
      'Open past 18:00 near Soho, your rewards are: Prince Charles Cinema, 10% off films; and Koya Soho, 10% off udon.'
    const blocks = parseAssistantMessageBlocks(transcript)
    expect(blocks).toEqual([
      {
        kind: 'paragraph',
        text: 'Open past 18:00 near Soho, your rewards are:',
      },
      {
        kind: 'list',
        items: [
          { lead: 'Prince Charles Cinema', body: '10% off films' },
          { lead: 'Koya Soho', body: '10% off udon' },
        ],
      },
    ])
  })

  it('structures flattened current nearby offers (multi-venue and single-venue) without splitting times or hyphenated words', () => {
    const flattenedMulti =
      "Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday: - UNITOM (Northern Quarter): 10% off design books and prints, a 1-minute walk, open 10:00-18:00. - Evelyn's Cafe Bar (Northern Quarter): 10% off brunch and lunch dishes, a 1-minute walk, open 09:00-22:30. - Frog Flowers (Northern Quarter): 10% off seasonal bouquets and plants, a 2-minute walk, open 10:00-17:00. This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?"

    expect(parseAssistantMessageBlocks(flattenedMulti)).toEqual([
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
            lead: "Evelyn's Cafe Bar (Northern Quarter)",
            body: '10% off brunch and lunch dishes, a 1-minute walk, open 09:00-22:30.',
          },
          {
            lead: 'Frog Flowers (Northern Quarter)',
            body: '10% off seasonal bouquets and plants, a 2-minute walk, open 10:00-17:00.',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel. Would you like me to turn these into a weekend walking itinerary?',
      },
    ])

    const flattenedSingle =
      'Here are your Cloudbank local rewards open near Clifton Village, Bristol for Saturday: - Avon Roasters (Clifton Village): 12% off single-origin coffee and bakes, a 2-minute walk, open 09:00-17:00. This uses Google Maps data; source links are in the Rewards panel.'

    expect(parseAssistantMessageBlocks(flattenedSingle)).toEqual([
      {
        kind: 'paragraph',
        text: 'Here are your Cloudbank local rewards open near Clifton Village, Bristol for Saturday:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Avon Roasters (Clifton Village)',
            body: '12% off single-origin coffee and bakes, a 2-minute walk, open 09:00-17:00.',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel.',
      },
    ])
  })

  it('structures flattened current itinerary replies without stray hyphens and preserves money and closing disclosure', () => {
    const flattenedItinerary =
      "Here is your local high street plan for Saturday in Manchester: - Stop 1: Siop Shop (10% off coffee and freshly made doughnuts, open 10:00-16:00). - Stop 2: Frog Flowers (10% off seasonal bouquets and plants, open 10:00-17:00), a 4-minute walk from Siop Shop. Across typical spend, you can save around £8.40 in total. Saturday weather is forecast as light showers with a high around 11 degrees Celsius (65% rain chance). All stops on this route are indoors if showers arrive. This uses Google Maps data; source links are in the Rewards panel."

    const blocks = parseAssistantMessageBlocks(flattenedItinerary)
    expect(blocks[0]).toEqual({
      kind: 'paragraph',
      text: 'Here is your local high street plan for Saturday in Manchester:',
    })
    expect(blocks[1]).toEqual({
      kind: 'list',
      items: [
        {
          lead: 'Stop 1: Siop Shop',
          body: '(10% off coffee and freshly made doughnuts, open 10:00-16:00).',
        },
        {
          lead: 'Stop 2: Frog Flowers',
          body: '(10% off seasonal bouquets and plants, open 10:00-17:00), a 4-minute walk from Siop Shop.',
        },
      ],
    })
    expect(blocks[2]).toEqual({
      kind: 'paragraph',
      text: 'Across typical spend, you can save around £8.40 in total. Saturday weather is forecast as light showers with a high around 11 degrees Celsius (65% rain chance).',
    })
    expect(blocks[3]).toEqual({
      kind: 'paragraph',
      text: 'All stops on this route are indoors if showers arrive. This uses Google Maps data; source links are in the Rewards panel.',
    })

    // Also handles flattened nearby replies when voice ASR omits bullet dashes completely
    const noDashNearby =
      'Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday: UNITOM (Northern Quarter): 10% off design books, a 1-minute walk, open 10:00-18:00. Frog Flowers (Northern Quarter): 10% off bouquets, a 2-minute walk, open 10:00-17:00. This uses Google Maps data; source links are in the Rewards panel.'
    expect(parseAssistantMessageBlocks(noDashNearby)).toEqual([
      {
        kind: 'paragraph',
        text: 'Here are your Cloudbank local rewards open near Northern Quarter, Manchester for Saturday:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'UNITOM (Northern Quarter)',
            body: '10% off design books, a 1-minute walk, open 10:00-18:00.',
          },
          {
            lead: 'Frog Flowers (Northern Quarter)',
            body: '10% off bouquets, a 2-minute walk, open 10:00-17:00.',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel.',
      },
    ])

    // Mixed colon-lead + semicolon-delimited items delegate cleanly to the semicolon list parser
    const mixedColonSemicolon =
      'Here are your rewards: Alder: 10% off; Birch: 15% off. This uses Google Maps data; source links are in the Rewards panel.'
    expect(parseAssistantMessageBlocks(mixedColonSemicolon)).toEqual([
      {
        kind: 'paragraph',
        text: 'Here are your rewards:',
      },
      {
        kind: 'list',
        items: [
          { lead: 'Alder', body: '10% off' },
          { lead: 'Birch', body: '15% off' },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data; source links are in the Rewards panel.',
      },
    ])
  })
})
