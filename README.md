# Cloudbank: Multi-Product Retail Banking Reference on CX Agent Studio

Cloudbank is a voice-and-chat multi-product retail banking reference application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience (GCX)). It pairs a 5-agent, tool-first `gemini-composite-v2` application (`CXAS`) with a hardened FastAPI `BidiRunSession` WebSocket proxy (supporting both localhost workstation development and single-origin Cloud Run Direct IAP deployment) and a React 19 + Tailwind CSS v4 6-tab Split-Screen banking and concierge workbench featuring native Google Maps MCP local rewards and weekend high street itineraries. Cloudbank is a fictional bank; all four customer personas, sort codes, accounts, transactions, and sample demo local offers are synthetic.

```text
Customer (Voice / Text)
  -> Root Concierge (greet, home/profile navigation, silent intent classification)
       |-> Everyday Banking Specialist (balances, 3-month spending, anomaly check, cancel help)
       |-> Savings Specialist (AER summary, monthly compound goal projections)
       |-> Mortgage Specialist (10% ERC-free overpayments, fixed-rate renewals, renter readiness)
       `-> Local Rewards Specialist (nearby independent local offers & weekend high street itineraries via Google Maps MCP)
```

## Start Here

- New to CX Agent Studio (GECX)? Read [GECX for Beginners](docs/guides/gecx_for_beginners.md) for a 5-minute mental model with zero unexplained jargon.
- Want to trace a real conversation? Read the [End-to-End Multi-Turn Walkthrough](docs/architecture/end_to_end_walkthrough.md).
- Testing the app as a customer? Follow the [QA Tester Guide](docs/guides/qa_tester_guide.md).

## 2-Minute Local Quickstart (Zero GCP Credentials)

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 22.13+, and `jq` (for `cloudbank/push.sh`). Package installation (`make install`), Playwright browser download, and vulnerability audits (`make audit`) access public PyPI, npmjs, and OSV registries; once installed, every structural lint, Composite v2 readiness audit, shared-bundle sync check, Ruff and Pyright check, Python controller/callback/parity test, proxy security test, React Vitest suite, and Playwright E2E test runs locally without cloud credentials:

```bash
# 1. Install locked Python environments (cloudbank, proxy) and npm packages (web, auth_ui)
make install

# 2. Run all credential-free lint, typecheck, unit/parity test, build, and privacy/lockfile gates
make check

# 3. Optional: run locked Python and npm dependency vulnerability audits (queries OSV / npmjs)
make audit

# 4. Optional: run individual component gates in isolated subshells
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report)
(cd cloudbank && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)
(cd cloudbank/auth_ui && npm test && npm run typecheck && npm run lint && npm run build:ci)
```

To run the live-browser Playwright + `@axe-core/playwright` WCAG 2.1 AA suites for both `cloudbank/web` and `cloudbank/auth_ui` (install Chromium once per package):

```bash
(cd cloudbank/web && npx playwright install --with-deps chromium)
(cd cloudbank/auth_ui && npx playwright install chromium)
make build
make e2e
```

## Running the Live Local Demo

> Prerequisites: If you are connecting to an **already provisioned** Cloudbank CXAS demo, ask the project owner for its GCP project ID, region (`eu`), deployed CXAS app UUID, and ensure your ADC identity can call sessions on that project. If you are setting up a **new environment**, first provision a dedicated empty CXAS app (or inspect active runs and back up an existing target with `cxas pull`, because `./push.sh` imports with `OVERWRITE` and syncs managed golden evaluations), confirm Google Maps Platform billing-region and voice-channel terms plus Maps MCP IAM prerequisites in the [Developer & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md), and push and sync the bundle (`(cd cloudbank && ./push.sh --yes)`) before starting the proxy and UI.

1. Copy the tracked configuration template to your local gitignored config file and fill in your GCP project ID, deployed CXAS app UUID, and Maps MCP service account email (or export `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT` when pushing the bundle):

```bash
cp cloudbank/gecx-config.example.json cloudbank/gecx-config.json
gcloud auth application-default login
```

2. Start both local processes in separate terminals:

```bash
# Terminal 1: localhost BidiRunSession WebSocket proxy on 127.0.0.1:8765 (never bind to 0.0.0.0)
(cd cloudbank/proxy && uv run --locked python -m proxy)

