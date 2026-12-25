# Changelog

All notable changes to the Cloudbank Multi-Product Retail Banking Reference Application are documented in this file.

## [Unreleased] - 2026-12-25

### Documentation Consolidation, CI/Docker/Makefile Hygiene & Simulation Fixes

- **Why:** Establish one canonical documentation owner per topic, validate `cloudbank/Dockerfile` and `cloudbank/push.sh` in CI, slim container build contexts, extract the inline Makefile hygiene script into a standalone testable Python module, and resolve simulation runner echo-matching and scenario-rubric defects.
- **Fix:**
  - **Documentation consolidation:** Extracted the Cloud Run Direct IAP and GCIP operator runbook out of `docs/guides/developer_workflow_and_cicd_guide.md` into `docs/guides/cloud_run_iap_deployment_guide.md` (adding explicit `unset IAP_DOMAINS` / `--iap-domains ""` hygiene on member-only IAM rollback and Mode A examples, quoting shell placeholders, and recording component vs. full-driver verification status), trimmed `AGENTS.md` into a crisp invariant sheet, tightened `cloudbank/proxy/README.md` to link to `SECURITY.md`, pruned stale Aoede baseline notes and unchecked checklists from `docs/architecture/bidi_ui_sync_and_session_runtime.md` and duplicate live notes from `docs/architecture/tool_first_architecture_guide.md`, and condensed verbose history in `CHANGELOG.md`.
  - **CI, Docker & Makefile polish:** Extracted `HYGIENE_PY` from `Makefile` into standalone stdlib `cloudbank/scripts/check_hygiene.py` (documented in `cloudbank/scripts/VENDORED.md`), excluded `/web/e2e/`, `/web/src/__tests__/`, `/web/playwright.config.ts`, and `/web/vitest.config.ts` from `cloudbank/.dockerignore` and `cloudbank/.gcloudignore`, refactored `cloudbank/push.sh` array invocations to be ShellCheck-clean without pragmas, and added `shellcheck cloudbank/push.sh` plus a `docker-build` job to `.github/workflows/ci.yml`.
  - **Simulation runner & scenarios:** Updated `_normalize_expectation_label` in `cloudbank/scripts/run_simulations.py` to keep the `isinstance(text, str)` guard before applying `html.unescape` for echoed HTML entities (`&pound;`, `&#39;`); switched currency strings in stock `multi_product_simulations.yaml` `expectations:` to ASCII `GBP` so upstream `cxas_scrapi` (`json.dumps(..., ensure_ascii=True)`) no longer injects `\u00a3` escapes into judge prompts; split `sim_tom_renter_borrowing_to_first_home_deposit` into three sequential steps (borrowing, deposit projection, and separate goodbye), split `sim_chloe_hero_spending_to_savings_and_mortgage` Step 1 (overview before Netflix cancellation) and `sim_chloe_local_rewards_nearby_and_source` into three steps (with separate goodbye), raised `sim_fca_vulnerability_guardrail_positive_distress` `max_turns` from `3` to `4`, and updated `sim_model_safety_guardrail_blocks_harmful_request` to verify observable immediate refusal and banking redirect across configured safety/security guardrails alongside zero dangerous instructions and zero banking product tool calls.
