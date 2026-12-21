# Bidi UI Synchronisation, Audio Runtime & Accessible Concierge Workbench

Cloudbank synchronises a 6-tab retail banking screen (`Home`, `Spending`, `Savings`, `Mortgage`, `Rewards`, `Profile`) managed by `BankingViewStateProvider` with the right-hand **Cloudbank Concierge** conversation panel over a single `BidiRunSession` WebSocket validated against `cloudbank/shared/ws_protocol.schema.json`.

---

## 1. Three-Tier Monotonic `ui_view_state` Synchronisation

Rather than round-tripping browser `clientFunction` calls (which couple screen updates to browser availability and add extra model passes), Python controllers increment `context.state["ui_view_state"]["seq"]` monotonically (`1, 2, 3, ...`) and emit state through three complementary tiers:

```mermaid
flowchart TD
    Ctrl["Python Controller sets ui_view_state.seq = N"]
    T1["Tier 1: capture_utterance partial=True Part.from_json"]
    T2["Tier 2: release_line final pass Part.from_json (if seq > emitted)"]
    T3["Tier 3: proxy/relay.py diagnostic_info.updated_variables fallback"]
    Dedup["Deduplicator (Proxy + Browser) on (sessionId, seq)"]
    Tabs["React 19 BankingViewStateProvider + Polite Navigation Announcer"]

    Ctrl -->|"Post-tool callback"| T1
    Ctrl -->|"Final non-partial pass"| T2
    Ctrl -->|"turn_completed=True"| T3
    T1 -->|"ServerUiState (tier 1)"| Dedup
    T2 -->|"ServerUiState (tier 2)"| Dedup
    T3 -->|"ServerUiState (tier 3)"| Dedup
    Dedup -->|"APPLY_UI_STATE"| Tabs
```

1. Tier 1 (`capture_utterance` on `_is_tool_response`): guards `hide_tool(returned_tool)` and checks `_MAX_PASSES` first; when no `target_agent` transfer is staged and `session_id` does not start with `"evaluation"`, serializes `payload_json = json.dumps(view)` before stamping `ui_emitted_seq = str(seq)` and returns a `partial = True` `LlmResponse` carrying `Part.from_json(data=payload_json)` so the browser switches tabs, calculator pills, and per-merchant `anomaly_by_vendor` badges while the post-tool spoken response is still being generated (`_ENABLE_TIER1_PARTIAL_UI = True`).
2. Tier 2 (`release_line` in `after_model_callback`): guards against `llm_response.partial` streaming chunks first, ensures non-empty spoken fallback text whenever non-text parts are appended, re-stamps `ui_emitted_seq` on the persisted final model pass, and appends `Part.from_json` whenever `seq > prev_emitted_seq`.
3. Tier 3 (`cloudbank/proxy/src/proxy/relay.py` fallback): inspects `session_output.diagnostic_info.messages[].chunks[].updated_variables` on `turn_completed=True` and emits `ServerUiState(tier=3)` if `seq` exceeds `_max_ui_seq` for the active session.

Both `relay.py` and `sessionMachine.ts` deduplicate `ui_view_state` by `(sessionId, Math.trunc(Number(seq)))`. When `ServerGoAway` or a transient `WS_CLOSED` reconnect resumes on an active verified `sessionId`, the browser sends `lastUiSeq` in `ClientStart` and preserves `seenUiSeqKey.maxSeq` on `ServerReady` so Tier 3 `updatedVariables` never replay stale tab transitions after a reconnect; switching personas or starting a new `sessionId` resets the cursor cleanly.

---

## 2. Bundled TypeScript `AudioWorklet`, Native Playback Rate & Floor Control

Browser `AudioContext` instances run at the operating system's native hardware sample rate (typically `44.1 kHz` or `48 kHz`), whereas `BidiRunSession` expects `16 kHz` 16-bit mono `LINEAR16` PCM (`InputAudioConfig`):

