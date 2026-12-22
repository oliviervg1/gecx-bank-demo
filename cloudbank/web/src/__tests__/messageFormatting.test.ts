import { describe, it, expect } from 'vitest'
import {
  parseAssistantMessageBlocks,
  parseInlineTextSegments,
  stripInlineBoldMarkers,
} from '../workbench/messageFormatting'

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

  it('bolds every venue consistently in Composite v2 voice nearby-offer transcripts with mixed comma and "for" items', () => {
    const transcript =
      "Let me check the latest food offers and opening times for you. Near Northern Quarter, Manchester today: Evelyn's Cafe Bar, open ten till ten, for 15% off brunch and lunch dishes; Foundation Coffee House for 12% cashback on artisan coffee and breakfast bowls, with typical unconfirmed hours half seven till six; Bundobust Manchester for £5 off Indian street food and craft beer when you spend £25 or more; and Siop Shop for a free doughnut with any speciality coffee. This uses Google Maps data, with full hours and source links in the Rewards panel. Would you like more details on any of these offers, or shall I turn them into a walking itinerary?"

    expect(parseAssistantMessageBlocks(transcript)).toEqual([
      {
        kind: 'paragraph',
        text: 'Let me check the latest food offers and opening times for you. Near Northern Quarter, Manchester today:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: "Evelyn's Cafe Bar",
            body: 'open ten till ten, for 15% off brunch and lunch dishes',
          },
          {
            lead: 'Foundation Coffee House',
            body: '12% cashback on artisan coffee and breakfast bowls, with typical unconfirmed hours half seven till six',
          },
          {
            lead: 'Bundobust Manchester',
            body: '£5 off Indian street food and craft beer when you spend £25 or more',
          },
          {
            lead: 'Siop Shop',
            body: 'a free doughnut with any speciality coffee',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'This uses Google Maps data, with full hours and source links in the Rewards panel. Would you like more details on any of these offers, or shall I turn them into a walking itinerary?',
      },
    ])
  })

  it('handles venue names with numbers, connectors, single words, alternative offer connectors, and late commas after "for"', () => {
    const transcript =
      'Near Harbourside, Bristol today: No. 1 Harbourside, open eleven till eleven, for £5 off seasonal harbourside lunch when you spend £25 or more; Yoga Hero for a free intro class for waterfront yoga and pilates; Unitom for 15% off design books, open ten till six; Siop Shop for a free doughnut, with typical unconfirmed hours half eight till four; and George & Joseph Cheesemongers offering 10% off Yorkshire farmhouse cheeses.'

    expect(parseAssistantMessageBlocks(transcript)).toEqual([
      {
        kind: 'paragraph',
        text: 'Near Harbourside, Bristol today:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'No. 1 Harbourside',
            body: 'open eleven till eleven, for £5 off seasonal harbourside lunch when you spend £25 or more',
          },
          {
            lead: 'Yoga Hero',
            body: 'a free intro class for waterfront yoga and pilates',
          },
          {
            lead: 'Unitom',
            body: '15% off design books, open ten till six',
          },
          {
            lead: 'Siop Shop',
            body: 'a free doughnut, with typical unconfirmed hours half eight till four',
          },
          {
            lead: 'George & Joseph Cheesemongers',
            body: '10% off Yorkshire farmhouse cheeses',
          },
        ],
      },
    ])
  })

  it('formats Composite v2 voice walking itineraries and expands grouped same-day-part stops cleanly', () => {
    const fourStopWalk =
      'Your 4-stop Manchester walk today: morning at Foundation Coffee House, open half seven till six, for 12% cashback on artisan coffee and breakfast bowls; late morning at Unitom for 15% off design books and prints; and afternoon at Siop Shop for a free doughnut with any speciality coffee and Piccadilly Records for £5 off vinyl records and independent releases when you spend £30 or more. On typical spend, you could save around £13.96, with 8 minutes of walking between stops. Light showers, a high of 11 degrees and a 65% chance of rain, and all stops are indoors. This uses Google Maps data, with full hours and source links in the Rewards panel.'

    expect(parseAssistantMessageBlocks(fourStopWalk)).toEqual([
      {
        kind: 'paragraph',
        text: 'Your 4-stop Manchester walk today:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Morning: Foundation Coffee House',
            body: 'open half seven till six, for 12% cashback on artisan coffee and breakfast bowls',
          },
          {
            lead: 'Late morning: Unitom',
            body: '15% off design books and prints',
          },
          {
            lead: 'Afternoon: Siop Shop',
            body: 'a free doughnut with any speciality coffee',
          },
          {
            lead: 'Afternoon: Piccadilly Records',
            body: '£5 off vinyl records and independent releases when you spend £30 or more',
          },
        ],
      },
      {
        kind: 'paragraph',
        text: 'On typical spend, you could save around £13.96, with 8 minutes of walking between stops. Light showers, a high of 11 degrees and a 65% chance of rain, and all stops are indoors. This uses Google Maps data, with full hours and source links in the Rewards panel.',
      },
    ])

    // Same-day-part 2-stop walk without semicolons, including "and" inside venue names and commas inside offers
    const groupedNoSemicolon =
      'Your 2-stop Leeds walk today: afternoon at Village, open ten till half five, for 15% off books, zines, and prints and Manchester Craft and Design Centre for 2-for-1 on weekend maker studio workshops.'
    expect(parseAssistantMessageBlocks(groupedNoSemicolon)).toEqual([
      {
        kind: 'paragraph',
        text: 'Your 2-stop Leeds walk today:',
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Afternoon: Village',
            body: 'open ten till half five, for 15% off books, zines, and prints',
          },
          {
            lead: 'Afternoon: Manchester Craft and Design Centre',
            body: '2-for-1 on weekend maker studio workshops',
          },
        ],
      },
    ])
  })

  it('bolds full role-labelled Stop N (Role): Venue leads in both multi-line and flattened itineraries', () => {
    const multiLine = [
      "Here's your local high street walking plan for today in Manchester:",
      '- Stop 1 (Morning): Foundation Coffee House (12% cashback on artisan coffee and breakfast bowls, open 7:30am to 6pm), a 2-minute walk from Northern Quarter, Manchester.',
      '- Stop 2 (Late morning): UNITOM (15% off design books and prints, open 10am to 6pm), a 1-minute walk from Foundation Coffee House.',
    ].join('\n')

    expect(parseAssistantMessageBlocks(multiLine)).toEqual([
      {
        kind: 'paragraph',
        text: "Here's your local high street walking plan for today in Manchester:",
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Stop 1 (Morning): Foundation Coffee House',
            body: '(12% cashback on artisan coffee and breakfast bowls, open 7:30am to 6pm), a 2-minute walk from Northern Quarter, Manchester.',
          },
          {
            lead: 'Stop 2 (Late morning): UNITOM',
            body: '(15% off design books and prints, open 10am to 6pm), a 1-minute walk from Foundation Coffee House.',
          },
        ],
      },
    ])

    const flattenedRoleStops =
      "Here's your local high street walking plan for today in London: Stop 1 (Lunch): Koya Soho (£5 off handmade udon, open 12pm to 10:30pm). Stop 2 (Dinner): Barrafina Dean Street (10% cashback on tapas, open 5pm to 10:30pm)."
    expect(parseAssistantMessageBlocks(flattenedRoleStops)).toEqual([
      {
        kind: 'paragraph',
        text: "Here's your local high street walking plan for today in London:",
      },
      {
        kind: 'list',
        items: [
          {
            lead: 'Stop 1 (Lunch): Koya Soho',
            body: '(£5 off handmade udon, open 12pm to 10:30pm)',
          },
          {
            lead: 'Stop 2 (Dinner): Barrafina Dean Street',
            body: '(10% cashback on tapas, open 5pm to 10:30pm)',
          },
        ],
      },
    ])
  })

  it('strips explicit Markdown bold leads, preserves signed amounts and inline prose, and avoids false bolding on mixed or prose lists', () => {
    const markdownList = [
      'Local offers:',
      "- **Evelyn's Cafe Bar**: 15% off brunch and lunch dishes",
      '- **Foundation Coffee House** for 12% cashback on artisan coffee',
      '- **Siop Shop** (Free doughnut with any speciality coffee)',
      '- **UNITOM** (Northern Quarter): 15% off design books',
      '- Bundobust Manchester — £5 off Indian street food',
    ].join('\n')

    expect(parseAssistantMessageBlocks(markdownList)).toEqual([
      { kind: 'paragraph', text: 'Local offers:' },
      {
        kind: 'list',
        items: [
          { lead: "Evelyn's Cafe Bar", body: '15% off brunch and lunch dishes' },
          { lead: 'Foundation Coffee House', body: '12% cashback on artisan coffee' },
          { lead: 'Siop Shop', body: '(Free doughnut with any speciality coffee)' },
          { lead: 'UNITOM (Northern Quarter)', body: '15% off design books' },
          { lead: 'Bundobust Manchester', body: '£5 off Indian street food' },
        ],
      },
    ])

    // Negative amounts, colons inside intact bold spans, and ordinary leading emphasis stay inline
    // without splitting inside bold spans or stripping minus signs / "for"
    const signedAndProseBold = [
      'Balances:',
      '- **Current account** -£50.00',
      '- **Current account: £50** available',
      '- **Current account** for everyday bills',
      '- **Note** transfers take up to two hours',
    ].join('\n')

    expect(parseAssistantMessageBlocks(signedAndProseBold)).toEqual([
      { kind: 'paragraph', text: 'Balances:' },
      {
        kind: 'list',
        items: [
          { body: '**Current account** -£50.00' },
          { body: '**Current account: £50** available' },
          { body: '**Current account** for everyday bills' },
          { body: '**Note** transfers take up to two hours' },
        ],
      },
    ])

    // Inline bold inside an offer lookahead still recognizes the venue lead, and an earlier valid
    // offer connector beats a later colon ("hours: ten till six")
    const boldOfferAndLateColon = [
      'Offers:',
      '- Unitom for **15% off** books',
      '- Unitom for 15% off books, hours: ten till six',
    ].join('\n')
    expect(parseAssistantMessageBlocks(boldOfferAndLateColon)).toEqual([
      { kind: 'paragraph', text: 'Offers:' },
      {
        kind: 'list',
        items: [
          { lead: 'Unitom', body: '**15% off** books' },
          { lead: 'Unitom', body: '15% off books, hours: ten till six' },
        ],
      },
    ])

    // Combined Markdown markers inside Stop N (Role) and flattened no-dash lists are normalized cleanly
    const combinedRoleAndMd = [
      'Walking plan:',
      '- Stop 1 (Morning): **Siop Shop** (Free doughnut with any speciality coffee)',
      '- Stop 2 (Late morning): **UNITOM** (15% off design books)',
    ].join('\n')
    expect(parseAssistantMessageBlocks(combinedRoleAndMd)).toEqual([
      { kind: 'paragraph', text: 'Walking plan:' },
      {
        kind: 'list',
        items: [
          { lead: 'Stop 1 (Morning): Siop Shop', body: '(Free doughnut with any speciality coffee)' },
          { lead: 'Stop 2 (Late morning): UNITOM', body: '(15% off design books)' },
        ],
      },
    ])

    const flattenedNoDashMd =
      'Here are your local rewards near Northern Quarter: **UNITOM**: 15% off design books. **Siop Shop**: Free doughnut.'
    expect(parseAssistantMessageBlocks(flattenedNoDashMd)).toEqual([
      { kind: 'paragraph', text: 'Here are your local rewards near Northern Quarter:' },
      {
        kind: 'list',
        items: [
          { lead: 'UNITOM', body: '15% off design books.' },
          { lead: 'Siop Shop', body: 'Free doughnut.' },
        ],
      },
    ])

    // Mixed list containing a formatted colon sibling must NOT falsely split non-offer "for" bullets
    // (including bare £ amounts and bare percentages used in ordinary budgeting advice)
    const mixedProseBullets = [
      'Next steps:',
      '- Balance: £100',
      '- Budget for £100 a week.',
      '- Aim for 10% of your income.',
      '- Options for tomorrow',
      '- Call Netflix for help.',
      '- Ask me for a breakdown of your spending.',
      '- Save extra money for your deposit.',
      '- Set aside £200 for your emergency fund.',
      '- Open on Sunday for brunch',
    ].join('\n')

    expect(parseAssistantMessageBlocks(mixedProseBullets)).toEqual([
      { kind: 'paragraph', text: 'Next steps:' },
      {
        kind: 'list',
        items: [
          { lead: 'Balance', body: '£100' },
          { body: 'Budget for £100 a week.' },
          { body: 'Aim for 10% of your income.' },
          { body: 'Options for tomorrow' },
          { body: 'Call Netflix for help.' },
          { body: 'Ask me for a breakdown of your spending.' },
          { body: 'Save extra money for your deposit.' },
          { body: 'Set aside £200 for your emergency fund.' },
          { body: 'Open on Sunday for brunch' },
        ],
      },
    ])
  })

  it('parses inline **bold** segments safely while leaving unclosed or empty markers literal', () => {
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

  it('preserves all factual details for Wave 2 concise assist_rewards nearby and itinerary prose', () => {
    const nearbyProse =
      'Near Northern Quarter, Manchester for Saturday: Piccadilly Records (a 2-minute walk, open 10am to 6pm) for £5 off vinyl records and independent releases when you spend £30 or more; Foundation Coffee House for 12% cashback on artisan coffee and breakfast bowls; UNITOM for 15% off design books and prints; and Siop Shop for a free doughnut with any speciality coffee. This uses Google Maps data; full hours and source links are in the Rewards panel. Would you like details on any of these, or a walking itinerary?'
    const nearbyBlocks = parseAssistantMessageBlocks(nearbyProse)
    const nearbyJoined = nearbyBlocks
      .map((b) =>
        b.kind === 'paragraph'
          ? b.text
          : b.items.map((it) => `${it.lead ?? ''} ${it.body}`).join(' '),
      )
      .join(' ')
    for (const expectedFact of [
      'Piccadilly Records',
      '10am to 6pm',
      '£5 off vinyl records and independent releases when you spend £30 or more',
      'Foundation Coffee House',
      '12% cashback on artisan coffee and breakfast bowls',
      'UNITOM',
      '15% off design books and prints',
      'Siop Shop',
      'a free doughnut with any speciality coffee',
      'This uses Google Maps data',
      'Rewards panel',
    ]) {
      expect(nearbyJoined).toContain(expectedFact)
    }

    const itineraryProse =
      "Your 4-stop Manchester walk for Saturday: morning at Foundation Coffee House (a 2-minute walk from Northern Quarter, Manchester, open 8:30am to 6pm) for 12% cashback on artisan coffee and breakfast bowls; late morning at UNITOM for 15% off design books and prints; and afternoon at Siop Shop for a free doughnut with any speciality coffee and Piccadilly Records for £5 off vinyl records and independent releases when you spend £30 or more. Typical spend saves around £13.96, with 8 minutes of walking between stops (separate from getting to the first stop). Saturday weather is light showers with a high around 11 degrees Celsius, with a 65% chance of rain. All stops on this route are indoors if showers arrive. This uses Google Maps data; full hours and source links are in the Rewards panel."
    const itinBlocks = parseAssistantMessageBlocks(itineraryProse)
    const itinJoined = itinBlocks
      .map((b) =>
        b.kind === 'paragraph'
          ? b.text
          : b.items.map((it) => `${it.lead ?? ''} ${it.body}`).join(' '),
      )
      .join(' ')
    for (const expectedFact of [
      'Foundation Coffee House',
      '8:30am to 6pm',
      'UNITOM',
      'Siop Shop',
      'Piccadilly Records',
      '£13.96',
      '8 minutes of walking between stops',
      '11 degrees Celsius',
      '65% chance of rain',
      'This uses Google Maps data',
      'Rewards panel',
    ]) {
      expect(itinJoined).toContain(expectedFact)
    }
  })
})
