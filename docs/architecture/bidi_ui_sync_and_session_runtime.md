# Bidi UI Synchronisation, Audio Runtime, and Accessible Workbench

Cloudbank pairs a six-tab retail banking screen (`Home`, `Spending`, `Savings`, `Mortgage`, `Rewards`, and `Profile`) on the left with the **Cloudbank Concierge** conversation panel on the right. Both sides stay synchronized over a single bi-directional WebSocket connection (`BidiRunSession`), with every frame checked against `cloudbank/shared/ws_protocol.schema.json`.

This guide explains what the customer experiences on screen and through their speakers, why the browser and proxy are structured the way they are, and where each piece lives in code.

## 1. Keeping the Screen in Sync Without Extra Round-Trips

When you ask Cloudbank about your savings goal or November spending, the left-hand banking screen switches tabs and highlights the relevant row right as the concierge begins speaking.

One common way to build that behaviour is to give the AI model browser-side `clientFunction` tools to click tabs on its own. Cloudbank deliberately avoids browser function round-trips because they add latency to every voice turn and tie server-side conversation logic to whether a browser tab happens to be listening.

Instead, Python controllers stay the single source of truth for screen navigation. Whenever a turn should update the banking screen, the controller increments a sequence number (`seq = 1, 2, 3, ...`) inside `ui_view_state`. That update reaches the browser through two complementary channels, deduplicated by `(sessionId, seq)`:

```mermaid
flowchart TD
    Ctrl["Python Controller increments ui_view_state.seq"] -->|"Post-tool callback"| Primary["Primary: before_model_guard partial JSON (or farewell JSON)"]
    Ctrl -->|"Turn completion"| Fallback["Fallback: proxy/relay.py diagnostic updated_variables"]
    Primary -->|"ServerUiState"| Dedup["Proxy & Browser Deduplicator on (sessionId, seq)"]
    Fallback -->|"ServerUiState"| Dedup
    Dedup -->|"APPLY_UI_STATE"| Tabs["React 19 BankingViewStateProvider & Screen-Reader Announcer"]
```

- **Fast primary path (`before_model_guard`):** On live sessions (whenever `session_id` does not start with `"evaluation"`), right after a same-agent controller finishes, `before_model_guard` checks its pass limit, serialises `ui_view_state` to JSON before recording `ui_emitted_seq`, and streams a `partial=True` JSON part ahead of speech generation. The screen updates immediately while the voice reply is still being synthesised. On latched farewells (`call_complete == "true"`), it sends the prepared goodbye line, any pending live UI JSON, and `Part.from_end_session` together without asking the model to run another pass.
- **Safety-net fallback (`cloudbank/proxy/src/proxy/relay.py`):** When `turn_completed=True` arrives, the proxy also inspects `diagnostic_info.messages[].chunks[].updated_variables`. If a screen update was ever missed on the primary path, the fallback sends it so the UI never gets stuck on an old tab.

To stop stale screen updates from replaying after a network blip or `ServerGoAway` reconnect, both the proxy and browser track the highest sequence number seen for the active `sessionId`. When reconnecting to an existing verified session, the browser sends `lastUiSeq` in `ClientStart` and keeps its sequence cursor intact; switching personas or starting a brand-new session resets the cursor cleanly.

## 2. Browser Audio Capture, Playback, and Microphone Floor Control

Live voice in a web browser has three practical hurdles: mismatched sample rates, turn-end detection, and speaker echo. Cloudbank handles each one directly in `cloudbank/web/src/agent/audio.ts` and `cloudbank/proxy/src/proxy/relay.py`.

### Matching Hardware Audio to CX Agent Studio

Laptops and phones normally capture microphone audio at `44.1 kHz` or `48 kHz`, while `BidiRunSession` expects `16 kHz` 16-bit mono PCM input and streams back `24 kHz` speech output. Doing audio resampling on the main JavaScript thread causes choppy UI interactions, so `audio.ts` loads a Vite-bundled TypeScript `AudioWorklet` (`pcm-capture`) that downsamples microphone audio smoothly on the audio thread into `100 ms` chunks (`1,600` samples) and hands them off via zero-copy buffers before encoding base64 PCM16 frames capped at `64 KB`.

On playback, `createAudioPlayer` opens its `AudioContext` lazily on the first user gesture or spoken frame using the operating system's native sample rate and decodes incoming `24 kHz` TTS audio safely (guarding against empty or odd-byte frames both in the browser and in the proxy). If someone unplugs their microphone mid-turn, the track `ended` event shuts down capture cleanly; after a brief idle pause in Push-to-Talk mode, the browser releases the microphone hardware track so the tab's recording light turns off; and capture guards prevent leaked streams if the user stops while a browser permission dialog is still open.

