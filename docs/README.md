# Cloudbank Documentation Hub

Welcome to the Cloudbank documentation. Cloudbank is a multi-product retail banking reference application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio), part of Gemini for customer experience (GCX).

This documentation is organized by audience and depth so you never have to read low-level deployment flags just to understand how the assistant works, and engineers can jump straight into architectural rationales or individual Python controller specs when they are ready.

## How the Documentation Is Organized

```text
docs/
├── README.md                                        # Reading paths by role and plain-English glossary
├── architecture/
│   ├── banking_flows.md                             # Customer journeys across all five banking areas and safeguarding
│   ├── end_to_end_walkthrough.md                    # Turn-by-turn transcripts tracing Chloe, Sarah, and Tom
│   ├── tool_first_architecture_guide.md             # Why Python owns maths, state, routing, and wrapped live tools
│   └── bidi_ui_sync_and_session_runtime.md          # How live screen sync, browser audio, and the React UI work
├── tools/
│   ├── README.md                                    # How the five Python controllers fit together
│   ├── route_banking_intent.md                      # Front concierge routing, greetings, and unclear recovery
│   ├── assist_everyday_banking.md                   # Spending analysis, anomaly checks, and allowlisted cancel help
│   ├── assist_savings.md                            # Savings pot summaries and monthly compound goal projections
│   ├── assist_mortgages.md                          # Mortgage overpayments, fixed-rate renewals, and renter readiness
│   └── assist_rewards.md                            # Local rewards discovery, Google Maps MCP, and pilot swap runbook
└── guides/
    ├── gecx_for_beginners.md                        # Five-minute mental model using everyday analogies
    ├── developer_workflow_and_cicd_guide.md         # Local setup, offline checks, CXAS push, evaluations, and CI
    ├── cloud_run_iap_deployment_guide.md            # Hosting on Cloud Run behind Direct IAP (IAM and GCIP modes)
    └── qa_tester_guide.md                           # Customer-facing test scripts across all four personas
```

## Recommended Reading Paths by Role

### 1. Newcomers, Product Managers, and Executive Stakeholders
1. [CX Agent Studio for Beginners](guides/gecx_for_beginners.md) explains the high-street bank branch analogy, how the browser, proxy, and AI platform fit together, and why the AI never guesses maths.
2. [Retail Banking Flows](architecture/banking_flows.md) walks through the customer journeys across Everyday Banking, Savings, Mortgages, Local Rewards, and Safeguarding.
3. [End-to-End Walkthroughs](architecture/end_to_end_walkthrough.md) lets you follow real conversations turn by turn to see how the voice reply and the banking screen move together.

### 2. Software and Agent Engineers
1. [Cloudbank Engineering Blueprint](../cloudbank/README.md) gives a technical map of the five agents, the callback pipeline, session state, shared contracts, and the five-layer testing pyramid.
2. [Tool-First Architecture Guide](architecture/tool_first_architecture_guide.md) explains the core design decisions and trade-offs: why Python owns calculations and routing, why five specialist agents were chosen, why customer snapshots live on the server, and why Google Search and Google Maps stay detached behind Python controllers.
3. [Bidi UI Sync & Session Runtime](architecture/bidi_ui_sync_and_session_runtime.md) explains how screen updates arrive ahead of speech, how browser audio is resampled for voice streaming, how the pure frontend session state machine avoids race conditions, and how streaming text gets cleaned up.
4. [Python Controller Specifications](tools/README.md) documents the inputs, state reads and writes, workflow diagrams, and design invariants of each controller tool.
5. [Developer Workflow & CI/CD Guide](guides/developer_workflow_and_cicd_guide.md) covers local verification gates, shared file syncing, safe bundle pushes, golden and simulation evaluations, and GitHub Actions CI.
6. [Cloud Run Direct IAP Deployment & GCIP Operator Guide](guides/cloud_run_iap_deployment_guide.md) walks through hosting the single-origin Cloud Run deployment behind Google Cloud IAM or Identity Platform External Identities.

### 3. Conversation Designers
1. [Retail Banking Flows](architecture/banking_flows.md) covers every conversational stage, confirmation prompt, voice pacing rule, and safeguarding escalation.
2. [End-to-End Walkthroughs](architecture/end_to_end_walkthrough.md) shows how spoken replies, voice vs. text formatting, and cross-product pivots feel in practice.
3. [Developer Workflow & CI/CD Guide](guides/developer_workflow_and_cicd_guide.md) explains how to configure a local app target and sync multi-turn golden evaluations.

