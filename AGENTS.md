# Workspace Guide

Cloudbank is a multi-product retail banking reference application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience, or GCX; `CXAS`). It pairs a 5-agent, tool-first `gemini-composite-v2` application with a hardened FastAPI `BidiRunSession` bridge proxy and a React 19 + Tailwind CSS v4 6-tab Split-Screen banking workbench.

## Repository Layout

- `Makefile`, `LICENSE`, `SECURITY.md`, `README.md`, `CHANGELOG.md`, `GEMINI.md`
- `cloudbank/cxas_app/Cloudbank/`: 5-agent CXAS bundle, guardrails, detached `search_help` and `google_maps` MCP toolset, synced callbacks, and Python controllers.
- `cloudbank/cxas_shared/`: Canonical sources synced into `cxas_app/` via `cloudbank/scripts/sync_shared.py` (`callbacks/`, `rewards/`, `controller_common.py`, `prompts/`).
- `cloudbank/shared/`: Server-owned `personas/*.json` (synthetic display copies also bundled into `web/`), `rewards_merchants.json`, JSON Schemas, `parity_vectors.json`, `official_help_hosts.json`, and `composite_v2_tags.json`.
- `cloudbank/evals/`: Hand-authored NAIVE goldens (`goldens/`) and `SimulationEvals` (`simulations/`), both hydrating personas at runtime from `shared/personas/*.json`.
- `cloudbank/proxy/`: FastAPI `BidiRunSession` WebSocket proxy, Static Maps URL builder, `polyline_utils.py`, and static SPA host.
- `cloudbank/web/` & `cloudbank/auth_ui/`: React 19 workbench and standalone Firebase Hosting IAP External Identities sign-in UI.
- `cloudbank/scripts/` & `cloudbank/tests/`: Lifecycle, sync, hygiene (`check_hygiene.py`), eval, and Cloud Run/GCIP CLIs plus offline pytest suite (`VENDORED.md` lists provenance).
- `docs/`: Architecture guides (`docs/architecture/`), per-tool specs (`docs/tools/`), and operator/QA runbooks (`docs/guides/`).

## Setup and Verification Gates

Requires Python `3.11+`, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js `22.13+`. Both Python workspaces pin `[[tool.uv.index]]` to `https://pypi.org/simple`. Run all `make` targets from the repository root:

```bash
make install          # Sync locked Python (cloudbank, proxy) and npm (web, auth_ui) envs
make check            # Run cxas lint, sync_shared --check, Ruff, Pyright, pytest, Vitest, tsc, ESLint, builds, and hygiene
make e2e              # Run Playwright + axe-core WCAG 2.1 AA suites (web + auth_ui)
make audit            # Run locked pip-audit and npm audit --audit-level=high
```

Always run `cxas lint` from `cloudbank/` **without** `--app-dir` so evaluation rules `E001`–`E011` execute. Never commit real cloud identifiers; copy `cloudbank/gecx-config.example.json` to gitignored `cloudbank/gecx-config.json` or set `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`.

## Non-Negotiable Architecture Invariants

1. **Tool-first 5-agent hub-and-spoke topology (`cloudbank/README.md`, `docs/architecture/tool_first_architecture_guide.md`):**
   - `root_agent` is the sole parent (`S007` acyclic tree); sub-agents declare `"childAgents": []`, omit `modelSettings` (inheriting `gemini-composite-v2` and voice config from `app.json`), and keep `search_help` and `google_maps` detached behind Python controllers.
   - Stage specialist handoffs exclusively via `context.state["target_agent"]` (validated against the 5 known agents in `before_model_guard` via `Part.from_agent_transfer`). Never use `{@AGENT: ...}`, expose `transfer_to_agent`/`end_session`/`search_help` to the model, or write `"transfer"`, `"transferring"`, `"connecting"`, or `"handoff"` in `instruction.txt` or `agent_action`.
   - Every Python controller returns strictly a single-key `{"agent_action": "..."}` dictionary, handles `NAVIGATE_HOME` / `NAVIGATE_PROFILE` / `CAPABILITIES` locally, bounds cross-spoke pivots with `pass_count`, clears `handoff_context` on `REWARDS` pivots or Home/Profile navigation, and applies the non-terminating two-strike `unclear_count` ladder.