### Helping the Server Detect End-of-Speech and Managing Timeouts

When you release **Hold to talk**, the worklet flushes any short trailing audio tail immediately, and the browser sends brief `100 ms` silence frames (up to `2.5 seconds`, stopping the moment the server responds). Those short trailing silence frames help the server-side Voice Activity Detector wrap up your turn promptly instead of waiting for a silence timeout.

Between turns, `cloudbank/proxy` sends a lightweight 10-second silence keepalive so the upstream WebSocket stays open. Crucially, the session idle timeout (`900 seconds` by default) resets only on genuine user or assistant activity (typed text, non-empty speech transcripts, or assistant outputs), never on ambient microphone noise, and every session has an overall maximum lifetime (`3600 seconds` locally, `3300 seconds` on Cloud Run so sessions close cleanly before Cloud Run's request timeout).

### Why Push-to-Talk Is the Default Mode

Without guaranteed hardware echo cancellation, leaving a browser microphone permanently open while an AI voice speaks through laptop speakers causes the assistant's own voice to loop back into the mic and trigger accidental interruptions.

Cloudbank therefore defaults to **Push-to-Talk (`ptt`)**, while supporting **continuous listening (`?ptt=0`)** for headphone users:

- **Push-to-Talk (`ptt`, default):** Hold **Hold to talk** with the primary mouse button or finger while speaking, or focus the button and press **Enter** or **Space** to toggle capture (`aria-pressed`, with a 60-second safety cap). Pressing while the concierge is thinking or speaking interrupts immediately and gives you the floor. If a first-time browser permission popup blurs the window before any audio frame is recorded, the app returns calmly to ready instead of stalling on a thinking timeout.
- **Continuous listening (`?ptt=0`):** Automatically resumes listening after the concierge finishes speaking whenever the microphone is toggled on, keeps an interactive **Thinking… · Stop mic** control active if you type a message while the mic is live, and stays passive while a final goodbye plays out.

## 3. Why Session Lifecycle Lives in a Pure State Machine

A live voice app juggles WebSockets, microphone permissions, audio playback buffers, barge-in interrupts, server `GoAway` reconnects, persona switches, and browser geolocation all at once. Managing those transitions inside scattered React `useEffect` hooks makes subtle race conditions almost inevitable, such as an old closing WebSocket overwriting a newly opened persona session or a `turn_complete` event cutting off the final syllable of speech.

Cloudbank solves this by placing every session transition inside a pure TypeScript state machine under `cloudbank/web/src/agent/` (`sessionMachine.ts`, `sessionServerReducer.ts`, `sessionTurns.ts`, and `sessionTypes.ts`). Given the current state and an incoming event, the reducer computes the next state and a list of side effects without touching the network or DOM. `sessionRuntime.ts` executes those effects in strict first-in, first-out order behind `AgentProvider.tsx`, while `BankingViewStateProvider.tsx` keeps per-tab banking UI state (`spending`, `savings`, `mortgage`, `rewards`) neatly separated.

| # | Lifecycle Scenario | How the State Machine Handles It |
| :--- | :--- | :--- |
| **1** | Interrupting speech or thinking with Push-to-Talk | During `agentSpeaking`, flushes audio playback, increments `playbackEpoch` to ignore late audio chunks, marks the active assistant turn `interrupted: true`, clears stale errors, and starts mic capture. During `thinking`, stops trailing silence and starts capture cleanly without flushing playback or marking an assistant reply interrupted. |
| **2** | `turn_complete` arrives before TTS audio finishes playing | Records `turnCompletedWhileSpeaking = true` and stays in `agentSpeaking` until `PLAYER_DRAINED` fires for the matching `playbackEpoch`, then returns to `capturing` (continuous mode with mic active) or `ready`. |
| **3** | Text-only reply or mid-session error | Returns from `thinking` to `ready` (or `capturing` in continuous mode) on `turn_complete` or any non-location `ServerError`. A `15,000 ms` `THINKING_WATCHDOG` guards against silent stalls and clears as soon as the first `text`, `audio`, `turn_complete`, or non-location `ServerError` arrives. |
| **4** | Closing goodbye (`ServerEnd`) | Enters `drainingFarewell` so closing speech plays in full (`relay.py` also flushes any held `ServerEnd` on upstream close), then transitions to `ended` once `PLAYER_DRAINED` completes. Pressing Push-to-Talk during drain opens a fresh session immediately. |
| **5** | Normal socket close after goodbye | Treated as expected completion (`ended`), never as a network error. |
| **6** | Server `GoAway` or transient drop during an active session | Preserves `resumeSessionId` and `lastUiSeq` across active phases (`ready`, `thinking`, `agentSpeaking`) and reconnects with bounded exponential backoff plus jitter (up to 3 attempts, `10 s` connect timeout). |
| **7** | Late events from a replaced WebSocket | Ignored cleanly via a monotonically increasing `connectionEpoch`. |
| **8** | React 19 `StrictMode` double-mount in development | Deferred macrotask teardown reuses the single initial socket instead of opening duplicate sessions. |
| **9** | First-time permission popup or denied microphone | Returns `capturing` → `ready` if release occurs before any audio is captured (`hasCapturedAudioInTurn === false`). On `NotAllowedError`, keeps the WebSocket open, shows calm guidance while typed chat stays usable, and retries cleanly next time. |
| **10** | Secondary clicks, multi-touch, or window blur | Ignores non-primary mouse buttons and unrelated touch pointers, restricts click-toggle to keyboard or assistive activation (`e.detail === 0`), stops active capture on typed submit, and releases Push-to-Talk on window `blur` or `visibilitychange`. |
| **11** | Switching personas, locking the mock app, or typing while connecting | Switching personas closes the socket, resets all tabs, turns, sequence cursors, location consent, and input drafts (`<ConciergePanel key={persona}>`), and opens a fresh session. **Profile → Log out securely** clears turns and location consent and displays the mock signed-out screen (`Cloudbank — Signed out`, owned solely by `WorkbenchLayout.tsx`) until **Sign back in**. Typed messages (up to `8,192` chars) barge in cleanly or queue one message while connecting (`textQueued` disables duplicate submits without erasing the user's draft; terminal pre-ready failure marks the unsent turn `"Not sent. Resubmit after reconnecting."` without auto-replaying later). |
| **12** | Opt-in browser geolocation and revocation | Zero geolocation runs on startup. Clicking **Use my location** assigns a non-coordinate monotonic `grantId` inside the `LocationConsent` union (`unchanged \| set \| revoked`), echoed end-to-end (`ClientLocation.grantId` → `customer_location.grant_id` → `rewards_location_grant_id`). `sessionServerReducer.ts` drops stale uncorrelated browser-derived UI updates and fails closed on location errors. Clicking **Clear location** revokes immediately and replays `{lat: null, lng: null}` on same-ID resume; session end, expiry, sign-out, or a replacement session ID clears consent and invalidates in-flight callbacks; audio capture stays gated on verified `ready`. |

Because `app.json` enables `bargeInAwareness: true`, interrupting the concierge mid-sentence notifies CX Agent Studio on the next turn so the assistant adapts naturally, while the frontend seals the interrupted turn quietly with no error banner.

## 4. Accessible Workbench, Local Rewards, and Stream Cleanup

Cloudbank's frontend is designed to feel calm, high-contrast, and usable with a keyboard or screen reader at up to 400% browser zoom, using flat Tailwind CSS v4 tokens (`#f7f6f2` warm stone canvas, `#ffffff` surfaces, `1px #e5e3dc` borders, accessible gold and strong-border contrast ratios, lightweight CSS transitions with zero JS animation runtime, and clear `2px` focus rings).

### Clear Navigation, Screen Readers, and Mobile Behaviour

- **Unobtrusive specialist awareness:** At most one quiet domain pill appears in the Concierge header (`Everyday Banking`, `Savings`, `Mortgages`, or `Local Rewards`), preserved across verified resumes and reset on fresh sessions. `WorkbenchLayout.tsx` owns `document.title` exclusively and moves keyboard focus to `<h1 tabIndex={-1}>` whenever a page switch removes the previously focused panel.
- **No screen-reader echo over speech:** When a turn plays WebAudio TTS (`turn.hadAudio` is true), the live-region announcer suppresses duplicate text announcements so screen readers do not talk over the concierge's voice. For consecutive identical text-only replies, it alternates a zero-width marker so screen readers still announce the new turn politely.
- **Resilient mobile chat drawer:** On narrow viewports (`<768px`), mobile chat open state is tied strictly to the active `persona`, never to the active banking `page`. That way, when a concierge reply navigates the banking screen underneath, it never closes the user's mobile chat drawer mid-sentence. While chat covers the banking column, the Concierge heading promotes to `<h1>`, **Escape** closes the drawer and restores focus, and a queued Push-to-Talk reconnect presents an enabled `"Connecting… · Cancel microphone"` action so focus is never lost.

### Local Rewards, Maps, and Two-Step Location Privacy

The **Rewards** tab (`RewardsPage.tsx`) lets customers switch cities manually, toggle multiple category chips at once (showing only categories present in that city), browse six venues per page so cards stay aligned 1:1 with map pins, and preview today's open venues on the **Walking Itinerary** tab. Full multi-stop itinerary planning always runs in Python (`assist_rewards`), and switching tabs manually remembers any confirmed spoken area so the **"Build live walking route with Concierge"** button sends the right city and categories.

Why are **Use my location** and **Show approximate pin on map (~110 m)** two separate controls? Sharing your approximate area with the concierge to find nearby shops is useful even if you do not want a starting marker or arrival path drawn on a map image. Cloudbank therefore keeps both the approximate origin pin and the arrival walking polyline hidden for browser-sourced locations until the user explicitly turns on the map pin toggle for their active location grant (and hides the toggle altogether when viewing a city more than 25 km away).

By contrast, when a customer explicitly confirms a UK area or uses their persona's default city, there is no personal GPS coordinate at stake, so confirmed itineraries automatically include the coarse 3-decimal area anchor and walking polylines (up to 6 paths in stop order) when requesting a map URL from `POST /api/maps/static-url`. When live Static Maps is configured, `RewardsMap.tsx` displays the Google-hosted image directly (noting honestly if any live walking segment is missing and pointing to per-stop route links); when Static Maps is unconfigured or unavailable, it renders an accessible coordinate-free stop summary card instead. `RewardsItineraryView.tsx` keeps the arrival walk clearly separated from the `"Walking between stops:"` total, and `MapsSourcesList.tsx` places verified Google Maps and Search links neatly on the Rewards tab so the chat column (`ConciergePanel.tsx` and `ConciergeMessage.tsx`) stays clean and easy to read.

### Cleaning Up Streamed Voice Tags in One Place

`gemini-composite-v2` streams inline voice cues (such as `<warm>`, `<short pause>`, and `<prosody>`) inside `SessionOutput.text`. Rather than maintaining two separate tag parsers in Python and TypeScript, Cloudbank performs all streaming text cleanup in one place: `TurnTextSanitizer` inside `cloudbank/proxy/src/proxy/relay.py`.

`TurnTextSanitizer` strips the canonical vocal tags (`shared/composite_v2_tags.json`), `<prosody>` and `<break>` tags, `{@AGENT: ...}` tokens, `<untrusted_web_snippet>` blocks, and `[Diagnosis context: ...]` notes across streamed chunk boundaries within a turn on a single WebSocket leg (starting fresh per connection rather than carrying partial-tag buffers across `GoAway` reconnects; `after_model_guard` also strips diagnosis and snippet blocks on non-partial model outputs). That leaves the browser (`sessionTurns.ts`) with a tiny, safe job: normalizing boundary spacing while preserving split numeric tokens (`£450` + `0` → `£4500`) and original uppercase acronyms.

### Official Citations and Sandboxed Search Suggestions

When subscription cancellation guidance uses Google Search, `relay.py` filters `SessionOutput.citations` strictly against exact `https://` official vendor help hosts in `shared/official_help_hosts.json`. Google Search suggestion chips (`SessionOutput.google_search_suggestions`) render inside a scriptless sandboxed `<iframe>` (`sandbox="allow-popups allow-popups-to-escape-sandbox"`) with a locked-down inner Content Security Policy and zoom-safe height, clearly labelled as web search results.

### Frontend and Proxy Module Reference

| Area | Key Source Files |
| :--- | :--- |
| Session reducer and protocol | [sessionMachine.ts](../../cloudbank/web/src/agent/sessionMachine.ts), [sessionServerReducer.ts](../../cloudbank/web/src/agent/sessionServerReducer.ts), [sessionTurns.ts](../../cloudbank/web/src/agent/sessionTurns.ts), [sessionTypes.ts](../../cloudbank/web/src/agent/sessionTypes.ts), [sessionRuntime.ts](../../cloudbank/web/src/agent/sessionRuntime.ts), [protocol.ts](../../cloudbank/web/src/agent/protocol.ts), [uiViewStateParser.ts](../../cloudbank/web/src/agent/uiViewStateParser.ts) |
| Audio capture and playback | [audio.ts](../../cloudbank/web/src/agent/audio.ts), [pcmCaptureWorklet.ts](../../cloudbank/web/src/agent/pcmCaptureWorklet.ts), [pcmResampler.ts](../../cloudbank/web/src/agent/pcmResampler.ts), [useHoldToTalk.ts](../../cloudbank/web/src/agent/useHoldToTalk.ts) |
| Workbench and banking state | [WorkbenchLayout.tsx](../../cloudbank/web/src/workbench/WorkbenchLayout.tsx), [AgentProvider.tsx](../../cloudbank/web/src/agent/AgentProvider.tsx), [BankingViewStateProvider.tsx](../../cloudbank/web/src/agent/BankingViewStateProvider.tsx), [ConciergePanel.tsx](../../cloudbank/web/src/workbench/ConciergePanel.tsx), [ConciergeMessage.tsx](../../cloudbank/web/src/workbench/ConciergeMessage.tsx), [messageFormatting.ts](../../cloudbank/web/src/workbench/messageFormatting.ts) |
| Rewards map and sources | [RewardsPage.tsx](../../cloudbank/web/src/pages/rewards/RewardsPage.tsx), [RewardsMap.tsx](../../cloudbank/web/src/pages/rewards/RewardsMap.tsx), [RewardsItineraryView.tsx](../../cloudbank/web/src/pages/rewards/RewardsItineraryView.tsx), [MapsSourcesList.tsx](../../cloudbank/web/src/components/MapsSourcesList.tsx) |
| Proxy relay and static maps | [relay.py](../../cloudbank/proxy/src/proxy/relay.py) (`TurnTextSanitizer`), [maps_static_url.py](../../cloudbank/proxy/src/proxy/maps_static_url.py), [polyline_utils.py](../../cloudbank/proxy/src/proxy/polyline_utils.py) |

## 5. Observed Live `locations/eu` Runtime Behaviours

Several platform wire behaviours were observed directly against live CX Agent Studio in `locations/eu` and shape how the callbacks and proxy work today:

| Area | Observed `locations/eu` Wire Behaviour | How Cloudbank Handles It |
| :--- | :--- | :--- |
| **Primary partial UI sync** | Emitting a `partial=True` `Part.from_json(ui_view_state)` from `before_model_guard` delivers the screen update ahead of speech synthesis without duplicating audio. | Deduplicated by `(sessionId, seq)` across primary payloads and `diagnosticInfo` `updated_variables` fallback, with `lastUiSeq` preserved on verified same-ID resumes. |
| **Streamed vocal tags** | `gemini-composite-v2` emits inline vocal and prosody tags inside `SessionOutput.text` chunks. | `TurnTextSanitizer` in `relay.py` strips known vocal, prosody, diagnosis, and snippet tags across chunk boundaries within a turn while `sessionTurns.ts` preserves split numeric tokens. |
| **Farewell `end_session` framing** | When `before_model_guard` short-circuits a latched farewell with closing text and `Part.from_end_session`, `24 kHz` farewell audio streams first and `end_session` plus `call_complete = "released"` surface in `diagnosticInfo` on `turnCompleted`. | `relay.py` checks both top-level `endSession` and `diagnosticInfo` chunks so `ServerEnd` fires only after farewell audio is queued, entering `drainingFarewell` until playback drains (`after_model_guard` keeps `call_complete` defense-in-depth). |
| **Detached `search_help` return shape** | Live `tools.search_help` returns a response wrapper whose `.json()` payload is `{"search_query": ..., "snippets": [{"url", "title", "text"}]}` alongside `SessionOutput.citations`, whereas `toolFakeConfig` returns a plain `dict`. | `_unwrap_search_response` unwraps live wrappers cleanly, `_lookup_cancellation_guidance` enforces `official_help_hosts.json`, `_handle_cancel_subscription` strips contact details and wraps snippets, and `relay.py` filters outbound citations against the same allowlist. |
| **Detached Google Maps MCP** | Live turns invoke `search_places`, `compute_routes` (`includePolyline: true`), and `lookup_weather` concurrently via `async_tools` using `serviceAccountAuthConfig`, returning live hours (including holiday `[Exception]` closures), walking polylines, forecasts, and attribution links. | `assist_rewards` verifies places (`place_id` or `<= 250 m` + name/address corroboration), emits up to 16 validated `maps_sources` links, and degrades gracefully to local catalogue data on outages. |
| **`16 kHz` endpointing and batched goldens** | Streaming `100 ms` `16 kHz` `LINEAR16` chunks followed on release by `100 ms` trailing silence frames (`<= 2.5 s`) endpoints reliably; server-side NAIVE goldens (`11 / 11` in `FAKE` mode) run in batched LROs via `run_golden_evals.py`. | `audio.ts` flushes partial worklet buffers on `PTT_RELEASE` and cancels trailing silence immediately on the first server reaction. |
