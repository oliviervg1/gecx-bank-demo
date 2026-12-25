# Cloudbank Engineering Blueprint

This directory contains the CX Agent Studio (GECX) (`CXAS`) bundle, canonical shared callbacks, offline Python test suite, evaluation suites, hardened FastAPI `BidiRunSession` WebSocket proxy, React 19 + Tailwind CSS v4 Split-Screen web application, and standalone IAP External Identities sign-in UI (`auth_ui/`) for **Cloudbank**.

## 1. Hub-and-Spoke Agent Topology

`root_agent` is the entry concierge and sole parent in an acyclic 5-agent tree (`S007`). Sub-agents declare `"childAgents": []`, keep `search_help` and `google_maps` detached behind Python controller facades, and omit `modelSettings` so every agent inherits `gemini-composite-v2` (`temperature: 1.0`), `en-GB-Ces-Podcaster-George` (`instruction: ""`), native `errorHandlingSettings` (`FALLBACK_RESPONSE`), and `evaluationSettings` (`NAIVE` / `FAKE` / `FAKE`) from `cxas_app/Cloudbank/app.json`, together with voice/text modality-split formatting, content-aware `<prosody rate>` pacing (`105%` / `90%` / `100%`), and `Scope:`-guarded spoken normalization from `global_instruction.txt`.

```mermaid
flowchart LR
    Caller(["Customer (Voice / Text)"]) --> Root["root_agent<br/>(route_banking_intent)"]
    Root -->|"target_agent = everyday_banking_agent"| Everyday["everyday_banking_agent<br/>(assist_everyday_banking + detached search_help)"]
    Root -->|"target_agent = savings_agent"| Savings["savings_agent<br/>(assist_savings)"]
    Root -->|"target_agent = mortgage_agent"| Mortgage["mortgage_agent<br/>(assist_mortgages)"]
    Root -->|"target_agent = rewards_agent"| Rewards["rewards_agent<br/>(assist_rewards + detached google_maps MCP)"]
    Everyday <-->|"switch_intent + handoff_context"| Savings
    Savings <-->|"switch_intent"| Mortgage
    Everyday <-->|"switch_intent"| Mortgage
    Rewards <-->|"switch_intent"| Everyday
    Rewards <-->|"switch_intent"| Savings
    Rewards <-->|"switch_intent"| Mortgage
```

### Micro-Agent Anatomy

Every agent pairs a concise slot-extraction `instruction.txt` with a single exposed Python controller (receiving the shared helper body from `cxas_shared/controller_common.py`, with `assist_rewards` assembled deterministically from `cxas_shared/rewards/*.py`) and two byte-identical model callbacks (`10` synced callback files across the `5` agents):

```mermaid
flowchart TD
    In["Caller Turn"] --> Pre["before_model_callback: before_model_guard<br/>(hide internal tools, track pass_count, silent transfer, partial UI)"]
    Pre --> LLM["gemini-composite-v2<br/>(instruction.txt + global_instruction.txt)"]
    LLM --> Ctrl["Single Exposed Python Controller<br/>(exact integer math + state + ui_view_state)"]
    Ctrl --> PrePost["Post-Tool before_model_guard<br/>(hide returned controller; emit farewell, transfer, OR partial UI JSON)"]
    PrePost -->|"call_complete == true"| EndOut["Terminal Output<br/>(closing agent_action + optional UI JSON + Part.from_end_session)"]
    PrePost -->|"target_agent != ''"| Dest["Destination Agent<br/>(Part.from_agent_transfer)"]
    PrePost -->|"Same-agent reply"| Speech["Post-Tool Spoken Synthesis"]
    Speech --> Post["after_model_callback: after_model_guard<br/>(strip forbidden calls & Diagnosis/snippets, zero-speech fallback, call_complete defense-in-depth)"]
```

## 2. Agents & Tools Inventory