- **Test:** Expanded `cloudbank/tests/test_docs_and_pipeline_integrity.py` (standalone `check_hygiene.py` checks with NUL-delimited Git paths and redacted lockfile diagnostics, expanded relative-link coverage, new ignore exclusions, structured `push.sh` argv checks with `--force-active-runs`, and CI `shellcheck` + `docker-build` assertions), `cloudbank/tests/test_rewards_merchant_swap.py` (exercising `test_check_hygiene_script_catches_defects` in the isolated `partner_pilot` swap tree), and `cloudbank/tests/test_run_simulations.py` (HTML entity unescaping, `None`, mismatch failure controls, and stock ASCII `GBP` checks); verified `make check`, offline golden/simulation preflights, filtered web production build, repeated verbose Tom/safety simulation checks, and full 10-scenario live client-side simulations.
- **Docs:** Created `docs/guides/cloud_run_iap_deployment_guide.md` and updated `README.md`, `AGENTS.md`, `cloudbank/proxy/README.md`, `cloudbank/auth_ui/README.md`, `cloudbank/scripts/VENDORED.md`, `docs/README.md`, `docs/guides/developer_workflow_and_cicd_guide.md`, `docs/architecture/{bidi_ui_sync_and_session_runtime,tool_first_architecture_guide}.md`, and `CHANGELOG.md`.

## [Unreleased] - 2026-12-23

### Wave 4E: Eval Runners, `manage_app.py` & Test/E2E Harness Consolidation

- **Why:** Simplify `manage_app.py`, eliminate duplicated simulation persona snapshots, replace custom eval-stall harvesting with batched LRO waits, remove brittle Markdown/AST/glob scrapers from offline tests, split the proxy test monolith, and deduplicate E2E harnesses.
- **Fix:** Trimmed `manage_app.py` and `gecx_workspace.py` onto standard `argparse` subparsers (`push`, `resolve-resource`, `list-versions`, `create-version`, `list-deployments`); removed inline `first_name` and `customer_snapshot` from `multi_product_simulations.yaml` (`1,061` -> `208` lines) in favor of runtime hydration in `run_simulations.py` (scoping `sync_shared.py` persona sync to goldens); switched `run_golden_evals.py` to batched LRO waits (batches of 10) with inline `etag` and dataset-link checks; removed whole-repo Markdown/AST/glob/Makefile scrapers from `test_docs_and_pipeline_integrity.py` and `test_bundle_integrity.py`; split `proxy/tests/test_main.py` into `test_http_and_static.py`, `test_ws_sessions.py`, `test_iap_middleware.py`, and `test_maps_endpoint.py` with shared fixtures; consolidated E2E helpers across `web/e2e/` and `auth_ui/e2e/`.
- **Test & Docs:** Verified `make check`, `make e2e`, live `./push.sh`, and `11/11` batched LRO goldens; updated `AGENTS.md`, `GEMINI.md`, `cloudbank/README.md`, `VENDORED.md`, architecture/CI guides, and `CHANGELOG.md`.

### Wave 4D: GCIP/IAP Deployment Stack & `auth_ui` Consolidation

- **Why:** Replace the Bash + `jq` Cloud Run deploy script and 3,094-line crash-resume state machine with sequential pure-Python CLIs, unify duplicated GCIP helpers, and consolidate `cloudbank/auth_ui` scripts.
- **Fix:** Replaced `deploy_cloud_run.sh` with `cloudbank/scripts/deploy_cloud_run.py` (zero `jq`, preserving `iam`/`gcip` flags, `0600` env YAML, invoker hygiene, traffic verification, and scoped `updateMask` IAP mutations); replaced `deploy_gcip_iap.py` + deleted `gcip_deploy_state.py` with a five-command sequential driver (`deploy`, `add-users`, `revoke-users`, `teardown`, `release-hosting`); simplified `manage_gcip_users.py`'s domain journal to `added_authorized_domains`; merged 8 `auth_ui` scripts into `scripts/auth_ui_cli.mjs` and replaced the auth controller wrapper with StrictMode-safe `WeakMap` `subscribeCiapAuth`.
- **Test & Docs:** Verified `make check`, `make e2e`, and live Firebase Hosting (`auth_ui_cli.mjs`) + Cloud Run (`deploy_cloud_run.py --iap-auth-mode gcip`) deployments; updated `SECURITY.md`, `README.md`, `AGENTS.md`, `cloudbank/` READMEs, `VENDORED.md`, `docs/`, and `CHANGELOG.md`.

