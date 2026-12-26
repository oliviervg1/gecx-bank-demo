import { describe, it, expect } from 'vitest'
import {
  MAX_RESUME_ATTEMPTS,
  RESUME_BACKOFF_DELAYS_MS,
  THINKING_WATCHDOG_MS,
  createInitialSessionState,
  reduceSessionMachine,
  type InputMode,
  type SessionEffect,
  type SessionEvent,
  type SessionMachineState,
} from '../agent/sessionMachine'
import { normalizeProseWhitespace } from '../agent/sessionTurns'

function step(
  state: SessionMachineState,
  ...events: SessionEvent[]
): { state: SessionMachineState; effects: SessionEffect[] } {
  let cur = state
  const allEffects: SessionEffect[] = []
  for (const ev of events) {
    const res = reduceSessionMachine(cur, ev)
    cur = res.state
    allEffects.push(...res.effects)
  }
  return { state: cur, effects: allEffects }
}

function connectedReadyState(
  sessionId = 'sess-1',
  inputMode: InputMode = 'ptt',
): SessionMachineState {
  const init = createInitialSessionState('chloe', inputMode)
  const c = step(
    init,
    { type: 'CONNECT_REQUESTED' },
    { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId } },
  )
  return c.state
}

describe('sessionMachine.ts: transition invariants, voice floor, continuous mode, and GoAway', () => {
  it('Row 1: PTT_PRESS during agentSpeaking flushes player, bumps playbackEpoch, marks interrupted, and ignores stale audio/drain', () => {
    const ready = connectedReadyState()
    const speaking = step(
      ready,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: '<warm> In November you spent £2,018.64.', partial: true },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
    ).state

    expect(speaking.phase).toBe('agentSpeaking')
    expect(speaking.turns[0]?.hadAudio).toBe(true)
    const oldPlaybackEpoch = speaking.playbackEpoch

    const barged = reduceSessionMachine(speaking, { type: 'PTT_PRESS' })
    expect(barged.state.phase).toBe('capturing')
    expect(barged.state.playbackEpoch).toBe(oldPlaybackEpoch + 1)
    expect(barged.state.userHasFloor).toBe(true)
    expect(barged.state.turns[0]?.interrupted).toBe(true)
    expect(barged.effects).toContainEqual({ type: 'FLUSH_PLAYER' })
    expect(barged.effects).toContainEqual({ type: 'START_MIC_CAPTURE' })

    const staleDrain = reduceSessionMachine(barged.state, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: oldPlaybackEpoch,
    })
    expect(staleDrain.state.phase).toBe('capturing')

    const residualAudio = reduceSessionMachine(barged.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'audio', data: 'AAAA' },
    })
    expect(residualAudio.state.phase).toBe('capturing')
    expect(residualAudio.effects.some((e) => e.type === 'ENQUEUE_AUDIO')).toBe(false)
  })

  it('P1-9: PTT_RELEASE before MIC_CAPTURE_ACTIVE (e.g. getUserMedia permission prompt blur) returns cleanly to ready without freezing in thinking', () => {
    const ready = connectedReadyState()
    const releasedBeforeCapture = step(ready, { type: 'PTT_PRESS' }, { type: 'PTT_RELEASE' })
    expect(releasedBeforeCapture.state.phase).toBe('ready')
    expect(releasedBeforeCapture.state.hasCapturedAudioInTurn).toBe(false)
    expect(releasedBeforeCapture.effects).toContainEqual({ type: 'STOP_MIC_CAPTURE' })
    expect(
      releasedBeforeCapture.effects.some((e) => e.type === 'START_THINKING_WATCHDOG'),
    ).toBe(false)
    expect(
      releasedBeforeCapture.effects.some((e) => e.type === 'FLUSH_MIC_AND_SEND_SILENCE'),
    ).toBe(false)

    // MIC_DEVICE_ENDED (unplugged headset) also returns cleanly to ready.
    const unplugged = step(
      ready,
      { type: 'PTT_PRESS' },
      { type: 'MIC_CAPTURE_ACTIVE' },
      { type: 'MIC_DEVICE_ENDED' },
    )
    expect(unplugged.state.phase).toBe('ready')
    expect(unplugged.state.micActive).toBe(false)
    expect(unplugged.effects).toContainEqual({ type: 'STOP_MIC_CAPTURE' })
  })

  it('PTT_PRESS during thinking grants userHasFloor and bumps playbackEpoch so late audio never mutes speech', () => {
    const ready = connectedReadyState()
    const thinking = step(
      ready,
      { type: 'PTT_PRESS' },
      { type: 'MIC_CAPTURE_ACTIVE' },
      { type: 'PTT_RELEASE' },
    ).state
    expect(thinking.phase).toBe('thinking')

    const heldDuringThinking = step(
      thinking,
      { type: 'PTT_PRESS' },
      { type: 'MIC_CAPTURE_ACTIVE' },
    ).state
    expect(heldDuringThinking.phase).toBe('capturing')
    expect(heldDuringThinking.userHasFloor).toBe(true)
    expect(heldDuringThinking.playbackEpoch).toBe(thinking.playbackEpoch + 1)

    // Arriving audio chunk from prior turn is dropped while user holds floor.
    const lateAudio = reduceSessionMachine(heldDuringThinking, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'audio', data: 'AAAA' },
    })
    expect(lateAudio.state.phase).toBe('capturing')
    expect(lateAudio.effects.some((e) => e.type === 'ENQUEUE_AUDIO')).toBe(false)

    // Releasing sends the new utterance and allows subsequent agent audio to play.
    const released = reduceSessionMachine(lateAudio.state, { type: 'PTT_RELEASE' })
    expect(released.state.phase).toBe('thinking')
    expect(released.state.userHasFloor).toBe(false)
  })

  it('continuous mode (?ptt=0) returns cleanly to capturing + UNMUTE_MIC after PLAYER_DRAINED and stops on STOP_MIC_ONLY', () => {
    const ready = connectedReadyState('sess-cont', 'continuous')
    const listening = reduceSessionMachine(ready, { type: 'PTT_PRESS' })
    expect(listening.state.phase).toBe('capturing')
    expect(listening.state.micActive).toBe(true)

    const afterReply = step(
      listening.state,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    expect(afterReply.phase).toBe('agentSpeaking')

    const drained = reduceSessionMachine(afterReply, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: afterReply.playbackEpoch,
    })
    expect(drained.state.phase).toBe('capturing')
    expect(drained.state.micActive).toBe(true)
    expect(drained.effects).toContainEqual({ type: 'UNMUTE_MIC' })

    // Clicking the Listening pill dispatches STOP_MIC_ONLY -> ready + STOP_MIC_CAPTURE.
    const stopped = reduceSessionMachine(drained.state, { type: 'STOP_MIC_ONLY' })
    expect(stopped.state.phase).toBe('ready')
    expect(stopped.state.micActive).toBe(false)
    expect(stopped.effects).toContainEqual({ type: 'STOP_MIC_CAPTURE' })
  })

  it('Row 2: turn_complete waits for PLAYER_DRAINED when audio is still playing (and handles reverse order)', () => {
    const ready = connectedReadyState()
    const afterTurnComplete = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state

    expect(afterTurnComplete.phase).toBe('agentSpeaking')
    expect(afterTurnComplete.turnCompletedWhileSpeaking).toBe(true)

    const drained = reduceSessionMachine(afterTurnComplete, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: afterTurnComplete.playbackEpoch,
    })
    expect(drained.state.phase).toBe('ready')
    expect(drained.state.playerActive).toBe(false)

    const drainFirst = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'PLAYER_DRAINED', playbackEpoch: ready.playbackEpoch },
    ).state
    expect(drainFirst.phase).toBe('agentSpeaking')
    const completedAfter = reduceSessionMachine(drainFirst, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'turn_complete', turnIndex: 1 },
    })
    expect(completedAfter.state.phase).toBe('ready')
  })

  it('Row 3: zero-audio turn_complete, mid-turn ServerError, and 15,000ms THINKING_WATCHDOG_FIRED recover thinking -> ready', () => {
    expect(THINKING_WATCHDOG_MS).toBe(15_000)
    const ready = connectedReadyState()
    const released = step(
      ready,
      { type: 'PTT_PRESS' },
      { type: 'MIC_CAPTURE_ACTIVE' },
      { type: 'PTT_RELEASE' },
    )
    expect(released.state.phase).toBe('thinking')
    expect(released.effects).toContainEqual({ type: 'FLUSH_MIC_AND_SEND_SILENCE' })
    expect(released.effects).toContainEqual({
      type: 'START_THINKING_WATCHDOG',
      epoch: 1,
      timeoutMs: 15_000,
    })

    const completed = reduceSessionMachine(released.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'turn_complete' },
    })
    expect(completed.state.phase).toBe('ready')

    const midTurnValidationErr = reduceSessionMachine(released.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'error', message: 'text frame too large', field: 'text' },
    })
    expect(midTurnValidationErr.state.phase).toBe('ready')
    expect(midTurnValidationErr.state.sessionId).toBe('sess-1')
    expect(midTurnValidationErr.effects).toContainEqual({ type: 'CLEAR_THINKING_WATCHDOG' })

    const wrongEpoch = reduceSessionMachine(released.state, {
      type: 'THINKING_WATCHDOG_FIRED',
      epoch: 999,
    })
    expect(wrongEpoch.state.phase).toBe('thinking')

    const watchdogFired = reduceSessionMachine(released.state, {
      type: 'THINKING_WATCHDOG_FIRED',
      epoch: 1,
    })
    expect(watchdogFired.state.phase).toBe('ready')
  })

  it('Row 4: end waits for farewell audio drain, and PTT_PRESS during drainingFarewell flushes and opens a fresh session', () => {
    const ready = connectedReadyState('sess-farewell')
    const draining = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'end' } },
    )
    expect(draining.state.phase).toBe('drainingFarewell')
    expect(draining.effects.some((e) => e.type === 'CLOSE_WS')).toBe(false)

    const finished = reduceSessionMachine(draining.state, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: draining.state.playbackEpoch,
    })
    expect(finished.state.phase).toBe('ended')
    expect(finished.state.sessionId).toBeNull()
    expect(finished.effects).toContainEqual({ type: 'CLOSE_WS' })

    const interruptedDrain = reduceSessionMachine(draining.state, { type: 'PTT_PRESS' })
    expect(interruptedDrain.state.phase).toBe('connecting')
    expect(interruptedDrain.effects).toContainEqual({ type: 'FLUSH_PLAYER' })
    expect(interruptedDrain.effects).toContainEqual({ type: 'CLOSE_WS' })
    expect(interruptedDrain.effects).toContainEqual({
      type: 'OPEN_WS',
      epoch: 2,
      persona: 'chloe',
      sessionId: null,
    })
  })

  it('Row 5: WS_CLOSED after end, drainingFarewell, or session_expired is normal, while transient WS_CLOSED in active phases resumes with backoff', () => {
    const ready = connectedReadyState('sess-transient')
    const endedImmediate = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'end' },
    }).state
    expect(endedImmediate.phase).toBe('ended')

    const afterClose = reduceSessionMachine(endedImmediate, { type: 'WS_CLOSED', epoch: 1 })
    expect(afterClose.state.phase).toBe('ended')
    expect(afterClose.state.errorMessage).toBeNull()

    const paused = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'session_expired', message: 'Session paused due to inactivity' },
    }).state
    expect(paused.phase).toBe('paused')
    expect(paused.sessionExpiredMessage).toBe('Session paused due to inactivity')
    const pausedClose = reduceSessionMachine(paused, { type: 'WS_CLOSED', epoch: 1 })
    expect(pausedClose.state.phase).toBe('paused')
    expect(pausedClose.state.sessionExpiredMessage).toBe('Session paused due to inactivity')

    const reconnectingFromPaused = reduceSessionMachine(paused, { type: 'CONNECT_REQUESTED' }).state
    expect(reconnectingFromPaused.sessionExpiredMessage).toBeNull()

    // Transient Wi-Fi / socket drop in ready sets resumeSessionId and schedules reconnect!
    const droppedReady = reduceSessionMachine(ready, { type: 'WS_CLOSED', epoch: 1 })
    expect(droppedReady.state.phase).toBe('connecting')
    expect(droppedReady.state.resumeSessionId).toBe('sess-transient')
    expect(droppedReady.state.resumeAttempts).toBe(1)
    expect(droppedReady.effects).toContainEqual({
      type: 'SCHEDULE_RECONNECT',
      epoch: 2,
      attempt: 1,
    })
  })

  it('Row 6: go_away reconnects with same sessionId + lastUiSeq and caps WS_CLOSED retries with backoff', () => {
    const ready = connectedReadyState('sess-keep')
    const goAwayIdle = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'go_away', sessionId: 'sess-keep' },
    })
    expect(goAwayIdle.state.phase).toBe('connecting')
    expect(goAwayIdle.effects).toContainEqual({
      type: 'OPEN_WS',
      epoch: 2,
      persona: 'chloe',
      sessionId: 'sess-keep',
    })

    // Repeated WS_CLOSED failures schedule 250ms, 500ms, 1000ms backoff then transition to error.
    expect(RESUME_BACKOFF_DELAYS_MS).toEqual([250, 500, 1000])
    let cur = goAwayIdle.state
    for (let i = 0; i < MAX_RESUME_ATTEMPTS; i++) {
      const closed = reduceSessionMachine(cur, {
        type: 'WS_CLOSED',
        epoch: cur.connectionEpoch,
      })
      expect(closed.state.phase).toBe('connecting')
      expect(closed.state.resumeAttempts).toBe(i + 1)
      expect(closed.effects).toContainEqual({
        type: 'SCHEDULE_RECONNECT',
        epoch: closed.state.connectionEpoch,
        attempt: i + 1,
      })
      const timerFired = reduceSessionMachine(closed.state, {
        type: 'RECONNECT_TIMER_FIRED',
        epoch: closed.state.connectionEpoch,
      })
      expect(timerFired.effects).toContainEqual({
        type: 'OPEN_WS',
        epoch: closed.state.connectionEpoch,
        persona: 'chloe',
        sessionId: 'sess-keep',
      })
      cur = timerFired.state
    }
    const exhausted = reduceSessionMachine(cur, {
      type: 'WS_CLOSED',
      epoch: cur.connectionEpoch,
    })
    expect(exhausted.state.phase).toBe('error')
    expect(exhausted.state.resumeSessionId).toBeNull()

    // Deferred while speaking until PLAYER_DRAINED.
    const speaking = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'audio', data: 'AAAA' },
    }).state
    const deferred = step(
      speaking,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-keep' } },
      { type: 'WS_CLOSED', epoch: 1 },
    )
    expect(deferred.state.phase).toBe('agentSpeaking')
    expect(deferred.effects.some((e) => e.type === 'OPEN_WS')).toBe(false)

    const resumedAfterDrain = reduceSessionMachine(deferred.state, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: deferred.state.playbackEpoch,
    })
    expect(resumedAfterDrain.state.phase).toBe('connecting')
    expect(resumedAfterDrain.effects).toContainEqual({
      type: 'OPEN_WS',
      epoch: 2,
      persona: 'chloe',
      sessionId: 'sess-keep',
    })
  })

  it('Row 7, 8, 9, 10, 11: connection epochs, StrictMode idempotency, MIC_DENIED retry, key-repeat, and PERSONA_SWITCH', () => {
    const ready = connectedReadyState('sess-chloe')
    const switched = reduceSessionMachine(ready, {
      type: 'PERSONA_SWITCH',
      persona: 'david',
    }).state
    expect(switched.connectionEpoch).toBe(2)
    expect(
      reduceSessionMachine(switched, {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'error', message: 'stale' },
      }).state,
    ).toBe(switched)

    const init = createInitialSessionState('chloe')
    const first = reduceSessionMachine(init, { type: 'CONNECT_REQUESTED' })
    expect(reduceSessionMachine(first.state, { type: 'CONNECT_REQUESTED' }).effects).toEqual([])

    const denied = step(ready, { type: 'PTT_PRESS' }, { type: 'MIC_DENIED' })
    expect(denied.state.phase).toBe('error')
    expect(denied.state.micDenied).toBe(true)
    const retried = reduceSessionMachine(denied.state, { type: 'PTT_PRESS' })
    expect(retried.state.phase).toBe('capturing')
    expect(retried.effects).toEqual([{ type: 'START_MIC_CAPTURE' }])

    const capturing = reduceSessionMachine(ready, { type: 'PTT_PRESS' }).state
    expect(reduceSessionMachine(capturing, { type: 'PTT_PRESS' }).effects).toEqual([])
  })

  it('enforces exact-integer seq, preserves seenUiSeqKey.maxSeq across GoAway ready on the SAME sessionId, and resets on new sessionId / PERSONA_SWITCH', () => {
    const ready = connectedReadyState('sess-a')
    // Fractional seq is strictly rejected without Math.trunc coercion
    const fractional = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'ui_state', state: { seq: 2.9, page: 'spending' } },
    })
    expect(fractional.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(false)
    expect(fractional.state.seenUiSeqKey.maxSeq).toBe(0)

    const u1 = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'ui_state', state: { seq: 2, page: 'spending' } },
    })
    expect(u1.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 2, page: 'spending' },
    })

    const dup = reduceSessionMachine(u1.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'ui_state', state: { seq: 2, page: 'spending' } },
    })
    expect(dup.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(false)

    // GoAway resume on identical 'sess-a' preserves maxSeq === 2 and passes lastUiSeq: 2!
    const goAway = reduceSessionMachine(u1.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'go_away', sessionId: 'sess-a' },
    })
    expect(goAway.effects).toContainEqual({
      type: 'OPEN_WS',
      epoch: 2,
      persona: 'chloe',
      sessionId: 'sess-a',
      lastUiSeq: 2,
    })
    const reReadySameId = reduceSessionMachine(goAway.state, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: { type: 'ready', sessionId: 'sess-a' },
    }).state
    expect(reReadySameId.seenUiSeqKey).toEqual({ sessionId: 'sess-a', maxSeq: 2 })
    expect(reReadySameId.activeAgentName).toBe('everyday_banking_agent')

    // Stale echo seq=2 after GoAway is rejected, whereas seq=3 applies cleanly!
    const staleAfterResume = reduceSessionMachine(reReadySameId, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: { type: 'ui_state', state: { seq: 2, page: 'spending' } },
    })
    expect(staleAfterResume.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(false)

    const freshSeq3 = reduceSessionMachine(reReadySameId, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: { type: 'ui_state', state: { seq: 3, page: 'mortgage' } },
    })
    expect(freshSeq3.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 3, page: 'mortgage' },
    })
    expect(freshSeq3.state.activeAgentName).toBe('mortgage_agent')

    // Fresh/replacement sessionId ('sess-b') resets maxSeq to 0 and resets activeAgentName to root_agent!
    const reReadyNewId = reduceSessionMachine(freshSeq3.state, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: { type: 'ready', sessionId: 'sess-b' },
    }).state
    expect(reReadyNewId.seenUiSeqKey).toEqual({ sessionId: 'sess-b', maxSeq: 0 })
    expect(reReadyNewId.activeAgentName).toBe('root_agent')
  })

  it('halts pending reconnects on AUTH_SESSION_EXPIRED and uses environment-neutral fallback error copy', () => {
    const ready = connectedReadyState('sess-iap')
    const reconnecting = reduceSessionMachine(ready, { type: 'WS_CLOSED', epoch: 1 })
    expect(reconnecting.state.phase).toBe('connecting')
    expect(reconnecting.state.resumeSessionId).toBe('sess-iap')

    const expired = reduceSessionMachine(reconnecting.state, { type: 'AUTH_SESSION_EXPIRED' })
    expect(expired.state.phase).toBe('error')
    expect(expired.state.authExpired).toBe(true)
    expect(expired.state.resumeSessionId).toBeNull()
    expect(expired.state.errorMessage).toContain('Reload the page')
    expect(expired.effects).toContainEqual({ type: 'CLEAR_RECONNECT_TIMER' })
    expect(expired.effects).toContainEqual({ type: 'CLOSE_WS' })

    // Ignored when a live session is already active
    expect(reduceSessionMachine(ready, { type: 'AUTH_SESSION_EXPIRED' }).state).toBe(ready)

    // Environment-neutral WS_CLOSED fallback copy (no "localhost proxy")
    const initConnecting = reduceSessionMachine(createInitialSessionState('chloe'), {
      type: 'CONNECT_REQUESTED',
    }).state
    const closedInitial = reduceSessionMachine(initConnecting, {
      type: 'WS_CLOSED',
      epoch: initConnecting.connectionEpoch,
    }).state
    expect(closedInitial.errorMessage).toBe(
      'Connection lost. Unable to reach the concierge service.',
    )
    expect(closedInitial.errorMessage).not.toContain('localhost proxy')
  })
})