2. **Deterministic sync (`cloudbank/scripts/sync_shared.py`):**
   - Edit callbacks only in `cloudbank/cxas_shared/callbacks/`, rewards modules in `cloudbank/cxas_shared/rewards/`, shared controller helpers in `cloudbank/cxas_shared/controller_common.py`, static rewards examples in `cloudbank/cxas_shared/prompts/`, and shared allowlists/catalogues in `cloudbank/shared/`, then run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)`.
   - `run_golden_evals.py` hydrates `first_name` and `customer_snapshot` from `shared/personas/*.json` during `preflight` (local compilation) and `sync` (embedding current personas into uploaded server-side goldens); re-run `run_golden_evals.py sync` (or `./push.sh`) after editing personas so `run` executes updated snapshots, whereas client-side `run_simulations.py` hydrates local personas directly on `preflight` and `run`. Checked-in eval YAMLs omit inline persona snapshots.
3. **Authoritative server-side snapshots and exact integer maths (`docs/architecture/tool_first_architecture_guide.md`):**
   - Store money strictly as integer `*_pence` and rates as integer `*_bps` using exact `half_up(n, d)` (`BigInt` in TypeScript) and integer bisection, verified against `cloudbank/shared/parity_vectors.json` in `pytest` and `vitest`.
   - Declare `OBJECT` variables in `app.json` as `{"type": "OBJECT", "required": []}` (`V001`), never interpolate `{customer_snapshot}` or `{ui_view_state}` in prompts, and coerce `protobuf.Struct` floats back to Python `int` once at entry in the three financial controllers (`assist_everyday_banking`, `assist_savings`, `assist_mortgages`).
4. **Monotonic UI sync and proxy security (`docs/architecture/bidi_ui_sync_and_session_runtime.md`, `SECURITY.md`, `cloudbank/proxy/README.md`):**
   - Emit `ui_view_state` monotonically via `before_model_guard` (`partial=True` `Part.from_json`) with `relay.py` `diagnosticInfo` fallback, deduplicated by `(sessionId, seq)`.
   - Run `cloudbank/proxy` locally on `127.0.0.1:8765` (`python -m proxy`); never bind local `ADC` mode to `0.0.0.0`. Hosted deployments run single-origin behind Cloud Run Direct IAP (`iam` or `gcip` mode, mutually fail-closed) with `ES256` JWT verification on non-`/health` HTTP requests and `/ws/agent` upgrades, exact `Host`/`Origin` allowlists, static server-owned CSP, and 3-decimal coordinate quantization.

## Deploying and Syncing Evaluations

Deploy the CXAS bundle exclusively via `./cloudbank/push.sh` (which runs sync/lint/preflight/pytest, enforces interactive confirmation or `--yes` on `prod`, checks tool declarations with zero orphans, and syncs managed NAIVE goldens via `run_golden_evals.py sync`; never run `cxas push-eval`, which mis-orders multi-agent transfer steps):

```bash
# Interactive deploy to prod (pass --yes only in non-interactive automation after verifying the target)
(cd cloudbank && ./push.sh)
```

When adding or removing tools or agents, declare exposed tools in `agents/<agent>/<agent>.json`, set non-empty `description` in `tools/<tool>/<tool>.json` (`T012`), reference `{@TOOL: <tool>}` in `instruction.txt` (`I012`), and keep `sync_shared.py --check` green.

For full operator runbooks, see:
- Local dev, eval commands, and CI: [docs/guides/developer_workflow_and_cicd_guide.md](docs/guides/developer_workflow_and_cicd_guide.md)
- Cloud Run Direct IAP (`iam` and `gcip` modes): [docs/guides/cloud_run_iap_deployment_guide.md](docs/guides/cloud_run_iap_deployment_guide.md)
- Platform references: [CX Agent Studio instructions](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/instruction) and [callbacks](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/callback)
