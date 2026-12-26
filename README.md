# Cloudbank: Multi-Product Retail Banking Reference on CX Agent Studio

Cloudbank is a fictional UK retail banking reference application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio), part of Gemini for customer experience (GCX). It demonstrates how a conversational voice and chat concierge can sit side by side with a live retail banking web application, guiding customers through everyday spending, savings goals, mortgages, and local high street rewards while keeping the screen in step with the conversation.

All four customer personas, sort codes, accounts, transactions, and sample local offers in this repository are synthetic demonstration data.

## How Everything Fits Together

If you are opening this repository for the first time, it helps to picture Cloudbank as four cooperating layers rather than a single monolithic app. Each layer owns one clear responsibility, which keeps financial numbers exact, prevents browser code from touching cloud credentials, and lets the user interface update the moment an answer is ready.

```mermaid
flowchart TD
    Customer(["Customer in Browser"]) -->|"Voice or chat"| Web["Banking Web App (cloudbank/web)"]
    Web -->|"WebSocket & API calls"| Proxy["Bridge Proxy Server (cloudbank/proxy)"]
    Proxy -->|"Authenticated Bidi stream"| CXAS["CX Agent Studio (cloudbank/cxas_app)"]
    CXAS -->|"Detached web lookup"| Search["Google Search (Official Help Hosts)"]
    CXAS -->|"Detached MCP calls"| Maps["Google Maps (Places, Routes, Weather)"]
    Proxy -->|"Optionally signed map URL"| Web
    Web -->|"Direct map image load (optional)"| StaticMaps["Google Static Maps"]
    AuthUI["Hosted Sign-In App (cloudbank/auth_ui)"] -.->|"External reviewer login (optional)"| Proxy
```

Here is what each piece does and why it exists:

1. **Banking Web App (`cloudbank/web`)**: A six-tab React banking interface paired with the **Cloudbank Concierge** conversation panel. As you talk or type on the right, the left-hand banking screen switches automatically to the matching tab, highlights the exact transaction or offer under discussion, and keeps its calculators aligned to the penny with what the concierge says.
2. **Bridge Proxy Server (`cloudbank/proxy`)**: A FastAPI server that sits between the browser and Google Cloud. Browsers should never hold Google Cloud credentials or supply their own account balances, so the proxy authenticates upstream sessions, loads the customer's financial snapshot on the server, cleans up internal voice tags before streaming text to the screen, and serves the compiled web app on hosted deployments.
3. **CX Agent Studio Application (`cloudbank/cxas_app`)**: Five focused conversational agents paired with deterministic Python controllers and shared safety callbacks. The AI voice model focuses on listening naturally, extracting what the customer asked for, and speaking warmly. Python controllers compute every figure, apply business rules, embed required disclosures, update the screen, and stage silent specialist handoffs, while the agents are instructed to speak only those verified results without guessing maths or adding transfer chatter.
4. **Live Integrations and Optional Sign-In UI**: Subscription cancellation guidance uses Google Search wrapped behind a strict allowlist of official UK vendor help sites, and local rewards itineraries use Google Maps through a detached Model Context Protocol (MCP) toolset so the controller verifies opening hours, walking paths, and attribution links before anything reaches the customer. When hosting a shared demo for external reviewers who cannot be added to Cloud IAM, the standalone sign-in app (`cloudbank/auth_ui`) runs on a separate Firebase Hosting site outside the protected Cloud Run perimeter.

Inside CX Agent Studio, conversations enter through a front concierge that silently brings in the right specialist without putting the customer on hold:

```mermaid
flowchart TD
    Caller(["Customer (Voice or Chat)"]) -->|"Starts conversation"| Root["Front Concierge (root_agent)"]
    Root -->|"Balances, spending, anomalies"| Everyday["Everyday Banking Specialist"]
    Root -->|"Pots, AER, goal timelines"| Savings["Savings Specialist"]
    Root -->|"Overpayments, renewals, renting"| Mortgage["Mortgage Specialist"]
    Root -->|"Nearby offers & walking routes"| Rewards["Local Rewards Specialist"]
```

## Start Here

Choose the path that matches what you want to do first:

- **New to CX Agent Studio?** Start with [CX Agent Studio for Beginners](docs/guides/gecx_for_beginners.md) for a five-minute mental model using everyday analogies and no unexplained jargon.
- **Want to trace a real conversation?** Read the [End-to-End Multi-Turn Walkthroughs](docs/architecture/end_to_end_walkthrough.md) to watch how speech, Python controllers, session state, and the screen move together turn by turn.
- **Want to understand the engineering trade-offs?** Read the [Tool-First Architecture Guide](docs/architecture/tool_first_architecture_guide.md) and the [Cloudbank Engineering Blueprint](cloudbank/README.md).
- **Testing the application as a customer?** Follow the business-language scenarios in the [QA Tester Guide](docs/guides/qa_tester_guide.md).

## Two-Minute Local Verification (No Cloud Credentials Needed)

You do not need a Google Cloud project or API keys to inspect, lint, build, and test the entire codebase locally. You only need Python `3.11+`, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js `22.13+`.

Installing packages, downloading Playwright's Chromium binary, and running vulnerability audits connect to public PyPI, npmjs, and advisory registries. Once installed, every structural check, Python controller test, proxy security test, React unit test, financial parity check, and end-to-end browser test runs completely offline.

```bash
# 1. Install locked Python environments (cloudbank, proxy) and npm packages (web, auth_ui)
make install

# 2. Run all credential-free lint, typecheck, unit, parity, build, and hygiene checks
make check

# 3. Optional: check locked Python and npm dependencies for known vulnerabilities
make audit
```

If you prefer to verify one component at a time, each layer can be checked in its own isolated subshell:

```bash
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)
(cd cloudbank/auth_ui && npm test && npm run typecheck && npm run lint && npm run build:ci)
```

To run the live-browser Playwright and WCAG 2.1 AA accessibility suites across both the banking workbench and the sign-in app, install Chromium once per web package and run `make e2e`:

```bash
(cd cloudbank/web && npx playwright install --with-deps chromium)
(cd cloudbank/auth_ui && npx playwright install chromium)
make e2e
```

## Running the Live Demo Locally

To talk to a live CX Agent Studio deployment from your workstation, you authenticate locally with Google Cloud, point Cloudbank at your target app, and then start the local proxy and web app.

