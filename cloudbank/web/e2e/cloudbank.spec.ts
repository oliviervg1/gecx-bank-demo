import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const WEB_DIR = fileURLToPath(new URL('..', import.meta.url))
const E2E_DIR = fileURLToPath(new URL('.', import.meta.url))

function stripProxyEnv(extra: Record<string, string> = {}): Record<string, string> {
  const clean = Object.fromEntries(
    Object.entries(process.env).filter(
      (entry): entry is [string, string] =>
        typeof entry[1] === 'string' && !entry[0].startsWith('PROXY_'),
    ),
  )
  return { ...clean, ...extra }
}

function spawnProxyScript(
  scriptName: string,
  extraEnv: Record<string, string> = {},
): ChildProcess {
  return spawn(
    'uv',
    ['--directory', '../proxy', 'run', '--locked', 'python', `${E2E_DIR}/${scriptName}`],
    {
      cwd: WEB_DIR,
      env: stripProxyEnv(extraEnv),
      stdio: 'pipe',
    },
  )
}

function reserveLoopbackPort(): Promise<number> {
  return new Promise((resolvePort, rejectPort) => {
    const srv = createServer()
    srv.once('error', rejectPort)
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address()
      const port = typeof addr === 'object' && addr ? addr.port : 0
      srv.close((err) => (err ? rejectPort(err) : resolvePort(port)))
    })
  })
}

function captureChildStderr(child: ChildProcess, maxChars = 4000): () => string {
  let stderrBuf = ''
  child.stderr?.on('data', (chunk: Buffer) => {
    if (stderrBuf.length < maxChars) {
      stderrBuf += chunk.toString('utf-8').slice(0, maxChars - stderrBuf.length)
    }
  })
  return () => stderrBuf.trim()
}

async function waitForHttpReady(
  url: string,
  options?: { child?: ChildProcess; getStderr?: () => string; timeoutMs?: number },
): Promise<void> {
  const { child, getStderr, timeoutMs = 15_000 } = options ?? {}
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (child && (child.exitCode !== null || child.signalCode !== null)) {
      const detail = getStderr?.()
      throw new Error(
        `Process exited early (code=${String(child.exitCode)}, signal=${String(child.signalCode)}) while waiting for ${url}${detail ? `\n${detail}` : ''}`,
      )
    }
    const remainingMs = deadline - Date.now()
    if (remainingMs <= 0) break
    try {
      const resp = await fetch(url, {
        signal: AbortSignal.timeout(Math.min(2_000, remainingMs)),
      })
      if (resp.status < 500) return
    } catch {
      // Server still starting.
    }
    await new Promise((r) => setTimeout(r, 150))
  }
  const detail = getStderr?.()
  throw new Error(`Timed out waiting for ${url}${detail ? `\n${detail}` : ''}`)
}

async function waitForStdoutPrefix(
  child: ChildProcess,
  prefix: string,
  timeoutMs = 15_000,
): Promise<string> {
  return new Promise((resolveLine, rejectLine) => {
    let buffer = ''
    let stderrBuf = ''
    const timer = setTimeout(() => {
      rejectLine(new Error(`Timed out waiting for '${prefix}' (stderr: ${stderrBuf})`))
    }, timeoutMs)

    child.stderr?.on('data', (chunk: Buffer) => {
      stderrBuf += chunk.toString('utf-8')
    })
    child.stdout?.on('data', (chunk: Buffer) => {
      buffer += chunk.toString('utf-8')
      for (const line of buffer.split('\n')) {
        if (line.startsWith(prefix)) {
          clearTimeout(timer)
          resolveLine(line.slice(prefix.length).trim())
          return
        }
      }
    })
    child.once('exit', (code) => {
      clearTimeout(timer)
      rejectLine(new Error(`Process exited early with code ${code} (stderr: ${stderrBuf})`))
    })
  })
}

function stopChild(child: ChildProcess): Promise<void> {
  return new Promise((resolveStop) => {
    if (child.exitCode !== null || child.killed) {
      resolveStop()
      return
    }
    const timer = setTimeout(() => {
      child.kill('SIGKILL')
      resolveStop()
    }, 3_000)
    child.once('exit', () => {
      clearTimeout(timer)
      resolveStop()
    })
    child.kill('SIGTERM')
  })
}

async function waitForPageTransitionSettled(page: Page): Promise<void> {
  await expect
    .poll(async () =>
      page.evaluate(() => {
        const main = document.getElementById('main-content')
        if (!main) return false
        const heading = main.querySelector('h1')
        if (!heading) return false
        // CSS opacity is non-inherited; walk ancestors so a mid-fade .cb-page-transition
        // wrapper does not lower effective text contrast during axe-core scans.
        for (let el: HTMLElement | null = heading; el !== null; el = el.parentElement) {
          const opacity = Number.parseFloat(window.getComputedStyle(el).opacity)
          if (!Number.isFinite(opacity) || opacity < 0.99) return false
        }
        const transitions = Array.from(document.querySelectorAll<HTMLElement>('.cb-page-transition'))
        return transitions.every((el) => {
          const opacity = Number.parseFloat(window.getComputedStyle(el).opacity)
          if (!Number.isFinite(opacity) || opacity < 0.99) return false
          return el.getAnimations().every((anim) => anim.playState !== 'running')
        })
      }),
    )
    .toBe(true)
}

async function expectZeroAxeViolations(page: Page, contextLabel: string): Promise<void> {
  await waitForPageTransitionSettled(page)
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze()
  const summary = results.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.map((n) => ({
      target: n.target,
      failureSummary: n.failureSummary,
    })),
  }))
  expect(summary, `Expected 0 WCAG 2.1 AA violations on ${contextLabel}`).toEqual([])
}

async function expectNoDesktopDocumentOverflow(page: Page, contextLabel: string): Promise<void> {
  const { scrollHeight, innerHeight } = await page.evaluate(() => ({
    scrollHeight: document.documentElement.scrollHeight,
    innerHeight: window.innerHeight,
  }))
  expect(
    scrollHeight,
    `Expected no outer document scroll overflow on ${contextLabel} (scrollHeight=${scrollHeight}, innerHeight=${innerHeight})`,
  ).toBeLessThanOrEqual(innerHeight)
}