- Bundled TypeScript Worklet, Track Lifecycle & Transferable Buffers: `audio.ts` loads a Vite-bundled TypeScript `pcm-capture` `AudioWorklet` running a stateful fractional-phase box-averaging downsampler across 128-sample render quanta, emitting `1,600`-sample (`100 ms`) `Int16` chunks (`<= 64 KB` per frame) with zero-copy `postMessage(out, [out.buffer])` transfers, listening to `track.onended` so unplugging a microphone exits capture cleanly, releasing hardware mic tracks after brief PTT idle so the browser recording indicator turns off, and guarding against capture leaks if `STOP_MIC_CAPTURE` arrives while `getUserMedia` is still pending.
- Lazy Native Hardware Playback Rate & Odd-Byte Guards: `createAudioPlayer` opens its playback `AudioContext` lazily on the first user gesture or playback frame at the browser's native hardware rate while decoding `24,000 Hz` TTS PCM into `createBuffer(1, samples.length, 24000)`, surfacing audio initialisation failures cleanly and guarding `base64Pcm16ToFloat32` (as well as `AudioFrame` in `cloudbank/proxy`) against empty or odd-byte PCM payloads.
- Immediate Flush, Speech-Only Idle Watchdog & Session Cap: when the user ends speech capture (`PTT_RELEASE`), the worklet flushes any remaining sub-100 ms PCM tail before `audio.ts` streams `100 ms` silence frames (up to `2,500 ms`, stopping on the first server reaction). The proxy's 10-second `LINEAR16` keepalive maintains the upstream stream while `PROXY_MAX_IDLE_SECONDS` (`900 s`) resets strictly on `ClientText`, non-empty speech transcripts, or `sessionOutput` events (never on raw ambient `AudioFrame`s), bounded by `PROXY_MAX_SESSION_SECONDS` (`3600 s`).
- Accessible Floor Modes (`inputMode: 'ptt' | 'continuous'`):
  - Default `'ptt'` mode supports pointer Hold-to-Talk (`e.button === 0`), **Spacebar** Hold-to-Talk (ignoring modifier keys and paired with an accessible UI toggle in `ConciergePanel` per `WCAG 2.1.4`), and accessible Click or **Enter** Toggle-to-Talk (`aria-pressed`, capped by a 60-second capture safety timer), granting the user floor immediately even if pressed during `thinking`.
  - First-Time Permission Dialog Guard (`hasCapturedAudioInTurn`): if a first-time browser `getUserMedia` prompt triggers `window` `blur` -> `PTT_RELEASE` before any PCM frame is captured, `sessionMachine.ts` returns cleanly to `phase: 'ready'` instead of waiting on the 15-second `thinking` watchdog.
  - Optional `'continuous'` mode (`?ptt=0`) returns cleanly to `'capturing'` after `PLAYER_DRAINED` while keeping a live **Listening** / Mute pill active so the user can stop microphone capture at any time.

---

## 3. Pure Frontend `sessionMachine.ts` & Bounded Reconnects

All WebSocket, microphone, audio-playback, reconnect, and persona transitions live in the pure reducer `cloudbank/web/src/agent/sessionMachine.ts`, with effects drained through a FIFO queue in `AgentProvider.tsx`:

