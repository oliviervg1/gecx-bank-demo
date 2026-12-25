import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, fireEvent, act, cleanup } from '@testing-library/react'
import App from '../App'
import { buildSandboxedSuggestionDoc } from '../workbench/ConciergeMessage'
import { installWebSocketSpy, type FakeSocketInstance } from './testHelpers'

let sockets: FakeSocketInstance[] = []
let restoreWS: (() => void) | null = null

const BANNED_TECHNICAL_TOKENS = [
  'gemini-composite-v2',
  'BidiRunSession',
  'before_model_callback',
  'Part.from_agent_transfer',
  'ui_view_state',
  'root_agent',
  'everyday_banking_agent',
  'savings_agent',
  'mortgage_agent',
  'rewards_agent',
  '16 kHz',
  'Worklet',
  'phase:',
  'seq:',
]

beforeEach(() => {
  const spy = installWebSocketSpy()
  sockets = spy.instances
  restoreWS = spy.restore
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  cleanup()
  restoreWS?.()
  restoreWS = null
  window.history.replaceState({}, '', '/')
})

describe('Executive ConciergePanel & full ui_view_state screen sync', () => {
  it('renders executive greeting on ready, mode-aware helper copy for ?ptt=0, calm Reconnect alert on error, and zero technical jargon', async () => {
    const { unmount } = render(<App />)

    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-exec' })
    })

    expect(document.title).toBe('Cloudbank — Home')
    expect(screen.getByText('How can I help today, Chloe?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'What local rewards are available?' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Help me plan a local high street walking itinerary.' }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('active-specialist-pill')).toBeNull()

    const attributeStrings: string[] = []
    for (const el of Array.from(document.querySelectorAll('[aria-label], [title]'))) {
      const aria = el.getAttribute('aria-label')
      const title = el.getAttribute('title')
      if (aria) attributeStrings.push(aria)
      if (title) attributeStrings.push(title)
    }
    const combinedVisibleAndA11y = `${document.body.textContent ?? ''} ${attributeStrings.join(' ')}`
    for (const token of BANNED_TECHNICAL_TOKENS) {
      expect(combinedVisibleAndA11y).not.toContain(token)
    }

    await act(async () => {
      ws.deliver({ type: 'error', message: 'upstream 1007 failed_precondition' })
    })
    const unavailable = screen.getByTestId('concierge-unavailable-state')
    expect(unavailable).toHaveAttribute('role', 'alert')
    expect(unavailable).toHaveTextContent(
      "We couldn't reach the concierge. Select Reconnect to try again.",
    )
    fireEvent.click(screen.getAllByRole('button', { name: 'Reconnect' })[0]!)
    expect(sockets.length).toBeGreaterThan(1)
    unmount()

    // Continuous mode (?ptt=0) renders hands-free helper copy instead of "Hold to talk".
    window.history.replaceState({}, '', '/?ptt=0')
    render(<App />)
    const wsCont = sockets[sockets.length - 1]!
    await act(async () => {
      wsCont.open()
      wsCont.deliver({ type: 'ready', sessionId: 'sess-cont' })
    })
    expect(screen.getByText(/start hands-free listening/i)).toBeInTheDocument()
  })

  it('drives every field of ui_view_state across all 5 tabs, updates document.title, and sandboxes search HTML with inner CSP', async () => {
    const doc = buildSandboxedSuggestionDoc('<div>chip</div>')
    expect(doc).toContain(
      `http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data: https:; form-action 'none';"`,
    )

    render(<App />)

    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-e2e' })
    })

    const input = screen.getByLabelText('Ask your Cloudbank concierge')
    expect(input).toHaveAttribute('maxLength', '8192')

    // 1. Spending overview + highlight_vendor + anomaly_by_vendor + polite navigation announcement
    await act(async () => {
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 1,
          page: 'spending',
          view: 'overview',
          period: 'this_month',
          highlight_vendor: 'Netflix',
          anomaly_by_vendor: { Netflix: 'unrecognised' },
        },
      })
    })
    expect(document.title).toBe('Cloudbank — Spending')
    expect(await screen.findByTestId('anomaly-status-badge')).toHaveTextContent(
      'Marked as not recognised',
    )
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Everyday Banking')
    expect(screen.getByTestId('ui-navigation-announcer')).toHaveTextContent(
      'Showing Spending: Overview',
    )

    // 2. Spending category + vendor subviews
    await act(async () => {
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 2,
          page: 'spending',
          view: 'category',
          period: 'last_month',
          category: 'coffee_shops',
        },
      })
    })
    expect(await screen.findByText(/Spending › Coffee shops/)).toBeInTheDocument()
    expect(screen.getByTestId('ui-navigation-announcer')).toHaveTextContent(
      'Showing Spending: Coffee shops',
    )

    await act(async () => {
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 3,
          page: 'spending',
          view: 'vendor',
          period: 'this_month',
          vendor: 'Tesco',
        },
      })
    })
    expect(await screen.findByText(/Spending › Tesco/)).toBeInTheDocument()

    // 3. Streaming partial sets aria-busy without spamming aria-live; final turn updates polite announcer once.
    await act(async () => {
      ws.deliver({
        type: 'text',
        partial: true,
        text: 'Your spend is £77.15 HIGHER than October and Netflix was FLAGGED.',
      })
    })
    const stream = screen.getByTestId('conversation-stream')
    expect(stream).toHaveAttribute('role', 'log')
    expect(stream).toHaveAttribute('aria-live', 'off')
    expect(stream).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByTestId('concierge-turn-announcer')).toHaveTextContent('')

    await act(async () => {
      ws.deliver({ type: 'interrupt' })
      ws.deliver({
        type: 'text',
        partial: false,
        text: 'To cancel Netflix in the UK, open Account settings or FREEZE your card (4.50% AER, no ERC via BACS or CHAPS).',
      })
      ws.deliver({
        type: 'search_suggestions',
        htmls: ['<div class="chip">how to cancel Netflix UK</div>'],
        webSearchQueries: ['how to cancel Netflix subscription UK'],
        citations: [
          { title: 'Evil URI', uri: 'javascript:alert(1)' },
          { title: 'Netflix Help Centre', uri: 'https://help.netflix.com/cancel' },
          { title: 'Duplicate Netflix', uri: 'https://help.netflix.com/en/node/407' },
          { title: 'Spotify Support', uri: 'https://support.spotify.com/uk/article/close-account/' },
          { title: 'Apple Support', uri: 'https://support.apple.com/en-gb/118428' },
          { title: 'Extra Help Page', uri: 'https://help.disneyplus.com/article/cancel' },
        ],
      })
      ws.deliver({
        type: 'turn_diagnostics',
        turnIndex: 1,
        agentTransfers: [{ targetAgent: 'everyday_banking_agent' }],
      })
      ws.deliver({ type: 'turn_complete', turnIndex: 1 })
    })

    expect(stream).toHaveAttribute('aria-busy', 'false')
    expect(screen.getByTestId('concierge-turn-announcer')).toHaveTextContent(
      'Cloudbank Concierge: To cancel Netflix in the UK, open Account settings or FREEZE your card (4.50% AER, no ERC via BACS or CHAPS).',
    )
    expect(stream.textContent).toContain('4.50% AER')

    const suggestionsBlock = screen.getByTestId('search-suggestions-block')
    expect(suggestionsBlock).toHaveTextContent(/Web search results/i)
    const iframe = stream.querySelector('iframe')
    expect(iframe).not.toBeNull()
    expect(iframe?.className).toContain('min-h-10')
    expect(iframe?.getAttribute('sandbox')).toBe('allow-popups allow-popups-to-escape-sandbox')
    const citationLinks = Array.from(suggestionsBlock.querySelectorAll('a'))
    expect(citationLinks).toHaveLength(3)
    expect(citationLinks.map((a) => ({ label: a.textContent, href: a.getAttribute('href') }))).toEqual([
      { label: 'Netflix Help Centre', href: 'https://help.netflix.com/cancel' },
      { label: 'Spotify Support', href: 'https://support.spotify.com/uk/article/close-account/' },
      { label: 'Apple Support', href: 'https://support.apple.com/en-gb/118428' },
    ])

    // 4. Savings, Mortgage, Profile, and Home sync
    await act(async () => {
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 4,
          page: 'savings',
          extra_monthly_pence: 4500,
          custom_target_pence: 1500000,
        },
      })
    })
    expect(document.title).toBe('Cloudbank — Savings')
    expect(await screen.findByText('Home Emergency Pot')).toBeInTheDocument()
    expect(screen.getByText('+£45.00/mo')).toBeInTheDocument()
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Savings')

    await act(async () => {
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 5,
          page: 'mortgage',
          subview: 'overpay',
          monthly_overpayment_pence: 20000,
          lump_sum_overpayment_pence: 500000,
        },
      })
    })
    expect(document.title).toBe('Cloudbank — Mortgage')
    expect(await screen.findByTestId('mortgage-overpay-view')).toBeInTheDocument()
    expect(screen.getByTestId('ui-navigation-announcer')).toHaveTextContent(
      'Showing Mortgage: Overpay',
    )

    await act(async () => {
      ws.deliver({ type: 'ui_state', state: { seq: 6, page: 'profile' } })
    })
    expect(document.title).toBe('Cloudbank — Profile')
    expect(await screen.findByText('Debit Card Controls')).toBeInTheDocument()

    await act(async () => {
      ws.deliver({ type: 'ui_state', state: { seq: 7, page: 'home' } })
    })
    expect(document.title).toBe('Cloudbank — Home')
    expect(await screen.findByText('Accounts Overview')).toBeInTheDocument()
  })

  it('suppresses concierge-turn-announcer when turn.hadAudio is true and alternates zero-width space on repeated text-only replies', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-audio-live' })
    })

    // 1. Text-only turn #1 -> announced cleanly without zero-width space.
    await act(async () => {
      ws.deliver({ type: 'transcript', text: 'Balance?', isFinal: true })
      ws.deliver({ type: 'text', partial: false, text: 'Your balance is £4,250.75.' })
      ws.deliver({ type: 'turn_complete', turnIndex: 1 })
    })
    const announcer = screen.getByTestId('concierge-turn-announcer')
    expect(announcer.textContent).toBe('Cloudbank Concierge: Your balance is £4,250.75.')

    // 2. Identical text-only turn #2 -> appends \u200B so screen readers announce the repeat!
    await act(async () => {
      ws.deliver({ type: 'transcript', text: 'Say that again', isFinal: true })
      ws.deliver({ type: 'text', partial: false, text: 'Your balance is £4,250.75.' })
      ws.deliver({ type: 'turn_complete', turnIndex: 2 })
    })
    expect(announcer.textContent).toBe('Cloudbank Concierge: Your balance is £4,250.75.\u200B')

    // 3. Spoken audio turn -> announcer text suppressed so screen readers do not talk over WebAudio TTS!
    await act(async () => {
      ws.deliver({ type: 'transcript', text: 'Read it aloud', isFinal: true })
      ws.deliver({ type: 'audio', data: 'AAAA' })
      ws.deliver({ type: 'text', partial: false, text: 'Your balance is £4,250.75.' })
      ws.deliver({ type: 'turn_complete', turnIndex: 3 })
    })
    expect(announcer.textContent).toBe('')
  })

  it('shows microphone permission guidance instead of connection error when mic is blocked on an open socket', async () => {
    const origMediaDevices = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: vi
          .fn()
          .mockRejectedValue(
            Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }),
          ),
      },
    })
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      currentTime = 0
      state = 'running'
      sampleRate = 48000
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      resume = vi.fn().mockResolvedValue(undefined)
      close = vi.fn().mockResolvedValue(undefined)
      createMediaStreamSource = vi.fn()
      createBuffer = vi.fn()
      createBufferSource = vi.fn()
      destination = {}
    }

    try {
      Object.assign(HTMLElement.prototype, {
        setPointerCapture: vi.fn(),
        releasePointerCapture: vi.fn(),
      })

      render(<App />)

      const ws = sockets[sockets.length - 1]!
      await act(async () => {
        ws.open()
        ws.deliver({ type: 'ready', sessionId: 'sess-mic-denied' })
      })

      const pill = screen.getByRole('button', { name: /Hold to talk/i })
      await act(async () => {
        fireEvent.pointerDown(pill, { pointerId: 1, button: 0 })
      })

      expect(screen.getByTestId('concierge-mic-blocked-state')).toHaveTextContent(
        /Allow microphone access in your browser to speak/i,
      )
      expect(screen.queryByTestId('concierge-unavailable-state')).toBeNull()

      const input = screen.getByLabelText('Ask your Cloudbank concierge')
      fireEvent.change(input, { target: { value: 'Show my savings pot' } })
      fireEvent.submit(input.closest('form')!)

      expect(sockets).toHaveLength(1)
      const textFrames = ws.sent
        .map((raw) => JSON.parse(raw) as { type: string; text?: string })
        .filter((m) => m.type === 'text')
      expect(textFrames).toEqual([{ type: 'text', text: 'Show my savings pot' }])
    } finally {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMediaDevices,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
    }
  })

  it('keeps mobile concierge drawer open across cross-page ServerUiState updates and closes on Escape', async () => {
    window.history.replaceState({}, '', '/?persona=tom')
    const { unmount } = render(<App />)

    const wsTom = sockets[sockets.length - 1]!
    await act(async () => {
      wsTom.open()
      wsTom.deliver({ type: 'ready', sessionId: 'sess-tom' })
    })

    expect(
      screen.getByRole('button', { name: 'How much could I borrow for my first home?' }),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Sarah/i }))
    const wsSarah = sockets[sockets.length - 1]!
    await act(async () => {
      wsSarah.open()
      wsSarah.deliver({ type: 'ready', sessionId: 'sess-sarah' })
    })
    expect(
      screen.getByRole('button', {
        name: 'What happens if I overpay my mortgage by £400 a month?',
      }),
    ).toBeInTheDocument()
    unmount()

    window.history.replaceState({}, '', '/?layout=mobile')
    render(<App />)
    const wsMob = sockets[sockets.length - 1]!
    await act(async () => {
      wsMob.open()
      wsMob.deliver({ type: 'ready', sessionId: 'sess-mob' })
    })

    expect(screen.getByRole('button', { name: 'Desktop View' })).toBeInTheDocument()
    const toggleBtn = screen.getByTestId('mobile-concierge-toggle')
    fireEvent.click(toggleBtn)
    expect(screen.getByTestId('mobile-concierge-drawer')).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { level: 1, name: 'Cloudbank Concierge' }),
    ).toBeInTheDocument()

    // Cross-page navigation from Home -> Spending MUST NOT close the mobile chat drawer!
    await act(async () => {
      wsMob.deliver({
        type: 'ui_state',
        state: { seq: 1, page: 'spending', view: 'subscriptions' },
      })
      wsMob.deliver({
        type: 'text',
        partial: false,
        text: 'You have 6 recurring charges this month totalling £1,731.90.',
      })
      wsMob.deliver({ type: 'turn_complete', turnIndex: 1 })
    })
    expect(screen.getByTestId('mobile-concierge-drawer')).toBeInTheDocument()
    expect(
      within(screen.getByTestId('turn-assistant')).getByText(/£1,731.90/),
    ).toBeInTheDocument()

    // Pressing Escape closes the drawer cleanly!
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('mobile-concierge-drawer')).toBeNull()
  })

  it('displays Session expired reload prompt and IAP sign-out link when pre-ready WS close receives 401 from /api/auth/ping', async () => {
    const origFetch = globalThis.fetch
    globalThis.fetch = vi
      .fn()
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        type: 'basic',
        json: () => Promise.resolve({ authenticated: true, auth_mode: 'gcip' }),
      } as Response)
      .mockResolvedValue({ status: 401, ok: false, type: 'basic' } as Response) as unknown as typeof fetch
    try {
      render(<App />)
      await act(async () => {
        await Promise.resolve()
        await Promise.resolve()
      })
      const ws = sockets[sockets.length - 1]!
      await act(async () => {
        ws.close()
        await Promise.resolve()
      })
      const unavailable = screen.getByTestId('concierge-unavailable-state')
      expect(unavailable).toHaveTextContent('Session expired')
      expect(unavailable).toHaveTextContent(
        'Your sign-in session has expired. Reload the page to sign in again.',
      )
      expect(screen.getAllByRole('button', { name: 'Reload page' }).length).toBeGreaterThanOrEqual(
        1,
      )
      expect(screen.getByTestId('auth-expired-signout-link')).toHaveAttribute(
        'href',
        '/?gcp-iap-mode=GCIP_SIGNOUT',
      )
    } finally {
      globalThis.fetch = origFetch
    }
  })

  it('preserves WCAG 2.1 SC 2.5.3 Label in Name on the responsive concierge toggle', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-label-in-name' })
    })

    const assertVisibleTextInAriaLabels = () => {
      for (const btn of Array.from(document.querySelectorAll('button[aria-label], a[aria-label]'))) {
        const aria = (btn.getAttribute('aria-label') ?? '').trim().toLowerCase()
        // Exclude screen-reader-only spans when computing visible label text
        const clone = btn.cloneNode(true) as HTMLElement
        for (const srOnly of Array.from(clone.querySelectorAll('.sr-only, [aria-hidden="true"]'))) {
          srOnly.remove()
        }
        const visible = (clone.textContent ?? '').replace(/\s+/g, ' ').trim().toLowerCase()
        if (visible) {
          expect(aria).toContain(visible)
        }
      }
    }

    expect(screen.queryByTestId('spacebar-shortcut-toggle')).toBeNull()
    assertVisibleTextInAriaLabels()

    const responsiveToggle = screen.getByTestId('responsive-concierge-toggle')
    expect(responsiveToggle).toHaveAttribute('aria-pressed', 'false')
    expect(responsiveToggle).toHaveAccessibleName('Concierge chat')
    fireEvent.click(responsiveToggle)
    expect(responsiveToggle).toHaveAttribute('aria-pressed', 'true')
    expect(responsiveToggle).toHaveAccessibleName('Concierge chat')
    assertVisibleTextInAriaLabels()
  })

  it('displays Local Rewards specialist pill, renders scannable formatted bullets in chat, and shows Google Maps sources exclusively in the left-hand Rewards panel', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-rewards-panel' })
    })

    const elevenSources = [
      ...Array.from({ length: 10 }, (_, idx) => ({
        title: `Local Venue ${idx + 1} on Google Maps`,
        uri: `https://maps.google.com/?cid=70000000${idx + 1}`,
        kind: 'place',
      })),
      {
        title: 'Manchester weather on Google Search',
        uri: 'https://www.google.com/search?q=weather+Manchester',
        kind: 'weather',
      },
    ]

    await act(async () => {
      ws.deliver({ type: 'transcript', text: 'Weekend plan?', isFinal: true })
      ws.deliver({
        type: 'ui_state',
        state: {
          seq: 1,
          page: 'rewards',
          rewards_view: 'itinerary',
          rewards_city: 'Manchester',
          maps_sources: elevenSources,
        },
      })
      ws.deliver({
        type: 'text',
        partial: false,
        text: 'Here is your Saturday plan:\n- Stop 1: Siop Shop (10% off coffee).\n- Stop 2: Frog Flowers (10% off bouquets).\n\nThis uses Google Maps data; source links are in the Rewards panel.',
      })
      ws.deliver({ type: 'turn_complete', turnIndex: 1 })
    })

    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Local Rewards')
    // Formatted bullets render inside the concierge message bubble
    const formatted = screen.getByTestId('assistant-formatted-content')
    expect(within(formatted).getAllByRole('listitem')).toHaveLength(2)

    // Chat panel stays clean: Google Maps source links render ONLY in the left-hand Rewards panel
    expect(screen.queryByTestId('maps-sources-block')).toBeNull()
    const rewardsSources = screen.getByTestId('rewards-page-maps-sources')
    expect(within(rewardsSources).getAllByRole('link')).toHaveLength(11)
    expect(
      within(rewardsSources).getByRole('link', { name: /Manchester weather on Google Search/i }),
    ).toHaveAttribute('href', 'https://www.google.com/search?q=weather+Manchester')
  })

  it('renders explicit bullets and inline **bold** cleanly and surfaces ServerSessionExpired across empty and populated transcripts', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-voice-bolding' })
    })

    // 1. Empty transcript: idle pause renders "Session paused" without reload button
    await act(async () => {
      ws.deliver({ type: 'session_expired', message: 'Session paused due to inactivity' })
    })
    const idleEmpty = screen.getByTestId('concierge-paused-state')
    expect(idleEmpty).toHaveTextContent('Session paused')
    expect(idleEmpty).toHaveTextContent(/Session paused due to inactivity/)
    expect(within(idleEmpty).queryByRole('button', { name: 'Reload page' })).toBeNull()

    // Reconnect fresh to test populated transcript formatting + populated paused banner
    await act(async () => {
      const input = screen.getByLabelText('Ask your Cloudbank concierge')
      fireEvent.change(input, { target: { value: 'balance' } })
      fireEvent.submit(input.closest('form')!)
    })
    const ws3 = sockets[sockets.length - 1]!
    await act(async () => {
      ws3.open()
      ws3.deliver({ type: 'ready', sessionId: 'sess-voice-bolding-3' })
      ws3.deliver({
        type: 'text',
        partial: false,
        text: 'Your balance is **£4,250.75** today.',
      })
      ws3.deliver({ type: 'turn_complete', turnIndex: 1 })
    })

    let allFormatted = screen.getAllByTestId('assistant-formatted-content')
    let latest = allFormatted[allFormatted.length - 1]!
    expect(latest.querySelector('strong')?.textContent).toBe('£4,250.75')
    expect(latest.textContent).not.toContain('**')
    expect(screen.getByTestId('concierge-turn-announcer').textContent).toBe(
      'Cloudbank Concierge: Your balance is £4,250.75 today.',
    )

    await act(async () => {
      ws3.deliver({ type: 'transcript', text: 'summary', isFinal: true })
      ws3.deliver({
        type: 'text',
        partial: false,
        text: 'Balances:\n- **Current account** -£50.00\n- **Current account: £50** available\n- **Unitom** for **15% off** books\n- Stop 1 (Morning): **Siop Shop** (Free doughnut)',
      })
      ws3.deliver({ type: 'turn_complete', turnIndex: 2 })
    })

    allFormatted = screen.getAllByTestId('assistant-formatted-content')
    latest = allFormatted[allFormatted.length - 1]!
    const summaryItems = within(latest).getAllByRole('listitem')
    expect(summaryItems).toHaveLength(4)
    expect(summaryItems[0]!.textContent).toContain('Current account -£50.00')
    expect(summaryItems[0]!.querySelector('strong')?.textContent).toBe('Current account')
    expect(summaryItems[1]!.textContent).toContain('Current account: £50 available')
    expect(summaryItems[1]!.querySelector('strong')?.textContent).toBe('Current account: £50')
    expect(
      Array.from(summaryItems[2]!.querySelectorAll('strong')).map((el) => el.textContent),
    ).toEqual(['Unitom', '15% off'])
    expect(
      Array.from(summaryItems[3]!.querySelectorAll('strong')).map((el) => el.textContent),
    ).toEqual(['Siop Shop'])
    expect(latest.textContent).not.toContain('**')

    // 2. Populated transcript: idle expiry shows paused banner (no reload button)
    await act(async () => {
      ws3.deliver({ type: 'session_expired', message: 'Session paused due to inactivity' })
    })
    const idlePopulated = screen.getByTestId('concierge-paused-banner')
    expect(idlePopulated).toHaveTextContent(/Session paused due to inactivity/)
    expect(within(idlePopulated).queryByRole('button', { name: 'Reload page' })).toBeNull()
  })

  it('gives paused expiry priority over micDenied in both empty and populated transcripts (F6)', async () => {
    const origMediaDevices = navigator.mediaDevices
    const origAudioCtx = globalThis.AudioContext
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockRejectedValue(
          Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }),
        ),
      },
    })
    ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = class {
      state = 'running'
      sampleRate = 48000
      audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) }
      resume = vi.fn().mockResolvedValue(undefined)
      close = vi.fn().mockResolvedValue(undefined)
      createMediaStreamSource = vi.fn()
      createBuffer = vi.fn()
      createBufferSource = vi.fn()
      destination = {}
    }

    try {
      Object.assign(HTMLElement.prototype, {
        setPointerCapture: vi.fn(),
        releasePointerCapture: vi.fn(),
      })

      render(<App />)

      // 1. Empty transcript: micDenied followed by session_expired shows paused notice (not mic-blocked state)
      const ws1 = sockets[sockets.length - 1]!
      await act(async () => {
        ws1.open()
        ws1.deliver({ type: 'ready', sessionId: 'sess-mic-paused-empty' })
      })
      const pill = screen.getByRole('button', { name: /Hold to talk/i })
      await act(async () => {
        fireEvent.pointerDown(pill, { pointerId: 1, button: 0 })
      })
      expect(screen.getByTestId('concierge-mic-blocked-state')).toBeInTheDocument()

      await act(async () => {
        ws1.deliver({
          type: 'session_expired',
          message: 'Session paused due to inactivity',
        })
      })
      expect(screen.queryByTestId('concierge-mic-blocked-state')).toBeNull()
      const emptyPaused = screen.getByTestId('concierge-paused-state')
      expect(emptyPaused).toHaveTextContent('Session paused')
      expect(emptyPaused).toHaveTextContent(/Session paused due to inactivity/)

      // 2. Populated transcript: micDenied followed by idle expiry shows paused banner (not mic-blocked banner)
      const input = screen.getByLabelText('Ask your Cloudbank concierge')
      await act(async () => {
        fireEvent.change(input, { target: { value: 'Show my balance' } })
        fireEvent.submit(input.closest('form')!)
      })
      const ws2 = sockets[sockets.length - 1]!
      await act(async () => {
        ws2.open()
        ws2.deliver({ type: 'ready', sessionId: 'sess-mic-paused-populated' })
        ws2.deliver({ type: 'text', partial: false, text: 'Your balance is £4,250.75.' })
        ws2.deliver({ type: 'turn_complete', turnIndex: 1 })
      })
      await act(async () => {
        fireEvent.pointerDown(screen.getByRole('button', { name: /Hold to talk/i }), {
          pointerId: 2,
          button: 0,
        })
      })
      expect(screen.getByTestId('concierge-mic-blocked-banner')).toBeInTheDocument()

      await act(async () => {
        ws2.deliver({ type: 'session_expired', message: 'Session paused due to inactivity' })
      })
      expect(screen.queryByTestId('concierge-mic-blocked-banner')).toBeNull()
      expect(screen.getByTestId('concierge-paused-banner')).toHaveTextContent(
        /Session paused due to inactivity/,
      )
    } finally {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMediaDevices,
      })
      ;(globalThis as unknown as { AudioContext: unknown }).AudioContext = origAudioCtx
    }
  })

  it('updates specialist pill from turn_diagnostics even while staying on another page and clears on return to root_agent', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-specialist' })
      ws.deliver({
        type: 'ui_state',
        state: { seq: 1, page: 'spending', view: 'overview' },
      })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Everyday Banking')

    // Transfer to mortgage_agent without emitting a new ui_state immediately updates the pill.
    await act(async () => {
      ws.deliver({
        type: 'turn_diagnostics',
        turnIndex: 1,
        agentTransfers: [
          {
            targetAgent: 'projects/demo/locations/us/apps/app/agents/opaque-uuid',
            displayName: 'mortgage_agent',
          },
        ],
      })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Mortgages')

    // Opaque unknown transfer targets do not clobber the active specialist label.
    await act(async () => {
      ws.deliver({
        type: 'turn_diagnostics',
        turnIndex: 2,
        agentTransfers: [{ targetAgent: 'projects/demo/locations/us/apps/app/agents/unknown-123' }],
      })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Mortgages')

    // Returning to root_agent clears the specialist pill cleanly.
    await act(async () => {
      ws.deliver({
        type: 'turn_diagnostics',
        turnIndex: 3,
        agentTransfers: [{ targetAgent: 'root_agent' }],
      })
    })
    expect(screen.queryByTestId('active-specialist-pill')).toBeNull()

    // Same-ID GoAway resume preserves active specialist; replacement ID or expiry -> fresh session resets to root.
    await act(async () => {
      ws.deliver({ type: 'ui_state', state: { seq: 2, page: 'spending', view: 'overview' } })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Everyday Banking')

    await act(async () => {
      ws.deliver({ type: 'go_away', sessionId: 'sess-specialist' })
    })
    const wsSame = sockets[sockets.length - 1]!
    await act(async () => {
      wsSame.open()
      wsSame.deliver({ type: 'ready', sessionId: 'sess-specialist' })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Everyday Banking')

    await act(async () => {
      wsSame.deliver({ type: 'go_away', sessionId: 'sess-specialist' })
    })
    const wsReplacement = sockets[sockets.length - 1]!
    await act(async () => {
      wsReplacement.open()
      wsReplacement.deliver({ type: 'ready', sessionId: 'sess-replacement' })
    })
    expect(screen.queryByTestId('active-specialist-pill')).toBeNull()

    await act(async () => {
      wsReplacement.deliver({ type: 'ui_state', state: { seq: 1, page: 'savings' } })
    })
    expect(screen.getByTestId('active-specialist-pill')).toHaveTextContent('Savings')

    await act(async () => {
      wsReplacement.deliver({ type: 'session_expired', message: 'Session paused' })
    })
    expect(screen.queryByTestId('active-specialist-pill')).toBeNull()
  })

  it('marks discarded queued text as not sent on pre-ready close and does not auto-replay on manual Reconnect', async () => {
    render(<App />)
    const ws1 = sockets[sockets.length - 1]!

    const input = screen.getByLabelText('Ask your Cloudbank concierge') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'Queued before timeout' } })
    fireEvent.submit(input.closest('form')!)
    expect(screen.getByTestId('concierge-queued-indicator')).toBeInTheDocument()

    // Socket closes before ready -> queued text is discarded and marked as not sent.
    await act(async () => {
      ws1.close()
    })
    expect(screen.queryByTestId('concierge-queued-indicator')).toBeNull()
    expect(screen.getByTestId('turn-not-sent-note')).toHaveTextContent(
      'Not sent. Resubmit after reconnecting.',
    )

    // Manual Reconnect starts fresh without replaying the discarded message.
    fireEvent.click(screen.getAllByRole('button', { name: 'Reconnect' })[0]!)
    const ws2 = sockets[sockets.length - 1]!
    await act(async () => {
      ws2.open()
      ws2.deliver({ type: 'ready', sessionId: 'sess-after-reconnect' })
    })
    const replayedTexts = ws2.sent
      .map((raw) => JSON.parse(raw) as { type: string; text?: string })
      .filter((m) => m.type === 'text')
    expect(replayedTexts).toEqual([])
    expect(screen.getByTestId('turn-not-sent-note')).toHaveTextContent(
      'Not sent. Resubmit after reconnecting.',
    )
  })

  it('preserves draft text and disables duplicate submits while a message is already queued during connecting', async () => {
    render(<App />)
    const ws = sockets[sockets.length - 1]!

    // Submit first message while socket is still connecting.
    const input = screen.getByLabelText('Ask your Cloudbank concierge') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'First queued question' } })
    fireEvent.submit(input.closest('form')!)
    expect(input.value).toBe('')
    expect(screen.getByTestId('concierge-queued-indicator')).toHaveTextContent(
      /your message will send once connected/i,
    )

    // Typing a second question while still connecting keeps Send disabled and preserves the draft.
    fireEvent.change(input, { target: { value: 'Second follow-up draft' } })
    const sendBtn = screen.getByRole('button', { name: 'Send message' })
    expect(sendBtn).toBeDisabled()
    fireEvent.submit(input.closest('form')!)
    expect(input.value).toBe('Second follow-up draft')
    expect(screen.getAllByTestId('turn-user')).toHaveLength(1)

    // Opening the socket flushes only the first queued message and re-enables submitting the draft.
    await act(async () => {
      ws.open()
      ws.deliver({ type: 'ready', sessionId: 'sess-queued' })
    })
    expect(screen.queryByTestId('concierge-queued-indicator')).toBeNull()
    expect(sendBtn).not.toBeDisabled()
    expect(input.value).toBe('Second follow-up draft')
    const sentText = ws.sent
      .map((raw) => JSON.parse(raw) as { type: string; text?: string })
      .filter((m) => m.type === 'text')
    expect(sentText).toEqual([{ type: 'text', text: 'First queued question' }])

    // Switching customer persona clears any unsent draft so it cannot be sent to the next persona.
    fireEvent.click(screen.getByRole('button', { name: /Sarah/i }))
    const sarahInput = screen.getByLabelText('Ask your Cloudbank concierge') as HTMLInputElement
    expect(sarahInput.value).toBe('')
  })
})