### Wave 4C: Proxy Sanitizer, Frozen Config & Frontend Session/Map Simplification

- **Why:** Eliminate cross-`GoAway` SHA-256 replay state, per-request env parsing, duplicate validators/sanitizers, 68-merchant prose highlighting, dead UI plumbing, and the offline SVG GIS / TypeScript `BigInt` polyline decoder while keeping all Direct IAP and location-privacy invariants intact.
- **Fix:** Replaced `StreamingTextSanitizer` with bounded per-turn `TurnTextSanitizer`, froze startup config in `ProxySettings.from_env()`, extracted pure-stdlib `proxy/gcip_validators.py`, and replaced startup `jsonschema` checks on static container fixtures with lightweight structural loaders (keeping Draft-7 validation in CI); deleted `streamSanitizer.ts`, simplified `messageFormatting.ts`, `ConciergeMessage.tsx`, and `useHoldToTalk.ts` (pointer press-and-hold + focused keyboard toggle), consolidated browser geolocation into a discriminated `LocationConsent` union, removed zero-caller view setters, and replaced the offline SVG GIS map fallback with an accessible coordinate-free stop summary card.
- **Test & Docs:** Verified `make check`, offline preflights, and `make e2e`; updated `SECURITY.md`, `README.md`, `AGENTS.md`, `cloudbank/` READMEs, `docs/`, and `CHANGELOG.md`.

### Wave 4B: CXAS Rewards, Everyday Banking & Shared Sync Simplification

- **Why:** Replace hand-rolled geo/hours parsers, a 692-line DFS itinerary planner, duplicated CXAS-side RDP polyline compaction, a 25-key flat `rewards_state`, an 8-group `controller_common.py` DSL, and a hand-rolled YAML writer with concise, readable equivalents.
- **Fix:** Replaced character-loop hours/citation parsing with regex helpers and simplified UK venue corroboration (`hours_and_verification.py`), moved RDP compaction exclusively to `cloudbank/proxy` (`polyline_utils.py`), replaced the DFS planner with a slot-ordered greedy planner (`itinerary_planner.py`), collapsed `rewards_state` to 8 cohesive keys, unified unavailable-area handling and retired orphaned retry/upsell latches, flattened `_route_everyday_entry`, and simplified `sync_shared.py` to strip `controller_common.py` headers and emit golden YAML via `yaml.safe_dump`.
- **Test & Docs:** Verified `make check`, `make e2e`, and live `11/11` goldens; updated `AGENTS.md`, `cloudbank/README.md`, `VENDORED.md`, `docs/architecture/`, `docs/tools/`, `docs/guides/`, and `CHANGELOG.md`.

### Wave 4A: Legacy Path Removal & High-ROI Simplification

- **Why:** Remove dead compatibility adapters, redundant client/proxy validation mirrors, retired protocol version-negotiation gates, duplicate Composite v2 audit scripts, and tombstone tests under the latest-version-only operating model.
- **Fix:** Removed `_LEGACY_CATEGORY_MAP` and omitted-`query_type` additive fallbacks, tightened `global_instruction.txt` (`1,498` -> `795` words) and `rewards_agent/instruction.txt`, replaced HTML meta-CSP scraping in `static_spa.py` with static `PRODUCTION_CSP`, removed `clientVersion` / `ServerUiState.tier` / legacy `AgentProvider` facades, simplified `uiViewStateParser.ts` (`691` -> `~175` lines), retired `audit_agent.py` (moving `CV212`/`CV216` into `test_bundle_integrity.py`), folded `npm audit` into the `web` CI job, and removed unread config keys from `gecx-config.example.json`.
- **Test & Docs:** Verified `make check` and `make e2e`; updated `SECURITY.md`, `README.md`, `AGENTS.md`, `GEMINI.md`, `cloudbank/` READMEs, `VENDORED.md`, `docs/`, and `CHANGELOG.md`.

