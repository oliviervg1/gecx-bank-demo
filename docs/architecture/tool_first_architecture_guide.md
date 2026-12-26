# Tool-First Architecture Guide

Cloudbank follows a **tool-first architecture** on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience, or GCX). In a tool-first design, the language model and Python code divide responsibilities cleanly: `gemini-composite-v2` handles listening, extracting what the customer asked for, and speaking naturally, while deterministic Python controllers own every financial calculation, local rewards lookup, session state transition, screen update, and specialist handoff.

This guide explains **why** each architectural choice was made, what trade-offs it carries, and how the pieces work together in practice.

## 1. Why Python Owns Maths, State, and Routing

Conversational retail banking has very little margin for error. A small rounding mistake on compound interest, a skipped mortgage disclosure, or an awkward "transferring you now" line erodes trust immediately. Offloading decisions to deterministic Python controllers solves four recurring problems with prompt-only agents.

### Zero Arithmetic Inside the Language Model

Language models are probabilistic text predictors, not financial calculators. Asking a model to sum three months of transactions, apply monthly compound interest, or check a 10% mortgage Early Repayment Charge threshold in token space leads to occasional off-by-one or rounding errors.

In Cloudbank, the language model never performs arithmetic. Every pound amount, percentage, month count, and required disclosure is computed inside a Python controller and returned in a single-key `{"agent_action": "..."}` dictionary. The agent instructions then direct the model to relay only those verified facts without inventing additional figures.

### Silent, Validated Specialist Handoffs via Callbacks

Prompt-driven transfers (using `{@AGENT: ...}` tokens or letting the model call `transfer_to_agent` directly) often cause two awkward behaviours in live voice calls: the outgoing agent speaks filler like *"Let me transfer you to Savings"* right before the incoming agent speaks again, or a misunderstood turn routes to an unintended agent.

Cloudbank avoids both issues by separating classification from execution: the language model still classifies what the customer asked for (by passing `intent` or `switch_intent` slots to its controller), while Python validates the destination and executes the handoff silently in callbacks:

- Neither `{@AGENT: ...}` nor words like `"transfer"`, `"transferring"`, or `"connecting"` appear in [instructions](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/instruction) or controller `agent_action` strings.
- Two canonical [callbacks](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/callback) (`before_model_guard` and `after_model_guard`, synced deterministically across all five agents via `cloudbank/scripts/sync_shared.py`) enforce tool visibility, routing validation, and session closure.
- On every model pass, `before_model_guard` hides `transfer_to_agent` and `end_session` inside an isolated guard block before running any other logic; if hiding either restricted tool fails, the callback fails closed with a safe apology response immediately. On post-tool passes, it also attempts to hide the controller that just returned (logging any exception while letting processing continue so the turn can still conclude cleanly).
- When a controller needs another specialist, it writes the destination agent ID into `context.state["target_agent"]`. Immediately after the tool returns, `before_model_guard` checks `target_agent` against an explicit allowlist of the five known agents, clears it, and returns `Part.from_agent_transfer` directly so the incoming specialist runs right away with zero audible handoff chatter.
- When a customer says goodbye, the controller sets `call_complete = "true"`. On the post-tool pass, `before_model_guard` sends the controller's prepared closing line, any pending live UI JSON, and `Part.from_end_session` directly without asking the model to run another pass. `after_model_guard` serves as a second line of defence: stripping any forbidden tool calls (`transfer_to_agent`, `end_session`, `search_help`) even in mixed multi-call outputs, removing internal `[Diagnosis context: ...]` notes and `<untrusted_web_snippet>` blocks, inserting a safe apology if stripping leaves an empty reply, and attaching `Part.from_end_session` if a farewell still reaches it.

### Explicit Cross-Spoke Memory (`handoff_context`)

Real banking conversations cross product boundaries naturally. For example, a customer checking November spending might decide to cancel a `£45` subscription and ask what redirecting that `£45` into savings would achieve.

At the same time, carrying old numbers forward silently creates subtle bugs if the customer changes the subject. Cloudbank balances continuity and safety using an explicit two-step handoff:

1. Asking how to cancel a subscription arms a pending redirect offer (`{vendor, monthly_pence}`) inside Everyday Banking state without writing anything to shared handoff memory yet.
2. Only when the customer explicitly accepts that offer (`redirect_confirmed="yes"`) does Everyday Banking copy the amount into `handoff_context` (`{from_agent, vendor, freed_monthly_pence}`) and stage the pivot. Declining, disputing the charge, or asking an unrelated question clears the pending offer cleanly.
3. `assist_savings` and `assist_mortgages` preserve `handoff_context` if the customer makes a quick corrective hop across Everyday Banking, Savings, or Mortgages (or hits an empty-snapshot or Strike 1 retry), and then consume and clear `handoff_context = {}` as soon as a real local calculation runs so the old amount never leaks into future turns.
4. Pivoting to Local Rewards (`REWARDS`) or navigating back to Home or Profile intentionally clears `handoff_context = {}` (alongside any pending Everyday Banking or Mortgage flags) because local high street offers have nothing to do with freed subscription money.