| Agent Directory | Exposed Controller | Detached / Hidden Tools | Responsibility | Silent Route Targets |
| :--- | :--- | :--- | :--- | :--- |
| `agents/root_agent/` | `route_banking_intent` | `end_session` | Greeting, `Home`/`Profile` navigation, capability summary, 2-strike unclear recovery, domain classification, farewell. | `everyday_banking_agent`, `savings_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/everyday_banking_agent/` | `assist_everyday_banking` | `search_help` (detached), `end_session` | Current account balance, 3-month spending, category/vendor drilldown, subscriptions, anomaly check (`yes`/`no`), UK cancellation search + savings redirect offer. | `savings_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/savings_agent/` | `assist_savings` | `end_session` | Savings pot balance, AER vs gross rate, monthly contribution, compound goal projections (consuming `handoff_context.freed_monthly_pence`). | `everyday_banking_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/mortgage_agent/` | `assist_mortgages` | `end_session` | Mortgage summary, next payment, 10% ERC-free allowance, overpayment amortisation savings, integer-bisection fixed-rate renewals, renter readiness (`accounts.mortgage` omitted). | `everyday_banking_agent`, `savings_agent`, `rewards_agent` |
| `agents/rewards_agent/` | `assist_rewards` | `google_maps` (detached `McpToolset`), `end_session` | Conversational 4-stage local rewards discovery (location confirmation, city category selection, multi-category overview, venue details, and full walking-path itineraries with arrival and inter-stop polylines and wall-clock weather), emitting concise British English prose directly with optional validated `pronunciation_hint` notes for voice delivery. | `everyday_banking_agent`, `savings_agent`, `mortgage_agent` |

See [`docs/tools/README.md`](../docs/tools/README.md) for function-symbol specifications of all five Python controllers.

## 3. Turn Lifecycle & Callback Chain

```mermaid
sequenceDiagram
    participant U as Browser (ConciergePanel)
    participant P as FastAPI Bidi Proxy
    participant B as before_model_guard (before_model)
    participant M as gemini-composite-v2
    participant T as Python Controller
    participant A as after_model_guard (after_model)

    U->>P: Audio (16 kHz PCM) or ClientText
    P->>B: BidiRunSession input
    B->>M: Hide end_session / transfer_to_agent
    M->>T: Call controller(slot_args)
    T-->>B: Update state (+ optional ui_view_state seq+1), return {"agent_action": "..."}
    alt Farewell latched (call_complete == "true")
        B-->>P: Closing agent_action + optional UI JSON + Part.from_end_session
        P-->>U: Farewell TTS Audio + ServerEnd (skips Pass 2 LLM)
    else Cross-agent route staged (target_agent != "")
        B-->>B: Clear target_agent, return Part.from_agent_transfer(target)
        Note over B,T: Destination agent runs its own controller pass immediately
    else Same-agent UI update (seq > ui_emitted_seq)
        B-->>P: Primary partial=True Part.from_json(ui_view_state)
        P-->>U: ServerUiState (left-hand tab updates immediately)
        B->>M: Continue to post-tool speech pass (controller hidden)
        M->>A: Final spoken response
        A-->>P: Strip forbidden calls & [Diagnosis context], defense-in-depth end_session
        P-->>U: TTS Audio + Sanitized Text + TurnComplete (diagnosticInfo fallback)
    end
```

