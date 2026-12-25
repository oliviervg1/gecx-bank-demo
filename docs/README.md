# Cloudbank Documentation Hub

Welcome to the documentation for the Cloudbank Multi-Product Retail Banking Reference Application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience (GCX)).

## Documentation Tree

```text
docs/
├── README.md                                        # Documentation index, reading paths, and domain glossary
├── architecture/
│   ├── banking_flows.md                             # Multi-product journey requirements and colour-coded flowcharts
│   ├── end_to_end_walkthrough.md                    # Turn-by-turn tables across Chloe, Sarah, and Tom journeys
│   ├── tool_first_architecture_guide.md             # Why Python controllers own state, integer math, and silent routing
│   └── bidi_ui_sync_and_session_runtime.md          # Primary + fallback ui_view_state sync, AudioWorklet, sessionMachine, WCAG AA UI
├── tools/
│   ├── README.md                                    # Controller progression diagram and symbol specification index
│   ├── route_banking_intent.md                      # Root concierge classifier, navigation, and 2-strike unclear spec
│   ├── assist_everyday_banking.md                   # Spending, vendor anomaly state, allowlisted search_help, and pivot spec
│   ├── assist_savings.md                            # Savings pot AER summary and monthly compound projection spec
│   ├── assist_mortgages.md                          # Mortgage overpayments, integer-bisection renewals, and renter spec
│   └── assist_rewards.md                            # Local rewards, Google Maps MCP orchestration, and pilot swap runbook
└── guides/
    ├── gecx_for_beginners.md                        # 5-minute everyday-analogy introduction (zero unexplained jargon)
    ├── developer_workflow_and_cicd_guide.md         # Makefile setup, verification gates, manage_app.py, push.sh, evals, and CI
    ├── cloud_run_iap_deployment_guide.md            # Single-origin Cloud Run Direct IAP (IAM & GCIP) deployment, revocation, and rollback
    └── qa_tester_guide.md                           # Business-language QA test script across all 4 customer profiles
```

## Navigation by Role

### 1. New to GECX / Product & Executive Stakeholders
1. [GECX for Beginners](guides/gecx_for_beginners.md): Understand how the concierge desk, specialist desks, and calculator work together in five minutes.
2. [Retail Banking Flows](architecture/banking_flows.md): Visualise the customer journeys across Everyday Banking, Savings, Mortgages, Local Rewards, and Customer Safeguarding.
3. [End-to-End Walkthrough](architecture/end_to_end_walkthrough.md): Follow Chloe's 6-turn hero conversation turn by turn.

### 2. Software & Agent Engineers
1. [Cloudbank Engineering Blueprint](../cloudbank/README.md): Topology, callback execution order, `context.state` table, and cross-runtime schemas.
2. [Tool-First Architecture Guide](architecture/tool_first_architecture_guide.md): Silent `target_agent` transfers, server-owned `customer_snapshot`, integer `half_up` math, and detached allowlisted `search_help`.
3. [Bidi UI Sync & Session Runtime](architecture/bidi_ui_sync_and_session_runtime.md): Primary + fallback `ui_view_state` delivery (`BankingViewStateProvider`), bundled TypeScript `AudioWorklet`, mode-aware `sessionMachine.ts`, WCAG 2.1 AA `ConciergePanel`, and `locations/eu` live runtime notes.
4. [Python Controller Specifications](tools/README.md): Deep-dive flowcharts, parameter schemas, and function-symbol references for every tool.
5. [Developer Workflow & CI/CD Guide](guides/developer_workflow_and_cicd_guide.md): Running `make check`, `make e2e`, and `make audit`, `sync_shared.py`, `manage_app.py`, `./push.sh --yes`, evaluation runners, and SHA-pinned GitHub Actions.
6. [Cloud Run Direct IAP Deployment & GCIP Operator Guide](guides/cloud_run_iap_deployment_guide.md): Single-origin Cloud Run Direct IAP deployment (`deploy_cloud_run.py` in `iam` or `gcip` mode, `deploy_gcip_iap.py`, `manage_gcip_users.py`, `cloudbank/auth_ui`), revocation, and rollback.