### 4. QA Testers
1. [QA Tester Guide](guides/qa_tester_guide.md) provides hands-on voice and text scripts for Chloe, David, Tom, and Sarah written entirely in plain customer terms, with zero internal code jargon.

---

## Domain and Platform Glossary

This glossary defines the banking, voice, and Google Cloud terms you will encounter across the repository so individual guides do not have to stop and re-explain them.

| Term | Plain-English Meaning |
| :--- | :--- |
| **ADC (Application Default Credentials)** | Your local Google Cloud login created with `gcloud auth application-default login`. During local development, the bridge proxy uses ADC to authenticate live sessions with Google Cloud without putting credentials in browser code. |
| **AER (Annual Equivalent Rate)** | The standard UK headline savings rate showing what a saver earns over a full year including compounding. Cloudbank speaks AER aloud and displays it on the Savings screen. |
| **BidiRunSession** | The bi-directional WebSocket streaming endpoint in the [CX Agent Studio v1 API](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/reference/rpc/google.cloud.ces.v1). It carries live microphone audio, typed messages, session variables, screen updates, and synthesized speech over a single persistent connection. |
| **Basis Points (BPS)** | One hundredth of a percentage point (`100 bps = 1.00%`, `465 bps = 4.65%`). Cloudbank stores every interest rate as a whole integer in basis points so Python and TypeScript avoid floating-point rounding surprises. |
| **CSWSH (Cross-Site WebSocket Hijacking)** | An attack where a malicious website opened in another browser tab tries to connect to a WebSocket running on your local machine. Cloudbank blocks it by verifying loopback peer addresses, exact `Host` headers, and exact `Origin` headers in the proxy. |
| **ERC (Early Repayment Charge)** | A fee UK mortgage lenders often charge if a homeowner overpays more than their annual fee-free allowance (typically 10% of the opening balance per year) during a fixed-rate period. |
| **Gross Rate** | The contractual annual interest rate before compounding or tax. Cloudbank divides the gross rate by 12 inside its month-by-month compound savings simulator while quoting the headline AER to customers. |
| **Half-Up Rounding** | Standard retail financial rounding where an exact half-penny (`.5`) always rounds up to the next penny. Both Python and TypeScript run the same integer formula so spoken figures and screen figures match to the penny. |
| **IAP External Identities (GCIP)** | [Identity-Aware Proxy External Identities](https://docs.cloud.google.com/iap/docs/external-identities) paired with a dedicated [Identity Platform multi-tenant](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy) pool and Cloudbank's standalone Firebase Hosting sign-in page (`cloudbank/auth_ui`). It lets invited external reviewers sign in with Email and Password or Google Sign-In when organization policy does not allow adding them to Cloud IAM. |
| **LTV (Loan-to-Value)** | The size of a mortgage loan compared with the property price. For example, an 85% LTV mortgage requires a 15% deposit. |
| **MCP Toolset** | A Model Context Protocol integration in CX Agent Studio. Cloudbank connects Google's hosted Maps MCP endpoint behind the Local Rewards controller so the assistant can fetch live opening hours, walking routes, and local weather. |
| **NAIVE Golden Evaluation** | A deterministic turn-by-turn evaluation mode in CX Agent Studio that replays exact scripted customer turns and asserts the expected tool calls, spoken expectations, and silent agent handoffs in chronological order. |
| **Push-to-Talk (PTT)** | Cloudbank's default microphone mode: you hold **Hold to talk** (or toggle it with **Enter** or **Space**) while speaking. Using Push-to-Talk by default stops audio from laptop speakers from echoing back into the microphone and accidentally interrupting the concierge. |
| **SVR (Standard Variable Rate)** | The lender's default interest rate that a mortgage reverts to after a 2-year or 5-year fixed-rate deal finishes. |
| **VAD / Endpointer** | Voice Activity Detection: the server-side detector on the live audio stream that decides when a caller has finished speaking. When you release Push-to-Talk, the browser briefly sends silent audio frames so the endpointer wraps up cleanly without waiting. |
