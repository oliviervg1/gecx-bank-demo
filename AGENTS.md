# Workspace Guide

This repository hosts the Cloudbank Multi-Product Retail Banking Reference Application built on CX Agent Studio (part of Gemini for customer experience (GCX), `CXAS`). It pairs a 5-agent, tool-first `gemini-composite-v2` voice and chat application (including native Google Maps MCP local rewards) with a hardened FastAPI `BidiRunSession` WebSocket proxy and a React 19 + Tailwind CSS v4 6-tab Split-Screen Workbench.

## Repository Structure

```text
Makefile                        # Root install, lint, test, build, e2e, audit, hygiene, and check targets
LICENSE                         # Apache License 2.0
SECURITY.md                     # Trust boundaries and vulnerability reporting policy
cloudbank/                      # Cloudbank application workspace
├── auth_ui/                    # Standalone IAP External Identities sign-in UI for isolated Firebase Hosting
├── cxas_app/Cloudbank/         # CXAS bundle (app.json, global_instruction.txt, guardrails, 5 agents, tools, google_maps MCP)
├── cxas_shared/                # Canonical callbacks (before_model_guard, after_model_guard), rewards/ modules, controller_common.py, prompts/
├── evals/                      # Hand-authored NAIVE golden evaluations (including rewards_journeys.yaml) and SimulationEvals
├── proxy/                      # Hardened FastAPI BidiRunSession WebSocket, Maps Static URL builder, polyline_utils.py, and static SPA proxy
├── scripts/                    # manage_app.py, manage_gcip_users.py, deploy_gcip_iap.py, deploy_cloud_run.py, sync, goldens, simulations
├── shared/                     # personas/*.json, rewards_merchants.json, schemas, parity_vectors, official_help_hosts & composite_v2_tags
├── tests/                      # Offline pytest suite (bundle integrity, controllers, rewards/swap, state matrix, callbacks, parity, GCIP CLI)
├── web/                        # Vite + React 19 + Tailwind v4 6-tab banking & Rewards app, Concierge UI, Playwright E2E suite
├── Dockerfile                  # Single-origin multi-stage container for Cloud Run Direct IAP
├── cxaslint.yaml               # Zero-warning CXAS structural and evaluation lint policy
├── gecx-config.example.json    # Committed config template (copy to gitignored gecx-config.json for live cloud use)
├── pyproject.toml              # Python environment for agent tests and CXAS tooling (PEP 735 dev group, PyPI pinned)
└── push.sh                     # Lint + pytest + confirmed OVERWRITE import + golden sync
docs/                           # Architecture guides, per-tool specs, and role-based runbooks
AGENTS.md                       # Workspace engineering rules (this file)
GEMINI.md                       # Agent delegation, deterministic sync, and zero-warning mandates
README.md                       # Root onboarding and offline quickstart
CHANGELOG.md                    # Release history (Why / Fix / Test / Docs)
```

## Setup

Install all locked Python and Node environments using the root `Makefile`:

```bash
make install
```

For live cloud deployment or live `BidiRunSession` streaming, copy the tracked template to your gitignored local configuration file (or export all four required deployment variables: `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`, since packaging the `google_maps` MCP toolset always requires `maps_mcp_service_account`):

```bash
cp cloudbank/gecx-config.example.json cloudbank/gecx-config.json
```

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js 22.13+. Both `cloudbank/pyproject.toml` and `cloudbank/proxy/pyproject.toml` use PEP 735 `[dependency-groups]` and pin `[[tool.uv.index]]` to `https://pypi.org/simple` so `uv.lock` resolves exclusively to public PyPI hosts.

## Local Verification Gates

Run `make check` (plus `make e2e` when changing web or proxy flows) before committing or deploying. CI (`.github/workflows/ci.yml`) enforces the same checks:

```bash
# Run all lint, test, production build, and privacy/lockfile hygiene gates
make check

# Or run individual gates in isolated subshells:
# 1. CXAS lint (from cloudbank/ WITHOUT --app-dir so E001-E011 run), shared sync, Ruff, Pyright, pytest
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)

# 2. Bidi WebSocket proxy Ruff, Pyright, and pytest suite
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)

# 3. Web unit/parity/state-machine tests, TypeScript check, zero-warning ESLint, and production build
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)

# 4. Standalone IAP External Identities sign-in UI typecheck, lint, unit tests, and offline CI build
(cd cloudbank/auth_ui && npm run typecheck && npm run lint && npm test && npm run build:ci)

# 5. Live-browser Playwright + axe-core WCAG 2.1 AA end-to-end suites (web + auth_ui)
make e2e

# 6. Locked Python (pip-audit) and npm (npm audit --audit-level=high) advisory checks
make audit
```