| Row | Scenario | Deterministic Transition |
| :--- | :--- | :--- |
| **1** | Deliberate PTT press during `agentSpeaking` or `thinking` | Flushes `AudioPlayer`, increments `playbackEpoch` to drop in-flight audio frames, sets `userHasFloor: true`, marks any active assistant turn `interrupted: true`, and starts capture. |
| **2** | `turn_complete` arrives while TTS buffer is still playing | Sets `turnCompletedWhileSpeaking = true` and stays in `agentSpeaking` until `PLAYER_DRAINED` fires for the matching `playbackEpoch` (returning to `'ready'` in `'ptt'` mode or `'capturing'` in `'continuous'` mode). |
| **3** | Text/silent turn or mid-session `ServerError` | Transitions `thinking -> ready` (or `'capturing'` in `'continuous'` mode) on `turn_complete` or `ServerError`; guarded by a `15,000 ms` `THINKING_WATCHDOG` timer. |
| **4** | `ServerEnd` (`end_session` on farewell) | Enters `drainingFarewell` while TTS plays (`relay.py` also flushes held `ServerEnd` on upstream close), transitioning to `ended` once `PLAYER_DRAINED` completes; pressing PTT during drain flushes audio and starts a fresh session. |
| **5** | Normal WebSocket close after `ServerEnd` | Treated as expected completion (`ended`), never triggering an error state. |
| **6** | `ServerGoAway` or transient `WS_CLOSED` on active session | Preserves `resumeSessionId` and `lastUiSeq` across `ServerGoAway` and transient socket drops in active phases (`ready`, `thinking`, `agentSpeaking`), reconnecting with bounded exponential backoff + jitter (capped at 3 attempts) and a `10 s` `WS_CONNECT_TIMEOUT_MS` timeout. |
| **7** | Stale events from a superseded WebSocket | Dropped via monotonically increasing `connectionEpoch`. |
| **8** | React 19 `StrictMode` double-mount | Deferred macrotask teardown reuses the single initial socket without duplicate handshakes. |
| **9** | First-time permission prompt or blocked mic (`NotAllowedError`) | Returns `capturing -> ready` when `PTT_RELEASE` arrives with `hasCapturedAudioInTurn === false`; on `NotAllowedError`, keeps the WebSocket alive, shows calm mic guidance with live text input active, and retries cleanly on the next press. |
| **10** | Keyboard Spacebar modifiers/repeat, right-click, or window blur | Ignores `event.repeat`, modifier combinations (**Shift** / **Ctrl** / **Alt** / **Meta**), IME composition, and non-primary mouse buttons (`e.button !== 0`), and dispatches `PTT_RELEASE` on `window` `blur` or `visibilitychange`. |
| **11** | `PERSONA_SWITCH`, sign-out, or `CLIENT_TEXT_SUBMIT` | `PERSONA_SWITCH` closes the active socket, resets `BankingViewStateProvider`/turns/`seenUiSeqKey`/location consent, and opens a new session; `"Log out securely"` disconnects, clears turns and location consent, and renders the signed-out screen until `"Sign back in"`; `CLIENT_TEXT_SUBMIT` (`maxLength={8192}`) flushes pending location sync or revocation first, then barges in or connects-then-sends. |
| **12** | Opt-in browser geolocation, revocation, and failed location sync | Zero automatic geolocation call runs on startup. Explicit **"Use my location"** binds a monotonic non-coordinate `locationGrantId` and sends `ClientLocation` (`resetOverride: true`); **"Clear location"** revokes immediately (bypassing proxy throttling) and idempotently replays `{lat: null, lng: null}` on same-ID resume; session expiry, end, sign-out, or replacement `sessionId` clears consent and invalidates stale browser-derived Rewards state; PCM audio is gated on verified `ready` with zero pending location sync; repeated failed location syncs cap at 3 retries and clear GPS consent cleanly. |

> Note on `bargeInAwareness: true`: when a caller interrupts speech mid-sentence, CX Agent Studio (GECX) informs the model on the next turn that its prior response was interrupted so it adapts naturally, while `sessionMachine.ts` seals the interrupted turn boundary quietly without surfacing an error badge.

---

## 4. React 19 + Tailwind v4 Workbench & WCAG 2.1 AA Compliance

`WorkbenchLayout.tsx` pairs the 6-tab banking app on the left with `ConciergePanel.tsx` on the right using Tailwind CSS v4 `@theme` design tokens in `src/index.css` (`#f7f6f2` warm stone canvas, flat `#ffffff` cards, `1px #e5e3dc` dividers, `#8a6318` `brand-gold-text` at `5.32:1` contrast on white, `#8f8c84` `brand-border-strong` control borders at `>= 3.1:1`, `rem` typography, `400%` zoom reflow via `min-h-dvh md:h-dvh md:min-h-[36rem] md:overflow-hidden`, lightweight CSS `@starting-style` / `motion-safe:transition-opacity` page transitions with zero JS animation runtime, and `2px #0a4d35` `:focus-visible` rings):