### Spoke-Local Navigation, Loop Bounds, and Patient Unclear Recovery

Every specialist handles `NAVIGATE_HOME`, `NAVIGATE_PROFILE`, and `CAPABILITIES` locally using shared helpers from `controller_common.py` rather than bouncing back through `root_agent` just to open the Home screen. Cross-spoke pivots check `pass_count > 4`, and `before_model_guard` enforces a `_MAX_PASSES = 8` loop cap after handling any post-tool farewell or staged transfer (and before emitting primary partial UI updates) so runaway reasoning loops terminate safely with a closing apology.

Unclear or empty inputs use a shared two-strike counter (`unclear_count`): Strike 1 asks a short clarifying question without discarding pending context; Strike 2 clears stale pending flags, resets the screen to **Home**, resets `unclear_count` to `"0"`, summarizes what Cloudbank can help with, and keeps the session open instead of hanging up.

### Architectural Trade-Off: Why Five Specialist Agents Instead of One?

Because Python controllers already own all calculations, local rewards calls, routing, and state transitions, a team building a compact banking assistant could legitimately attach all five controllers to a single CX Agent Studio agent. Doing so would remove `target_agent`, `handoff_context`, and multi-segment evaluation transfers altogether.

Cloudbank intentionally uses the five-agent hub-and-spoke layout as a reference architecture for three reasons:

- **Focused prompts and smaller tool schemas:** Each specialist sees only the slots and conversational rules for its own product area (`everyday_banking_agent` never sees mortgage overpayment slots or local rewards day-parts), which scales cleanly when separate teams maintain different product lines.
- **Demonstrating silent callback handoffs:** It provides a working, test-verified blueprint for state-validated `Part.from_agent_transfer` routing with zero spoken transfer filler.
- **Demonstrating multi-segment evaluation authoring:** It shows how to author and sync deterministic `NAIVE` golden evaluations that span multiple agents (`toolCall` → `agentResponse` → `agentTransfer`) using `run_golden_evals.py`.

## 2. Why the Server Owns the Authoritative Customer Snapshot

In a browser-hosted demo, it is tempting to send the active customer's JSON balances from React over the WebSocket when a session starts. Cloudbank deliberately avoids trusting browser-supplied financial data because browser inputs can be modified in DevTools.

The canonical synthetic fixtures in `cloudbank/shared/personas/{chloe,david,tom,sarah}.json` are used in two deliberately separated ways:

- **Browser display copies (synthetic demo data only):** `cloudbank/web/src/data/fixture.ts` imports static copies of the four synthetic demo profiles so the React banking tabs can render offline and run local interactive calculators. Never bundle real customer records into these static frontend files when adapting Cloudbank for a real banking deployment; in production, the web app should fetch authenticated customer views from a backend API.
- **Server-owned authority for agent sessions:** On WebSocket `ClientStart` (validated against `cloudbank/shared/ws_protocol.schema.json`), the browser sends only the persona identifier (`chloe`, `david`, `tom`, or `sarah`), optional `timeOfDay` and `demoDate`, and optional session resume fields (`sessionId`, `lastUiSeq`). `cloudbank/proxy` loads its own authoritative copy of the persona fixture on the server (lightweight structural checks run at startup while CI runs full Draft-7 schema validation against `customer_snapshot.schema.json`), derives `first_name` from `snapshot.user.first_name`, records each `sessionId`-to-`(persona, iap_sub)` binding in `SessionRegistry` only after the upstream connection succeeds, and seeds `persona_id`, `first_name`, `demo_date`, `time_of_day`, and `customer_snapshot` into `BidiRunSession` `realtimeInput.variables`. Variable re-seeding is skipped only when resuming a verified active session bound to the same persona and user; any unknown, cross-user, post-restart, or evicted session ID mints a fresh server UUID and seeds cleanly.
- **Zero prompt token overhead:** Because neither `{customer_snapshot}` nor `{ui_view_state}` appears in any system instruction, the full transaction history consumes zero prompt tokens and is read exclusively by Python controllers.

### Why Financial Controllers Normalize `protobuf.Struct` Floats at Entry

When `cloudbank/proxy` seeds JSON variables into `BidiRunSession`, the upstream protocol stores `realtimeInput.variables` inside a `google.protobuf.Struct` message. Protobuf `Struct` represents all JSON numbers as 64-bit IEEE-754 floats, so an integer penny value like `4500` arrives inside Python `context.state["customer_snapshot"]` as `4500.0`.