# Terminal 2: Split-Screen Cloudbank app and Cloudbank Concierge workbench
(cd cloudbank/web && npm run dev)
```

> Note: For auto-reload while editing proxy code, run `(cd cloudbank/proxy && uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576)`. Vite's dev server on `:5173` proxies `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `ws://127.0.0.1:8765` / `http://127.0.0.1:8765` by default (override Vite's server-side upstream target with `VITE_PROXY_TARGET`). In Google Cloud Shell or GitHub Codespaces, keep **both** port `8765` and port `5173` **Private** (authenticated to your account), because Vite forwards requests to `127.0.0.1:8765` over loopback.

Open `http://localhost:5173/` in Chrome. Use the top bar to switch across the four customer profiles (`Chloe · Homeowner`, `David · Remortgager`, `Tom · First-Time Buyer`, `Sarah · Pre-Retirement`). Hold **Hold to talk** (or hold **Spacebar**, which can be toggled off in the Concierge header), click or press **Enter** on the voice pill to toggle speech capture (`aria-pressed`), or type directly into the **Cloudbank Concierge** panel (`?ptt=0` enables continuous listening mode with a live Mute/Stop control).

### Deploying a Shared Demo on Cloud Run Behind Direct IAP

To host the compiled React workbench and `cloudbank/proxy` from a single HTTPS origin on Google Cloud Run behind [Direct Identity-Aware Proxy (IAP)](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run) with cryptographic `ES256` `x-goog-iap-jwt-assertion` verification, use [`cloudbank/scripts/deploy_cloud_run.sh`](cloudbank/scripts/deploy_cloud_run.sh). Two mutually isolated authentication modes are supported:

- **Google Cloud IAM mode (`--iap-auth-mode iam`, default):** Authorizes users via Cloud IAM `roles/iap.httpsResourceAccessor`.
- **Identity Platform External Identities mode (`--iap-auth-mode gcip`):** Uses [IAP External Identities](https://docs.cloud.google.com/iap/docs/external-identities) with a dedicated [Identity Platform multi-tenant](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy) pool (`cloudbank/scripts/manage_gcip_users.py`), the standalone Firebase Hosting sign-in app in [`cloudbank/auth_ui/`](cloudbank/auth_ui/README.md), and the resumable end-to-end orchestrator [`cloudbank/scripts/deploy_gcip_iap.py`](cloudbank/scripts/deploy_gcip_iap.py) (`deploy`, `add-users`, `teardown`) so invited external reviewers can sign in with Email/Password or Google Sign-In without external Cloud IAM bindings. Keep provider selection aligned across Hosting and Cloud Run; when calling `deploy_cloud_run.sh` directly, supply the complete desired allowlist, denylist, and provider policy on every redeploy (whereas `deploy_gcip_iap.py` unions saved and newly supplied allowlist files, so revoke orchestrator-managed reviewers via a complete `--iap-denied-emails-file`).

See the [Developer & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md) for required Google Cloud APIs, preflight backups, and the complete IAM and Identity Platform cutover, revocation, and rollback workflows:

```bash
# Default IAM mode (see the Developer & CI/CD Guide for the full GCIP workflow)
./cloudbank/scripts/deploy_cloud_run.sh \
  --service-account cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com \
  --iap-domains example.com \
  --iap-members user:alice@example.com \
  --yes
```

## The 3 Agent Building Blocks

| Building Block | Location | Role |
| :--- | :--- | :--- |
| Sub-Agents (`instruction.txt`) | `cloudbank/cxas_app/Cloudbank/agents/*/` | Concise persona, safety rules, and slot-extraction guidance; delegates all math, routing, and state to Python. |
| Python Controllers (`python_code.py`) | `cloudbank/cxas_app/Cloudbank/tools/*/python_function/` | Deterministic integer-pence and basis-point calculators, state owners, `ui_view_state` emitters, and silent route stagers. |
| Model Callbacks (`python_code.py`) | `cloudbank/cxas_shared/callbacks/` (synced to `agents/*/`) | Fail-closed hooks (`before_model_guard` and `after_model_guard`) that hide internal tools, execute validated `Part.from_agent_transfer` handoffs, stream Tier 1 `ui_view_state` JSON parts, strip `[Diagnosis context: ...]` notes and `<untrusted_web_snippet>` blocks, and close sessions cleanly. |

## Repository Map

```text
Makefile                            # Unified install, lint, test, build, e2e, audit, hygiene, and check gates
LICENSE                             # Apache License 2.0
SECURITY.md                         # Localhost ADC, Cloud Run Direct IAP (IAM/GCIP), auth_ui, and snapshot boundaries
cloudbank/                          # Cloudbank application workspace
├── auth_ui/                        # Standalone IAP External Identities sign-in app for isolated Firebase Hosting
├── cxas_app/Cloudbank/             # 5-agent CXAS bundle, guardrails, Google Maps MCP toolset, synced callbacks, Python tools
├── cxas_shared/                    # Canonical callbacks (before_model_guard, after_model_guard), rewards/ modules, controller_common.py, prompts/
├── evals/                          # Hand-authored NAIVE golden YAML suites (including rewards_journeys) and SimulationEvals
├── proxy/                          # Hardened FastAPI BidiRunSession WebSocket, Maps Static URL builder, polyline_utils.py, and static SPA proxy
├── scripts/                        # Lifecycle (manage_app.py, manage_gcip_users.py), GCIP/IAP deploy orchestrator, sync, audit, goldens, simulations
├── shared/                         # Server-owned personas/*.json, rewards_merchants.json, JSON Schemas, parity_vectors, allowlists
├── tests/                          # Offline pytest suite (bundle AST, controllers, rewards/swap, callbacks, parity, pipelines)
├── web/                            # React 19 + Tailwind v4 6-tab banking & Rewards app, Concierge UI, and Playwright E2E
├── Dockerfile                      # Single-origin multi-stage container for Cloud Run Direct IAP
├── cxaslint.yaml                   # Zero-warning CXAS structural and evaluation lint configuration
├── gecx-config.example.json        # Committed configuration template (local gecx-config.json is gitignored)
└── push.sh                         # Gates + confirmed OVERWRITE import + tool check + golden sync
docs/                               # Architecture guides, per-tool symbol specs, and role runbooks
```

## Documentation by Role

- All Readers: [Documentation Hub & Domain Glossary](docs/README.md) · [Security Policy](SECURITY.md) · [Release Changelog](CHANGELOG.md) · [License](LICENSE)
- Beginners & Stakeholders: [GECX for Beginners](docs/guides/gecx_for_beginners.md) · [Retail Banking Flows](docs/architecture/banking_flows.md)
- Software Engineers: [Cloudbank Engineering Blueprint](cloudbank/README.md) · [Tool-First Architecture](docs/architecture/tool_first_architecture_guide.md) · [Bidi UI Sync & Session Runtime](docs/architecture/bidi_ui_sync_and_session_runtime.md) · [Python Controller Specs](docs/tools/README.md) · [Developer & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md)
- QA Testers: [External QA Tester Script](docs/guides/qa_tester_guide.md)

## License and Data Attribution

Copyright 2026 Google LLC. Licensed under the [Apache License, Version 2.0](LICENSE).

Venue coordinates in `cloudbank/shared/rewards_merchants.json` (68 UK independent venues across Manchester, Leeds, Bristol, and London covering 7 categories and 5 reward variants) are approximate UK postcode centroids derived from the public ONS Postcode Directory (ONSPD August 2026, accessed via Postcodes.io) under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), rather than exact storefront geocodes or third-party map data:

- Contains OS data © Crown copyright and database right 2026
- Contains Royal Mail data © Royal Mail copyright and database right 2026
- Contains National Statistics data © Crown copyright and database right 2026