## Core Architecture Invariants

### 1. Tool-First Hub-and-Spoke Topology (`5` Agents, Silent Callback Transfers)

- `root_agent` declares `"childAgents": ["everyday_banking_agent", "savings_agent", "mortgage_agent", "rewards_agent"]` (`S007` single-parent acyclic tree). Sub-agents declare `"childAgents": []`, omit `modelSettings` so they inherit `gemini-composite-v2` from `app.json` (alongside native `errorHandlingSettings` and `evaluationSettings`), and keep `search_help` and `google_maps` detached behind Python controller facades.
- State-driven silent routing only: never place `{@AGENT: ...}` tokens in `instruction.txt`, never expose `transfer_to_agent`, `end_session`, or `search_help` to the model (`before_model_guard` hides `end_session` and `transfer_to_agent` inside an isolated top-level guard on every pass, `search_help` stays detached from all agent manifests, `after_model_guard` strips all three as defense-in-depth, and callbacks fail closed with a safe canned `LlmResponse` on unexpected errors), and never use the words `"transfer"`, `"transferring"`, `"connecting"`, or `"handoff"` in `instruction.txt` or `agent_action`.
- Python controllers (`route_banking_intent`, `assist_everyday_banking`, `assist_savings`, `assist_mortgages`, `assist_rewards`) stage `context.state["target_agent"] = "<agent>"` (validated against the five known agent names) and return a single-key `{"agent_action": "..."}` dictionary. On the post-tool pass (`_is_tool_response`), `before_model_callback` (`before_model_guard`) short-circuits latched farewells (`call_complete == "true"`) directly with the controller's closing line, any pending live `Part.from_json`, and `Part.from_end_session` (preventing Pass 2 `unexpected_function_call` fallbacks), or clears `state["target_agent"] = ""` and returns `LlmResponse.from_parts(parts=[Part.from_agent_transfer(agent=target)])`, skipping the source agent's post-tool LLM pass. Unified `after_model_callback` (`after_model_guard`) strips forbidden system `function_call`s even in mixed multi-call responses, guards against zero-speech silent turns, strips closed/unclosed `<untrusted_web_snippet>` blocks and case-insensitive `[Diagnosis context: ...]` notes (including voice pronunciation hints), and keeps `call_complete` defense-in-depth `end_session` attachment.
- Spokes handle `switch_intent="NAVIGATE_HOME" | "NAVIGATE_PROFILE" | "CAPABILITIES"` locally without hopping back to `root_agent` (clearing stale `handoff_context` on `NAVIGATE_HOME` / `NAVIGATE_PROFILE`), preserve cross-spoke pivot values in `context.state["handoff_context"]` across Everyday Banking, Savings, and Mortgages `switch_intent` hops (with an explicit exception for `REWARDS`, which clears `handoff_context = {}` alongside spoke pending flags `pending_anomaly_vendor` / `pending_redirect_offer` on Everyday Banking and `mortgage_state` on Mortgages), support `confirm_pivot` on `assist_mortgages`, key anomaly status per merchant via `anomaly_by_vendor` across both state and `ui_view_state` (with hardened `"no"` recognition handling), and use a non-terminating 2-strike `unclear_count` that clears stale pending flags on Strike 2 without hanging up.
- Detached `search_help` (`googleSearchTool` with 19 UK-primary `preferredDomains` and `"enableFakeMode": true` for `EvaluationToolCallBehaviour.FAKE` in NAIVE goldens while running live Google Search in `BidiRunSession`) is invoked strictly inside `assist_everyday_banking` for canonical subscription rows in the customer's transactions, enforces an exact `https://` official help-host allowlist (`cloudbank/shared/official_help_hosts.json`, falling back to deterministic steps otherwise), strips phone numbers, emails, and URLs, and wraps text in `<untrusted_web_snippet>` delimiters summarized per `everyday_banking_agent/instruction.txt`; `relay.py` enforces the same exact `https://` official help-host allowlist on outbound `SessionOutput.citations`.
- Detached `google_maps` (`McpToolset` pointing to `https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, `serviceAccountAuthConfig`, `toolFakeConfig.enableFakeMode: true`) is invoked concurrently via `async_tools` strictly inside `assist_rewards` (assembled deterministically from modular sources under `cloudbank/cxas_shared/rewards/`) for `search_places`, `compute_routes` (`includePolyline: true`), and `lookup_weather` (using wall-clock `Europe/London` dates from `current_date`), emitting concise spoken British English prose directly (with bounded `pronunciation_hint` notes from merchant metadata) for a conversational-first 4-stage discovery flow (location confirmation -> city category selection -> multi-category overview -> venue details or complete walking-path itinerary with arrival leg and Hop 2b closure bridging), 3-decimal (~110 m) coordinate quantization, end-to-end browser `grantId` correlation, 25 km out-of-area honesty, strict place verification, 68 venues across 7 categories and 5 strictly disjoint reward variants in `cloudbank/shared/rewards_merchants.json`, and validated Google Maps / Search attribution links (`maps_sources`) checked separately from vendor-help citations.
- Canonical shared sources (`cloudbank/cxas_shared/callbacks/{before_model_guard,after_model_guard}.py` producing 10 synced callback files, `cloudbank/cxas_shared/rewards/*.py`, shared controller helpers in `cloudbank/cxas_shared/controller_common.py`, static `cloudbank/cxas_shared/prompts/rewards_{sample_demo,pilot}_examples.txt`, official help hosts, personas, and the rewards merchant catalogue) are synced deterministically into `cxas pull`-compatible bundle and golden eval paths via `cloudbank/scripts/sync_shared.py` (`--check` verified by `test_bundle_integrity.py` and CI), while `run_simulations.py` hydrates simulation personas directly from `cloudbank/shared/personas/*.json` at runtime; `cloudbank/proxy/src/proxy/polyline_utils.py` is imported directly by `maps_static_url.py` as the sole RDP compaction layer.

See the official CX Agent Studio (GECX) documentation for [instructions](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/instruction) and [callbacks](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/callback).

### 2. Server-Owned `customer_snapshot` & Exact Cross-Language Integer Arithmetic

- Canonical persona fixtures live in `cloudbank/shared/personas/{chloe,david,tom,sarah}.json`, validated against `cloudbank/shared/customer_snapshot.schema.json` in `pytest` and `vitest` (with lightweight structural verification at `cloudbank/proxy` startup, synced into `cloudbank/evals/goldens/*.yaml` by `sync_shared.py`, and hydrated at runtime by `run_simulations.py`).
- All monetary fields use integer pence (`*_pence`) and all interest rates use integer basis points (`*_bps`, with both `gross_rate_bps` for monthly compounding and `aer_bps` for display and speech on savings accounts).
- On `ClientStart` (validated against `cloudbank/shared/ws_protocol.schema.json`), the browser sends only `{type: "start", persona, timeOfDay, demoDate, sessionId?, lastUiSeq?}`. `cloudbank/proxy` loads the trusted snapshot server-side, derives `first_name` from `snapshot.user.first_name`, records `sessionId` bindings in `SessionRegistry` only after upstream connection succeeds, skips variable re-seeding only on verified active resumes (minting a fresh server UUID with `is_resume=False` if `sessionId` is unknown, restarted, or evicted), and seeds `{persona_id, first_name, demo_date, time_of_day, customer_snapshot}` via `BidiRunSession` `realtimeInput.variables`.
- All `OBJECT` variables in `app.json` are declared as `{"type": "OBJECT", "required": []}` with no `properties` (`V001`, avoiding `V102`/`V103`), and neither `{customer_snapshot}` nor `{ui_view_state}` is ever referenced in any prompt (`0` prompt tokens).
- Because `realtimeInput.variables` is a `google.protobuf.Struct`, JSON numbers arrive in Python as floats (`4500.0`). `cloudbank/tests/conftest.py` round-trips fixtures through `Struct`, and controllers coerce snapshot integers once at entry via `_normalize_snapshot`.
- Python controllers and TypeScript selectors (`spendingViews.ts`, `savingsMath.ts`, `mortgageMath.ts`, using `BigInt` in `halfUp` for 64-bit integer safety) share exact integer `half_up(n, d)` rounding, month-by-month simulation loops, and integer bisection for fixed-rate renewal payments, verified against `cloudbank/shared/parity_vectors.json` in both `pytest` and `vitest`.

### 3. Monotonic `ui_view_state` Dynamic Screen Synchronisation

Controllers increment `ui_view_state.seq` monotonically and never rely on browser `clientFunction` round-trips, updating `BankingViewStateProvider` through two complementary paths:

1. Primary `sessionOutput.payload` path (`before_model_guard` on `_is_tool_response`): guards `hide_tool(returned_tool)` and checks `_MAX_PASSES` first; when not transferring and not in an `evaluation*` session, serializes `json.dumps(view)` before stamping `ui_emitted_seq = str(seq)` and returns a `partial = True` `LlmResponse.from_parts(parts=[Part.from_json(data=payload_json)])` (or a non-partial farewell response on `call_complete == "true"`) so the browser updates tabs and calculators before speech synthesis starts.
2. Fallback `diagnosticInfo` path (`relay.py`): extracts `ui_view_state` from `session_output.diagnostic_info.messages[].chunks[].updated_variables` on `turn_completed=True`, deduplicated by exact integer `(sessionId, seq)` in both proxy and browser (preserving `lastUiSeq` across same-`sessionId` resumes and resetting on new sessions or `PERSONA_SWITCH`).

## Proxy Security

`cloudbank/proxy` supports two explicit operating modes and fails closed on unauthenticated remote exposure:

- **Localhost workstation mode (`127.0.0.1:8765`, developer `ADC`):** Launch via `uv run --locked python -m proxy` (which sets `proxy_headers=False` and `ws_max_size=1048576` and honors `PORT` fallback only when `K_SERVICE` is non-empty and `PROXY_PORT` is unset) or `uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576` (`VITE_PROXY_TARGET` overrides Vite's server-side `ws://127.0.0.1:8765` upstream target in `cloudbank/web/src/proxyTarget.ts`, which forwards both `/ws/agent` and `/api/auth/ping`). Never bind local `ADC` mode to `0.0.0.0` on an untrusted network; in Cloud Shell (`WEB_HOST`) or GitHub Codespaces (`CODESPACE_NAME`), keep **both** port `8765` (proxy) and port `5173` (Vite) private/authenticated because Vite forwards requests over loopback.
- **Single-origin Cloud Run Direct IAP mode (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`, dedicated service account):** Deployed via `cloudbank/Dockerfile` and `cloudbank/scripts/deploy_cloud_run.py` (`--no-allow-unauthenticated --iap --session-affinity --max-instances=1 --concurrency=80 --timeout=3600`, explicit `--service-account` refusing default Compute/App Engine SAs, pre-cutover `roles/run.invoker` hygiene check, mandatory 100% revision traffic verification, refusing `PROXY_AUTH_TOKEN`). Supports two strictly mutually isolated modes via `PROXY_IAP_AUTH_MODE`: `iam` (default, Cloud IAM `roles/iap.httpsResourceAccessor`, unconditionally rejecting any `gcip` claim, GCIP `identity_source`, or `securetoken.google.com/` prefix) and `gcip` (Identity Platform External Identities via `deploy_gcip_iap.py`, `manage_gcip_users.py`, and isolated `cloudbank/auth_ui`, unconditionally rejecting IAM assertions and requiring strict boolean `email_verified`, exact case-sensitive `securetoken.google.com/<project>/<tenant>:` prefixes, allowed `sign_in_provider`, and deny-first `PROXY_IAP_DENIED_EMAILS` / `PROXY_IAP_ALLOWED_EMAILS` / `PROXY_IAP_ALLOWED_DOMAINS` authorization). Pure ASGI `ProxyIapMiddleware` (ordered inside `ProxyTrustedHostMiddleware`, exempting only exact HTTP `/health`) verifies `x-goog-iap-jwt-assertion` (`ES256` pinned before `google.auth.jwt.decode`, `<= 8192` chars, single-flight cached keys with 24h stale bound), returns a zero-script strict-CSP HTML `403` with `/?gcp-iap-mode=GCIP_SIGNOUT` on browser document navigations in `gcip` mode (plain-text `403` on XHR/API), exposes `GET /api/auth/ping` (`Cache-Control: no-store`, returning `auth_mode` across `local`, `token`, `iam`, `gcip` without PII), binds sessions to `(persona, iap_sub)` with `PROXY_MAX_SESSIONS_PER_USER` (`2` default, logging `sub` only), and serves `/` and `/assets/*` (`GET`/`HEAD`) with a static server-owned HTTP Content Security Policy header (`frame-ancestors 'none'`, rejecting unbuilt dev `index.html` at startup) and `X-Content-Type-Options: nosniff`.
- **Shared runtime invariants:** Enforces loopback peers unless `PROXY_ALLOW_REMOTE=1` is paired with `PROXY_AUTH_TOKEN` or valid `PROXY_IAP_AUDIENCE` (requiring `PROXY_IAP_AUDIENCE` whenever `PROXY_STATIC_DIR` is used on non-loopback/remote, and enforcing both when both are set), validates ASGI `Host` (zero `*` wildcards) and exact `Origin` (`PROXY_ALLOWED_ORIGINS`), disables OpenAPI routes with `redirect_slashes=False`, caps concurrent sessions (`PROXY_MAX_SESSIONS`), rejects binary frames (`1003`), caps inbound PCM16 audio frames at `64 KB` (`87,384` base64 chars) and disconnects after `5` malformed frames (`1008`), streams a 10-second `16 kHz` `LINEAR16` silence keepalive, resets `PROXY_MAX_IDLE_SECONDS` (`900 s`) strictly on `ClientText`, non-empty speech transcripts, or `sessionOutput` events, and enforces `PROXY_MAX_SESSION_SECONDS` (`3600 s` default, `3300 s` in Cloud Run).

## Deploying & Syncing Evaluations (`cloudbank/push.sh`)

Never hardcode a GCP project ID, app UUID, or Maps MCP service account email in tracked code, scripts, or docs; keep local cloud identifiers in gitignored `cloudbank/gecx-config.json` (copied from `cloudbank/gecx-config.example.json`) or pass all four required variables (`CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`). Before your first push, provision the dedicated Maps MCP service account with `roles/mcp.toolUser` and `roles/iam.serviceAccountTokenCreator` for the CXAS service agent (see `docs/guides/developer_workflow_and_cicd_guide.md`).

Use `./cloudbank/push.sh`, which runs the local lint/preflight/test gates, requires `--yes` (or interactive TTY confirmation) before overwriting `prod`, performs an overwrite import via `cloudbank/scripts/manage_app.py` (failing on any `ImportAppResponse.warnings` and verifying expected tool declarations so renamed or deleted tools never linger as orphans), and syncs multi-segment NAIVE golden evaluations via `cloudbank/scripts/run_golden_evals.py sync` (never `cxas push-eval`, which mis-orders `agentResponse` before `agentTransfer` on multi-agent turns):

```bash
(cd cloudbank && ./push.sh --yes)
```

When adding or removing tools or sub-agents:
- Declare every exposed tool in the owning agent's `agents/<agent>/<agent>.json` `"tools"` array, set a non-empty `description` in `tools/<tool>/<tool>.json` (`T012`), and reference `{@TOOL: <tool>}` in `instruction.txt` (`I012`; hidden tools such as `end_session` are referenced inside a negative `"Never call {@TOOL: ...} directly"` constraint, while wrapped `search_help` and `google_maps` remain detached from agent manifests).
- Keep `childAgents` in `root_agent.json` strictly acyclic (`S007`), edit shared callbacks in `cloudbank/cxas_shared/callbacks/`, modular rewards helpers in `cloudbank/cxas_shared/rewards/`, static rewards prompt examples in `cloudbank/cxas_shared/prompts/`, or shared controller helpers in `cloudbank/cxas_shared/controller_common.py` and run `uv run --locked python scripts/sync_shared.py --write` (`test_bundle_integrity.py` fails on drift). `./push.sh` already syncs managed goldens after import; if invoking `manage_app.py push <target>` directly (which imports with `OVERWRITE`), follow it with `run_golden_evals.py sync <target>` because `OVERWRITE` clears server-side evaluations on the target app. Run `run_simulations.py preflight` (strictly offline, zero RPCs, also executed by `push.sh`) or `run_simulations.py run <target> [FAKE|REAL]` for client-side goal-oriented simulations (hydrating personas from `shared/personas/*.json` into live CXAS sessions with Vertex AI `global` judging, without mutating remote evaluation resources).