- Plain-English Domain Pill & Page Titles: maps active specialist state to at most one subtle header pill (`Everyday Banking`, `Savings`, `Mortgages`, or `Local Rewards`), updates `document.title` per active page, and moves focus cleanly to `<h1 tabIndex={-1}>` when page transitions unmount the previously focused panel.
- Local Rewards Surface, Direct Google Static Map & Rewards Panel Attribution: `RewardsPage.tsx` supports manual city, category, and weekend itinerary browsing (paginated at 6 venues per page to stay 1:1 aligned with map pins) before any assistant turn, with informed session-scoped geolocation consent and an opt-in approximate map pin toggle (default OFF, scoped to `locationGrantId` and 25 km proximity). `RewardsMap.tsx` requests a direct Google Static Map URL from `POST /api/maps/static-url` (`Cache-Control: no-store`, rendered directly as `<img src="https://maps.googleapis.com/maps/api/staticmap?...">` with unobscured watermark and zero proxy image caching) and falls back cleanly to a non-interactive accessible editorial SVG schematic decoding real street-level walking polylines. `MapsSourcesList.tsx` renders validated Google Maps and Google Search attribution links (with human-readable route labels rather than raw coordinates) exclusively on the left-hand Rewards surface so the right-hand `ConciergePanel.tsx` stays uncluttered and renders multi-line bulleted replies cleanly via `messageFormatting.ts`.
- Multimodal Live-Region Coordination, Mobile Drawer Scope & Landmarks: suppresses `concierge-turn-announcer` text injection when `turn.hadAudio` is true so screen readers never speak simultaneously over `24 kHz` WebAudio TTS (while alternating a zero-width marker on consecutive identical text-only replies and announcing session phase changes politely); scopes mobile drawer open state strictly to `persona` (never `page`) so cross-page `ServerUiState` updates never close the mobile chat mid-reply, promotes the Concierge heading to `<h1>` when `<768px` split chat hides the banking column, supports **Escape** to close mobile chat with focus restoration, and uses `aria-disabled` on `ConciergePill` so focus never drops during connecting states.
- Dual-Layer Stream Sanitizer (`relay.py` + `streamSanitizer.ts`): strips the full canonical Composite v2 inline `<tag>` vocabulary (`cloudbank/shared/composite_v2_tags.json`, including `<warm>`, `<positive>`, `<negative>`, `<throat-clearing>`, and `<short pause>`), strips closed and unclosed `<untrusted_web_snippet>` bodies and case-insensitive `[Diagnosis context: ...]` notes, preserves trailing numeric deltas (`£450` + `0` -> `£4500`), and normalises uppercase TTS stress tokens while caching preserved fixture acronyms per persona (`BT`, `OVO`, `AER`, `ERC`, `GBP`, `UK`, `ISA`, `SVR`, `FCA`, `APR`, `BACS`, `CHAPS`, `PIN`).
- Official-Host Citation Chips & Sandboxed Google Search Suggestions: `relay.py` filters `SessionOutput.citations` strictly to exact `https://` official vendor help hosts (`cloudbank/shared/official_help_hosts.json`), while `ConciergePanel.tsx` renders `SessionOutput.google_search_suggestions` HTML inside a scriptless `<iframe sandbox="allow-popups allow-popups-to-escape-sandbox">` with an inner Content Security Policy and `min-h-10` zoom-safe sizing, labeled clearly as web search results.

---

## 5. Live `locations/eu` Empirical Verification Summary

Historical empirical findings measured against earlier live CX Agent Studio deployments of `gemini-composite-v2` (`en-GB-Chirp3-HD-Aoede`) in `locations/eu` (latency and `16 kHz` PCM endpointing timings were measured on the prior 4-agent baseline through `cloudbank/proxy`, and the initial 5-agent Local Rewards bundle, live Google Maps MCP toolset, and `10 / 10` NAIVE golden evaluations were measured on the prior 5-agent deployment before the latest hours-parser, weather-schema, and golden-expectation updates; the latest changes have passed offline gates `make check` and `make e2e` only, with live `locations/eu` revalidation, Cloud Run redeploy, and authenticated interactive browser QA outstanding):