| Order | Hook | Callback Path (synced from `cxas_shared/callbacks/` across all 5 agents) | Purpose |
| :--- | :--- | :--- | :--- |
| **1** | `before_model_callbacks` | `before_model_callbacks/before_model_guard/python_code.py` | Isolates `hide_tool` calls (`end_session`, `transfer_to_agent`, plus post-tool `returned_tool`), short-circuits after `call_complete == "released"`, completes latched post-tool farewells (`call_complete == "true"`) directly with closing text + optional live UI JSON + `Part.from_end_session` without a Pass 2 LLM call, checks `pass_count <= 8` before primary partial return, validates `target_agent` against `_ALLOWED_AGENTS` for silent `Part.from_agent_transfer`, serializes `json.dumps(view)` before stamping `ui_emitted_seq` on primary `partial=True` `Part.from_json`, and fails closed on unexpected errors. |
| **2** | `after_model_callbacks[0]` | `after_model_callbacks/after_model_guard/python_code.py` | Unified post-model guard: skips `llm_response.partial` streaming chunks and already-released farewells, strips forbidden `transfer_to_agent`, `end_session`, and `search_help` calls even in mixed multi-call responses, strips case-insensitive `[Diagnosis context: ...]` notes (including voice pronunciation hints) and closed/unclosed `<untrusted_web_snippet>` blocks, inserts a safe spoken fallback when all visible text is removed, and provides defense-in-depth `Part.from_end_session` attachment when `call_complete == "true"`. |

## 4. Session State Contract (`app.json` `variableDeclarations`)

All `OBJECT` variables declare `{"type": "OBJECT", "required": []}` with no `properties` (`V001`), and neither `customer_snapshot` nor `ui_view_state` appears in any prompt (`0` prompt tokens).

| Variable | Type | Writer | Reader | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `persona_id` | `STRING` | `cloudbank/proxy` (`ClientStart.persona`) | Controllers / Evals | Active persona ID (`chloe`, `david`, `tom`, `sarah`), bound per verified `sessionId`. |
| `first_name` | `STRING` | `cloudbank/proxy` (derived from `snapshot.user.first_name`) | `global_instruction.txt`, `route_banking_intent` | Customer first name derived from the server-owned persona snapshot. |
| `demo_date` | `STRING` | `cloudbank/proxy` (`ClientStart.demoDate`) | `global_instruction.txt`, Controllers | Validated statement anchor date (`YYYY-MM-DD`, default `2026-11-24`). |
| `time_of_day` | `STRING` | `cloudbank/proxy` (`ClientStart.timeOfDay`) | `route_banking_intent` | `morning`, `afternoon` (default), or `evening`. |
| `customer_snapshot` | `OBJECT` | `cloudbank/proxy` (`shared/personas/*.json`) | Spoke controllers | Server-loaded persona fixture in integer `*_pence` and `*_bps` (skipped only on verified active session resumes). |
| `customer_location` | `OBJECT` | `cloudbank/proxy` (`ClientLocation`) | `assist_rewards` | Optional session-scoped browser coordinates `{lat, lng, source: "browser", grant_id}` quantized to 3 decimal places (~110 m), or `{}` when revoked. |
| `target_agent` | `STRING` | All 5 controllers | `before_model_guard` | Next agent ID for silent callback transfer (`""` once consumed). |
| `handoff_context` | `OBJECT` | `assist_everyday_banking` | `assist_savings`, `assist_mortgages` | One-shot `{from_agent, vendor, freed_monthly_pence}` preserved across Everyday Banking / Savings / Mortgages hops; explicitly cleared to `{}` on `REWARDS` pivots (alongside spoke pending flags), `Home`/`Profile` navigation, or local consumption. |
| `ui_view_state` | `OBJECT` | All 5 controllers | `before_model_guard`, `relay.py` | Monotonic `{seq, page, ...}` screen state (including per-merchant `anomaly_by_vendor` and rewards map/itinerary fields) synchronised to React. |
| `ui_emitted_seq` | `STRING` | `before_model_guard` | `before_model_guard` | Highest `ui_view_state.seq` emitted by `before_model_guard` (primary `partial=True` or farewell JSON parts, `"0"` initial). |
| `unclear_count` | `STRING` | All 5 controllers | All 5 controllers | Shared 2-strike counter (`"0"` / `"1"`, resets to `"0"` and clears pending flags on Strike 2 without hanging up). |
| `everyday_state` | `OBJECT` | `assist_everyday_banking` | `assist_everyday_banking` | Tracks `pending_anomaly_vendor`, `anomaly_by_vendor`, `pending_redirect_offer` (`{vendor, monthly_pence}` or `{}`), `last_discussed_subscription`. |
| `mortgage_state` | `OBJECT` | `assist_mortgages` | `assist_mortgages` | Tracks `pending_savings_pivot` for renter deposit-timeline follow-up turns. |
| `rewards_state` | `OBJECT` | `assist_rewards` | `assist_rewards` | Tracks the 8-key conversational discovery state (`stage`, `confirmed_origin_key`, `last_browser_grant_id`, sticky `override_location`, `selected_categories`, `overview`, `pending`, and `itinerary`). |
| `pass_turn_id` / `pass_count` | `STRING` | `before_model_guard` | `before_model_guard`, Controllers | Per-invocation loop guard (`_MAX_PASSES = 8`). |
| `call_complete` | `STRING` | All 5 controllers, callbacks | `before_model_guard`, `after_model_guard` | `""` -> `"true"` (farewell staged) -> `"released"` (`end_session` emitted). |
| `escalation_reason` | `STRING` | Controllers, callbacks | `before_model_guard`, `after_model_guard` | Reason attached to `Part.from_end_session` (e.g. `CALL_COMPLETED`). |