### 3. Conversation Designers
1. [Retail Banking Flows](architecture/banking_flows.md): Review the conversational steps, confirmation prompts, and safeguarding signposts.
2. [End-to-End Walkthrough](architecture/end_to_end_walkthrough.md): Inspect spoken phrasing, modality formatting, and cross-product pivots.
3. [Developer Workflow & CI/CD Guide](guides/developer_workflow_and_cicd_guide.md): Configure `gecx-config.json` from `gecx-config.example.json` and sync multi-segment golden evaluations with `run_golden_evals.py`.

### 4. QA Testers
1. [QA Tester Guide](guides/qa_tester_guide.md): Step-by-step voice and text test scripts for `Chloe`, `David`, `Tom`, and `Sarah` written strictly in customer-facing business terms.

---

## Domain & Platform Glossary

| Term | Meaning |
| :--- | :--- |
| **ADC** | Application Default Credentials: local `gcloud auth application-default login` credentials used by `cloudbank/proxy` to authenticate upstream `BidiRunSession` WebSocket connections to Google Cloud. |
| **AER** | Annual Equivalent Rate: the UK headline savings interest rate illustrating what a saver earns over a full year including compounding, spoken aloud and shown on the Savings screen (`aer_bps`). |
| **BidiRunSession** | The bi-directional streaming session endpoint in the [CX Agent Studio v1 API](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/reference/rpc/google.cloud.ces.v1) (`wss://ces.googleapis.com/ws/google.cloud.ces.v1.SessionService/BidiRunSession/locations/<location>`) that exchanges live microphone audio, text, session variables, and synthesised speech over a single WebSocket stream. |
| **BPS (Basis Points)** | One hundredth of a percentage point (`100 bps = 1.00%`, `465 bps = 4.65%`). Cloudbank stores all interest rates as integers in basis points to avoid floating-point rounding errors. |
| **CSWSH** | Cross-Site WebSocket Hijacking: a browser attack where an untrusted website opens a WebSocket to `localhost`; blocked by loopback peer checks, ASGI `Host` allowlist validation, and strict `Origin` header validation in `cloudbank/proxy`. |
| **ERC** | Early Repayment Charge: a fee charged by UK mortgage lenders when a borrower overpays more than their annual fee-free overpayment allowance (typically 10% of the opening balance per year during a fixed-rate period). |
| **Gross Rate** | The contractual nominal annual interest rate (`gross_rate_bps`) divided by 12 (`rate_bps / 120,000`) in Cloudbank's month-by-month compound savings simulator before tax. |
| **Half-Up Rounding** | Standard financial integer rounding (`(n * 2 + d) // (2 * d)`) where exact `.5` pence fractions round up to the nearest penny identically in Python and TypeScript. |
| **IAP External Identities (GCIP)** | [Identity-Aware Proxy External Identities](https://docs.cloud.google.com/iap/docs/external-identities) backed by a dedicated [Identity Platform multi-tenant](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy) pool (`PROXY_IAP_AUTH_MODE=gcip`) and the standalone Firebase Hosting sign-in app (`cloudbank/auth_ui/`), allowing invited reviewers to authenticate with Email/Password or Google Sign-In without external Cloud IAM bindings. |
| **LTV** | Loan-to-Value: the ratio of a mortgage loan to the property price (for example, an `85%` LTV mortgage requires a `15%` deposit). |
| **MCP Toolset** | Model Context Protocol toolset (`McpToolset`) in CX Agent Studio. Cloudbank attaches Google's hosted Maps MCP endpoint (`https://mapstools.googleapis.com/mcp`) behind `assist_rewards` for live place lookup, street-level walking and driving routes, and local weather forecasts. |
| **NAIVE Golden Evaluation** | A deterministic turn-by-turn CX Agent Studio (GECX) evaluation mode where each turn's tool calls, spoken expectations, and silent agent handoffs are asserted in chronological order without simulated persona improvisation. |
| **PTT** | Push-to-Talk: default Cloudbank microphone mode where speech is captured while pressing and holding **Hold to talk**, or toggled when focused via **Enter** or **Space** (`aria-pressed`), preventing room-speaker echo (`?ptt=0` switches to continuous listening mode). |
| **SVR** | Standard Variable Rate: the lender's default revert interest rate that applies once an introductory 2-year or 5-year fixed-rate mortgage deal expires. |
| **VAD / Endpointer** | Voice Activity Detection: the server-side speech detector on `BidiRunSession` that decides when a caller has finished speaking; assisted on PTT release by up to `2.5 s` of trailing `16 kHz` silence frames. |