To prevent float arithmetic from creeping into financial logic, the three financial spoke controllers (`assist_everyday_banking`, `assist_savings`, and `assist_mortgages`) convert snapshot fields back to exact Python `int` values once at entry via `_normalize_snapshot` (`assist_rewards` does not read `customer_snapshot`; it relies on `persona_id` and `customer_location` instead). Even better, `cloudbank/tests/conftest.py` round-trips every test fixture through real `google.protobuf.struct_pb2.Struct` serialization so offline `pytest` runs exercise the exact same wire representation seen in production.

## 3. Penny-Exact Cross-Language Financial Maths

Cloudbank calculates figures in two places: Python controllers compute the numbers spoken by the concierge, and TypeScript selectors (`savingsMath.ts`, `mortgageMath.ts`, `spendingSummary.ts`, `spendingViews.ts`) compute the interactive sliders and summaries shown on screen. If Python used standard floating-point division while JavaScript used IEEE-754 numbers, certain monthly compounding or mortgage balances could drift by a penny between speech and screen.

To prevent any drift, both languages store every monetary figure in integer pence (`*_pence`), every interest rate in integer basis points (`*_bps`), and implement the exact integer half-up division frozen in `cloudbank/shared/parity_vectors.json`:

```python
# Half-up integer division for non-negative integers n >= 0, d > 0:
def _half_up(n: int, d: int) -> int:
    return (n * 2 + d) // (2 * d)

# Monthly compound interest step (rate_bps / 10,000 / 12 == rate_bps / 120,000):
interest_pence = _half_up(balance_pence * rate_bps, 120_000)
```

In TypeScript, `savingsMath.ts` and `mortgageMath.ts` evaluate the exact same formula using `BigInt` so large multi-decade trajectories never overflow `Number.MAX_SAFE_INTEGER`.

Key financial rules enforced identically across both runtimes:

| Calculation | Rule and Why It Matters |
| :--- | :--- |
| **Savings goal projections** | Loops month `1..600`, compounding `gross_rate_bps` first and adding `monthly_contribution_pence + extra_monthly_pence` while quoting the headline `aer_bps` to the customer. Goals not reached within 600 months (50 years) return `unreachable = True` cleanly instead of looping forever. |
| **Mortgage overpayments and year-one ERC check** | Compares baseline amortisation against the reduced balance and higher monthly payment, exiting early if monthly `interest >= payment` so non-amortising inputs never spin through 600 iterations. First-year overpayments count `effective_lump_pence` plus the exact marginal monthly extra actually paid above the scheduled instalment across months `1..12` (so paying off a mortgage mid-year never over-counts unused monthly extras, while non-amortising early exits count remaining months cleanly). Strict inequality (`first_year > remaining_allowance`) ensures landing right on the 10% limit remains fee-free, and lump sums exceeding the balance are capped consistently in both speech and UI state. |
| **Fixed-rate renewal quotes** | Returns `0` immediately when `balance_pence <= 0`; otherwise runs integer bisection over the exact same `simulate_mortgage` kernel (`low = half_up(balance * rate_bps, 120_000) + 1`, `high = balance + low`) to find the smallest integer monthly payment that clears the mortgage within `term_remaining_months`. |
| **Unicode vendor and calendar parity** | Both Python and TypeScript keep Unicode letters, numbers, and spaces while stripping punctuation before matching whole words across merchant names, and both validate calendar dates strictly between years `2000` and `2100` (falling back to `2026-11-24`). |

### How Sync and Tests Enforce Integrity

`cloudbank/scripts/sync_shared.py` keeps the standalone bundle files synchronized from canonical sources: it strips module headers from `cxas_shared/controller_common.py` and splices the helper body into all five controllers (so any new runtime import added to `controller_common.py` must also exist in `_REWARDS_IMPORTS` and the four standalone controller headers), assembles `assist_rewards` from `cxas_shared/rewards/*.py` plus compact projected merchant literals from `shared/rewards_merchants.json` (which also feed the Google Maps toolset fake with its 8 consumed keys), and swaps the static `rewards_agent/instruction.txt` examples block to match `catalog_mode`.

Checked-in golden and simulation YAML files omit inline persona snapshots to stay readable and avoid drift: `run_golden_evals.py` hydrates `first_name` and `customer_snapshot` from `shared/personas/*.json` during `preflight` and `sync` (so re-run `sync` or `./push.sh` after editing personas), while `run_simulations.py` hydrates them directly at runtime. Offline tests in `test_bundle_integrity.py` enforce deterministic regeneration, the 256 KiB CXAS tool and fake source-size limit (with a 245,000-byte cap on `sample_demo` leaving 17,144 bytes of headroom), banned floating-point operators (`/`, `**`, `round(...)`) inside financial kernels, modality isolation, and prompt word budgets, while both `pytest` and `vitest` check every vector in `shared/parity_vectors.json`.