describe('Assistant text turn accumulation and whitespace normalization', () => {
  it('supports cumulative prefix snapshots, per-segment chunks, and repeated trailing digits (£450 + 0 -> £4500)', () => {
    const ready = connectedReadyState()
    const cum = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'In November', partial: true } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'In November you spent £2,018.64.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    expect(cum.turns).toHaveLength(1)
    expect(cum.turns[0]?.text).toBe('In November you spent £2,018.64.')
    expect(cum.turns[0]?.partial).toBe(false)

    const seg = step(
      cum,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'One moment while I check Netflix.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'text',
          text: 'Sign in to Account settings and select Cancel Membership.',
          partial: true,
        },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'text',
          text: 'Sign in to Account settings and select Cancel Membership.',
          partial: false,
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    ).state
    expect(seg.turns).toHaveLength(2)
    expect(seg.turns[1]?.text).toBe(
      'One moment while I check Netflix. Sign in to Account settings and select Cancel Membership.',
    )

    // P1-10: single-digit delta '0' after '£450' MUST NOT be swallowed by endsWith!
    const numericDelta = step(
      seg,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Target £450', partial: true } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: '0', partial: false } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 3 } },
    ).state
    expect(numericDelta.turns[2]?.text).toBe('Target £4500')
  })

  it('normalizes horizontal whitespace while preserving intentional newlines, comparisons, and original casing', () => {
    expect(
      normalizeProseWhitespace(
        '  Your BT broadband, OVO Energy, TSB, NHS, GWR, NOW, and UNITOM charges were NOT FLAGGED. \r\n\r\n\r\n-  Coffee < £50 and x<y.  ',
      ),
    ).toBe(
      'Your BT broadband, OVO Energy, TSB, NHS, GWR, NOW, and UNITOM charges were NOT FLAGGED.\n\n- Coffee < £50 and x<y.',
    )

    const ready = connectedReadyState('sess-casing')
    const streamed = step(
      ready,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Your BT bill is 4.50% AER and REALLY clear', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'at UNITOM.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    expect(streamed.turns[0]?.text).toBe('Your BT bill is 4.50% AER and REALLY clear at UNITOM.')
  })

  it('infers rewards_agent, emits APPLY_UI_STATE with maps_sources across primary and fallback updates, and suppresses duplicate seq', () => {
    const ready = connectedReadyState('sess-rewards')
    const placeSource = {
      title: 'Venue on Google Maps',
      uri: 'https://maps.google.com/?cid=1234567890',
      kind: 'place' as const,
    }
    const weatherSource = {
      title: 'Weather on Google Search',
      uri: 'https://www.google.com/search?q=weather+Manchester',
      kind: 'weather' as const,
    }

    // 1. Primary ui_state switches activeAgentName to rewards_agent and emits APPLY_UI_STATE with maps_sources
    const tier1Early = step(
      ready,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Offers nearby?' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: { seq: 1, page: 'rewards', maps_sources: [placeSource] },
        },
      },
    )
    expect(tier1Early.state.activeAgentName).toBe('rewards_agent')
    expect(tier1Early.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 1, page: 'rewards', maps_sources: [placeSource] },
    })

    const tier1WithText = step(
      tier1Early.state,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Here are offers nearby.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    expect(tier1WithText.turns[1]?.text).toBe('Here are offers nearby.')

    // 2. Subsequent ui_state emits APPLY_UI_STATE with multiple sources (places + weather)
    const tier2AfterNonPartial = step(
      tier1WithText,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Weekend plan?' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Here is a weekend itinerary.', partial: false },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: {
            seq: 2,
            page: 'rewards',
            rewards_view: 'itinerary',
            maps_sources: [placeSource, weatherSource],
          },
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    )
    expect(tier2AfterNonPartial.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: {
        seq: 2,
        page: 'rewards',
        rewards_view: 'itinerary',
        maps_sources: [placeSource, weatherSource],
      },
    })

    // 3. Fallback ui_state arrives on turnCompleted after text -> emits APPLY_UI_STATE cleanly
    const tier3Late = step(
      tier2AfterNonPartial.state,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Florists?' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Here are florists.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: { seq: 3, page: 'rewards', maps_sources: [placeSource] },
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 3 } },
    )
    expect(tier3Late.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 3, page: 'rewards', maps_sources: [placeSource] },
    })

    // 4. Duplicate seq (seq 3 replayed) is ignored and emits zero APPLY_UI_STATE effects
    const dupRes = step(tier3Late.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: {
        type: 'ui_state',
        state: { seq: 3, page: 'rewards', maps_sources: [placeSource, weatherSource] },
      },
    })
    expect(dupRes.effects.filter((e) => e.type === 'APPLY_UI_STATE')).toEqual([])
    expect(dupRes.state.seenUiSeqKey.maxSeq).toBe(3)

    // 5. Fresh seq 4 followed by interrupt advances maxSeq cleanly
    const interrupted = step(
      dupRes.state,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Interrupted turn' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: { seq: 4, page: 'rewards', maps_sources: [placeSource] },
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'interrupt' } },
    ).state
    expect(interrupted.seenUiSeqKey.maxSeq).toBe(4)
  })

  it('preserves bounded boundary newlines across split streaming deltas, cumulative replacements, numeric continuations, and turn resets', () => {
    const ready = connectedReadyState('sess-stream-breaks')

    // Leading newline-only delta outside an active turn creates zero blank turns
    const afterLeadingBlank = step(ready, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'text', text: '\n\n', partial: true },
    }).state
    expect(afterLeadingBlank.turns).toHaveLength(0)

    // Split deltas with leading newlines + standalone newline-only break delta merge cleanly
    const splitTurn = step(
      afterLeadingBlank,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Offers:', partial: true } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: '\n- Venue A.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: '\n- Venue B.', partial: true },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: '\n\n\n', partial: true } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Next?', partial: false } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    expect(splitTurn.turns).toHaveLength(1)
    expect(splitTurn.turns[0]?.text).toBe('Offers:\n- Venue A.\n- Venue B.\n\nNext?')

    // Cumulative partial frames with trailing newlines replace cleanly without duplicating breaks
    const cumulativeTurn = step(
      splitTurn,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Plan:\n', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Plan:\n- Stop 1.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Plan:\n- Stop 1.\n- Stop 2.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    ).state
    expect(cumulativeTurn.turns).toHaveLength(2)
    expect(cumulativeTurn.turns[1]?.text).toBe('Plan:\n- Stop 1.\n- Stop 2.')

    // Numeric continuation without newlines stays unspaced; trailing newline trims cleanly on interrupt
    const numericTurn = step(
      cumulativeTurn,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Save £8', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: '.40\n\n', partial: true },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'interrupt' } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: '\nFresh reply.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 3 } },
    ).state
    expect(numericTurn.turns[2]?.text).toBe('Save £8.40')
    expect(numericTurn.turns[2]?.interrupted).toBe(true)
    expect(numericTurn.turns[3]?.text).toBe('Fresh reply.')

    // Split bullet list across GoAway -> verified same-ID ready resume preserves line breaks cleanly
    const resumedSplit = step(
      numericTurn,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Offers:\n- A.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'go_away', sessionId: 'sess-stream-breaks' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 2,
        msg: { type: 'ready', sessionId: 'sess-stream-breaks' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 2,
        msg: { type: 'text', text: '\n- B.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'turn_complete', turnIndex: 4 } },
    ).state
    expect(resumedSplit.turns[4]?.text).toBe('Offers:\n- A.\n- B.')

    // Even when pre-GoAway ends with "\n" and resumed delta starts with "\n", both items stay split
    const resumedDoubleBreak = step(
      resumedSplit,
      {
        type: 'SERVER_MESSAGE',
        epoch: 2,
        msg: { type: 'text', text: 'Offers:\n- A.\n', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 2,
        msg: { type: 'go_away', sessionId: 'sess-stream-breaks' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 3,
        msg: { type: 'ready', sessionId: 'sess-stream-breaks' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 3,
        msg: { type: 'text', text: '\n- B.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 3, msg: { type: 'turn_complete', turnIndex: 5 } },
    ).state
    expect(resumedDoubleBreak.turns[5]?.text).toBe('Offers:\n- A.\n\n- B.')
  })

  it('replays active location or pending revocation on verified same-session resume strictly BEFORE queued text', () => {
    const ready = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-loc-order' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    ).state

    // GoAway -> clear while connecting -> submit text -> verified same-ID resume replays revoke BEFORE text
    const queued = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-loc-order' } },
      { type: 'LOCATION_CLEARED' },
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Show offers' },
    )
    expect(queued.state.location).toEqual({ kind: 'revoked', sessionId: 'sess-loc-order' })

    const onReady = reduceSessionMachine(queued.state, {
      type: 'SERVER_MESSAGE',
      epoch: queued.state.connectionEpoch,
      msg: { type: 'ready', sessionId: 'sess-loc-order' },
    })
    expect(onReady.effects[0]).toEqual({
      type: 'SEND_CLIENT_LOCATION',
      lat: null,
      lng: null,
    })
    expect(onReady.effects[1]).toEqual({
      type: 'SEND_CLIENT_TEXT',
      text: 'Show offers',
    })

    // Second verified resume of the same session idempotently replays revocation until superseded
    const secondGoAway = reduceSessionMachine(onReady.state, {
      type: 'SERVER_MESSAGE',
      epoch: onReady.state.connectionEpoch,
      msg: { type: 'go_away', sessionId: 'sess-loc-order' },
    })
    const secondReady = reduceSessionMachine(secondGoAway.state, {
      type: 'SERVER_MESSAGE',
      epoch: secondGoAway.state.connectionEpoch,
      msg: { type: 'ready', sessionId: 'sess-loc-order' },
    })
    expect(secondReady.effects[0]).toEqual({
      type: 'SEND_CLIENT_LOCATION',
      lat: null,
      lng: null,
    })
  })

  it('treats MIC_DENIED with live session as connected for revoke', () => {
    const micDeniedWithLoc = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-mic' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
      { type: 'PTT_PRESS' },
      { type: 'MIC_DENIED' },
    ).state
    expect(micDeniedWithLoc.phase).toBe('error')
    expect(micDeniedWithLoc.micDenied).toBe(true)
    expect(micDeniedWithLoc.sessionId).toBe('sess-mic')

    // Clearing in MIC_DENIED sends revoke immediately over the live socket
    const cleared = reduceSessionMachine(micDeniedWithLoc, { type: 'LOCATION_CLEARED' })
    expect(cleared.state.location).toEqual({ kind: 'revoked', sessionId: 'sess-mic' })
    expect(cleared.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])
  })

  it('clears location consent on termination or replacement sessionId while supporting intentional pre-connect opt-in (F2)', () => {
    const baseReady = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-1' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    ).state

    // 1. session_expired wipes consent; new session never replays old coords
    const expired = reduceSessionMachine(baseReady, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'session_expired', message: 'Session paused.' },
    }).state
    expect(expired.location).toEqual({ kind: 'unchanged' })
    const afterExpiredReady = step(
      expired,
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: expired.connectionEpoch + 1, msg: { type: 'ready', sessionId: 'sess-fresh' } },
    )
    expect(afterExpiredReady.effects.filter((e) => e.type === 'SEND_CLIENT_LOCATION')).toEqual([])

    // 2. end (both immediate and drainingFarewell) wipes consent
    const ended = reduceSessionMachine(baseReady, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'end' },
    }).state
    expect(ended.location).toEqual({ kind: 'unchanged' })

    const draining = step(
      baseReady,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AA==' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'end' } },
    ).state
    expect(draining.phase).toBe('drainingFarewell')
    expect(draining.location).toEqual({ kind: 'unchanged' })

    // 3. Replacement sessionId on ready clears prior session consent and never replays old coords
    const goAway = reduceSessionMachine(baseReady, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'go_away', sessionId: 'sess-1' },
    }).state
    const replaced = reduceSessionMachine(goAway, {
      type: 'SERVER_MESSAGE',
      epoch: goAway.connectionEpoch,
      msg: { type: 'ready', sessionId: 'sess-replacement' },
    })
    expect(replaced.state.location).toEqual({ kind: 'unchanged' })
    expect(replaced.effects.filter((e) => e.type === 'SEND_CLIENT_LOCATION')).toEqual([])

    // 4. Intentional new opt-in while connecting binds to the new sessionId and sends on ready
    const optedInConnecting = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    ).state
    const onNewReady = reduceSessionMachine(optedInConnecting, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'ready', sessionId: 'sess-opt-in' },
    })
    expect(onNewReady.effects[0]).toEqual({
      type: 'SEND_CLIENT_LOCATION',
      lat: 53.4824,
      lng: -2.2356,
      grantId: 1,
    })
    expect(onNewReady.state.location).toEqual({
      kind: 'set',
      coords: { lat: 53.4824, lng: -2.2356 },
      grantId: 1,
      sessionId: 'sess-opt-in',
    })

    // 5. Pre-connect opt-in followed by clear before any ready sends nothing
    const clearedBeforeReady = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
      { type: 'LOCATION_CLEARED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-clean' } },
    )
    expect(clearedBeforeReady.state.location).toEqual({ kind: 'unchanged' })
    expect(clearedBeforeReady.effects.filter((e) => e.type === 'SEND_CLIENT_LOCATION')).toEqual([])
  })

  it('clears locationRequestPending on GoAway/reconnect epoch changes (F3) and preserves seenUiSeqKey across verified split-response resume (F10)', () => {
    const placeSource = {
      title: 'Split Venue on Google Maps',
      uri: 'https://maps.google.com/?cid=5555555555',
      kind: 'place' as const,
    }
    const ready = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-split' } },
    ).state

    // Start geolocation request AND receive Tier 1 ui_state before GoAway interrupts the response
    const midResponse = step(
      ready,
      { type: 'LOCATION_REQUEST_STARTED' },
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Offers nearby?' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: { seq: 1, page: 'rewards', maps_sources: [placeSource] },
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-split' } },
    ).state
    // F3: GoAway clears pending geolocation lock immediately
    expect(midResponse.locationRequestPending).toBe(false)
    expect(midResponse.seenUiSeqKey).toEqual({ sessionId: 'sess-split', maxSeq: 1 })

    // F10: Verified same-session resume preserves seenUiSeqKey and delivers resumed text cleanly
    const resumed = step(
      midResponse,
      {
        type: 'SERVER_MESSAGE',
        epoch: midResponse.connectionEpoch,
        msg: { type: 'ready', sessionId: 'sess-split' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: midResponse.connectionEpoch,
        msg: { type: 'text', text: 'Here are the offers nearby.', partial: false },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: midResponse.connectionEpoch,
        msg: { type: 'turn_complete', turnIndex: 1 },
      },
    ).state
    expect(resumed.turns[1]?.text).toBe('Here are the offers nearby.')
    expect(resumed.seenUiSeqKey).toEqual({ sessionId: 'sess-split', maxSeq: 1 })
  })

  it('bumps monotonic locationGrantId (F3), fails closed on all location server errors, and handles continuous-mode GoAway & text precedence (F5)', () => {
    const ready = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-retry' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    ).state
    const grantA = ready.location.kind === 'set' ? ready.location.grantId : null
    expect(grantA).toBe(1)

    // Proxy location rejection on any location field fails closed on local consent + browser UI state,
    // emits an idempotent null-pair clear, and retains `'revoked'` for same-ID resume without ending turns.
    for (const locField of ['location', 'lat', 'lng', 'grantId'] as const) {
      const grantedWithBrowserUi = step(
        createInitialSessionState('chloe'),
        { type: 'CONNECT_REQUESTED' },
        { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: `sess-err-${locField}` } },
        { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
        {
          type: 'SERVER_MESSAGE',
          epoch: 1,
          msg: {
            type: 'ui_state',
            state: {
              seq: 1,
              page: 'rewards',
              rewards_location_source: 'browser',
              rewards_location_grant_id: 1,
              rewards_area_label: 'Shared location',
            },
          },
        },
      )
      expect(grantedWithBrowserUi.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(true)
      const rejected = reduceSessionMachine(grantedWithBrowserUi.state, {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'error', field: locField, message: `Bad ${locField}` },
      })
      expect(rejected.state.phase).toBe('ready')
      expect(rejected.state.location).toEqual({
        kind: 'revoked',
        sessionId: `sess-err-${locField}`,
      })
      expect(rejected.state.locationError).toBe(`Bad ${locField}`)
      expect(rejected.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])
    }

    // F2: Live location rejection during held barge-in PTT preserves capturing/mic/floor through PTT_RELEASE
    const duringPtt = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-ptt-loc-err' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AA==' } },
      { type: 'PTT_PRESS' },
      { type: 'MIC_CAPTURE_ACTIVE' },
    ).state
    expect(duringPtt.phase).toBe('capturing')
    expect(duringPtt.hasCapturedAudioInTurn).toBe(true)
    expect(duringPtt.userHasFloor).toBe(true)
    const errDuringPtt = reduceSessionMachine(duringPtt, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'error', field: 'location', message: 'invalid location' },
    })
    expect(errDuringPtt.state.phase).toBe('capturing')
    expect(errDuringPtt.state.micActive).toBe(true)
    expect(errDuringPtt.state.hasCapturedAudioInTurn).toBe(true)
    expect(errDuringPtt.state.userHasFloor).toBe(true)
    expect(errDuringPtt.state.location).toEqual({
      kind: 'revoked',
      sessionId: 'sess-ptt-loc-err',
    })
    expect(errDuringPtt.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])
    const afterPttRelease = reduceSessionMachine(errDuringPtt.state, { type: 'PTT_RELEASE' })
    expect(afterPttRelease.state.phase).toBe('thinking')
    expect(afterPttRelease.effects.some((e) => e.type === 'FLUSH_MIC_AND_SEND_SILENCE')).toBe(true)
    expect(afterPttRelease.effects.some((e) => e.type === 'START_THINKING_WATCHDOG')).toBe(true)

    // F2: Live location rejection during thinking and agentSpeaking preserves phase/playback/watchdog
    const duringThinking = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-think-loc-err' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Check my balance' },
    ).state
    const errDuringThinking = reduceSessionMachine(duringThinking, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'error', field: 'lat', message: 'invalid lat' },
    })
    expect(errDuringThinking.state.phase).toBe('thinking')
    expect(errDuringThinking.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])

    const duringSpeaking = reduceSessionMachine(duringThinking, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'audio', data: 'AA==' },
    }).state
    expect(duringSpeaking.phase).toBe('agentSpeaking')
    const errDuringSpeaking = reduceSessionMachine(duringSpeaking, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'error', field: 'grantId', message: 'invalid grantId' },
    })
    expect(errDuringSpeaking.state.phase).toBe('agentSpeaking')
    expect(errDuringSpeaking.state.playerActive).toBe(true)
    expect(errDuringSpeaking.state.playbackEpoch).toBe(duringSpeaking.playbackEpoch)
    expect(errDuringSpeaking.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])

    // F3: Delayed error for an earlier grant arriving after a newer grant fails closed upstream
    // immediately AND replays null-pair revocation on same-ID resume.
    const newerGrantC = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-race-c' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 }, // grant 1
      { type: 'LOCATION_SET', lat: 53.4831, lng: -2.2361 }, // grant 2
      { type: 'LOCATION_SET', lat: 51.5128, lng: -0.1322 }, // grant 3
    ).state
    expect(newerGrantC.location).toEqual({
      kind: 'set',
      coords: { lat: 51.5128, lng: -0.1322 },
      grantId: 3,
      sessionId: 'sess-race-c',
    })
    const lateErrForB = reduceSessionMachine(newerGrantC, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'error', field: 'location', message: 'invalid location' },
    })
    expect(lateErrForB.state.location).toEqual({
      kind: 'revoked',
      sessionId: 'sess-race-c',
    })
    expect(lateErrForB.effects).toEqual([{ type: 'SEND_CLIENT_LOCATION', lat: null, lng: null }])
    const goAwayAfterLateErr = reduceSessionMachine(lateErrForB.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'go_away', sessionId: 'sess-race-c' },
    }).state
    const resumedAfterLateErr = reduceSessionMachine(goAwayAfterLateErr, {
      type: 'SERVER_MESSAGE',
      epoch: goAwayAfterLateErr.connectionEpoch,
      msg: { type: 'ready', sessionId: 'sess-race-c' },
    })
    expect(resumedAfterLateErr.effects).toContainEqual({
      type: 'SEND_CLIENT_LOCATION',
      lat: null,
      lng: null,
    })

    // F3: Session expiry clears location grant, and a new grant with identical coords gets a fresh grant ID
    const afterExpiry = reduceSessionMachine(ready, {
      type: 'SERVER_MESSAGE',
      epoch: ready.connectionEpoch,
      msg: { type: 'session_expired', message: 'Expired' },
    }).state
    expect(afterExpiry.location).toEqual({ kind: 'unchanged' })
    expect(afterExpiry.sessionExpiredMessage).toBe('Expired')
    const freshSessionGrant = step(
      afterExpiry,
      { type: 'CONNECT_REQUESTED' },
      {
        type: 'SERVER_MESSAGE',
        epoch: afterExpiry.connectionEpoch + 1,
        msg: { type: 'ready', sessionId: 'sess-b' },
      },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    ).state
    expect(freshSessionGrant.location.kind).toBe('set')
    if (freshSessionGrant.location.kind === 'set') {
      expect(freshSessionGrant.location.grantId).toBeGreaterThan(grantA!)
    }

    // F5: Continuous mode Tier 1 -> GoAway -> same-ID ready rearms capture cleanly,
    // while explicit queued text takes precedence over implicit continuous rearm
    const contSource = {
      title: 'Continuous Venue on Google Maps',
      uri: 'https://maps.google.com/?cid=6666666666',
      kind: 'place' as const,
    }
    const contMidResponseRes = step(
      createInitialSessionState('chloe', 'continuous'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-cont' } },
      { type: 'PTT_PRESS' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'ui_state',
          state: { seq: 1, page: 'rewards', maps_sources: [contSource] },
        },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-cont' } },
    )
    const contMidResponse = contMidResponseRes.state
    expect(contMidResponse.pendingPostConnect).toBeNull()
    expect(contMidResponseRes.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 1, page: 'rewards', maps_sources: [contSource] },
    })

    const contResumed = step(
      contMidResponse,
      {
        type: 'SERVER_MESSAGE',
        epoch: contMidResponse.connectionEpoch,
        msg: { type: 'ready', sessionId: 'sess-cont' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: contMidResponse.connectionEpoch,
        msg: { type: 'text', text: 'Here are your continuous-mode offers.', partial: false },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: contMidResponse.connectionEpoch,
        msg: { type: 'turn_complete', turnIndex: 1 },
      },
    ).state
    expect(contResumed.phase).toBe('capturing')
    expect(contResumed.turns[0]?.text).toBe('Here are your continuous-mode offers.')

    // Explicit queued text during continuous-mode GoAway wins over implicit mic rearm
    const contQueuedText = step(
      contResumed,
      {
        type: 'SERVER_MESSAGE',
        epoch: contResumed.connectionEpoch,
        msg: { type: 'go_away', sessionId: 'sess-cont' },
      },
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Switch to Leeds' },
    ).state
    const contTextReady = reduceSessionMachine(contQueuedText, {
      type: 'SERVER_MESSAGE',
      epoch: contQueuedText.connectionEpoch,
      msg: { type: 'ready', sessionId: 'sess-cont' },
    })
    expect(contTextReady.state.phase).toBe('thinking')
    expect(contTextReady.effects.some((e) => e.type === 'SEND_CLIENT_TEXT')).toBe(true)
    expect(contTextReady.effects.some((e) => e.type === 'START_MIC_CAPTURE')).toBe(false)

    // F2: GoAway emits STOP_MIC_CAPTURE so continuous audio cannot stream onto an unverified replacement socket
    const goAwayWithMic = reduceSessionMachine(contResumed, {
      type: 'SERVER_MESSAGE',
      epoch: contResumed.connectionEpoch,
      msg: { type: 'go_away', sessionId: 'sess-cont' },
    })
    expect(goAwayWithMic.effects.some((e) => e.type === 'STOP_MIC_CAPTURE')).toBe(true)
  })

  it('correlates browser ui_state strictly by rewards_location_grant_id and rejects stale browser frames on any page without mutating activeAgentName', () => {
    const withGrantA = step(
      createInitialSessionState('chloe'),
      { type: 'CONNECT_REQUESTED' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'ready', sessionId: 'sess-grant-corr' } },
      { type: 'LOCATION_SET', lat: 53.4824, lng: -2.2356 },
    )
    expect(withGrantA.state.location).toEqual({
      kind: 'set',
      coords: { lat: 53.4824, lng: -2.2356 },
      grantId: 1,
      sessionId: 'sess-grant-corr',
    })
    expect(withGrantA.effects.find((e) => e.type === 'SEND_CLIENT_LOCATION')).toEqual({
      type: 'SEND_CLIENT_LOCATION',
      lat: 53.4824,
      lng: -2.2356,
      grantId: 1,
    })

    // 1. Apply browser Grant A payload carrying arrival leg + Maps sources, then verify same-grant resume keeps Grant A active
    const appliedARes = reduceSessionMachine(withGrantA.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: {
        type: 'ui_state',
        state: {
          seq: 1,
          page: 'rewards',
          rewards_area_label: 'Grant A Manchester',
          rewards_location_source: 'browser',
          rewards_location_grant_id: 1,
          rewards_arrival_leg: {
            to_id: 'manchester-unitom',
            distance_meters: 90,
            duration_minutes: 1,
            distance_status: 'live',
            encoded_polyline: '_p~iF~ps|U_ulLnnqC',
          },
          maps_sources: [
            {
              title: 'Grant A Route',
              uri: 'https://maps.google.com/?cid=111',
              kind: 'route',
            },
          ],
        },
      },
    })
    expect(appliedARes.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(true)

    const resumedSameGrant = step(
      appliedARes.state,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-grant-corr' } },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'ready', sessionId: 'sess-grant-corr' } },
    ).state
    expect(resumedSameGrant.location).toEqual({
      kind: 'set',
      coords: { lat: 53.4824, lng: -2.2356 },
      grantId: 1,
      sessionId: 'sess-grant-corr',
    })

    // 2. Clearing Grant A revokes location; issuing Grant B advances grantId to 2.
    const clearedA = reduceSessionMachine(resumedSameGrant, { type: 'LOCATION_CLEARED' }).state
    expect(clearedA.location).toEqual({ kind: 'revoked', sessionId: 'sess-grant-corr' })

    const withGrantB = reduceSessionMachine(clearedA, {
      type: 'LOCATION_SET',
      lat: 51.5128,
      lng: -0.1322,
    }).state
    expect(withGrantB.location).toEqual({
      kind: 'set',
      coords: { lat: 51.5128, lng: -0.1322 },
      grantId: 2,
      sessionId: 'sess-grant-corr',
    })

    // 3. Matching Grant B frame applies cleanly; replacement sessionId clears consent so stale Grant B frames are rejected.
    const appliedB = reduceSessionMachine(withGrantB, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: {
        type: 'ui_state',
        state: {
          seq: 2,
          page: 'rewards',
          rewards_area_label: 'Grant B London',
          rewards_location_source: 'browser',
          rewards_location_grant_id: 2,
          rewards_arrival_leg: {
            to_id: 'london-koya-soho',
            distance_meters: 150,
            duration_minutes: 2,
            distance_status: 'live',
            encoded_polyline: '_p~iF~ps|U_ulLnnqC',
          },
        },
      },
    })
    expect(appliedB.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: expect.objectContaining({ rewards_area_label: 'Grant B London' }),
    })

    const replacedSess = step(
      appliedB.state,
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'go_away', sessionId: 'sess-grant-corr' } },
      { type: 'SERVER_MESSAGE', epoch: 3, msg: { type: 'ready', sessionId: 'sess-replaced-new' } },
    ).state
    expect(replacedSess.location).toEqual({ kind: 'unchanged' })

    // 4. Pivot to savings_agent, then send (a) stale browser-tagged `home` frame and (b) stale browser-tagged `rewards` frame:
    //    BOTH must be suppressed, advance seenUiSeqKey, emit zero APPLY_UI_STATE, and keep activeAgentName === 'savings_agent'!
    const onSavings = reduceSessionMachine(appliedB.state, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: {
        type: 'ui_state',
        state: { seq: 3, page: 'savings', extra_monthly_pence: 4500 },
      },
    }).state
    expect(onSavings.activeAgentName).toBe('savings_agent')

    const staleBrowserHome = reduceSessionMachine(onSavings, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: {
        type: 'ui_state',
        state: {
          seq: 4,
          page: 'home',
          rewards_location_source: 'browser',
          rewards_location_grant_id: 1,
        },
      },
    })
    expect(staleBrowserHome.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(false)
    expect(staleBrowserHome.state.seenUiSeqKey).toEqual({ sessionId: 'sess-grant-corr', maxSeq: 4 })
    expect(staleBrowserHome.state.activeAgentName).toBe('savings_agent')

    const lateGrantARewards = reduceSessionMachine(staleBrowserHome.state, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: {
        type: 'ui_state',
        state: {
          seq: 5,
          page: 'rewards',
          rewards_area_label: 'Late Grant A Manchester',
          rewards_location_source: 'browser',
          rewards_location_grant_id: 1,
        },
      },
    })
    expect(lateGrantARewards.effects.some((e) => e.type === 'APPLY_UI_STATE')).toBe(false)
    expect(lateGrantARewards.state.seenUiSeqKey).toEqual({
      sessionId: 'sess-grant-corr',
      maxSeq: 5,
    })
    expect(lateGrantARewards.state.activeAgentName).toBe('savings_agent')
  })

  it('concatenates stateful-proxy sanitized deltas and cumulative replays cleanly', () => {
    const ready = connectedReadyState('sess-stream-deltas')
    const afterDeltas = step(
      ready,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Your balance is', partial: true } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: '£1,200.', partial: true } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Your balance is £1,200. Anything else?', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state

    expect(afterDeltas.turns).toHaveLength(1)
    expect(afterDeltas.turns[0]?.text).toBe('Your balance is £1,200. Anything else?')
    expect(afterDeltas.turns[0]?.partial).toBe(false)
  })

  it('clears deferred pendingGoAwaySessionId on end, session_expired, and fresh sessions so old session A can never reopen (F23)', () => {
    // 1. audio in A -> go_away(A) -> end -> PLAYER_DRAINED -> fresh text opens B -> ready(B) -> next text/PTT stay on B
    const speakingWithGoAway = step(
      connectedReadyState('sess-A'),
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-A' } },
    ).state
    expect(speakingWithGoAway.pendingGoAwaySessionId).toBe('sess-A')

    const endedDraining = reduceSessionMachine(speakingWithGoAway, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'end' },
    }).state
    expect(endedDraining.phase).toBe('drainingFarewell')
    expect(endedDraining.pendingGoAwaySessionId).toBeNull()

    const drained = reduceSessionMachine(endedDraining, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: endedDraining.playbackEpoch,
    }).state
    expect(drained.phase).toBe('ended')
    expect(drained.pendingGoAwaySessionId).toBeNull()

    const freshStart = reduceSessionMachine(drained, {
      type: 'CLIENT_TEXT_SUBMIT',
      text: 'Hello fresh session',
    })
    expect(freshStart.state.phase).toBe('connecting')
    expect(freshStart.state.pendingGoAwaySessionId).toBeNull()
    expect(freshStart.effects.find((e) => e.type === 'OPEN_WS')).toMatchObject({
      type: 'OPEN_WS',
      sessionId: null,
    })

    const readyB = step(
      freshStart.state,
      {
        type: 'SERVER_MESSAGE',
        epoch: freshStart.state.connectionEpoch,
        msg: { type: 'ready', sessionId: 'sess-B' },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: freshStart.state.connectionEpoch,
        msg: { type: 'turn_complete', turnIndex: 1 },
      },
    ).state
    expect(readyB.phase).toBe('ready')
    expect(readyB.sessionId).toBe('sess-B')
    expect(readyB.pendingGoAwaySessionId).toBeNull()

    const nextTextOnB = reduceSessionMachine(readyB, {
      type: 'CLIENT_TEXT_SUBMIT',
      text: 'Stay on B',
    })
    expect(nextTextOnB.state.phase).toBe('thinking')
    expect(nextTextOnB.effects.some((e) => e.type === 'OPEN_WS')).toBe(false)

    const nextPttOnB = reduceSessionMachine(readyB, { type: 'PTT_PRESS' })
    expect(nextPttOnB.state.phase).toBe('capturing')
    expect(nextPttOnB.effects.some((e) => e.type === 'OPEN_WS')).toBe(false)

    // 2. audio in A -> go_away(A) -> session_expired -> late PLAYER_DRAINED stays paused (never reopens A)
    const expired = reduceSessionMachine(speakingWithGoAway, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'session_expired', message: 'Paused due to inactivity.' },
    }).state
    expect(expired.phase).toBe('paused')
    expect(expired.pendingGoAwaySessionId).toBeNull()
    const lateDrain = reduceSessionMachine(expired, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: expired.playbackEpoch,
    })
    expect(lateDrain.state.phase).toBe('paused')
    expect(lateDrain.effects).toEqual([])
  })

  it('guards queued text during connecting from duplicate text submit or PTT clobbering (B-02) and clears pendingPostConnect on terminal resets (B-03)', () => {
    const connecting = reduceSessionMachine(createInitialSessionState('chloe'), {
      type: 'CONNECT_REQUESTED',
    }).state
    const queuedFirst = reduceSessionMachine(connecting, {
      type: 'CLIENT_TEXT_SUBMIT',
      text: 'First message',
    })
    expect(queuedFirst.state.pendingPostConnect).toEqual({ kind: 'text', text: 'First message' })
    expect(queuedFirst.state.turns).toHaveLength(1)

    // Second text submit while connecting is ignored without overwriting or adding a duplicate turn.
    const dupText = reduceSessionMachine(queuedFirst.state, {
      type: 'CLIENT_TEXT_SUBMIT',
      text: 'Second message',
    })
    expect(dupText.state).toBe(queuedFirst.state)
    expect(dupText.effects).toEqual([])

    // PTT press while text is queued does not clobber pendingPostConnect.
    const pttWhileQueued = reduceSessionMachine(queuedFirst.state, { type: 'PTT_PRESS' })
    expect(pttWhileQueued.state).toBe(queuedFirst.state)
    expect(pttWhileQueued.effects).toEqual([])

    // Terminal transitions clear pendingPostConnect, activeAgentName, and turnCompletedWhileSpeaking,
    // and mark discarded queued text turns as notSent.
    const disconnected = reduceSessionMachine(queuedFirst.state, { type: 'DISCONNECT_REQUESTED' })
    expect(disconnected.state.pendingPostConnect).toBeNull()
    expect(disconnected.state.turnCompletedWhileSpeaking).toBe(false)
    expect(disconnected.state.turns[0]?.notSent).toBe(true)

    const authExpired = reduceSessionMachine(queuedFirst.state, { type: 'AUTH_SESSION_EXPIRED' })
    expect(authExpired.state.pendingPostConnect).toBeNull()
    expect(authExpired.state.turnCompletedWhileSpeaking).toBe(false)
    expect(authExpired.state.turns[0]?.notSent).toBe(true)

    const wsClosed = reduceSessionMachine(queuedFirst.state, {
      type: 'WS_CLOSED',
      epoch: queuedFirst.state.connectionEpoch,
    })
    expect(wsClosed.state.phase).toBe('error')
    expect(wsClosed.state.pendingPostConnect).toBeNull()
    expect(wsClosed.state.turns[0]?.notSent).toBe(true)

    const sessionExpired = reduceSessionMachine(queuedFirst.state, {
      type: 'SERVER_MESSAGE',
      epoch: queuedFirst.state.connectionEpoch,
      msg: { type: 'session_expired', message: 'Paused' },
    })
    expect(sessionExpired.state.phase).toBe('paused')
    expect(sessionExpired.state.pendingPostConnect).toBeNull()
    expect(sessionExpired.state.turns[0]?.notSent).toBe(true)

    // CONNECT_REQUESTED also clears stale pendingPostConnect/turnCompletedWhileSpeaking.
    const reconnected = reduceSessionMachine(
      { ...disconnected.state, pendingPostConnect: { kind: 'text', text: 'stale' }, turnCompletedWhileSpeaking: true },
      { type: 'CONNECT_REQUESTED' },
    )
    expect(reconnected.state.pendingPostConnect).toBeNull()
    expect(reconnected.state.turnCompletedWhileSpeaking).toBe(false)
  })
})