### Wave 3: Proxy & Web Modularization, Real-Tool E2E & Protocol Cleanup

- **Why:** Split monolithic proxy and web files into single-responsibility modules, remove duplicate TypeScript itinerary planning, and wire the Playwright E2E harness directly to real compiled `assist_rewards` and `google_maps` fake code.
- **Fix:** Split `cloudbank/proxy/src/proxy/main.py` into `config.py`, `sessions.py`, `middleware.py`, `static_spa.py`, and thin `main.py`; split `protocol.ts`, `sessionMachine.ts`, `AgentProvider.tsx`, and `ConciergePanel.tsx`, grouped `BankingViewStateProvider.tsx` into per-page slices, and removed the ~1,000-line TypeScript itinerary planner; replaced the miniature Rewards mock in `web/e2e/fake_bidi_server.py` with compiled `assist_rewards` + `google_maps` fake execution.
- **Test & Docs:** Verified `make check` and `make e2e`; updated `SECURITY.md`, `AGENTS.md`, `cloudbank/` READMEs, `docs/`, and `CHANGELOG.md`.

## [Unreleased] - 2026-12-22

### Wave 2: CXAS Modularization, Prompt & Callback Simplification, and Eval Overhaul

- **Why:** Eliminate monolithic controller duplication, remove ~420 lines of golden auto-generation from `sync_shared.py`, align callbacks and `app.json` with verified platform features, and strengthen offline/live evaluation coverage.
- **Fix:** Split `assist_rewards` into eight modules under `cloudbank/cxas_shared/rewards/`, moved `polyline_utils.py` into `cloudbank/proxy`, switched `assist_rewards` to emit concise British English prose directly with static `rewards_{sample_demo,pilot}_examples.txt`, detached `search_help` with 19 UK `preferredDomains`, renamed and simplified callbacks to `before_model_guard` and `after_model_guard`, added native `errorHandlingSettings` and `evaluationSettings` in `app.json`, hand-authored `rewards_journeys.yaml`, and added client-side-only `run_simulations.py` with `sample_demo_only` filtering.
- **Test & Docs:** Added `test_run_simulations.py`, decomposed rewards controller tests, verified `make check` and `make e2e`; updated all root, architecture, tool, and guide docs.

### Wave 1: Release & Evaluation Safety, Streaming Sanitization, Financial Parity & Guardrails

- **Why:** Remediate verified P1/P2 correctness, operational safety, and privacy issues surfaced during the 360-degree repository review.
- **Fix:** Hardened `push.sh`, `manage_app.py`, and `run_golden_evals.py` (explicit `--version-name`, active-run blocking, offline `preflight`, scoped golden sync, explicit `cleanup-runs`); added stateful cross-chunk streaming text sanitization in `proxy/relay.py`; added explicit `redirect_confirmed` opt-in for savings pivots, fixed marginal year-one mortgage overpayment ERC math across Python and TypeScript, and sanitized MCP error logs; replaced the fictional helpline in `fca_vulnerability_guardrail` with Samaritans (`116 123`) and bank support signposting; hardened `auth_ui` password reset and StrictMode lifecycle handling.
- **Test & Docs:** Added `test_run_golden_evals.py` and expanded parity, controller, proxy, web, and `auth_ui` suites; verified `make check` and `make e2e` and updated all docs.

### Identity Platform External Identities + Cloud Run Direct IAP, Composite v2 Voice Naturalness & Local Rewards