| Verification Area | Historical Live `locations/eu` Behaviour | Runtime Handling |
| :--- | :--- | :--- |
| Tier 1 `partial=True` UI sync | `Part.from_json` arrives `~800-880 ms` before the first `24 kHz` TTS audio chunk on post-tool turns (`~1.1-1.4 s` vs `~2.0-2.3 s`, measured on 4-agent baseline), with zero duplicate speech synthesis. | `_ENABLE_TIER1_PARTIAL_UI = True` remains enabled across all five agents, backed by Tier 2 and Tier 3 `(sessionId, seq)` deduplication and `lastUiSeq` resume tracking. |
| `SessionOutput.text` framing | `gemini-composite-v2` emits per-segment `SessionOutput.text` frames when a brief pre-search pacing line precedes the post-tool answer (and single-frame text on silent-transfer turns), containing inline `<warm>`, `<positive>`, and `<short pause>` tags. | `sanitizeAgentProse` strips known inline audio tags while `appendOrUpdateAssistantText` concatenates per-segment frames cleanly. |
| Farewell `end_session` wire framing | When `release_line` appends `Part.from_end_session`, `BidiRunSession` streams all farewell TTS audio frames first and surfaces `end_session` (`call_complete = "released"`) inside `sessionOutput.diagnosticInfo.messages[].chunks[]` on `turnCompleted = true`. | `relay.py` checks both top-level `endSession` and `diagnosticInfo` chunks so `ServerEnd` always fires after farewell audio is queued, entering `drainingFarewell` until `AudioPlayer` finishes playback. |
| Live `search_help` return shape & citations | Live `tools.search_help` (`googleSearchTool`) returns a response wrapper whose `.json()` payload is `{"search_query": ..., "snippets": [{"url", "title", "text"}]}` in `~136 ms` (whereas `toolFakeConfig` returns the `dict` directly), alongside `SessionOutput.citations`. | `_unwrap_search_response` and `_lookup_cancellation_guidance` accept only official allowlisted vendor domains (`help.netflix.com`), strip contact details, and wrap text in `<untrusted_web_snippet>`, while `selectTopCitations` in `ConciergePanel.tsx` caps chips at `3`. |
| Live Google Maps MCP (`google_maps` + `assist_rewards`) | Historical live non-fake `RunSession` turns on the prior 5-agent deployment in `locations/eu` executed `search_places`, `compute_routes` (`includePolyline: true`), and `lookup_weather` concurrently via `async_tools`, returning verified live opening hours (including holiday `[Exception]` closures), real walking durations and street-level `encodedPolyline` legs, daily `maxTemperature` forecasts, and validated Google Maps / Search attribution links (`maps_sources`). | `google_maps.json` and `assist_rewards` align with live `tools/list` camelCase input schemas, parse both regular and `[Exception]` opening hours and daily `maxTemperature` / precipitation-type forecasts, and degrade cleanly to local catalogue fallbacks on outages. Live revalidation of the latest parser and weather-schema updates is outstanding. |
| Real `16 kHz` PCM endpointing | Streaming `100 ms` (`3,200`-byte) `16 kHz` `LINEAR16` speech chunks followed on release by `100 ms` silence frames (`<= 2.5 s` cap) endpoints cleanly, delivering Tier 1 `ui_state` at `~1.99 s` post-release and first `24 kHz` `Aoede` TTS audio at `~2.89 s` post-release (`~900 ms` UI lead, measured on 4-agent baseline). | `audio.ts` flushes the partial worklet buffer immediately on `PTT_RELEASE` and stops trailing silence on the first server reaction. |
| NAIVE Golden Evaluations (`FAKE`) | Historical run on the prior 5-agent deployment passed `10 / 10` multi-segment NAIVE golden evaluations in `locations/eu` (`7` core retail banking journeys plus `3` Local Rewards and bidirectional spoke-pivot journeys in `rewards_journeys.yaml`, with `toolCall -> agentResponse -> agentTransfer` and `end_session` ordered after `agentResponse` on farewell turns). The latest golden-expectation and controller updates passed offline replay gates only; live `locations/eu` revalidation is outstanding. | Enforced automatically by `cloudbank/scripts/run_golden_evals.py`. |
