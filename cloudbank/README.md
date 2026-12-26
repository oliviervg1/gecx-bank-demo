# Cloudbank Engineering Blueprint

This directory holds the full Cloudbank application: the [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (CXAS) agent bundle, the canonical shared Python and prompt sources that sync into it, the offline Python test and evaluation suites, the FastAPI WebSocket bridge proxy, the React 19 banking workbench, and the standalone sign-in UI for hosted external reviewers.

If you want the high-level "why" behind each design choice before diving into tables and contracts, read the [Tool-First Architecture Guide](../docs/architecture/tool_first_architecture_guide.md) alongside this blueprint.

## 1. Hub-and-Spoke Agent Topology

Cloudbank organizes its conversational assistant as a flat hub-and-spoke tree of five agents: one front concierge (`root_agent`) and four domain specialists (`everyday_banking_agent`, `savings_agent`, `mortgage_agent`, and `rewards_agent`).

Why keep the tree strictly flat with one parent? CX Agent Studio enforces acyclic agent graphs (`S007`), and keeping `root_agent` as the sole parent makes ownership obvious: sub-agents declare empty `childAgents` lists and never form nested sub-trees. Each specialist also omits its own `modelSettings`, so model selection (`gemini-composite-v2` at `temperature: 1.0`), British voice synthesis (`en-GB-Ces-Podcaster-George` with empty `instruction: ""`), native fallback error handling, evaluation defaults, and global voice/text pacing rules are defined once in `cxas_app/Cloudbank/app.json` and `global_instruction.txt` and inherited cleanly across all five agents.

Both external live integrations (`search_help` and `google_maps`) stay detached from agent manifests and are called only from inside their owning Python controllers. That way the language model never calls raw web search or Maps APIs directly; Python stays in charge of host allowlists, venue verification, and location privacy.

```mermaid
flowchart LR
    Caller(["Customer (Voice or Chat)"]) -->|"Starts conversation"| Root["root_agent (route_banking_intent)"]
    Root -->|"Silent handoff"| Everyday["everyday_banking_agent (assist_everyday_banking)"]
    Root -->|"Silent handoff"| Savings["savings_agent (assist_savings)"]
    Root -->|"Silent handoff"| Mortgage["mortgage_agent (assist_mortgages)"]
    Root -->|"Silent handoff"| Rewards["rewards_agent (assist_rewards)"]
    Everyday <-->|"Cross-product pivot"| Savings
    Savings <-->|"Cross-product pivot"| Mortgage
    Everyday <-->|"Cross-product pivot"| Mortgage
    Rewards <-->|"Cross-product pivot"| Everyday
    Rewards <-->|"Cross-product pivot"| Savings
    Rewards <-->|"Cross-product pivot"| Mortgage
```

### Anatomy of Every Specialist Agent

All five agents follow the exact same repeatable structure. Each pairs a short slot-extraction prompt (`instruction.txt`) with one exposed Python controller and two shared model callbacks (`before_model_guard` and `after_model_guard`, kept byte-identical across all five agents for 10 synced callback files). Shared controller helpers live once in `cloudbank/cxas_shared/controller_common.py`, and `assist_rewards` is assembled deterministically from modular source files under `cloudbank/cxas_shared/rewards/`.

```mermaid
flowchart TD
    In(["Customer Turn"]) -->|"Enters active agent"| Pre["before_model_guard (hide internal tools, track pass count)"]
    Pre -->|"Runs model pass"| LLM["gemini-composite-v2 (instruction + global rules)"]
    LLM -->|"Validates tool call"| PostCall["after_model_guard (strip forbidden calls)"]
    PostCall -->|"Calls single controller"| Ctrl["Python Controller (exact maths, state, optional ui_view_state)"]
    Ctrl -->|"Returns agent_action"| PrePost["Post-Tool before_model_guard (hide returned tool)"]
    PrePost -->|"call_complete is true"| EndOut["Emit closing text, optional UI JSON, and end_session"]
    PrePost -->|"target_agent is set"| Dest["Silent handoff via Part.from_agent_transfer"]
    PrePost -->|"New UI seq on live session"| UIEmit["Emit primary partial UI JSON"]
    PrePost -->|"No UI change needed"| Speech["Post-Tool Spoken Synthesis"]
    UIEmit -->|"Generates spoken reply"| Speech
    Speech -->|"Final guard pass"| Post["after_model_guard (strip internal notes)"]
```

## 2. Agents and Tools Inventory

| Agent Directory | Exposed Controller | Detached or Hidden Tools | What It Owns | Silent Handoff Targets |
| :--- | :--- | :--- | :--- | :--- |
| `agents/root_agent/` | `route_banking_intent` | `end_session` | Greeting, opening Home or Profile, summarising capabilities, two-strike unclear recovery, intent classification, and closing farewells. | `everyday_banking_agent`, `savings_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/everyday_banking_agent/` | `assist_everyday_banking` | `search_help` (detached), `end_session` | Current account balance, three-month spending overview, category and merchant drilldowns, subscription audit, per-merchant anomaly checks, allowlisted UK cancellation lookup, and optional savings redirect offers. | `savings_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/savings_agent/` | `assist_savings` | `end_session` | Savings pot summary, headline AER vs. gross contractual rate, monthly contributions, and compound goal projections (consuming any accepted freed-subscription amount from `handoff_context`). | `everyday_banking_agent`, `mortgage_agent`, `rewards_agent` |
| `agents/mortgage_agent/` | `assist_mortgages` | `end_session` | Mortgage balance summary, next payment date, 10% annual fee-free allowance, overpayment amortisation with year-one ERC checks, integer-bisection fixed-rate renewals, and first-home borrowing readiness for renters. | `everyday_banking_agent`, `savings_agent`, `rewards_agent` |
| `agents/rewards_agent/` | `assist_rewards` | `google_maps` (detached MCP), `end_session` | Four-stage conversational local rewards discovery (area confirmation, city categories, multi-category offer overview, venue details, and walkable day-part itineraries with arrival and inter-stop walking polylines and local weather). | `everyday_banking_agent`, `savings_agent`, `mortgage_agent` |

See [`docs/tools/README.md`](../docs/tools/README.md) for detailed workflow diagrams, parameter contracts, and state tables for all five controllers.

## 3. Turn Lifecycle and Callback Chain

Why does Cloudbank wrap every model call in two shared callbacks instead of relying purely on prompt rules? Prompts guide language style well, but they should never be the sole enforcement layer for tool visibility, loop bounds, silent routing, or session termination. Putting those invariants in deterministic Python callbacks guarantees fail-closed behaviour even if the model attempts an unexpected tool call or tries to loop across specialists.

```mermaid
sequenceDiagram
    participant U as Browser (ConciergePanel)
    participant P as FastAPI Bridge Proxy
    participant B as before_model_guard
    participant M as gemini-composite-v2
    participant A as after_model_guard
    participant T as Python Controller

    U->>P: Microphone audio (16 kHz PCM) or typed text
    P->>B: Forward turn on BidiRunSession
    B->>M: Hide end_session and transfer_to_agent
    M->>A: Propose controller call with extracted slots
    A->>T: Strip any forbidden calls and run controller
    T-->>B: Update state (optional ui_view_state seq+1) and return agent_action
    alt Farewell latched (call_complete == "true")
        B-->>P: Closing text + optional UI JSON + end_session
        P-->>U: Play full farewell audio, then close session
    else Specialist handoff staged (target_agent != "")
        B-->>B: Clear target_agent and return Part.from_agent_transfer
        Note over B,T: Destination specialist runs its own controller immediately
    else Same-agent reply
        opt New screen update on live session (seq > ui_emitted_seq)
            B-->>P: Primary partial UI JSON
            P-->>U: Update left-hand banking tab immediately
        end
        B->>M: Run post-tool speech pass (returned controller hidden)
        M->>A: Final spoken or written reply
        A-->>P: Strip forbidden calls and internal notes
        P-->>U: Stream audio, cleaned text, and TurnComplete
    end
```

Both callbacks are authored once under `cloudbank/cxas_shared/callbacks/` and synced across all five agents:

| Order | Hook Type | Canonical Source | Responsibilities |
| :--- | :--- | :--- | :--- |
| **1** | `before_model_callbacks` | `cxas_shared/callbacks/before_model_guard.py` | Hides `end_session` and `transfer_to_agent` inside an isolated top-level guard on every pass (and hides the controller that just returned on post-tool passes so the model does not re-call it). Stops immediately if `call_complete` is already `"released"`. Completes latched farewells (`call_complete == "true"`) directly with the controller's closing line, any pending live UI JSON, and `Part.from_end_session` without a second LLM call. Validates `target_agent` against the five allowed agents for silent `Part.from_agent_transfer`. Enforces the per-invocation loop cap (`_MAX_PASSES = 8`) before emitting primary `partial=True` UI JSON (serialising JSON before stamping `ui_emitted_seq`). Returns a safe fallback apology on unexpected errors. |
| **2** | `after_model_callbacks` | `cxas_shared/callbacks/after_model_guard.py` | Skips `partial` streaming chunks and already-released farewells. Strips any forbidden `transfer_to_agent`, `end_session`, or `search_help` calls even inside mixed multi-call outputs. Removes case-insensitive `[Diagnosis context: ...]` notes (including voice pronunciation hints) and closed or unclosed `<untrusted_web_snippet>` blocks, inserting a safe spoken fallback if all visible text was stripped. Retains defense-in-depth `Part.from_end_session` attachment if `call_complete` is `"true"`. |

## 4. Session State Contract (`app.json` `variableDeclarations`)

Every `OBJECT` variable in `cxas_app/Cloudbank/app.json` is declared as `{"type": "OBJECT", "required": []}` with no nested `properties` (satisfying CXAS lint rule `V001`). Neither `customer_snapshot` nor `ui_view_state` is ever referenced in `global_instruction.txt` or any agent `instruction.txt`: only Python controllers and callbacks read them, keeping large JSON payloads completely out of the model's prompt token budget.

| Variable | Type | Primary Writer | Primary Reader | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `persona_id` | `STRING` | `cloudbank/proxy` | Controllers, evals | Active demo persona (`chloe`, `david`, `tom`, `sarah`), bound server-side per verified session ID. |
| `first_name` | `STRING` | `cloudbank/proxy` | `global_instruction.txt`, `route_banking_intent` | Customer first name derived server-side from `snapshot.user.first_name`. |
| `demo_date` | `STRING` | `cloudbank/proxy` | `global_instruction.txt`, controllers | Validated statement anchor date (`YYYY-MM-DD`, default `2026-11-24`). |
| `time_of_day` | `STRING` | `cloudbank/proxy` | `route_banking_intent` | Greeting window (`morning`, `afternoon` default, or `evening`). |
| `customer_snapshot` | `OBJECT` | `cloudbank/proxy` | Spoke controllers | Server-loaded persona fixture in integer `*_pence` and `*_bps` (skipped only on verified active resumes). |
| `customer_location` | `OBJECT` | `cloudbank/proxy` | `assist_rewards` | Optional session-scoped browser coordinates (`{lat, lng, source: "browser", grant_id}`) rounded to 3 decimal places (~110 m), or `{}` when revoked. |
| `target_agent` | `STRING` | All 5 controllers | `before_model_guard` | Next specialist agent staged for silent callback handoff (`""` once consumed). |
| `handoff_context` | `OBJECT` | `assist_everyday_banking` | `assist_savings`, `assist_mortgages` | One-shot `{from_agent, vendor, freed_monthly_pence}` preserved across Everyday Banking, Savings, and Mortgages hops; cleared to `{}` on Rewards pivots, Home or Profile navigation, or local consumption. |
| `ui_view_state` | `OBJECT` | All 5 controllers | `before_model_guard`, `relay.py` | Monotonic `{seq, page, ...}` screen payload synchronized to the React banking tabs. |
| `ui_emitted_seq` | `STRING` | `before_model_guard` | `before_model_guard` | Highest `ui_view_state.seq` emitted directly by `before_model_guard` on live sessions (starts at `"0"`). |
| `unclear_count` | `STRING` | All 5 controllers | All 5 controllers | Shared two-strike unclear counter (`"0"` or `"1"`; resets to `"0"` and clears pending prompts on Strike 2 without ending the call). |
| `everyday_state` | `OBJECT` | `assist_everyday_banking` | `assist_everyday_banking` | Tracks `pending_anomaly_vendor`, per-merchant `anomaly_by_vendor`, `pending_redirect_offer`, and `last_discussed_subscription`. |
| `mortgage_state` | `OBJECT` | `assist_mortgages` | `assist_mortgages` | Tracks `pending_savings_pivot` for renter deposit-timeline follow-up turns. |
| `rewards_state` | `OBJECT` | `assist_rewards` | `assist_rewards` | Tracks the 8-key conversational rewards discovery state (`stage`, `confirmed_origin_key`, `last_browser_grant_id`, `override_location`, `selected_categories`, `overview`, `pending`, and `itinerary`). |
| `pass_turn_id` / `pass_count` | `STRING` | `before_model_guard` | `before_model_guard`, controllers | Per-invocation loop guard (`_MAX_PASSES = 8` in callbacks; spoke pivots cap at `pass_count > 4`). |
| `call_complete` | `STRING` | Controllers, callbacks | `before_model_guard`, `after_model_guard` | Session closing latch: `""` → `"true"` (staged) → `"released"` (`end_session` emitted). |
| `escalation_reason` | `STRING` | Controllers, callbacks | `before_model_guard`, `after_model_guard` | Reason code attached to `Part.from_end_session` (for example `CALL_COMPLETED` or `MAX_PASSES_EXCEEDED`). |

## 5. Single Source of Truth and Shared Contracts (`shared/` and `cxas_shared/`)

Why does Cloudbank maintain both `cloudbank/cxas_shared/` and `cloudbank/shared/`?

- **Keeping CXAS standalone files drift-free (`cxas_shared/`):** CX Agent Studio imports each agent callback and Python tool as a standalone file. Rather than asking developers to hand-edit ten copies of a callback or five copies of shared formatting helpers, `scripts/sync_shared.py` propagates canonical edits from `cxas_shared/` into `cxas_app/Cloudbank/` deterministically, and CI runs `sync_shared.py --check` to catch any drift immediately.
- **Keeping Python and TypeScript in lockstep (`shared/`):** The proxy, the CXAS controllers, the evaluation runners, and the React web app all depend on the exact same persona data, JSON Schemas, financial parity vectors, official help hosts, vocal tag list, and rewards merchant catalogue. Storing those files once in `cloudbank/shared/` guarantees there is only one source of truth across runtimes.

```mermaid
flowchart LR
    Personas["shared/personas/*.json"] -->|"Server-side seeding"| ProxySeed["proxy/src/proxy/config.py"]
    Personas -->|"Runtime hydration"| EvalRunners["run_golden_evals.py and run_simulations.py"]
    Personas -->|"Display fixtures"| WebData["web/src/data/fixture.ts"]
    SnapSchema["shared/customer_snapshot.schema.json"] -->|"CI validation"| PyTest["tests/test_bundle_integrity.py"]
    SnapSchema -->|"CI validation"| WebTest["web/src/__tests__/fixtureConformance.test.ts"]
    UiSchema["shared/ui_view_state.schema.json"] -->|"Wire validation"| ProxyRelay["proxy/src/proxy/relay.py"]
    UiSchema -->|"Unit assertions"| PyCtrl["tests/test_controllers.py"]
    WsSchema["shared/ws_protocol.schema.json"] -->|"Frame tests"| ProxyProto["proxy/tests/test_protocol.py"]
    WsSchema -->|"Frame tests"| WebProto["web/src/__tests__/protocol.test.ts"]
    Hosts["shared/official_help_hosts.json"] -->|"Controller sync"| SyncShared["scripts/sync_shared.py"]
    Hosts -->|"Citation filtering"| ProxyRelay
    Rewards["shared/rewards_merchants.json"] -->|"Catalogue sync"| SyncShared
    Rewards -->|"Merchant ID allowlist"| ProxyMaps["proxy/src/proxy/maps_static_url.py"]
    Rewards -->|"Rewards UI data"| WebRewards["web/src/data/rewardsCatalog.ts"]
    Tags["shared/composite_v2_tags.json"] -->|"Bundle audit"| PyTest
    Tags -->|"Stream cleanup"| ProxyRelay
    Parity["shared/parity_vectors.json"] -->|"Python maths check"| PyParity["tests/test_parity_vectors.py"]
    Parity -->|"TypeScript maths check"| TsParity["web/src/__tests__/parityVectors.test.ts"]
```

## 6. Five-Layer Testing Pyramid

Cloudbank separates fast offline verification (which runs in seconds with zero cloud credentials) from live platform evaluations so contributors catch almost every bug locally before pushing to Google Cloud. All `make` targets below run from the repository root (not inside `cloudbank/`).

| Layer | How to Run | What It Verifies |
| :--- | :--- | :--- |
| **1. Sync and Static Lint** | `make lint` (repo root) or `sync_shared.py --check`, `cxas lint`, `ruff check .`, `pyright`, `tsc`, `eslint` | Shared file sync, CXAS structural and evaluation lint rules (`A013`, `I017`, `I018`, `T012`, `E001`–`E011`) with zero warnings, Python and TypeScript type safety, and ESLint zero-warning compliance. |
| **2. Offline Python and Proxy Tests** | `uv run --locked pytest -v` (in `cloudbank/` and `cloudbank/proxy/`) | Byte-identical callbacks, CXAS sandbox and integer-math AST rules, `protobuf.Struct` coercion, controller state matrix, server-owned personas, WebSocket protocol schemas, proxy loopback/host/IAP/Maps security, and offline Cloud Run and GCIP deploy pipelines. |
| **3. Web and Sign-In UI Unit, Parity, and Build Checks** | `npm test && npm run typecheck && npm run lint && npm run build` (`cloudbank/web/`) and `npm test && npm run typecheck && npm run lint && npm run build:ci` (`cloudbank/auth_ui/`) | Bundled TypeScript `AudioWorklet` resampling, pure `sessionMachine.ts` voice/text/reconnect transitions, `/api/auth/ping` and sign-out handling, penny-exact financial parity vectors, six-tab React UI sync, and `gcip-iap` tenant/provider validation. |
| **4. Live-Browser Playwright and Accessibility E2E** | `make e2e` (repo root) | Real Chromium against Vite preview and direct single-origin `proxy.main` (covering local, token, and hosted `gcip` modes) plus built `auth_ui` hosting bundles: live UI sync, strict HTTP CSP (zero violations), audio capture, `GoAway` session resume, keyboard and voice floor controls, and zero WCAG 2.1 AA violations via `@axe-core/playwright`. |
| **5. Platform NAIVE Goldens and Simulations** | `run_golden_evals.py` (`preflight`, `sync`, `run`) and `run_simulations.py` (`preflight`, `run`) | Multi-segment NAIVE golden turn ordering validated offline (`preflight`) and executed server-side in batched LRO runs (`sync` then `run`), plus goal-oriented `SimulationEvals` validated offline and executed client-side against live CXAS sessions with Vertex AI judging. Both hydrate local `shared/personas/*.json` automatically (re-run `sync` after persona edits so remote goldens pick up the changes). |

### Core Engineering Conventions

Keep these five habits in mind whenever you extend Cloudbank:

- **Store money and rates as integers:** Keep all currency values in integer `*_pence` and interest rates in integer `*_bps`, using exact integer `half_up` division and integer bisection so Python and TypeScript match to the penny.
- **Edit canonical sources, never synced copies:** Modify callbacks in `cxas_shared/callbacks/`, rewards modules in `cxas_shared/rewards/`, static rewards prompt examples in `cxas_shared/prompts/`, shared helpers in `cxas_shared/controller_common.py`, and shared JSON allowlists or catalogues in `shared/`, then run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)`.
- **Keep handoffs silent and state-driven:** Stage cross-agent routing only through `context.state["target_agent"]`. Never use `{@AGENT: ...}` tokens, never expose `transfer_to_agent`, `end_session`, or `search_help` directly to the model, and never interpolate `{customer_snapshot}` or `{ui_view_state}` into prompts.
- **Deploy CXAS changes through `./push.sh`:** Never run raw `cxas push` or `cxas push-eval` (`push-eval` mis-orders multi-agent transfer steps). Use `./push.sh` with gitignored `gecx-config.json` or `CLOUDBANK_*` environment variables so preflights, overwrite confirmation, orphan tool checks, and managed golden sync run in order.
- **Keep local proxy traffic on loopback:** Run local `cloudbank/proxy` strictly on `127.0.0.1:8765`. Only expose the proxy remotely through single-origin Cloud Run Direct IAP (`scripts/deploy_cloud_run.py`) with a dedicated least-privilege service account.