## 5. Frozen Cross-Runtime Contracts (`shared/`)

```mermaid
flowchart LR
    Personas["shared/personas/*.json"] --> ProxySeed["proxy/src/proxy/config.py"]
    Personas --> EvalRunners["scripts/run_golden_evals.py & run_simulations.py"]
    Personas --> WebData["web/src/data/fixture.ts"]
    Schema1["shared/customer_snapshot.schema.json"] --> PyTest["tests/test_bundle_integrity.py"]
    Schema1 --> WebTest["web/src/__tests__/fixtureConformance.test.ts"]
    Schema2["shared/ui_view_state.schema.json"] --> ProxyRelay["proxy/src/proxy/relay.py"]
    Schema2 --> PyCtrl["tests/test_controllers.py"]
    Schema3["shared/ws_protocol.schema.json"] --> ProxyProto["proxy/tests/test_protocol.py"]
    Schema3 --> WebProto["web/src/__tests__/protocol.test.ts"]
    Hosts["shared/official_help_hosts.json"] --> SyncShared
    Hosts --> ProxyRelay
    Rewards["shared/rewards_merchants.json"] --> SyncShared
    Rewards --> ProxyMaps["proxy/src/proxy/maps_static_url.py"]
    Rewards --> WebRewards["web/src/data/rewardsCatalog.ts"]
    PolyUtils["proxy/src/proxy/polyline_utils.py"] --> ProxyMaps
    Tags["shared/composite_v2_tags.json"] --> PyTest
    Tags --> ProxyRelay
    Parity["shared/parity_vectors.json"] --> PyParity["tests/test_parity_vectors.py"]
    Parity --> TsParity["web/src/__tests__/parityVectors.test.ts"]
```

## 6. Testing Pyramid & Engineering Rules