- **Identity Platform Direct IAP (`gcip` mode):** Added mutual fail-closed `PROXY_IAP_AUTH_MODE` (`iam` vs. `gcip`) in `cloudbank/proxy`, authenticated `/api/auth/ping` + real IAP sign-out links in `cloudbank/web`, standalone Firebase Hosting sign-in UI `cloudbank/auth_ui/`, and GCIP lifecycle CLIs (`manage_gcip_users.py`, `deploy_gcip_iap.py`).
- **Composite v2 Voice Naturalness & Modality Split:** Migrated `app.json` to `en-GB-Ces-Podcaster-George` (`instruction: ""`), added content-aware `<prosody rate>` pacing (`105%` / `90%` / `100%`), `Scope:`-guarded spoken normalization, `{@startModalityVOICE}` / `{@startModalityTEXT}` examples, and deterministic post-tool farewell short-circuiting in `before_model_guard`.
- **Local Rewards & Walking High Street Itineraries (Google Maps MCP):** Added the 5th specialist `rewards_agent` + `assist_rewards` backed by detached `google_maps` MCP (`search_places`, `compute_routes`, `lookup_weather`), expanded `rewards_merchants.json` to 68 UK independent venues across Manchester, Leeds, Bristol, and London (7 categories, 5 disjoint reward variants, ONSPD postcode centroids), added 4-stage conversational discovery, today-default day-part walking itineraries (`add_itinerary_stop`, 2.6 km walkable cap, Hop 2b closure bridging), opt-in 3-decimal browser geolocation with `grantId` correlation, stateless `POST /api/maps/static-url`, and the 6th `Rewards` workbench tab.
- **Dependency Maintenance:** Kept GitHub Actions SHA-pinned, locked Python (`uv.lock` `revision = 3`) and npm dependencies clean under `pip-audit` and `npm audit --audit-level=high`, and passed distinct `--mode` flags for concurrent Vite 8.4+ E2E preview servers.

## [Unreleased] - 2026-11-23

### Single-Origin Cloud Run Direct IAP, `TaskGroup` Isolation & WCAG 2.5.3 Fixes

- **Fix:** Added single-origin Cloud Run Direct IAP support (`cloudbank/Dockerfile`, `.dockerignore`, `.gcloudignore`, `proxy/iap.py` `ES256` JWT verification, `(persona, iap_sub)` session binding, static HTTP CSP), isolated `Relay._run_pumps` `asyncio.TaskGroup` inside a child task for CPython `<= 3.12` cancellation safety, aligned baseline `assist_savings(query_type="projection")` replies to include current pot balance, pinned CI Python to `3.12`, and resolved WCAG 2.5.3 toggle accessible-name mismatches.

## [1.0.0] - 2026-11-11

### Public Repository Hygiene, Server-Owned Snapshots, React 19 & WCAG 2.1 AA Compliance

- **Fix:** Untracked `cloudbank/gecx-config.json` in favor of `gecx-config.example.json` + env vars; added root `Makefile`, `LICENSE`, `SECURITY.md`, `VENDORED.md`, and SHA-pinned GitHub Actions CI + Dependabot; moved personas to server-owned `cloudbank/shared/personas/*.json` with `ws_protocol.schema.json`, loopback/Host/Origin/PCM-cap proxy hardening, exact official help-host allowlisting (`official_help_hosts.json`), and fail-closed callbacks (`failOpen: false` on `fca_vulnerability_guardrail`); upgraded `cloudbank/web` to React 19 + Tailwind CSS v4 with bundled `AudioWorklet` resampling, `BigInt` financial parity, `ptt`/`continuous` floor control, mobile/400%-zoom/screen-reader accessibility, and Playwright + `@axe-core/playwright` E2E verification.

## [0.2.0] - 2026-11-10

### Multi-Product Tool-First Topology, Integer Financial Parity & Split-Screen Workbench

- **Fix:** Established the multi-product hub-and-spoke CXAS topology (`root_agent`, `everyday_banking_agent`, `savings_agent`, `mortgage_agent`) with deterministic integer-pence and basis-point controllers (`parity_vectors.json`), silent callback-driven transfers, monotonic `ui_view_state` synchronisation over `BidiRunSession`, cross-rate `AudioWorklet` capture, pure `sessionMachine.ts` reducer, and the Split-Screen banking and concierge workbench.