describe('STOP_AGENT_SPEAKING and mid-stream turn suppression', () => {
  it('flushes queued audio after turn_complete in PTT mode, ignores stale PLAYER_DRAINED, and plays the next turn', () => {
    const ready = connectedReadyState('sess-stop-post-tc')
    const speakingDoneStreaming = step(
      ready,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Give me a long breakdown' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Here is a lengthy breakdown.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state

    expect(speakingDoneStreaming.phase).toBe('agentSpeaking')
    expect(speakingDoneStreaming.turnCompletedWhileSpeaking).toBe(true)
    const oldPlaybackEpoch = speakingDoneStreaming.playbackEpoch

    const stopped = reduceSessionMachine(speakingDoneStreaming, { type: 'STOP_AGENT_SPEAKING' })
    expect(stopped.state.phase).toBe('ready')
    expect(stopped.state.playerActive).toBe(false)
    expect(stopped.state.playbackEpoch).toBe(oldPlaybackEpoch + 1)
    expect(stopped.state.stoppedTurnSuppression).toBe('none')
    expect(stopped.state.turns[1]?.interrupted).toBe(true)
    expect(stopped.state.turns[1]?.partial).toBe(false)
    expect(stopped.effects).toContainEqual({ type: 'FLUSH_PLAYER' })

    // Stale PLAYER_DRAINED from the flushed audio epoch is ignored cleanly.
    const staleDrain = reduceSessionMachine(stopped.state, {
      type: 'PLAYER_DRAINED',
      playbackEpoch: oldPlaybackEpoch,
    })
    expect(staleDrain.state).toBe(stopped.state)
    expect(staleDrain.effects).toEqual([])

    // Subsequent turns play normally without suppression.
    const nextReply = step(
      stopped.state,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Short reply please' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Sure.', partial: false } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'BBBB' } },
    )
    expect(nextReply.state.phase).toBe('agentSpeaking')
    expect(nextReply.effects).toContainEqual({
      type: 'ENQUEUE_AUDIO',
      data: 'BBBB',
      playbackEpoch: stopped.state.playbackEpoch,
    })
  })

  it('suppresses late audio, text, and search suggestions mid-stream while syncing ui_state and turn_diagnostics until turn_complete', () => {
    const ready = connectedReadyState('sess-stop-mid-stream')
    const streaming = step(
      ready,
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Tell me everything about London rewards' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'First sentence of a very long reply.', partial: true },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'AAAA' } },
    ).state

    expect(streaming.phase).toBe('agentSpeaking')
    expect(streaming.turnCompletedWhileSpeaking).toBe(false)

    const stopped = reduceSessionMachine(streaming, { type: 'STOP_AGENT_SPEAKING' })
    expect(stopped.state.phase).toBe('ready')
    expect(stopped.state.stoppedTurnSuppression).toBe('suppressing')
    expect(stopped.state.turns[1]?.interrupted).toBe(true)
    expect(stopped.effects).toContainEqual({ type: 'FLUSH_PLAYER' })

    const suppressedBurst = step(
      stopped.state,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'LATE_AUDIO' } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Second sentence that should not appear.', partial: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'search_suggestions',
          htmls: ['<div>late</div>'],
          webSearchQueries: ['late'],
          citations: [],
        },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'ui_state', state: { seq: 1, page: 'rewards' } },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: {
          type: 'turn_diagnostics',
          turnIndex: 1,
          agentTransfers: [{ targetAgent: 'rewards_agent' }],
        },
      },
    )
    expect(suppressedBurst.state.phase).toBe('ready')
    expect(suppressedBurst.state.stoppedTurnSuppression).toBe('suppressing')
    expect(suppressedBurst.state.turns[1]?.text).toBe('First sentence of a very long reply.')
    expect(suppressedBurst.state.turns[1]?.searchSuggestions).toBeUndefined()
    expect(suppressedBurst.state.seenUiSeqKey.maxSeq).toBe(1)
    expect(suppressedBurst.state.activeAgentName).toBe('rewards_agent')
    expect(suppressedBurst.effects.some((e) => e.type === 'ENQUEUE_AUDIO')).toBe(false)
    expect(suppressedBurst.effects).toContainEqual({
      type: 'APPLY_UI_STATE',
      state: { seq: 1, page: 'rewards' },
    })

    const completed = reduceSessionMachine(suppressedBurst.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'turn_complete', turnIndex: 1 },
    })
    expect(completed.state.phase).toBe('ready')
    expect(completed.state.stoppedTurnSuppression).toBe('none')
    expect(completed.effects).toEqual([])
  })

  it('delivers an immediate text follow-up after Stop whether upstream sends interrupt alone or interrupt plus old turn_complete', () => {
    const startStopped = () => {
      const streaming = step(
        connectedReadyState('sess-stop-followup'),
        { type: 'CLIENT_TEXT_SUBMIT', text: 'Long explanation please' },
        { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Part 1.', partial: true } },
        { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T1_A' } },
      ).state
      return step(
        streaming,
        { type: 'STOP_AGENT_SPEAKING' },
        { type: 'CLIENT_TEXT_SUBMIT', text: 'Just check my balance' },
      ).state
    }

    // 1. Interrupt alone (no intervening old turn_complete): Turn 2 text and audio play immediately.
    const submittedA = startStopped()
    expect(submittedA.phase).toBe('thinking')
    expect(submittedA.stoppedTurnSuppression).toBe('suppressing')

    const afterInterruptOnly = reduceSessionMachine(submittedA, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'interrupt' },
    })
    expect(afterInterruptOnly.state.phase).toBe('thinking')
    expect(afterInterruptOnly.state.stoppedTurnSuppression).toBe('awaitingTurnComplete')
    expect(afterInterruptOnly.effects).toEqual([])

    const turn2A = step(
      afterInterruptOnly.state,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Your balance is £4,250.75.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T2_A' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    )
    expect(turn2A.state.phase).toBe('agentSpeaking')
    expect(turn2A.state.stoppedTurnSuppression).toBe('none')
    expect(turn2A.state.turnCompletedWhileSpeaking).toBe(true)
    expect(turn2A.state.turns[3]?.text).toBe('Your balance is £4,250.75.')
    expect(turn2A.effects).toContainEqual({
      type: 'ENQUEUE_AUDIO',
      data: 'T2_A',
      playbackEpoch: afterInterruptOnly.state.playbackEpoch,
    })

    // 2. Interrupt followed by old turn_complete: keeps Turn 2 thinking and watchdog intact, then plays Turn 2.
    const submittedB = startStopped()
    const afterInterruptAndOldComplete = step(
      submittedB,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'LATE_T1' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'interrupt' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    )
    expect(afterInterruptAndOldComplete.state.phase).toBe('thinking')
    expect(afterInterruptAndOldComplete.state.stoppedTurnSuppression).toBe('none')
    expect(afterInterruptAndOldComplete.effects.some((e) => e.type === 'ENQUEUE_AUDIO')).toBe(false)
    expect(
      afterInterruptAndOldComplete.effects.some((e) => e.type === 'CLEAR_THINKING_WATCHDOG'),
    ).toBe(false)

    const turn2B = step(
      afterInterruptAndOldComplete.state,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Your balance is £4,250.75.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T2_B' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    )
    expect(turn2B.state.phase).toBe('agentSpeaking')
    expect(turn2B.state.turns[3]?.text).toBe('Your balance is £4,250.75.')
    expect(turn2B.effects).toContainEqual({
      type: 'ENQUEUE_AUDIO',
      data: 'T2_B',
      playbackEpoch: afterInterruptAndOldComplete.state.playbackEpoch,
    })
  })

  it('delivers an immediate voice follow-up after Stop across interrupt alone and interrupt plus old turn_complete', () => {
    const startVoiceFollowUp = () => {
      const streaming = step(
        connectedReadyState('sess-stop-voice-followup'),
        { type: 'CLIENT_TEXT_SUBMIT', text: 'Long explanation please' },
        { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Part 1.', partial: true } },
        { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T1_A' } },
      ).state
      return step(
        streaming,
        { type: 'STOP_AGENT_SPEAKING' },
        { type: 'PTT_PRESS' },
        { type: 'MIC_CAPTURE_ACTIVE' },
      ).state
    }

    // 1. Voice follow-up where interrupt arrives alone during capturing, then PTT_RELEASE -> Turn 2 reply.
    const capturingA = startVoiceFollowUp()
    expect(capturingA.phase).toBe('capturing')
    expect(capturingA.stoppedTurnSuppression).toBe('suppressing')

    const afterVoiceReplyA = step(
      capturingA,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'LATE_T1' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'interrupt' } },
      { type: 'PTT_RELEASE' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'transcript', text: 'Check savings', isFinal: true },
      },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Home Emergency Pot holds £4,850.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T2_VOICE_A' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 2 } },
    )
    expect(afterVoiceReplyA.state.phase).toBe('agentSpeaking')
    expect(afterVoiceReplyA.state.stoppedTurnSuppression).toBe('none')
    expect(afterVoiceReplyA.state.turns[2]?.text).toBe('Check savings')
    expect(afterVoiceReplyA.state.turns[3]?.text).toBe('Home Emergency Pot holds £4,850.')
    expect(afterVoiceReplyA.effects).toContainEqual({
      type: 'ENQUEUE_AUDIO',
      data: 'T2_VOICE_A',
      playbackEpoch: capturingA.playbackEpoch,
    })

    // 2. Voice follow-up where interrupt arrives during capturing and old turn_complete arrives after PTT_RELEASE.
    const capturingB = startVoiceFollowUp()
    const thinkingAfterOldComplete = step(
      capturingB,
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'interrupt' } },
      { type: 'PTT_RELEASE' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    )
    expect(thinkingAfterOldComplete.state.phase).toBe('thinking')
    expect(thinkingAfterOldComplete.state.stoppedTurnSuppression).toBe('none')

    const afterVoiceReplyB = step(
      thinkingAfterOldComplete.state,
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Done.', partial: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T2_VOICE_B' } },
    )
    expect(afterVoiceReplyB.state.phase).toBe('agentSpeaking')
    expect(afterVoiceReplyB.state.turns[2]?.text).toBe('Done.')
  })

  it('preserves ordinary no-Stop interruption recovery when interrupt arrives after partial assistant text during thinking', () => {
    const partialDuringThinking = step(
      connectedReadyState('sess-ordinary-interrupt'),
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Tell me about mortgages' },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'text', text: 'Your current rate is', partial: true },
      },
    ).state

    expect(partialDuringThinking.phase).toBe('thinking')
    expect(partialDuringThinking.stoppedTurnSuppression).toBe('none')
    expect(partialDuringThinking.turns[1]?.partial).toBe(true)

    const interrupted = reduceSessionMachine(partialDuringThinking, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'interrupt' },
    })
    expect(interrupted.state.phase).toBe('ready')
    expect(interrupted.state.turns[1]?.partial).toBe(false)
    expect(interrupted.state.turns[1]?.interrupted).toBe(true)
    expect(interrupted.effects).toContainEqual({ type: 'FLUSH_PLAYER' })

    // A fresh reply starts a separate bubble instead of merging into the interrupted partial bubble.
    const freshReply = reduceSessionMachine(interrupted.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'text', text: 'Fresh reply.', partial: false },
    })
    expect(freshReply.state.turns[1]?.text).toBe('Your current rate is')
    expect(freshReply.state.turns[2]?.text).toBe('Fresh reply.')
  })

  it('retains mid-stream suppression across verified same-session GoAway resumes (both orderings) and clears on replacement session', () => {
    // 1. GoAway arrives while speaking -> Stop flushes and resumes same ID -> resumed Turn 1 output stays suppressed until turn_complete.
    const speakingWithGoAway = step(
      connectedReadyState('sess-stop-goaway-1'),
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Start of reply.', partial: true } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'GA_1' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-stop-goaway-1' } },
    ).state
    expect(speakingWithGoAway.pendingGoAwaySessionId).toBe('sess-stop-goaway-1')

    const resumedAfterStop = reduceSessionMachine(speakingWithGoAway, { type: 'STOP_AGENT_SPEAKING' })
    expect(resumedAfterStop.state.phase).toBe('connecting')
    expect(resumedAfterStop.state.pendingGoAwaySessionId).toBeNull()
    expect(resumedAfterStop.state.resumeSessionId).toBe('sess-stop-goaway-1')
    expect(resumedAfterStop.state.stoppedTurnSuppression).toBe('suppressing')
    expect(resumedAfterStop.effects).toContainEqual({ type: 'FLUSH_PLAYER' })
    expect(resumedAfterStop.effects).toContainEqual({ type: 'CLOSE_WS' })
    expect(resumedAfterStop.effects).toContainEqual({
      type: 'OPEN_WS',
      epoch: 2,
      persona: 'chloe',
      sessionId: 'sess-stop-goaway-1',
    })

    const resumedSameId = step(
      resumedAfterStop.state,
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'ready', sessionId: 'sess-stop-goaway-1' } },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'audio', data: 'RESUMED_OLD_AUDIO' } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 2,
        msg: { type: 'text', text: ' Continued old reply.', partial: true },
      },
    )
    expect(resumedSameId.state.phase).toBe('ready')
    expect(resumedSameId.state.stoppedTurnSuppression).toBe('suppressing')
    expect(resumedSameId.state.turns[0]?.text).toBe('Start of reply.')
    expect(resumedSameId.effects.some((e) => e.type === 'ENQUEUE_AUDIO')).toBe(false)

    // Turn 1 completion lifts suppression and allows the next turn on the resumed socket.
    const nextTurnAfterResume = step(
      resumedSameId.state,
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'turn_complete', turnIndex: 1 } },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'audio', data: 'NEW_TURN_AUDIO' } },
    )
    expect(nextTurnAfterResume.state.phase).toBe('agentSpeaking')
    expect(nextTurnAfterResume.state.stoppedTurnSuppression).toBe('none')

    // 2. Stop arrives mid-stream FIRST -> GoAway arrives before turn_complete -> same-ID ready still suppresses resumed Turn 1 audio.
    const resumedBeforeOldAudio = step(
      connectedReadyState('sess-stop-goaway-2'),
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'A1' } },
      { type: 'STOP_AGENT_SPEAKING' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'go_away', sessionId: 'sess-stop-goaway-2' } },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'ready', sessionId: 'sess-stop-goaway-2' } },
    ).state
    const stoppedBeforeGoAway = reduceSessionMachine(resumedBeforeOldAudio, {
      type: 'SERVER_MESSAGE',
      epoch: 2,
      msg: { type: 'audio', data: 'A2_OLD' },
    })
    expect(stoppedBeforeGoAway.state.phase).toBe('ready')
    expect(stoppedBeforeGoAway.state.stoppedTurnSuppression).toBe('suppressing')
    expect(stoppedBeforeGoAway.effects).toEqual([])

    // 3. Replacement session ID clears suppression immediately so fresh audio plays.
    const replacementSession = step(
      resumedAfterStop.state,
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'ready', sessionId: 'sess-brand-new' } },
      { type: 'SERVER_MESSAGE', epoch: 2, msg: { type: 'audio', data: 'FRESH_AUDIO' } },
    )
    expect(replacementSession.state.stoppedTurnSuppression).toBe('none')
    expect(replacementSession.state.phase).toBe('agentSpeaking')
  })

  it('seals partial user transcripts at Stop and respects user turn boundaries when audio arrives before assistant text', () => {
    // 1. Partial user transcript + audio before assistant text -> Stop -> turn_complete -> next transcript keeps both turns.
    const partialUserSpeaking = step(
      connectedReadyState('sess-stop-partial-user'),
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'transcript', text: 'Tell me about my spending', isFinal: false },
      },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'EARLY_AUDIO' } },
    ).state

    const afterStopAndNextSpeech = step(
      partialUserSpeaking,
      { type: 'STOP_AGENT_SPEAKING' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
      {
        type: 'SERVER_MESSAGE',
        epoch: 1,
        msg: { type: 'transcript', text: 'Actually check my savings', isFinal: true },
      },
    ).state
    expect(afterStopAndNextSpeech.turns).toHaveLength(2)
    expect(afterStopAndNextSpeech.turns[0]?.text).toBe('Tell me about my spending')
    expect(afterStopAndNextSpeech.turns[0]?.partial).toBe(false)
    expect(afterStopAndNextSpeech.turns[1]?.text).toBe('Actually check my savings')

    // 2. Stopping audio-before-text on Turn 2 never mutates Turn 1's completed assistant turn.
    const turn2AudioFirst = step(
      connectedReadyState('sess-stop-boundary'),
      { type: 'CLIENT_TEXT_SUBMIT', text: 'First question' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'First answer.', partial: false } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
      { type: 'CLIENT_TEXT_SUBMIT', text: 'Second question' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'T2_EARLY_AUDIO' } },
    ).state
    const stoppedTurn2 = reduceSessionMachine(turn2AudioFirst, { type: 'STOP_AGENT_SPEAKING' }).state
    expect(stoppedTurn2.turns[1]?.text).toBe('First answer.')
    expect(stoppedTurn2.turns[1]?.interrupted).toBe(false)
    expect(stoppedTurn2.stoppedTurnSuppression).toBe('suppressing')
  })

  it('returns to capturing + UNMUTE_MIC on Stop in continuous mode (?ptt=0) when micActive is true', () => {
    const contSpeaking = step(
      connectedReadyState('sess-stop-cont', 'continuous'),
      { type: 'PTT_PRESS' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'CONT_A' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'turn_complete', turnIndex: 1 } },
    ).state
    const contStopped = reduceSessionMachine(contSpeaking, { type: 'STOP_AGENT_SPEAKING' })
    expect(contStopped.state.phase).toBe('capturing')
    expect(contStopped.state.micActive).toBe(true)
    expect(contStopped.effects).toContainEqual({ type: 'FLUSH_PLAYER' })
    expect(contStopped.effects).toContainEqual({ type: 'UNMUTE_MIC' })
  })

  it('suppresses late audio until turn_complete after STOP_MIC_ONLY mid-stream in continuous mode', () => {
    const contStreaming = step(
      connectedReadyState('sess-stop-mic-mid', 'continuous'),
      { type: 'PTT_PRESS' },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'MID1' } },
    ).state
    const afterStopMic = reduceSessionMachine(contStreaming, { type: 'STOP_MIC_ONLY' })
    expect(afterStopMic.state.phase).toBe('ready')
    expect(afterStopMic.state.stoppedTurnSuppression).toBe('suppressing')
    const lateAudioAfterStopMic = reduceSessionMachine(afterStopMic.state, {
      type: 'SERVER_MESSAGE',
      epoch: 1,
      msg: { type: 'audio', data: 'MID2' },
    })
    expect(lateAudioAfterStopMic.state.phase).toBe('ready')
    expect(lateAudioAfterStopMic.effects).toEqual([])
  })

  it('flushes farewell audio, closes the socket, and enters ended immediately on Stop during drainingFarewell', () => {
    const draining = step(
      connectedReadyState('sess-stop-farewell'),
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'text', text: 'Goodbye!', partial: false } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'audio', data: 'BYE' } },
      { type: 'SERVER_MESSAGE', epoch: 1, msg: { type: 'end' } },
    ).state
    expect(draining.phase).toBe('drainingFarewell')
    const farewellStopped = reduceSessionMachine(draining, { type: 'STOP_AGENT_SPEAKING' })
    expect(farewellStopped.state.phase).toBe('ended')
    expect(farewellStopped.state.sessionId).toBeNull()
    expect(farewellStopped.effects).toContainEqual({ type: 'FLUSH_PLAYER' })
    expect(farewellStopped.effects).toContainEqual({ type: 'CLOSE_WS' })
  })

  it('treats STOP_AGENT_SPEAKING as a strict no-op in non-speaking phases', () => {
    const ready = connectedReadyState('sess-stop-noop')
    expect(reduceSessionMachine(ready, { type: 'STOP_AGENT_SPEAKING' })).toEqual({
      state: ready,
      effects: [],
    })
  })
})