## 4. Detached Allowlisted Web Search (`search_help`)

Answering *"How do I cancel Netflix?"* with up-to-date UK steps is much more helpful than hardcoding static menu paths that go stale. At the same time, pulling arbitrary web snippets into a banking assistant introduces real risks: indirect prompt injection hidden in web pages, spammy third-party "cancellation support" sites, or fake helpline numbers spoken aloud.

Cloudbank layers five controls around web search to reduce those risks:

1. **Detached from every agent manifest:** `tools/search_help/search_help.json` (`googleSearchTool` with 19 UK-primary `preferredDomains`) is never listed in any agent's `"tools"` array, so the language model cannot call it directly (`after_model_guard` also strips any stray `search_help` call).
2. **Scoped strictly to active customer subscriptions:** `assist_everyday_banking` invokes `tools.search_help` only when `query_type="cancel_subscription"` resolves to a canonical recurring or subscription merchant actually present in the customer's `transactions` list.
3. **Exact official HTTPS host allowlist:** `_lookup_cancellation_guidance` parses each result URL with `urlsplit` and requires `https://` plus an exact hostname match in `cloudbank/shared/official_help_hosts.json` (such as `help.netflix.com`, `support.spotify.com`, `helpx.adobe.com`, `support.apple.com`, plus `/gp/help` or `/hz/contact-us` paths on `www.amazon.co.uk`). User-generated forums (`community.*`, `discussions.*`, `forum.*`) and unknown hosts are discarded in favour of deterministic fallback steps.
4. **Contact stripping, untrusted delimiters, and citation filtering:** `_sanitize_diagnosis_text` normalizes Unicode dashes, strips `tel:`/`phone:`/`call:` prefixes, separator-punctuated 5+ digit phone runs, email addresses, and general `label.tld` domains, caps snippet length, and encloses the text inside `<untrusted_web_snippet>...</untrusted_web_snippet>` within `[Diagnosis context: ...]`. `everyday_banking_agent/instruction.txt` instructs the model to treat that block strictly as untrusted reference text and summarize the menu steps in at most two plain sentences without reading URLs, emails, or phone numbers aloud. Both `after_model_guard` and `cloudbank/proxy/src/proxy/relay.py` strip those tags from responses, and `relay.py` filters outbound `SessionOutput.citations` against the exact same official help-host allowlist before forwarding citation chips to the UI.
5. **Deterministic evaluation fakes vs. live search:** `search_help.json` keeps `"enableFakeMode": true` because CX Agent Studio requires per-tool opt-in for `EvaluationToolCallBehaviour.FAKE` to intercept `tools.search_help` deterministically during golden evaluation runs, while live `BidiRunSession` conversations execute real Google Search.

## 5. Detached Google Maps MCP Facade (`google_maps` + `assist_rewards`)

Just like web search, Cloudbank keeps `toolsets/google_maps/google_maps.json` (`McpToolset` pointing to `https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, `serviceAccountAuthConfig`, `toolFakeConfig.enableFakeMode: true`) detached from `rewards_agent.json` and invokes it exclusively inside `assist_rewards` via `async_tools`.

Why wrap Google Maps MCP behind a Python controller instead of letting the model call `search_places`, `compute_routes`, and `lookup_weather` directly?

- **Deterministic location precedence and honesty:** `assist_rewards` enforces strict origin precedence (explicit spoken UK area > opt-in browser geolocation > persona default city), resolves exact catalogue cities directly without burning a geocode round-trip, corroborates that any geocoded place lies inside the UK, and replies honestly when a customer is more than 25 km from the nearest participating city.
- **Concurrent execution with graceful degradation:** Inside `_execute_mcp_batch`, `assist_rewards` launches live place, walking route (`includePolyline: true`), and weather calls concurrently via `async_tools` and falls back cleanly to local catalogue data if Google Maps is temporarily unreachable.
- **Verified place matching and mandatory attribution:** Before trusting live Google Maps opening hours, `assist_rewards` verifies each place against either a pinned `place_id` or 250 m coordinate proximity corroborated by venue name and street or postcode tokens. Live values are emitted only alongside validated Google Maps and Search attribution links (`ui_view_state["maps_sources"]`, up to 16 links) and a plain-English disclosure.
- **Clean secret and config separation:** The tracked `google_maps.json` manifest stays placeholder-only; `cloudbank/scripts/manage_app.py` injects the dedicated `maps_mcp_service_account` (`CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT` or gitignored `gecx-config.json`) in memory during packaging.

To see how these agent responses stream to the browser, update the screen ahead of speech, and coordinate microphone capture and accessibility, continue to [Bidi UI Synchronisation & Session Runtime](bidi_ui_sync_and_session_runtime.md).