1. **Authenticate and configure your target app:** Copy the committed placeholder template to your local gitignored `cloudbank/gecx-config.json` file (or export `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, and `CLOUDBANK_APP_ID`), then sign in with Google Cloud Application Default Credentials (ADC). These two steps serve different purposes: `gecx-config.json` (or `CLOUDBANK_*`) holds only non-secret target identifiers (project ID, region, and app UUID) so real cloud identifiers stay out of Git, while `gcloud auth application-default login` provides the credentials that `cloudbank/proxy` uses to open live upstream sessions.

```bash
cp cloudbank/gecx-config.example.json cloudbank/gecx-config.json
gcloud auth application-default login
```

- **Connecting to an already provisioned demo:** Fill in `gcp_project_id`, `location` (`eu`), and `deployed_app_id`, confirm your Google Cloud identity can call CX Agent Studio sessions on that project, and skip straight to Step 2. You do not need `maps_mcp_service_account` just to run the local proxy and web app against an existing deployment.
- **Setting up a new environment:** Provision a dedicated empty CX Agent Studio app first, confirm the Google Maps Platform terms and Maps MCP service account prerequisites in the [Developer Workflow & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md), set `gcp_project_id`, `location` (`eu`), `deployed_app_id`, and `maps_mcp_service_account` to your new app's values in `cloudbank/gecx-config.json` (or via `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`), and run the interactive deployment script so you can review the target summary and confirm before writing:

```bash
(cd cloudbank && ./push.sh)
```

> [!IMPORTANT]
> **Reusing an existing CX Agent Studio app:** `./push.sh` imports with full `OVERWRITE` semantics and clears **all** remote evaluations on the target app (including custom evaluations outside this repository) before syncing Cloudbank's managed golden evaluations. A `cxas pull` backup alone does not preserve custom evaluations. Before overwriting any non-empty app, follow the active-run check, verified `cxas pull` backup, and `cxas export` instructions in the [Developer Workflow & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md).

2. **Start the local bridge proxy and web app in two separate terminals:**

```bash
# Terminal 1: local WebSocket bridge on 127.0.0.1:8765 (loopback only)
(cd cloudbank/proxy && uv run --locked python -m proxy)

# Terminal 2: Split-Screen banking app and Cloudbank Concierge workbench
(cd cloudbank/web && npm run dev)
```

If you are editing proxy code and want automatic reloads, start Uvicorn directly on loopback with the same frame size limit:

```bash
(cd cloudbank/proxy && uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576)
```

Vite's development server listens on port `5173` and forwards `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `127.0.0.1:8765` over loopback (you can override Vite's server-side upstream target with `VITE_PROXY_TARGET`). If you run Cloudbank inside Google Cloud Shell or GitHub Codespaces, keep **both** port `8765` and port `5173` set to **Private** so no one else can reach your local loopback bridge.

Open `http://localhost:5173/` in Chrome. Use the top bar to switch across the four synthetic customer profiles (`Chloe · Homeowner`, `David · Remortgager`, `Tom · First-Time Buyer`, and `Sarah · Pre-Retirement`). Press and hold **Hold to talk** while speaking, focus the voice pill and press **Enter** or **Space** to toggle microphone capture, or type directly into the **Cloudbank Concierge** panel. Whenever the concierge is speaking a lengthy reply, a **Stop** button appears beside **Speaking** in the header to silence the turn immediately: in default Push-to-Talk mode the microphone stays off, while in armed continuous listening mode (`?ptt=0`) listening resumes right away (select **Listening** to turn the microphone off). Push-to-Talk is the default because it stops the agent's own voice from playing back through room speakers into the microphone; appending `?ptt=0` switches to continuous listening mode if you are using headphones.

## Hosting a Shared Demo on Cloud Run

When you want to share Cloudbank over HTTPS with colleagues or external reviewers, `cloudbank/Dockerfile` packages the compiled React web app and the FastAPI proxy into a single container hosted on Google Cloud Run behind [Direct Identity-Aware Proxy (IAP)](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run). Serving both pieces from one HTTPS origin avoids cross-origin cookie and WebSocket headaches and lets the proxy cryptographically verify IAP identity headers on every non-`/health` HTTP request and during the `/ws/agent` WebSocket upgrade handshake.

The deployment script [`cloudbank/scripts/deploy_cloud_run.py`](cloudbank/scripts/deploy_cloud_run.py) supports two strictly separated authentication modes so teams can match their organization's identity policy:

| Mode | When to Use It | How Users Sign In |
| :--- | :--- | :--- |
| **Cloud IAM (`--iap-auth-mode iam`, default)** | All reviewers belong to your organization or can be granted Cloud IAM access directly. | Standard Google account sign-in controlled by Cloud IAM `roles/iap.httpsResourceAccessor`. |
| **Identity Platform External Identities (`--iap-auth-mode gcip`)** | Organization policies block adding external reviewers to Cloud IAM. | Invited reviewers sign in with Email and Password or Google Sign-In on the standalone Firebase Hosting page in [`cloudbank/auth_ui/`](cloudbank/auth_ui/README.md), backed by a dedicated [Identity Platform multi-tenant](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy) pool managed by [`manage_gcip_users.py`](cloudbank/scripts/manage_gcip_users.py) and [`deploy_gcip_iap.py`](cloudbank/scripts/deploy_gcip_iap.py). |

See the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](docs/guides/cloud_run_iap_deployment_guide.md) for required Google Cloud APIs, preflight backups, and the complete setup, revocation, and rollback workflows. Keep provider settings aligned across Firebase Hosting and Cloud Run, and always pass the complete desired allowlist, denylist, and provider list when calling `deploy_cloud_run.py` directly because each redeploy replaces the container's policy environment variables.

```bash
# Example default Cloud IAM deployment (see the operator guide for member-only and GCIP setups)
(cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
  --service-account "cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com" \
  --iap-domains "example.com" \
  --iap-members "user:alice@example.com" \
  --yes)
```

## Inside the Agent: Three Building Blocks

Every CX Agent Studio agent in Cloudbank is built from the same three layers, kept intentionally small and separate so business logic is testable offline in Python:

| Building Block | Where It Lives | What It Owns |
| :--- | :--- | :--- |
| **Sub-Agent Instructions** | `cloudbank/cxas_app/Cloudbank/agents/*/instruction.txt` | Tone, safety reminders, and how to turn natural speech into structured tool inputs. Keeps business maths and routing logic out of prompts. |
| **Python Controllers** | `cloudbank/cxas_app/Cloudbank/tools/*/python_function/` | Exact penny-level financial calculations, local rewards planning, conversation state, live screen updates, and staging silent handoffs to other specialists. |
| **Shared Model Callbacks** | `cloudbank/cxas_shared/callbacks/` (synced across all 5 agents) | Fail-closed hooks before and after each model call that hide internal platform tools, execute silent specialist handoffs, push live screen updates ahead of speech, strip internal helper notes, and close sessions cleanly on farewell. |

## Repository Map

```text
Makefile                            # Unified install, lint, test, build, e2e, audit, and hygiene commands
LICENSE                             # Apache License 2.0
SECURITY.md                         # Plain-English trust boundaries for localhost, Cloud Run IAP, search, and location
cloudbank/                          # Main Cloudbank application workspace
├── auth_ui/                        # Standalone sign-in app hosted on Firebase Hosting for external IAP reviewers
├── cxas_app/Cloudbank/             # 5-agent CX Agent Studio bundle, guardrails, Google Maps MCP toolset, callbacks, tools
├── cxas_shared/                    # Canonical callbacks, modular rewards code, shared controller helpers, and prompt examples
├── evals/                          # Hand-authored NAIVE golden YAML suites and SimulationEvals scenarios
├── proxy/                          # FastAPI BidiRunSession bridge, Static Maps URL builder, and hosted SPA server
├── scripts/                        # Deployment, sync, hygiene, evaluation, and Identity Platform lifecycle CLIs
├── shared/                         # Server-owned personas, rewards catalogue, JSON Schemas, parity vectors, and allowlists
├── tests/                          # Offline pytest suite (bundle integrity, controllers, callbacks, parity, pipelines)
├── web/                            # React 19 + Tailwind v4 6-tab banking workbench, Concierge UI, and Playwright E2E
├── Dockerfile                      # Single-origin multi-stage container for Cloud Run Direct IAP
├── cxaslint.yaml                   # Zero-warning CX Agent Studio structural and evaluation linter config
├── gecx-config.example.json        # Committed placeholder config template (copy to gitignored gecx-config.json)
└── push.sh                         # Safe CXAS deployment wrapper (gates, confirmed overwrite import, golden sync)
docs/                               # Architecture guides, controller specifications, and role-based runbooks
```

## Documentation by Role

- **All Readers**: [Documentation Hub & Domain Glossary](docs/README.md) · [Security Policy](SECURITY.md) · [Release Changelog](CHANGELOG.md) · [License](LICENSE)
- **Newcomers & Product Stakeholders**: [CX Agent Studio for Beginners](docs/guides/gecx_for_beginners.md) · [Retail Banking Flows](docs/architecture/banking_flows.md) · [End-to-End Walkthroughs](docs/architecture/end_to_end_walkthrough.md)
- **Software & Agent Engineers**: [Cloudbank Engineering Blueprint](cloudbank/README.md) · [Tool-First Architecture Guide](docs/architecture/tool_first_architecture_guide.md) · [Bidi UI Sync & Session Runtime](docs/architecture/bidi_ui_sync_and_session_runtime.md) · [Python Controller Specs](docs/tools/README.md) · [Developer Workflow & CI/CD Guide](docs/guides/developer_workflow_and_cicd_guide.md) · [Cloud Run Direct IAP Guide](docs/guides/cloud_run_iap_deployment_guide.md)
- **QA Testers**: [QA Tester Guide](docs/guides/qa_tester_guide.md)

## License and Data Attribution

Copyright 2026 Google LLC. Licensed under the [Apache License, Version 2.0](LICENSE).

Venue coordinates in `cloudbank/shared/rewards_merchants.json` (68 UK independent venues across Manchester, Leeds, Bristol, and London covering 7 categories and 5 reward variants) are approximate UK postcode centroids derived from the public ONS Postcode Directory (ONSPD August 2026, accessed via Postcodes.io) under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), rather than exact storefront geocodes or third-party map data:

- Contains OS data © Crown copyright and database right 2026
- Contains Royal Mail data © Royal Mail copyright and database right 2026
- Contains National Statistics data © Crown copyright and database right 2026