test.describe('Cloudbank live proxy E2E and WCAG 2.1 AA suite', () => {
  test('syncs Tier 1 ui_view_state, numerical screen/speech parity, live announcements, sandboxed search chips, and GoAway resume', async ({
    page,
  }) => {
    const startFrames: Array<{
      sessionId?: string
      lastUiSeq?: number
    }> = []
    const readySessionIds: string[] = []
    const goAwaySessionIds: string[] = []
    const uiStateFrames: Array<{ seq: number; page: string }> = []

    page.on('websocket', (ws) => {
      if (!ws.url().includes('/ws/agent')) return
      ws.on('framesent', ({ payload }) => {
        if (typeof payload !== 'string') return
        try {
          const parsed = JSON.parse(payload) as Record<string, unknown>
          if (parsed.type === 'start') {
            startFrames.push({
              sessionId: typeof parsed.sessionId === 'string' ? parsed.sessionId : undefined,
              lastUiSeq: typeof parsed.lastUiSeq === 'number' ? parsed.lastUiSeq : undefined,
            })
          }
        } catch {
          // Ignore non-JSON frames
        }
      })
      ws.on('framereceived', ({ payload }) => {
        if (typeof payload !== 'string') return
        try {
          const parsed = JSON.parse(payload) as Record<string, unknown>
          if (parsed.type === 'ready' && typeof parsed.sessionId === 'string') {
            readySessionIds.push(parsed.sessionId)
          } else if (parsed.type === 'go_away' && typeof parsed.sessionId === 'string') {
            goAwaySessionIds.push(parsed.sessionId)
          } else if (parsed.type === 'ui_state' && parsed.state && typeof parsed.state === 'object') {
            const st = parsed.state as Record<string, unknown>
            if (typeof st.seq === 'number' && typeof st.page === 'string') {
              uiStateFrames.push({ seq: st.seq, page: st.page })
            }
          }
        } catch {
          // Ignore non-JSON frames
        }
      })
    })

    await page.goto('/')
    await expect(page).toHaveTitle('Cloudbank — Home')

    const pill = page.locator('[data-concierge-pill="true"]')
    await expect(pill).toContainText('Hold to talk')

    const input = page.getByLabel('Ask your Cloudbank concierge')
    await input.fill('Which recurring subscriptions am I paying for, and how do I cancel Netflix?')
    await page.getByRole('button', { name: 'Send message' }).click()

    // Tier 1 ServerUiState navigates from Home to Spending -> Subscriptions and highlights Netflix.
    const spendingTab = page
      .getByRole('navigation', { name: 'Primary banking navigation' })
      .getByRole('button', { name: 'Spending' })
    await expect(spendingTab).toHaveAttribute('aria-current', 'page')
    await expect(page).toHaveTitle('Cloudbank — Spending')
    await expect(page.getByRole('heading', { name: 'Spending › Subscriptions' })).toBeVisible()

    // Left-pane figures match canonical chloe.json (£1,731.90 across 6 recurring charges, Netflix £45.00).
    const bankingPane = page.getByRole('region', { name: 'Cloudbank Personal Banking' })
    await expect(bankingPane).toContainText('£1,731.90')
    await expect(bankingPane).toContainText('6 recurring charges')

    const netflixRow = page.locator('[data-highlighted="true"]').filter({ hasText: 'Netflix' })
    await expect(netflixRow).toBeVisible()
    await expect(netflixRow).toContainText('£45.00')

    // Polite live-region announcers update once with clean sanitized text (no <warm> or <positive> tags)
    // and exact numerical parity with the left-hand screen.
    await expect(page.getByTestId('ui-navigation-announcer')).toHaveText(
      'Showing Spending: Subscriptions',
    )
    await expect(page.getByTestId('concierge-turn-announcer')).toContainText(
      'Cloudbank Concierge: You have 6 recurring charges this month totalling £1,731.90, including Netflix at £45.00.',
    )
    await expect(page.getByTestId('concierge-turn-announcer')).not.toContainText('<warm>')
    await expect(page.getByTestId('concierge-turn-announcer')).not.toContainText('<positive>')
    await expect(page.getByTestId('active-specialist-pill')).toHaveText('Everyday Banking')

    // Sandboxed Google Search web-result suggestions iframe + validated official help citation chip.
    const searchBlock = page.getByTestId('search-suggestions-block')
    await expect(searchBlock).toBeVisible()
    await expect(searchBlock).toContainText('Web search results')
    const suggestionIframe = searchBlock.locator(
      'iframe[title="Google Search web result suggestion 1"]',
    )
    await expect(suggestionIframe).toBeVisible()
    await expect(suggestionIframe).toHaveAttribute(
      'sandbox',
      'allow-popups allow-popups-to-escape-sandbox',
    )
    const citationLink = searchBlock.getByRole('link', { name: /How to cancel Netflix/i })
    await expect(citationLink).toHaveAttribute('href', 'https://help.netflix.com/en/node/407')

    // Mixed-product transition (Spending -> real assist_rewards -> Savings + GoAway -> Mortgage -> real assist_rewards -> Spending)
    // proving a single unified monotonic seq counter across simulated banking turns, real assist_rewards, and GoAway resume.
    await input.fill('What local rewards are available?')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page).toHaveTitle('Cloudbank — Local Rewards')
    await expect(page.getByTestId('active-specialist-pill')).toHaveText('Local Rewards')

    // ServerGoAway seamless session resume preserving turns and monotonic lastUiSeq cursor.
    await input.fill('trigger goaway')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByRole('heading', { name: 'Home Emergency Pot' })).toBeVisible()
    await expect(page).toHaveTitle('Cloudbank — Savings')
    await expect(pill).toContainText('Hold to talk')
    await expect(page.getByTestId('turn-assistant')).toHaveCount(3)

    await input.fill('confirm resumed')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByRole('heading', { name: 'Your Mortgage' })).toBeVisible()
    await expect(page).toHaveTitle('Cloudbank — Mortgage')
    await expect(page.getByRole('tab', { name: 'Fixed Rates' })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    // Real assist_rewards after GoAway resume advances shared seq cleanly, and a subsequent simulated Spending turn still applies!
    await input.fill('Build a walking itinerary for restaurants in London for lunch and dinner.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page).toHaveTitle('Cloudbank — Local Rewards')
    await expect(page.getByTestId('rewards-itinerary-stop-role')).toHaveCount(2)

    await input.fill('Give me a quick look at my spending this month.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page).toHaveTitle('Cloudbank — Spending')
    await expect(page.getByRole('heading', { name: 'Spending', exact: true })).toBeVisible()

    // Wire-level proof: GoAway resumed the exact same sessionId with the last pre-GoAway seq,
    // dropped the stale pre-GoAway seq on resume, and advanced monotonic seq across all 6 turns.
    expect(startFrames).toHaveLength(2)
    expect(readySessionIds).toHaveLength(2)
    expect(goAwaySessionIds).toEqual([readySessionIds[0]])
    expect(startFrames[0]).toEqual({
      sessionId: undefined,
      lastUiSeq: undefined,
    })
    expect(startFrames[1]).toEqual({
      sessionId: readySessionIds[0],
      lastUiSeq: 3,
    })
    expect(readySessionIds[1]).toBe(readySessionIds[0])
    expect(uiStateFrames).toEqual([
      { seq: 1, page: 'spending' },
      { seq: 2, page: 'rewards' },
      { seq: 3, page: 'savings' },
      { seq: 4, page: 'mortgage' },
      { seq: 5, page: 'rewards' },
      { seq: 6, page: 'spending' },
    ])
  })

  test('renders card-freeze Toast strictly inside viewport bounds on Profile page', async ({
    page,
  }) => {
    await page.goto('/')
    await expect(page.locator('[data-concierge-pill="true"]')).toContainText('Hold to talk')

    await page
      .getByRole('navigation', { name: 'Primary banking navigation' })
      .getByRole('button', { name: 'Profile' })
      .click()
    await expect(page.getByRole('heading', { name: 'Chloe Williams' })).toBeVisible()

    await page.getByRole('button', { name: 'Freeze card' }).click()

    const toast = page.locator('[data-toast]')
    await expect(toast).toBeVisible()
    await expect(toast).toContainText('Your debit card is frozen.')

    const viewport = page.viewportSize()
    expect(viewport).not.toBeNull()
    const box = await toast.boundingBox()
    expect(box).not.toBeNull()
    if (viewport && box) {
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.y).toBeGreaterThanOrEqual(0)
      expect(box.width).toBeGreaterThan(0)
      expect(box.height).toBeGreaterThan(0)
      expect(box.x + box.width).toBeLessThanOrEqual(viewport.width)
      expect(box.y + box.height).toBeLessThanOrEqual(viewport.height)
    }

    await page.getByRole('button', { name: 'Unfreeze' }).click()
    await expect(toast).toContainText('Your debit card is unfrozen.')
  })

  test('supports SkipLink, SegmentedTabs roving tabIndex, PTT toggle-to-talk, ?ptt=0 continuous mode, and sign-out', async ({
    page,
  }) => {
    let sentAudioFrames = 0
    page.on('websocket', (ws) => {
      ws.on('framesent', ({ payload }) => {
        if (typeof payload === 'string' && payload.includes('"type":"audio"')) {
          sentAudioFrames += 1
        }
      })
    })
    await page.goto('/')
    const pill = page.locator('[data-concierge-pill="true"]')
    await expect(pill).toContainText('Hold to talk')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')

    // 1. SkipLink focus jump to #main-content
    await page.keyboard.press('Tab')
    const skipLink = page.getByRole('link', { name: 'Skip to main content' })
    await expect(skipLink).toBeFocused()
    await page.keyboard.press('Enter')
    const focusedMainId = await page.evaluate(() => document.activeElement?.id ?? '')
    expect(focusedMainId).toBe('main-content')

    // 2. SegmentedTabs ArrowRight / ArrowLeft / Home / End roving tabIndex on Mortgage page
    await page
      .getByRole('navigation', { name: 'Primary banking navigation' })
      .getByRole('button', { name: 'Mortgage' })
      .click()
    const overviewTab = page.getByRole('tab', { name: 'Overview' })
    const overpayTab = page.getByRole('tab', { name: 'Overpay' })
    const ratesTab = page.getByRole('tab', { name: 'Fixed Rates' })

    await expect(overviewTab).toHaveAttribute('aria-selected', 'true')
    await expect(overviewTab).toHaveAttribute('tabindex', '0')
    await expect(overpayTab).toHaveAttribute('tabindex', '-1')
    await expect(ratesTab).toHaveAttribute('tabindex', '-1')

    await overviewTab.focus()
    await page.keyboard.press('ArrowRight')
    await expect(overpayTab).toBeFocused()
    await expect(overpayTab).toHaveAttribute('aria-selected', 'true')
    await expect(overpayTab).toHaveAttribute('tabindex', '0')
    await expect(overviewTab).toHaveAttribute('tabindex', '-1')

    await page.keyboard.press('End')
    await expect(ratesTab).toBeFocused()
    await expect(ratesTab).toHaveAttribute('aria-selected', 'true')

    await page.keyboard.press('Home')
    await expect(overviewTab).toBeFocused()
    await expect(overviewTab).toHaveAttribute('aria-selected', 'true')

    await page.keyboard.press('ArrowLeft')
    await expect(ratesTab).toBeFocused()
    await expect(ratesTab).toHaveAttribute('aria-selected', 'true')

    // 3. Pointer press-and-hold and Enter toggle-to-talk on ConciergePill toggling aria-pressed;
    //    spoken replies suppress concierge-turn-announcer so screen readers do not talk over TTS.
    const pillBox = await pill.boundingBox()
    expect(pillBox).not.toBeNull()
    const audioBeforeHold = sentAudioFrames
    await page.mouse.move(pillBox!.x + pillBox!.width / 2, pillBox!.y + pillBox!.height / 2)
    await page.mouse.down()
    await expect(pill).toHaveAttribute('aria-pressed', 'true')
    await expect(pill).toContainText('Release to send')
    await expect.poll(() => sentAudioFrames).toBeGreaterThan(audioBeforeHold)
    await page.mouse.up()
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
    await expect(pill).toContainText('Hold to talk', { timeout: 10_000 })
    await expect(page.getByTestId('conversation-stream')).toContainText('£4,250.75')
    await expect(page.getByTestId('concierge-turn-announcer')).toHaveText('')

    // Wait briefly so the wire audio gap (>450 ms) arms the next voice utterance
    await page.waitForTimeout(550)
    const audioBeforeEnter = sentAudioFrames
    await pill.focus()
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'true')
    await expect(pill).toContainText('Release to send')
    await expect.poll(() => sentAudioFrames).toBeGreaterThan(audioBeforeEnter)
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
    await expect(pill).toContainText('Hold to talk', { timeout: 10_000 })

    // 4. "Log out securely" clears transcript turns and locks tabs until "Sign back in"
    await page
      .getByRole('navigation', { name: 'Primary banking navigation' })
      .getByRole('button', { name: 'Profile' })
      .click()
    await page.getByRole('button', { name: 'Log out securely' }).click()

    await expect(page.getByTestId('signed-out-screen')).toBeVisible()
    await expect(
      page.getByRole('navigation', { name: 'Primary banking navigation' }),
    ).toHaveCount(0)
    await expect(pill).toHaveCount(0)

    await page.getByRole('button', { name: 'Sign back in' }).click()
    await expect(page.getByTestId('signed-out-screen')).toHaveCount(0)
    await expect(
      page.getByRole('navigation', { name: 'Primary banking navigation' }),
    ).toBeVisible()
    await expect(page.getByTestId('turn-user')).toHaveCount(0)
    await expect(page.getByTestId('turn-assistant')).toHaveCount(0)
    await expect(pill).toContainText('Hold to talk')

    // 5. ?ptt=0 continuous listening returns to "Listening" after agent audio reply and stops cleanly on click
    await page.goto('/?ptt=0')
    await expect(pill).toContainText('Talk to concierge')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')

    await pill.click()
    await expect(pill).toContainText('Listening')
    await expect(pill).toHaveAttribute('aria-pressed', 'true')

    // Hands-free AudioWorklet streams PCM -> FakeBidiUpstream replies with 24 kHz TTS audio + text ->
    // AudioPlayer drains and continuous mode returns automatically to "Listening".
    await expect(page.getByTestId('conversation-stream')).toContainText(
      'Your current account balance is £4,250.75.',
      { timeout: 10_000 },
    )
    await expect(pill).toContainText('Listening', { timeout: 10_000 })
    await expect(pill).toHaveAttribute('aria-pressed', 'true')

    // Clicking "Listening" stops continuous capture cleanly back to ready.
    await pill.click()
    await expect(pill).toContainText('Talk to concierge')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
  })

  test('stops lengthy spoken replies from the header Stop button in desktop and mobile views with WCAG 2.1 AA compliance and focus restoration', async ({
    page,
  }) => {
    let sentAudioFrames = 0
    let receivedAudioFrames = 0
    page.on('websocket', (ws) => {
      if (!ws.url().includes('/ws/agent')) return
      ws.on('framesent', ({ payload }) => {
        if (typeof payload === 'string' && payload.includes('"type":"audio"')) {
          sentAudioFrames += 1
        }
      })
      ws.on('framereceived', ({ payload }) => {
        if (typeof payload === 'string' && payload.includes('"type":"audio"')) {
          receivedAudioFrames += 1
        }
      })
    })

    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')

    const pill = page.locator('[data-concierge-pill="true"]')
    const stopBtn = page.getByTestId('stop-speaking-button')
    const input = page.getByLabel('Ask your Cloudbank concierge')

    await expect(pill).toContainText('Hold to talk')
    await expect(stopBtn).toHaveCount(0)

    // 1. Desktop: trigger open-ended lengthy spoken turn -> Stop stays visible through axe-core scan -> Stop silences turn immediately
    await input.fill('Give me a long spoken summary')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(pill).toContainText('Speaking', { timeout: 5_000 })
    await expect(stopBtn).toBeVisible()
    await expect(stopBtn).toHaveAccessibleName('Stop speaking')
    await expectZeroAxeViolations(page, 'Desktop with Stop speaking button visible')
    await expectNoDesktopDocumentOverflow(page, 'Desktop with Stop speaking button visible')

    await stopBtn.click()
    await expect(stopBtn).toHaveCount(0)
    await expect(pill).toContainText('Hold to talk')

    // Immediate follow-up turn works cleanly after stopping a lengthy spoken turn.
    await input.fill('How much did I spend this month?')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByTestId('conversation-stream')).toContainText('£2,018.64', {
      timeout: 5_000,
    })
    await expect(pill).toContainText('Hold to talk', { timeout: 5_000 })

    // 2. Stopping mid-stream suppresses subsequent incoming audio frames from the stopped turn.
    await input.fill('Give me a long spoken summary')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(stopBtn).toBeVisible({ timeout: 5_000 })
    await stopBtn.click()
    await expect(stopBtn).toHaveCount(0)
    const audioFramesAfterStop = receivedAudioFrames
    await expect.poll(() => receivedAudioFrames, { timeout: 5_000 }).toBeGreaterThan(
      audioFramesAfterStop,
    )
    await expect(stopBtn).toHaveCount(0)
    await expect(pill).toContainText('Hold to talk')

    // 3. Keyboard Enter restores focus to pill, held auto-repeat Enter does NOT start mic, and fresh Enter still activates PTT.
    await input.fill('Give me a long spoken summary')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(stopBtn).toBeVisible({ timeout: 5_000 })
    await stopBtn.focus()
    await expect(stopBtn).toBeFocused()
    const audioBeforeRepeat = sentAudioFrames
    await page.keyboard.down('Enter')
    await expect(stopBtn).toHaveCount(0)
    await expect(pill).toContainText('Hold to talk')
    await expect(pill).toBeFocused()
    // Simulated held-Enter auto-repeat after focus transfers to the pill must not start recording.
    await page.keyboard.down('Enter')
    await page.waitForTimeout(150)
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
    await expect(pill).toContainText('Hold to talk')
    expect(sentAudioFrames).toBe(audioBeforeRepeat)
    await page.keyboard.up('Enter')

    // Fresh Enter still toggles PTT capture cleanly on the focused pill.
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'true')
    await expect(pill).toContainText('Release to send')
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
    await expect(pill).toContainText('Hold to talk', { timeout: 10_000 })

    // 4. Default narrow 320px viewport (400% zoom of 1280px) with hosted Sign out + Chat + Speaking + Stop stays strictly in-bounds.
    await page.route('**/api/auth/ping', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ authenticated: true, auth_mode: 'gcip' }),
      })
    })
    await page.setViewportSize({ width: 320, height: 568 })
    await page.goto('/')
    await expect(page.getByTestId('iap-signout-link')).toBeVisible()
    await page.getByTestId('responsive-concierge-toggle').click()
    await page.getByLabel('Ask your Cloudbank concierge').fill('Give me a long spoken summary')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(stopBtn).toBeVisible({ timeout: 5_000 })
    await page.keyboard.press('Escape')
    await expect(stopBtn).toBeVisible()
    const narrowOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
    )
    expect(narrowOverflow).toBe(true)
    const stopBox = await stopBtn.boundingBox()
    expect(stopBox).not.toBeNull()
    expect(stopBox!.x).toBeGreaterThanOrEqual(0)
    expect(stopBox!.x + stopBox!.width).toBeLessThanOrEqual(320)
    await expectZeroAxeViolations(page, 'Default narrow 320px hosted header with Stop button visible')
    await stopBtn.click()
    await expect(stopBtn).toHaveCount(0)
    await expect(pill).toContainText('Hold to talk')
    await page.unroute('**/api/auth/ping')

    // 5. Mobile View (390x844, ?layout=mobile): Stop remains reachable in HeaderBar even when chat drawer is closed.
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/?layout=mobile')
    const mobilePill = page.locator('[data-concierge-pill="true"]')
    const mobileStopBtn = page.getByTestId('stop-speaking-button')
    await expect(mobilePill).toContainText('Hold to talk')

    await page.getByTestId('mobile-concierge-toggle').click()
    const drawer = page.getByTestId('mobile-concierge-drawer')
    await drawer.getByLabel('Ask your Cloudbank concierge').fill('Give me a long spoken summary')
    await drawer.getByRole('button', { name: 'Send message' }).click()
    await expect(mobileStopBtn).toBeVisible({ timeout: 5_000 })

    // Close the chat drawer so the customer is viewing the banking screen while the concierge speaks.
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
    await expect(mobileStopBtn).toBeVisible()
    const noHorizontalOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
    )
    expect(noHorizontalOverflow).toBe(true)
    await expectZeroAxeViolations(page, 'Mobile View (390x844) with Stop speaking button visible')

    await mobileStopBtn.click()
    await expect(mobileStopBtn).toHaveCount(0)
    await expect(mobilePill).toContainText('Hold to talk')
  })

  test('keeps mobile concierge chat open across cross-page ServerUiState navigation and closes on Escape', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/?layout=mobile')
    await expect(page.locator('[data-concierge-pill="true"]')).toContainText('Hold to talk')

    const mobileToggle = page.getByTestId('mobile-concierge-toggle')
    await mobileToggle.click()
    const drawer = page.getByTestId('mobile-concierge-drawer')
    await expect(drawer).toBeVisible()
    await expect(
      page.getByRole('heading', { level: 1, name: 'Cloudbank Concierge' }),
    ).toBeVisible()

    // Ask a question that triggers cross-page Home -> Spending navigation: drawer MUST stay open!
    const input = drawer.getByLabel('Ask your Cloudbank concierge')
    await input.fill('Which recurring subscriptions am I paying for, and how do I cancel Netflix?')
    await drawer.getByRole('button', { name: 'Send message' }).click()

    await expect(drawer).toBeVisible()
    await expect(drawer).toContainText('£1,731.90')
    await expect(drawer).toContainText('£45.00')
    await expect(page).toHaveTitle('Cloudbank — Spending')

    // Pressing Escape closes the mobile drawer, reveals Spending › Subscriptions, and restores focus.
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
    await expect(mobileToggle).toBeFocused()
    await expect(page.getByRole('heading', { name: 'Spending › Subscriptions' })).toBeVisible()
  })

  test('supports 4-stage conversational Rewards, multi-category chips, ordered walking-path Static Map requests, manual CTA, opt-in geolocation privacy, and 390px tab fit', async ({
    page,
    context,
  }) => {
    await context.grantPermissions(['geolocation'])
    await context.setGeolocation({ latitude: 53.4824, longitude: -2.2356 })

    const staticUrlRequests: Array<Record<string, unknown>> = []
    await page.route('**/api/maps/static-url', async (route) => {
      const reqBody = route.request().postDataJSON() as Record<string, unknown>
      staticUrlRequests.push(reqBody)
      await route.continue()
    })

    // Verify zero automatic geolocation call occurs on startup!
    await page.addInitScript(() => {
      const geo = navigator.geolocation
      const orig = geo.getCurrentPosition.bind(geo)
      ;(window as Window & { __geoCallCount?: number }).__geoCallCount = 0
      geo.getCurrentPosition = (
        success: PositionCallback,
        error?: PositionErrorCallback | null,
        options?: PositionOptions,
      ) => {
        const w = window as Window & { __geoCallCount?: number }
        w.__geoCallCount = (w.__geoCallCount ?? 0) + 1
        return orig(success, error, options)
      }
    })

    await page.goto('/')
    await expect(page.locator('[data-concierge-pill="true"]')).toContainText('Hold to talk')
    const startupGeoCalls = await page.evaluate(
      () => (window as Window & { __geoCallCount?: number }).__geoCallCount ?? 0,
    )
    expect(startupGeoCalls).toBe(0)

    // 1. Conversational-first 4-stage flow via starter prompt:
    //    Stage 1 location prompt -> Stage 2 category suggestions -> Stage 3 multi-category UI sync + 12h hours -> Stage 4 full walking itinerary!
    const input = page.getByLabel('Ask your Cloudbank concierge')
    await page.getByRole('button', { name: 'What local rewards are available?' }).click()
    await expect(page.getByTestId('active-specialist-pill')).toHaveText('Local Rewards')
    await expect(page.getByTestId('conversation-stream')).toContainText(
      'Are you around Northern Quarter, Manchester today',
    )

    await input.fill('Yes, I am in Manchester.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByTestId('conversation-stream')).toContainText(
      'Which categories are you interested in?',
    )

    await input.fill('Independent shops and cafes, please.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(
      page.getByRole('button', { name: 'Cafes & Bakeries', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true')
    await expect(
      page.getByRole('button', { name: 'Independent Shops', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId('maps-sources-block')).toHaveCount(0)
    await expect(page.getByTestId('rewards-page-maps-sources')).toBeVisible()
    await expect(page.getByTestId('conversation-stream')).toContainText(
      'Would you like details on any of these, or a walking itinerary?',
    )
    await expect(page.getByTestId('conversation-stream')).toContainText(
      /\b\d{1,2}(?::\d{2})?am to \d{1,2}(?::\d{2})?pm\b/i,
    )
    await expect(page.getByTestId('conversation-stream')).not.toContainText(/\b\d{2}:\d{2}\b/)
    await expect(page.getByTestId('conversation-stream')).not.toContainText('Diagnosis context')
    const visibleOfferNames = await page.getByTestId('rewards-offer-name').allTextContents()
    expect(visibleOfferNames.length).toBeGreaterThanOrEqual(4)
    const nearbyFormatted = page.getByTestId('assistant-formatted-content').last()
    const nearbyReplyText = (await nearbyFormatted.textContent()) ?? ''
    const mentionedOffers = visibleOfferNames.filter((name) => nearbyReplyText.includes(name))
    expect(mentionedOffers.length).toBeGreaterThanOrEqual(4)

    const requestsBeforeItin = staticUrlRequests.length
    await input.fill('Turn them into a walking itinerary.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByRole('tab', { name: 'Walking Itinerary' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await expect(page.getByTestId('rewards-arrival-leg')).toBeVisible()
    await expect(page.getByTestId('rewards-weather-strip')).toContainText(/Today forecast:/i)
    await expect(page.getByTestId('rewards-walking-beta-notice')).toBeVisible()
    const visibleStopNames = await page.getByTestId('rewards-itinerary-stop-name').allTextContents()
    expect(visibleStopNames).toHaveLength(4)
    const visibleStopRoles = await page.getByTestId('rewards-itinerary-stop-role').allTextContents()
    expect(visibleStopRoles.map((r) => r.trim())).toEqual([
      'Morning',
      'Late morning',
      'Afternoon',
      'Afternoon',
    ])
    const itineraryFormatted = page.getByTestId('assistant-formatted-content').last()
    await expect(itineraryFormatted).toContainText('Your 4-stop Manchester walk for today:')
    await expect(itineraryFormatted).not.toContainText('Diagnosis context')
    for (const stopName of visibleStopNames) {
      await expect(itineraryFormatted).toContainText(stopName)
    }

    // Verify intercepted POST /api/maps/static-url received 3dp origin, 4 stops, and 4 route polylines
    // (1 arrival + 3 inter-stop legs), and the coordinate-free summary card mirrors the 4 stops cleanly.
    const isMatchedItinReq = (r: Record<string, unknown>) =>
      r.mode === 'itinerary' &&
      r.showOriginPin === true &&
      Array.isArray(r.merchantIds) &&
      r.merchantIds.length === 4 &&
      Array.isArray(r.encodedPolylines) &&
      r.encodedPolylines.length === 4 &&
      r.encodedPolylines.every((p) => typeof p === 'string' && p.length >= 2)
    await expect
      .poll(() => staticUrlRequests.slice(requestsBeforeItin).find(isMatchedItinReq))
      .toBeTruthy()
    const matchedItinReq = staticUrlRequests.slice(requestsBeforeItin).find(isMatchedItinReq)!
    const reqOrigin = matchedItinReq.origin as { lat: number; lng: number }
    expect(reqOrigin).toBeTruthy()
    expect(Number(reqOrigin.lat.toFixed(3))).toBe(reqOrigin.lat)
    expect(Number(reqOrigin.lng.toFixed(3))).toBe(reqOrigin.lng)

    const summaryCard = page.getByTestId('rewards-map-summary-card')
    await expect(summaryCard).toBeVisible()
    await expect(page.getByTestId('rewards-summary-origin-badge')).toBeVisible()
    const summaryItems = summaryCard.locator('[data-summary-merchant-id]')
    await expect(summaryItems).toHaveCount(4)
    const summaryText = (await summaryCard.textContent()) ?? ''
    for (const stopName of visibleStopNames) {
      expect(summaryText).toContain(stopName)
    }
    expect(summaryText).not.toMatch(/53\.48|-2\.23/)

    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Rewards Walking Itinerary (Live)')
    await expectZeroAxeViolations(page, 'Split Workbench - Rewards Walking Itinerary (Live)')

    // 1a. Additive follow-up ("What about dinner?") at the 4-stop cap keeps 3 existing stops and replaces the 4th slot with Dinner
    const requestsBeforeDinner = staticUrlRequests.length
    await input.fill('What about dinner?')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByTestId('rewards-itinerary-stop-role')).toHaveCount(4)
    await expect(page.getByTestId('rewards-itinerary-stop-role').last()).toHaveText('Dinner')
    const afterDinnerRoles = await page.getByTestId('rewards-itinerary-stop-role').allTextContents()
    expect(afterDinnerRoles.map((r) => r.trim())).toEqual([
      'Morning',
      'Late morning',
      'Afternoon',
      'Dinner',
    ])
    const afterDinnerNames = await page.getByTestId('rewards-itinerary-stop-name').allTextContents()
    expect(afterDinnerNames).toContain(visibleStopNames[0]!)
    expect(afterDinnerNames).toContain(visibleStopNames[1]!)
    expect(visibleStopNames.filter((name) => afterDinnerNames.includes(name))).toHaveLength(3)
    expect(visibleStopNames).not.toContain(afterDinnerNames[3]!)
    await expect
      .poll(() => staticUrlRequests.slice(requestsBeforeDinner).find(isMatchedItinReq))
      .toBeTruthy()
    await expect(summaryItems).toHaveCount(4)

    // 1b. Meal-part itinerary briefing ("lunch and dinner" in London Restaurants) -> Lunch + Dinner roles (no upsell)
    await input.fill('Build a walking itinerary for restaurants in London for lunch and dinner.')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByTestId('rewards-itinerary-stop-role')).toHaveCount(2)
    const mealRoles = await page.getByTestId('rewards-itinerary-stop-role').allTextContents()
    expect(mealRoles.map((r) => r.trim())).toEqual(['Lunch', 'Dinner'])
    const mealReply = page.getByTestId('assistant-formatted-content').last()
    await expect(mealReply).toContainText(/lunch at .+ dinner at /i)
    await expect(mealReply).not.toContainText(/between lunch and dinner/i)

    // 2. Manual multi-category toggle + Walking Itinerary CTA -> triggers live route for selected city & categories
    await page.getByRole('button', { name: 'Bristol', exact: true }).click()
    await page.getByRole('tab', { name: 'Nearby Offers' }).click()
    await page.getByRole('button', { name: 'Cafes & Bakeries', exact: true }).click()
    await page.getByRole('button', { name: 'Independent Shops', exact: true }).click()
    await expect(
      page.getByRole('button', { name: 'Cafes & Bakeries', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true')
    await expect(
      page.getByRole('button', { name: 'Independent Shops', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('tab', { name: 'Walking Itinerary' }).click()
    await expect(page.getByTestId('build-live-itinerary-cta')).toBeVisible()
    const requestsBeforeBristolCta = staticUrlRequests.length
    await page.getByTestId('build-live-itinerary-cta').click()
    await expect(page.getByTestId('conversation-stream')).toContainText(
      'Build a walking itinerary for Cafes & Bakeries and Independent Shops in Bristol.',
    )
    await expect
      .poll(() =>
        staticUrlRequests
          .slice(requestsBeforeBristolCta)
          .find(
            (r) =>
              r.mode === 'itinerary' &&
              Array.isArray(r.encodedPolylines) &&
              r.encodedPolylines.length > 0,
          ),
      )
      .toBeTruthy()

    // 3. Opt-in browser geolocation + revocation check (explicit click only)
    await page.getByRole('button', { name: 'Manchester', exact: true }).click()
    await page.getByTestId('use-my-location-btn').click()
    await expect(page.getByTestId('clear-location-btn')).toBeVisible()
    await expect(page.getByTestId('toggle-origin-pin-btn')).toHaveAttribute('aria-pressed', 'false')
    const afterClickGeoCalls = await page.evaluate(
      () => (window as Window & { __geoCallCount?: number }).__geoCallCount ?? 0,
    )
    expect(afterClickGeoCalls).toBe(1)

    await page.getByTestId('clear-location-btn').click()
    await expect(page.getByTestId('clear-location-btn')).toHaveCount(0)

    // 4. 390px mobile viewport: all 6 tabs fit cleanly with >= 44px height, zero label clipping,
    // zero horizontal overflow, and Rewards controls (incl. multi-category chips) meet 44px touch target floor.
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/?layout=mobile')
    const mobileNav = page.getByRole('navigation', { name: 'Primary banking navigation' })
    const navButtons = mobileNav.getByRole('button')
    await expect(navButtons).toHaveCount(6)
    const tabMetrics = await mobileNav.evaluate((nav) => {
      const navOverflows = nav.scrollWidth > nav.clientWidth + 1
      const buttons = Array.from(nav.querySelectorAll('button')).map((btn) => {
        const rect = btn.getBoundingClientRect()
        const label = btn.querySelector('span:last-of-type')
        const labelClipped = label ? label.scrollWidth > label.clientWidth + 1 : false
        return {
          text: btn.textContent?.trim() ?? '',
          height: rect.height,
          buttonOverflows: btn.scrollWidth > btn.clientWidth + 1,
          labelClipped,
        }
      })
      return { navOverflows, buttons }
    })
    expect(tabMetrics.navOverflows).toBe(false)
    for (const metric of tabMetrics.buttons) {
      expect(metric.height, `Tab "${metric.text}" height >= 44px`).toBeGreaterThanOrEqual(44)
      expect(metric.buttonOverflows, `Tab "${metric.text}" no overflow`).toBe(false)
      expect(metric.labelClipped, `Tab "${metric.text}" label not clipped`).toBe(false)
    }

    await mobileNav.getByRole('button', { name: 'Rewards' }).click()
    await expect(page.getByRole('heading', { name: 'Local Rewards' })).toBeVisible()
    const rewardsControlHeights = await page.evaluate(() => {
      const targets = [
        document.querySelector('[data-testid="use-my-location-btn"]'),
        ...Array.from(
          document.querySelectorAll('[aria-label="Choose a participating city"] button'),
        ),
        ...Array.from(
          document.querySelectorAll('[aria-label="Local rewards view"] [role="tab"]'),
        ),
        ...Array.from(
          document.querySelectorAll('[aria-label="Filter local rewards by category"] button'),
        ),
        ...Array.from(document.querySelectorAll('[aria-label="Local rewards offers"] a')),
      ].filter((el): el is HTMLElement => el instanceof HTMLElement)
      return targets.map((el) => ({
        text: el.textContent?.trim() ?? '',
        height: el.getBoundingClientRect().height,
      }))
    })
    expect(rewardsControlHeights.length).toBeGreaterThan(0)
    for (const ctrl of rewardsControlHeights) {
      expect(ctrl.height, `Control "${ctrl.text}" height >= 44px`).toBeGreaterThanOrEqual(44)
    }
    await expectZeroAxeViolations(page, 'Mobile View (?layout=mobile) - Rewards')
  })

  test('passes WCAG 2.1 AA axe-core scans across all 6 tabs, SVG charts, renter Tom, and Mobile View', async ({
    page,
  }) => {
    // 15 sequential full-DOM AxeBuilder scans need headroom beyond the 30s per-test default on slower runners.
    test.setTimeout(90_000)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/')
    await expect(page.locator('[data-concierge-pill="true"]')).toContainText('Hold to talk')

    const primaryNav = page.getByRole('navigation', { name: 'Primary banking navigation' })

    // 1. Home
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Home (Chloe)')
    await expectZeroAxeViolations(page, 'Split Workbench - Home (Chloe)')

    // 2. Spending: Overview, Subscriptions, 3-Month Trend SVG chart, and Category Drilldown SVG chart
    await primaryNav.getByRole('button', { name: 'Spending' }).click()
    await expect(page.getByRole('heading', { name: 'Spending' })).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Spending Overview')
    await expectZeroAxeViolations(page, 'Split Workbench - Spending Overview')

    await page.getByRole('tab', { name: 'Subscriptions' }).click()
    await expect(page.getByRole('heading', { name: 'Spending › Subscriptions' })).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Spending Subscriptions')

    await page.getByRole('tab', { name: '3-Month Trend' }).click()
    await expect(page.getByText('Three-Month Statement Comparison', { exact: true })).toBeVisible()
    await expect(page.locator('svg[role="img"]')).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Spending 3-Month Trend SVG Chart')

    await page.getByRole('tab', { name: 'Overview' }).click()
    await page.getByRole('button', { name: /^Groceries\s+£/ }).click()
    await expect(page.getByRole('heading', { name: 'Spending › Groceries' })).toBeVisible()
    await expect(page.locator('svg[role="img"]')).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Spending Category Drilldown SVG Chart')

    // 3. Savings
    await primaryNav.getByRole('button', { name: 'Savings' }).click()
    await expect(page.getByRole('heading', { name: 'Home Emergency Pot' })).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Savings')
    await expectZeroAxeViolations(page, 'Split Workbench - Savings')

    // 4. Mortgage (Homeowner Chloe: Overview, Overpay, Fixed Rates + Renter Tom)
    await primaryNav.getByRole('button', { name: 'Mortgage' }).click()
    await expect(page.getByRole('heading', { name: 'Your Mortgage' })).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Mortgage Overview (Homeowner)')
    await expectZeroAxeViolations(page, 'Split Workbench - Mortgage Overview (Homeowner)')

    await page.getByRole('tab', { name: 'Overpay' }).click()
    await expectZeroAxeViolations(page, 'Split Workbench - Mortgage Overpay (Homeowner)')

    await page.getByRole('tab', { name: 'Fixed Rates' }).click()
    await expectZeroAxeViolations(page, 'Split Workbench - Mortgage Fixed Rates (Homeowner)')

    // Switch persona to Tom (Renter): resets to Tom's Home, then open Mortgage Renter Readiness view
    await page.locator('button[data-persona-id="tom"]').click()
    await expect(page.getByRole('heading', { name: 'Accounts Overview' })).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Home (Tom Renter)')
    await primaryNav.getByRole('button', { name: 'Mortgage' }).click()
    await expect(page.getByTestId('renter-readiness-view')).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Mortgage Renter Readiness (Tom)')

    // 5. Rewards (Nearby Offers + Walking Itinerary)
    await primaryNav.getByRole('button', { name: 'Rewards' }).click()
    await expect(page.getByRole('heading', { name: 'Local Rewards' })).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Rewards Nearby Offers')
    await expectZeroAxeViolations(page, 'Split Workbench - Rewards Nearby Offers')
    await page.getByRole('tab', { name: 'Walking Itinerary' }).click()
    await expect(page.getByTestId('rewards-itinerary-panel')).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Rewards Walking Itinerary')
    await expectZeroAxeViolations(page, 'Split Workbench - Rewards Walking Itinerary')

    // 6. Profile (including live Toast)
    await primaryNav.getByRole('button', { name: 'Profile' }).click()
    await expect(page.getByRole('heading', { name: 'Tom Harding' })).toBeVisible()
    await expectNoDesktopDocumentOverflow(page, 'Split Workbench - Profile')
    await page.getByRole('button', { name: 'Freeze card' }).click()
    await expect(page.locator('[data-toast]')).toBeVisible()
    await expectZeroAxeViolations(page, 'Split Workbench - Profile with Active Toast')

    // 6. Narrow Split Workbench (<768px) with responsive Chat toggle pressed + Mobile View (?layout=mobile)
    await page.setViewportSize({ width: 390, height: 844 })
    const responsiveChatToggle = page.getByTestId('responsive-concierge-toggle')
    await expect(responsiveChatToggle).toBeVisible()
    await responsiveChatToggle.click()
    await expect(responsiveChatToggle).toHaveAttribute('aria-pressed', 'true')
    await expectZeroAxeViolations(page, 'Narrow Split Workbench - Responsive Chat Open')

    await page.goto('/?layout=mobile')
    await expect(page.getByRole('navigation', { name: 'Workbench view controls' })).toBeVisible()
    await expectZeroAxeViolations(page, 'Mobile View (?layout=mobile) - Home')

    await page.getByTestId('mobile-concierge-toggle').click()
    await expect(page.getByTestId('mobile-concierge-drawer')).toBeVisible()
    await expectZeroAxeViolations(page, 'Mobile View (?layout=mobile) - Concierge Drawer')
  })

  test('serves production dist/ directly from proxy.main:app (PROXY_STATIC_DIR) with strict CSP headers, AudioWorklet voice capture, WS turn, and sandboxed search iframe', async ({
    page,
    request,
  }) => {
    const proxyPort = Number.parseInt(process.env.CLOUDBANK_E2E_PROXY_PORT ?? '8765', 10) || 8765
    const proxyOrigin = `http://127.0.0.1:${proxyPort}`

    const cspViolations: string[] = []
    const cspConsoleErrors: string[] = []
    await page.exposeFunction('__recordCspViolation', (detail: string) => {
      cspViolations.push(detail)
    })
    await page.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (ev) => {
        const report = (
          window as Window & { __recordCspViolation?: (detail: string) => void }
        ).__recordCspViolation
        report?.(`${ev.effectiveDirective}: ${ev.blockedURI}`)
      })
    })
    page.on('console', (msg) => {
      if (msg.type() === 'error' && /Content Security Policy/i.test(msg.text())) {
        cspConsoleErrors.push(msg.text())
      }
    })

    // 1. Verify disabled OpenAPI routes and missing assets return 404 (never SPA index.html)
    const docsResp = await request.get(`${proxyOrigin}/docs`)
    expect(docsResp.status()).toBe(404)
    const missingAssetResp = await request.get(`${proxyOrigin}/assets/missing-chunk.js`)
    expect(missingAssetResp.status()).toBe(404)

    // 2. Load SPA directly from proxy.main:app and verify response security headers
    let prodSentAudioFrames = 0
    page.on('websocket', (ws) => {
      ws.on('framesent', ({ payload }) => {
        if (typeof payload === 'string' && payload.includes('"type":"audio"')) {
          prodSentAudioFrames += 1
        }
      })
    })
    const rootResp = await page.goto(`${proxyOrigin}/`)
    expect(rootResp).not.toBeNull()
    expect(rootResp?.status()).toBe(200)
    const headers = rootResp?.headers() ?? {}
    expect(headers['cache-control']).toBe('no-cache')
    expect(headers['content-security-policy']).toContain("script-src 'self'")
    expect(headers['content-security-policy']).toContain("connect-src 'self'")
    expect(headers['content-security-policy']).toContain(
      "img-src 'self' data: https://maps.googleapis.com",
    )
    expect(headers['content-security-policy']).toContain("frame-ancestors 'none'")
    expect(headers['permissions-policy']).toBe(
      'microphone=(self), camera=(), geolocation=(self)',
    )
    expect(headers['x-content-type-options']).toBe('nosniff')
    expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin')
    expect(headers['x-frame-options']).toBe('DENY')

    await expect(page).toHaveTitle('Cloudbank — Home')
    const pill = page.locator('[data-concierge-pill="true"]')
    await expect(pill).toContainText('Hold to talk')

    // 3. Exercise AudioWorklet load + voice utterance over same-origin WebSocket under nosniff + CSP
    const audioBeforeProdEnter = prodSentAudioFrames
    await pill.focus()
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'true')
    await expect(pill).toContainText('Release to send')
    await expect.poll(() => prodSentAudioFrames).toBeGreaterThan(audioBeforeProdEnter)
    await page.keyboard.press('Enter')
    await expect(pill).toHaveAttribute('aria-pressed', 'false')
    await expect(pill).toContainText('Hold to talk', { timeout: 10_000 })
    await expect(page.getByTestId('conversation-stream')).toContainText('£4,250.75')

    // 4. Exercise WS text turn + sandboxed Google Search suggestion srcDoc iframe rendering
    const input = page.getByLabel('Ask your Cloudbank concierge')
    await input.fill('Which recurring subscriptions am I paying for, and how do I cancel Netflix?')
    await page.getByRole('button', { name: 'Send message' }).click()

    await expect(page.getByRole('heading', { name: 'Spending › Subscriptions' })).toBeVisible()
    const searchBlock = page.getByTestId('search-suggestions-block')
    await expect(searchBlock).toBeVisible()
    const suggestionIframe = searchBlock.locator(
      'iframe[title="Google Search web result suggestion 1"]',
    )
    await expect(suggestionIframe).toBeVisible()
    await expect(
      suggestionIframe.contentFrame().getByRole('link', { name: 'Cancel Netflix subscription UK' }),
    ).toBeVisible()

    expect(cspViolations).toEqual([])
    expect(cspConsoleErrors).toEqual([])
  })

  test('proxies /api/auth/ping in both local and token-only Vite preview with zero false session-expired prompt on pre-ready WS disconnect', async ({
    page,
    request,
  }) => {
    // 1. Local mode (default Vite preview + loopback proxy, no PROXY_AUTH_TOKEN)
    const pingResp = await request.get('/api/auth/ping', {
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
    })
    expect(pingResp.status()).toBe(200)
    expect(pingResp.headers()['cache-control']).toBe('no-store')
    await expect(pingResp.json()).resolves.toEqual({ authenticated: true, auth_mode: 'local' })

    const localPingUrl = pingResp.url()
    const localPings: Array<{ authenticated: boolean; auth_mode: string }> = []
    page.on('response', async (resp) => {
      if (resp.url() === localPingUrl && resp.status() === 200) {
        try {
          localPings.push((await resp.json()) as { authenticated: boolean; auth_mode: string })
        } catch {
          // Ignore response body errors if page closed.
        }
      }
    })
    await page.routeWebSocket('**/ws/agent', (ws) => {
      ws.close()
    })

    await page.goto('/')
    // Await BOTH the initial mount ping AND the post-close pre-ready disconnect ping
    await expect.poll(() => localPings.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(2)
    expect(localPings.every((p) => p.authenticated && p.auth_mode === 'local')).toBe(true)

    await expect(page.getByTestId('concierge-unavailable-state')).toBeVisible({ timeout: 10_000 })
    await expect(page.getByTestId('concierge-unavailable-state')).toContainText(
      'Concierge connection unavailable',
    )
    await expect(page.getByTestId('concierge-unavailable-state')).not.toContainText(
      'Session expired',
    )
    await expect(
      page.getByTestId('concierge-unavailable-state').getByRole('button', { name: 'Reconnect' }),
    ).toBeVisible()
    await expect(page.getByTestId('iap-signout-link')).toHaveCount(0)

    // 2. Token-only mode: isolated proxy + Vite preview with server-side injected PROXY_AUTH_TOKEN
    const tokenProxyPort = await reserveLoopbackPort()
    const tokenWebPort = await reserveLoopbackPort()
    const syntheticToken = 'e2e-synthetic-proxy-token-9876'

    const tokenProxy = spawnProxyScript('fake_bidi_server.py', {
      CLOUDBANK_E2E_PROXY_PORT: String(tokenProxyPort),
      CLOUDBANK_E2E_WEB_PORT: String(tokenWebPort),
      PROXY_AUTH_TOKEN: syntheticToken,
    })
    const getTokenProxyStderr = captureChildStderr(tokenProxy)
    // Pass a dedicated --mode so Vite 8.4+ command locks do not collide with
    // Playwright's primary `webServer` preview (mode `e2e-preview`), while
    // staying compatible with Vite 8.3 (which rejects `--bypass-lock`).
    const tokenPreview = spawn(
      './node_modules/.bin/vite',
      [
        'preview',
        '--host',
        '127.0.0.1',
        '--port',
        String(tokenWebPort),
        '--strictPort',
        '--mode',
        'e2e-token-preview',
      ],
      {
        cwd: WEB_DIR,
        env: stripProxyEnv({
          VITE_PROXY_TARGET: `ws://127.0.0.1:${tokenProxyPort}`,
          PROXY_AUTH_TOKEN: syntheticToken,
        }),
        stdio: 'pipe',
      },
    )
    const getTokenPreviewStderr = captureChildStderr(tokenPreview)

    try {
      await Promise.all([
        waitForHttpReady(`http://127.0.0.1:${tokenProxyPort}/health`, {
          child: tokenProxy,
          getStderr: getTokenProxyStderr,
        }),
        waitForHttpReady(`http://127.0.0.1:${tokenWebPort}/`, {
          child: tokenPreview,
          getStderr: getTokenPreviewStderr,
        }),
      ])

      // Direct unauthenticated request to token-mode proxy MUST fail with 401
      const directResp = await request.get(`http://127.0.0.1:${tokenProxyPort}/api/auth/ping`, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      })
      expect(directResp.status()).toBe(401)

      // Headerless request via Vite preview MUST succeed with auth_mode="token" (Vite injected x-proxy-token)
      const proxiedResp = await request.get(`http://127.0.0.1:${tokenWebPort}/api/auth/ping`, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      })
      expect(proxiedResp.status()).toBe(200)
      await expect(proxiedResp.json()).resolves.toEqual({
        authenticated: true,
        auth_mode: 'token',
      })

      const tokenPings: Array<{ authenticated: boolean; auth_mode: string }> = []
      page.on('response', async (resp) => {
        if (
          resp.url().startsWith(`http://127.0.0.1:${tokenWebPort}/api/auth/ping`) &&
          resp.status() === 200
        ) {
          try {
            tokenPings.push((await resp.json()) as { authenticated: boolean; auth_mode: string })
          } catch {
            // Ignore response body errors if page closed.
          }
        }
      })

      await page.goto(`http://127.0.0.1:${tokenWebPort}/`)
      await expect.poll(() => tokenPings.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(2)
      expect(tokenPings.every((p) => p.authenticated && p.auth_mode === 'token')).toBe(true)
      await expect(page.getByTestId('concierge-unavailable-state')).toContainText(
        'Concierge connection unavailable',
      )
      await expect(page.getByTestId('concierge-unavailable-state')).not.toContainText(
        'Session expired',
      )
      await expect(page.getByTestId('iap-signout-link')).toHaveCount(0)
    } finally {
      await stopChild(tokenPreview)
      await stopChild(tokenProxy)
    }
  })

  test('renders real Step 1 GCIP 403 page, recovers via /?gcp-iap-mode=GCIP_SIGNOUT back to /, and passes axe-core with Sign out link', async ({
    page,
    request,
  }) => {
    const harness = spawnProxyScript('gcip_e2e_harness.py')

    try {
      const origin = await waitForStdoutPrefix(harness, 'READY ')

      // 1. Denied user hits the REAL Step 1 proxy -> receives real 403 HTML + recovery link
      const deniedResp = await page.goto(`${origin}/`)
      expect(deniedResp?.status()).toBe(403)
      expect(deniedResp?.headers()['cache-control']).toBe('no-store')
      await expect(page.getByRole('heading', { name: 'Access not authorized' })).toBeVisible()
      const switchLink = page.getByRole('link', { name: 'Sign out and switch account' })
      await expect(switchLink).toHaveAttribute('href', '/?gcp-iap-mode=GCIP_SIGNOUT')

      // Still-denied browser reloading `/` MUST continue receiving 403 (never loads Cloudbank)
      const stillDenied = await page.goto(`${origin}/`)
      expect(stillDenied?.status()).toBe(403)
      await expect(page.getByRole('heading', { name: 'Access not authorized' })).toBeVisible()

      // 2. Click the real Step 1 recovery link -> IAP edge shim handles /?gcp-iap-mode=GCIP_SIGNOUT
      //    and redirects cleanly back to `/` as the allowlisted user.
      const pingAfterRecovery = page.waitForResponse(
        (resp) => new URL(resp.url()).pathname === '/api/auth/ping' && resp.status() === 200,
      )
      await switchLink.click()
      await page.waitForURL(`${origin}/`)
      expect(new URL(page.url()).pathname).toBe('/')
      expect(new URL(page.url()).search).toBe('')

      const simState = await request.get(`${origin}/__sim_state`)
      await expect(simState.json()).resolves.toEqual({ signout_transitions: 1 })

      const pingResp = await pingAfterRecovery
      await expect(pingResp.json()).resolves.toEqual({ authenticated: true, auth_mode: 'gcip' })
      await expect(page).toHaveTitle('Cloudbank — Home')

      // 3. Hosted GCIP mode renders real Sign out link in desktop and mobile views with 0 axe violations
      const desktopSignOut = page.getByTestId('iap-signout-link')
      await expect(desktopSignOut).toBeVisible()
      await expect(desktopSignOut).toHaveAttribute('href', '/?gcp-iap-mode=GCIP_SIGNOUT')
      await expectZeroAxeViolations(page, 'Hosted GCIP Desktop Header with Sign Out')

      await page.goto(`${origin}/?layout=mobile`)
      const mobileSignOut = page.getByTestId('iap-signout-link')
      await expect(mobileSignOut).toBeVisible()
      await expect(mobileSignOut).toHaveAttribute('href', '/?gcp-iap-mode=GCIP_SIGNOUT')
      await expectZeroAxeViolations(page, 'Hosted GCIP Mobile Bar with Sign Out')
    } finally {
      await stopChild(harness)
    }
  })
})