| Layer | Command | What It Verifies |
| :--- | :--- | :--- |
| **1. Sync & Static Lint** | `sync_shared.py --check`, `cxas lint`, `ruff check .`, `pyright` | Shared callback/controller/prompt sync, schema/prompt/callback and Composite v2 voice lint rules (`A013`, `I017`, `I018`, `T012`, `E001`-`E011`), `0` warnings, Ruff & Pyright checks. |
| **2. Offline Python & Proxy Suites** | `uv run --locked pytest -v` (`cloudbank/` & `proxy/`) | Byte-identical callbacks, CXAS sandbox/math/modality bundle integrity checks, `protobuf.Struct` coercion, controller state matrix, server-owned personas, `ws_protocol.schema.json`, split proxy test suites (`test_http_and_static`, `test_ws_sessions`, `test_iap_middleware`, `test_maps_endpoint`) covering loopback/host/semaphore guards and mutual `iam`/`gcip` IAP JWT isolation, and offline `manage_gcip_users.py` / `deploy_gcip_iap.py` / `deploy_cloud_run.py` pipelines. |
| **3. Web & Auth UI Unit, Parity & Build Suites** | `npm test && npm run typecheck && npm run lint && npm run build` (`web/`) and `npm run build:ci` (`auth_ui/`) | Bundled TypeScript `AudioWorklet` resampling, `sessionMachine.ts` (`ptt` & `continuous`), `/api/auth/ping` & `IapSignOutLink`, exact parity vectors, React 19 + Tailwind v4 6-tab UI sync, `gcip-iap` tenant/provider validation, and zero-warning ESLint. |
| **4. Live Proxy & Auth UI Playwright + axe-core E2E** | `make e2e` (`web/` & `auth_ui/`) | Real Chromium over Vite preview + direct `PROXY_STATIC_DIR` single-origin `proxy.main` (local, token, and hosted `gcip` modes) + loopback `BidiRunSession` test server, plus built `auth_ui` Firebase Hosting CSP/login/signout E2E: primary UI sync, strict HTTP CSP (`0` violations), `AudioWorklet` voice capture, `GoAway` resume, viewport `<Toast>`, keyboard/voice floor modes, and `0` WCAG 2.1 AA violations. |
| **5. Platform NAIVE Goldens & Client-Side Simulations** | `python scripts/run_golden_evals.py sync <target>` / `run <target>`; `python scripts/run_simulations.py preflight` / `run <target> [FAKE\|REAL]` | Multi-segment NAIVE golden turn ordering (tools, optional response, then transfer per segment, with silent source transfers before target response) validated offline via `preflight` and uploaded via scoped `sync` (both hydrating `first_name` and `customer_snapshot` from `shared/personas/*.json` and filtering `sample_demo_only` in non-`sample_demo` mode; re-run `sync` after persona edits so `run` replays updated server-side goldens); goal-oriented `SimulationEvals` scenarios in `evals/simulations/` validated offline via `run_simulations.py preflight` (zero RPCs) and executed client-side via `run_simulations.py run` (hydrating local `shared/personas/*.json` directly into live CXAS sessions and sending traces to Vertex AI Gemini `global` for judging, without mutating remote evaluation resources). |

### DO / DO NOT Cheatsheet

- **DO** store all money in integer `*_pence` and rates in integer `*_bps`, using integer `half_up(n, d)` and integer bisection.
- **DO** stage agent transfers exclusively via `context.state["target_agent"]`, edit shared callbacks in `cxas_shared/callbacks/`, modular rewards helpers in `cxas_shared/rewards/`, static rewards prompt examples in `cxas_shared/prompts/`, shared controller helpers in `cxas_shared/controller_common.py`, official help hosts in `shared/official_help_hosts.json`, and local rewards merchants in `shared/rewards_merchants.json`, then run `uv run --locked python scripts/sync_shared.py --write` (edit personas directly in `shared/personas/*.json`; re-run `run_golden_evals.py sync` or `./push.sh` to update remote goldens, while `run_simulations.py` reads local personas directly).
- **DO** deploy via `./push.sh --yes` (local gates including golden and simulation preflights + `OVERWRITE` import via `scripts/manage_app.py` + orphan tool check + `run_golden_evals.py sync`) using gitignored `gecx-config.json` (copied from `gecx-config.example.json`) or `CLOUDBANK_*` environment variables.
- **DO NOT** reference `{customer_snapshot}` or `{ui_view_state}` in any prompt, use `{@AGENT: ...}` tokens, or expose `transfer_to_agent`, `end_session`, or `search_help` to the model.
- **DO NOT** run `cxas push-eval` (it mis-orders multi-agent transfer steps) or bind `cloudbank/proxy` to `0.0.0.0` outside single-origin Cloud Run Direct IAP (`scripts/deploy_cloud_run.py` with `PROXY_IAP_AUDIENCE` and a dedicated least-privilege `--service-account`).
