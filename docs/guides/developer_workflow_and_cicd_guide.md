# Developer Workflow & CI/CD Guide

This guide covers local environment setup via the root `Makefile`, the zero-warning verification gates, shared callback and evaluation synchronisation, localhost and Cloud Run Direct IAP proxy hardening, CXAS bundle deployment via `./cloudbank/push.sh` and `manage_app.py`, single-origin Cloud Run Direct IAP deployment via `./cloudbank/scripts/deploy_cloud_run.sh`, and SHA-pinned GitHub Actions CI.

## 1. Local Setup

Prerequisites:
- Python `3.11+` and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Node.js `22.13+` (see `cloudbank/web/.nvmrc`)
- `jq` (used by `cloudbank/push.sh`)

Install all locked Python and Node dependencies from committed public PyPI and npm lockfiles (network access to public PyPI and npmjs registries is required for installation and advisory checks, while local verification tests require zero GCP credentials):

```bash
# Install locked dependencies (requires public PyPI / npmjs access, zero GCP credentials)
make install
```

Both `cloudbank/pyproject.toml` and `cloudbank/proxy/pyproject.toml` use PEP 735 `[dependency-groups]` and pin `[[tool.uv.index]]` to `https://pypi.org/simple` so `uv.lock` resolves exclusively to public PyPI registries.

---

## 2. Local Verification Gates (`make check`, `make e2e` & `make audit`)

Run `make check` before committing or deploying. Once dependencies and Playwright Chromium are installed, `make check` and `make e2e` run completely offline with zero GCP credentials (`make audit` queries public PyPA/OSV and npmjs advisory endpoints), and `.github/workflows/ci.yml` enforces the exact same commands on every pull request:

```bash
# Run lint, test, production build, and privacy/lockfile hygiene gates together
make check

# Or invoke individual gates in isolated subshells:
# Gate 1: CXAS structural & evaluation lint (from cloudbank/ WITHOUT --app-dir so E001-E011 run), Composite v2 audit, shared sync, Ruff, Pyright
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report)
(cd cloudbank && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright)

# Gate 2: Offline Python agent suite (bundle AST/schema checks, controllers, state matrix, callback chains, parity, push & GCIP CLI checks)
(cd cloudbank && uv run --locked pytest -v)

# Gate 3: Bidi WebSocket proxy Ruff, Pyright, and pytest suite (including mutual iam/gcip IAP verification)
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)

# Gate 4: Web unit/parity/state-machine tests, TypeScript check, zero-warning ESLint, and production build
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)

# Gate 5: Standalone IAP External Identities sign-in UI typecheck, zero-warning ESLint, unit tests, and offline CI build
(cd cloudbank/auth_ui && npm run typecheck && npm run lint && npm test && npm run build:ci)

# Gate 6: Live-browser Playwright + axe-core WCAG 2.1 AA end-to-end suites (web + auth_ui)
make e2e

# Gate 7: Locked Python (pip-audit) and npm (npm audit --audit-level=high) advisory checks
make audit
```

> Zero-Warning Policy: `cxas lint`, Ruff, Pyright, TypeScript, and ESLint (`--max-warnings 0`) treat warnings as blockers. Edit shared callbacks (`before_model_guard`, `after_model_guard`) in `cloudbank/cxas_shared/callbacks/`, modular rewards helpers in `cloudbank/cxas_shared/rewards/`, static rewards prompt examples in `cloudbank/cxas_shared/prompts/`, grouped controller helpers in `cloudbank/cxas_shared/controller_common.py`, canonical polyline helpers in `cloudbank/proxy/src/proxy/polyline_utils.py`, official help hosts in `cloudbank/shared/official_help_hosts.json`, local rewards merchants in `cloudbank/shared/rewards_merchants.json`, and persona fixtures in `cloudbank/shared/personas/*.json`, then run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)` so all five agents, selective controller shared blocks, assembled `assist_rewards`, Google Maps fakes, static rewards examples, and evaluation persona snapshots stay cleanly synchronized.

---

## 3. Configuration & Privacy Hygiene (`cloudbank/gecx-config.example.json`)

Never hardcode a GCP project ID, region, app UUID, or Maps MCP service account email in tracked code, tests, scripts, or Markdown documentation. Commit only placeholder values in `cloudbank/gecx-config.example.json`, and configure your local environment by copying the template to gitignored `cloudbank/gecx-config.json` (or setting all four required deployment variables: `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`, since packaging the `google_maps` MCP toolset always requires `maps_mcp_service_account`):

```bash
cp cloudbank/gecx-config.example.json cloudbank/gecx-config.json
```

```json
{
  "gcp_project_id": "<your-gcp-project-id>",
  "location": "eu",
  "app_name": "Cloudbank",
  "deployed_app_id": "<your-deployed-app-uuid>",
  "maps_mcp_service_account": "<your-maps-mcp-service-account>",
  "app_dir": "cxas_app/",
  "model": "gemini-composite-v2",
  "modality": "audio",
  "default_channel": "audio",
  "default_language_code": "en-GB",
  "goldens_dir": "evals/goldens",
  "simulations_dir": "evals/simulations"
}
```

`make hygiene` (invoked directly by the `privacy-and-hygiene` job in `.github/workflows/ci.yml` with zero duplicated script logic) verifies that `cloudbank/gecx-config.json`, `cloudbank/auth_ui/firebase.json`, `.firebaserc`, and `*.gcip-state.json` files are never tracked in Git, verifies that `cloudbank/gecx-config.example.json` retains `<your-gcp-project-id>` and `<your-maps-mcp-service-account>` placeholders and `cloudbank/shared/rewards_merchants.json` keeps `catalog_mode: "sample_demo"`, validates that every URL in `cloudbank/uv.lock`, `cloudbank/proxy/uv.lock`, `cloudbank/web/package-lock.json`, and `cloudbank/auth_ui/package-lock.json` points to public PyPI or npmjs hosts, and scans all tracked and untracked non-ignored files (`git ls-files --cached --others --exclude-standard`) for internal domains, shortlinks, legacy product names, or workstation paths.

---

## 4. Running & Hardening `cloudbank/proxy`

`cloudbank/proxy` supports two operating modes: local workstation development on `127.0.0.1:8765` using Application Default Credentials (`ADC`), and single-origin Cloud Run Direct IAP hosting (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`) under a dedicated service account. For local development, always bind to loopback (`127.0.0.1:8765`):

```bash
# Recommended package entrypoint (binds 127.0.0.1:8765 with proxy_headers=False and ws_max_size=1048576)
(cd cloudbank/proxy && uv run --locked python -m proxy)

# Or run with Uvicorn auto-reload behind Vite dev server (:5173 -> ws://127.0.0.1:8765/ws/agent)
(cd cloudbank/proxy && uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576)
```

Key proxy controls:
- Vite Upstream Override & Server-Side Auth Injection: `cloudbank/web/vite.config.ts` delegates upstream target resolution to `resolveProxyTargets` (`cloudbank/web/src/proxyTarget.ts`), proxying `/ws/agent` (`ws://127.0.0.1:8765`), `/api/auth/ping`, and `/api/maps` (`http://127.0.0.1:8765`) across Vite dev (`:5173`) and preview (`:4173`) servers (`VITE_PROXY_TARGET` overrides the server-side upstream URL) and injecting `x-proxy-token` server-side whenever `PROXY_AUTH_TOKEN` is set so bearer secrets never enter browser JavaScript. When running `vite preview` manually on `http://127.0.0.1:4173`, explicitly include `http://127.0.0.1:4173` in `PROXY_ALLOWED_ORIGINS`. `proxy/__main__.py` honors `PORT` only when `PROXY_PORT` is unset and `K_SERVICE` is non-empty, preserving `8765` in local shells.
- Stateless Direct Google Static Map URL Builder (`POST /api/maps/static-url`): validates `merchantIds` strictly against server-owned `cloudbank/shared/rewards_merchants.json` (max 6 IDs), up to 6 walking polylines (arrival leg plus up to 5 inter-stop legs) progressively compacted with bounded-error RDP simplification via `cloudbank/proxy/src/proxy/polyline_utils.py` to stay under the `8,192`-character signed URL cap, and optional 3-decimal origin (included only when `showOriginPin: true`, covering either opt-in browser GPS pins or confirmed spoken/city itinerary anchors). Returns `200 {"url": null}` (`Cache-Control: no-store`) when `PROXY_MAPS_STATIC_API_KEY` is unset so offline dev and E2E render the editorial SVG fallback cleanly; otherwise returns a direct `https://maps.googleapis.com/maps/api/staticmap?...` URL (optionally HMAC-SHA1 signed via `PROXY_MAPS_STATIC_SIGNING_SECRET`) without proxying or caching map bytes. For live Static Maps during local development, use a separate localhost-only API key restricted strictly to `static-maps-backend.googleapis.com` and `http://localhost:5173/*` / `http://127.0.0.1:5173/*` (never widen the production Cloud Run key's HTTPS referrers to `localhost`).
- Server-Owned Personas & `(persona, iap_sub)` Session Binding: loads `cloudbank/shared/personas/{persona}.json` on the server, derives `first_name` from `snapshot.user.first_name`, records `(persona, iap_sub)` bindings only after upstream connection succeeds (logging `sub` only), enforces `PROXY_MAX_SESSIONS_PER_USER` (`2` default) in IAP mode, skips variable re-seeding only on verified active resumes for the same `persona` and `iap_sub`, mints a fresh server UUID (`is_resume=False`) when a `sessionId` is unrecognized, cross-user, or post-restart, and seeds `Relay._max_ui_seq` from `lastUiSeq`.
- Loopback Peer, ASGI Host, Mutual `iam`/`gcip` IAP Isolation, Static CSP, Frame & Lifetime Guards: runs Uvicorn with `proxy_headers=False`, fails closed at startup in `validate_runtime_security_config` if `PROXY_ALLOW_REMOTE=1` or non-loopback `PROXY_HOST` lacks `PROXY_AUTH_TOKEN` or a valid `PROXY_IAP_AUDIENCE` (requiring `PROXY_IAP_AUDIENCE` whenever `PROXY_STATIC_DIR` is combined with remote/non-loopback exposure, and enforcing both checks if both are configured), validates HTTP/WebSocket `Host` headers cleanly in `ProxyTrustedHostMiddleware` (zero `*` wildcard support) before pure ASGI `ProxyIapMiddleware` (`ES256` `x-goog-iap-jwt-assertion` verification, exempting only exact HTTP `/health`), isolates `PROXY_IAP_AUTH_MODE=iam` and `PROXY_IAP_AUTH_MODE=gcip` mutually fail-closed, serves a zero-script strict-CSP HTML `403` with `/?gcp-iap-mode=GCIP_SIGNOUT` for unauthorized GCIP browser document navigations (plain-text `403` on XHR/API), enforces exact `Origin` (`PROXY_ALLOWED_ORIGINS`), disables `/docs`, `/redoc`, and `/openapi.json` with `redirect_slashes=False`, serves `/` and `/assets/*` (`GET`/`HEAD`) with a startup-validated HTTP Content Security Policy (`frame-ancestors 'none'`) when `PROXY_STATIC_DIR` is set, rejects binary frames (`1003`), caps PCM16 audio frames at `64 KB` (`87,384` base64 chars) and disconnects after `5` malformed frames (`1008`), caps concurrent sessions via `SessionRegistry` (`PROXY_MAX_SESSIONS`), resets `PROXY_MAX_IDLE_SECONDS` (`900 s`) strictly on `ClientText`, non-empty speech transcripts, or `sessionOutput` events, and enforces `PROXY_MAX_SESSION_SECONDS` (`3600 s` default, `3300 s` in Cloud Run).
- IAP Session-Expiry Detection & Real Sign-Out in `cloudbank/web`: `AgentProvider.tsx` probes same-origin `GET /api/auth/ping` (`X-Requested-With: XMLHttpRequest`, `redirect: 'manual'`, `cache: 'no-store'`) on mount to read `auth_mode` (`local`, `token`, `iam`, or `gcip`) and after any pre-`ready` WebSocket close, halting automatic reconnects and transitioning to `AUTH_SESSION_EXPIRED` only on `401`, `403`, or `opaqueredirect` (never on transient `5xx` or local disconnects). `IapSignOutLink` renders a real **Sign out** link in the top header and session-expired banner whenever hosted behind IAP (`/?gcp-iap-mode=GCIP_SIGNOUT` in `gcip` mode, `/?gcp-iap-mode=CLEAR_LOGIN_COOKIE` in `iam` mode) and stays hidden in `local` or `token` modes.
- Cloud Shell & GitHub Codespaces: keep **both** the proxy port (`8765`) and Vite's dev-server port (`5173`) set to **Private** (authenticated to your account), because Vite proxies `/ws/agent` and `/api/auth/ping` to `127.0.0.1:8765` over loopback while forwarding the workspace `Origin` header (`WEB_HOST` or `CODESPACE_NAME`).

---

## 5. Deploying & Syncing Golden Evaluations (`cloudbank/push.sh` & `manage_app.py`)

Always deploy through `./cloudbank/push.sh` rather than calling `cxas push` or `cxas push-eval` directly. Provenance for retained lifecycle utilities in `cloudbank/scripts/` is documented in `cloudbank/scripts/VENDORED.md`.

Before your first push, complete these setup and safety prerequisites:
- **Dedicated target or pre-overwrite backup:** `manage_app.py push` imports with `conflict_strategy="OVERWRITE"` and `run_golden_evals.py sync` replaces server-side evaluations. Point `gecx-config.json` at a dedicated empty CXAS app, or inspect active runs (`list_evaluation_runs`) and pull a backup with `cxas pull --app-dir-name Cloudbank` before overwriting an existing app.
- **Google Maps Platform terms and IAM:** Confirm applicable Google Maps Platform billing-region and voice-channel terms for your GCP project, enable `mapstools.googleapis.com` (plus `gcloud beta services mcp enable mapstools.googleapis.com` when required in your project), create a dedicated least-privilege Maps MCP service account with `roles/mcp.toolUser` on the project and `roles/iam.serviceAccountTokenCreator` granted to the CX Agent Studio service agent (`service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`), and set `maps_mcp_service_account` in gitignored `cloudbank/gecx-config.json` (or export `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`). `manage_app.py` injects this service account in-memory during packaging and refuses to push if the placeholder remains.

*(If you are only connecting `cloudbank/proxy` and `cloudbank/web` to an already provisioned matching demo, skip `./push.sh` and configure `gcp_project_id`, `location`, and `deployed_app_id` directly.)*

```bash
# Deploy to prod target in gecx-config.json (prompts on TTY, or pass --yes in non-interactive shells)
(cd cloudbank && ./push.sh --yes)

# Deploy to a configured dev target (dev_deployed_app_id in gecx-config.json) or explicit app UUID
(cd cloudbank && ./push.sh dev)

# Deploy, sync goldens, and snapshot an immutable CXAS version (auto-named or explicit --version-name / --create-version=NAME)
(cd cloudbank && ./push.sh --yes --create-version)
(cd cloudbank && ./push.sh --yes --version-name v-release-1)
(cd cloudbank && ./push.sh --yes --create-version=v-release-1 dev)
```

What `./push.sh` enforces in chronological order:
1. Fails fast if `maps_mcp_service_account` is missing or still a placeholder, rejects duplicate positional targets or empty/reserved version names, resolves the canonical `projects/<project>/locations/<location>/apps/<id>` target resource once via `manage_app.py resolve-resource`, and confirms `OVERWRITE` intent whenever the resolved target matches `prod` (`--yes` or interactive terminal prompt, whether invoked as `prod`, app display name, UUID, or full resource path).
2. Runs `scripts/sync_shared.py --check`, `uv run --locked cxas lint`, `scripts/audit_agent.py`, zero-RPC offline golden validation (`scripts/run_golden_evals.py --config "${CONFIG_FILE}" preflight`), zero-RPC offline simulation validation (`scripts/run_simulations.py --config "${CONFIG_FILE}" preflight`), and `uv run --locked pytest -v` before any remote write.
3. Runs `scripts/manage_app.py --config "${CONFIG_FILE}" push "${TARGET_RESOURCE}"`, which blocks while active `RUNNING`/`QUEUED` evaluation runs exist on that target (even with `--yes`, unless `--force-active-runs` is explicitly passed), preserves existing remote `display_name` on non-prod/non-dev pilot UUIDs, logs the full remote evaluation overwrite inventory before confirmation, imports `cxas_app/Cloudbank` with `conflict_strategy="OVERWRITE"` (which clears all remote evaluations on the target before the scoped `sync` below), fails closed on any `ImportAppResponse.warnings`, and calls `verify_expected_tools` so neither missing tools nor orphaned legacy tools remain on the server.
4. Runs `scripts/run_golden_evals.py --config "${CONFIG_FILE}" sync "${TARGET_RESOURCE}"`, binding remote tool/agent IDs before deletion, refusing to touch unrelated goldens or non-golden scenarios (aborting on any display-name collision, dataset reference, or active run), deleting only exact matched managed goldens, creating replacements via `create_evaluation`, verifying the exact remote managed golden name set, and printing an actionable recovery command without creating a version if upload fails partway.
5. Optionally snapshots an immutable version via `scripts/manage_app.py --config "${CONFIG_FILE}" create-version "${VERSION_NAME}" "" "${TARGET_RESOURCE}"`.

To inspect versions, manage channel deployments, execute live platform NAIVE golden evaluations (with honest first-pass reporting and opt-in `--retry-failed`), run client-side goal-oriented simulations via `run_simulations.py` (`preflight` is strictly offline with zero ADC or RPCs; `run <target> [FAKE|REAL]` executes live client-side CES `RunSession` turns even in `FAKE` mode and sends traces to Vertex AI Gemini in `global` by default, independent of EU CES, requiring CES and Vertex AI ADC permissions and incurring API usage, while `run_on_platform=False` guarantees no remote CES evaluation resources are mutated), or cancel and delete every active evaluation run on a target explicitly (use `cleanup-runs` with care because it terminates every active run on that app, not only stale runs):

```bash
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-versions prod)
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-deployments prod)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json preflight)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json sync prod --yes)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json run prod FAKE)
(cd cloudbank && uv run --locked python scripts/run_simulations.py --config gecx-config.json preflight)
(cd cloudbank && uv run --locked python scripts/run_simulations.py --config gecx-config.json run prod FAKE)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json cleanup-runs prod)
```

---

## 6. Deploying a Single-Origin Demo to Cloud Run Behind Direct IAP (`deploy_cloud_run.sh`, `manage_gcip_users.py` & `deploy_gcip_iap.py`)

To host a shared demo without a Global External Application Load Balancer, `cloudbank/Dockerfile` packages the compiled React SPA (`cloudbank/web/dist`) and `cloudbank/proxy` into a single non-root container (`PROXY_STATIC_DIR=/app/web/dist`, listening on Cloud Run's injected `PORT` when `K_SERVICE` is set) so HTML, `AudioWorklet` modules, `/api/auth/ping`, WebSockets (`wss://<host>/ws/agent`), and Direct IAP cookies stay strictly same-origin. Both `cloudbank/.dockerignore` and `cloudbank/.gcloudignore` exclude `gecx-config.json`, `.env*`, `*.gcip-state.json`, `/auth_ui/`, `.venv`, and `node_modules` from build contexts and Cloud Build staging uploads.

For platform details, see the official Google Cloud documentation for [Cloud Run Direct IAP](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run), [IAP External Identities](https://docs.cloud.google.com/iap/docs/external-identities), [authenticating external users](https://docs.cloud.google.com/iap/docs/authenticate-users-external-identities), and [Identity Platform multi-tenancy](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy).

### Required Google Cloud APIs, Tooling & Runtime Service Account Permissions

`deploy_cloud_run.sh` deploys the Cloud Run service and targets the CXAS application (`CLOUDBANK_GCP_PROJECT_ID`) in the same Google Cloud project (`--project` or `gcp_project_id` in gitignored `cloudbank/gecx-config.json`). Before deploying, enable these Google Cloud APIs in that project:
1. Cloud Run Admin API (`run.googleapis.com`)
2. Cloud Build API (`cloudbuild.googleapis.com`)
3. Artifact Registry API (`artifactregistry.googleapis.com`)
4. Cloud Identity-Aware Proxy API (`iap.googleapis.com`)
5. Service Usage API (`serviceusage.googleapis.com`)
6. CX Agent Studio API (`ces.googleapis.com`)
7. Google Maps MCP API (`mapstools.googleapis.com`, plus `gcloud beta services mcp enable mapstools.googleapis.com` when required in your project) for live Local Rewards places, routes, and weather
8. Maps Static API (`static-maps-backend.googleapis.com`) when rendering live Google Static Maps on the Rewards screen
9. Identity Toolkit API (`identitytoolkit.googleapis.com`, required for `--iap-auth-mode gcip`, with Identity Platform enabled in the project)
10. Firebase Management API (`firebase.googleapis.com`) and Firebase Hosting API (`firebasehosting.googleapis.com`), required for `--iap-auth-mode gcip` to link Firebase and create/deploy the isolated secondary Firebase Hosting site (initialize Firebase Hosting once in Firebase Console under **Build -> Hosting -> Get started** before running `hosting:sites:create`, otherwise the API returns `404`)
11. Secret Manager API (`secretmanager.googleapis.com`), required when passing `--maps-static-api-key-secret` / `--maps-static-signing-secret`, custom IAP OAuth credentials (`--iap-oauth-client-id` and `--iap-oauth-secret-name` in `iam` mode), or `--client-secret-name` to `manage_gcip_users.py configure-google-idp`

Authenticate both Google Cloud CLI / ADC (`gcloud auth login` and `gcloud auth application-default login`, used by `deploy_cloud_run.sh` and `manage_gcip_users.py`) and Firebase Hosting tooling (`npx --yes firebase-tools login`, used when creating and deploying the secondary Hosting site in `gcip` mode). For `gcip` mode, obtain the project's Firebase public Web API key from Identity Platform or Firebase project settings (this browser-public key must belong to the same project and is passed to both `cloudbank/auth_ui` and `--gcip-login-page-uri`).

For live Google Maps MCP calls from CX Agent Studio, reuse the dedicated least-privilege service account configured before pushing (`maps_mcp_service_account` in gitignored `cloudbank/gecx-config.json` or `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`, with `roles/mcp.toolUser` on `--project` and `roles/iam.serviceAccountTokenCreator` granted to `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`). For live Static Maps on Cloud Run, provision a separate optional production API key restricted strictly to `static-maps-backend.googleapis.com` and exact HTTPS `.run.app` HTTP referrers (never adding `localhost`), store it in Secret Manager without a trailing newline, and pass `--maps-static-api-key-secret <name>` (plus optional `--maps-static-signing-secret <name>` for server-side URL signing). On a fresh service with no prior Maps secret bindings, omitting both flags uses the offline SVG fallback. Because `deploy_cloud_run.sh` binds `roles/secretmanager.secretAccessor` on those secrets only and applies them with `--update-secrets` to preserve unrelated bindings on the Cloud Run service, omitting the flags on an already-configured service does **not** remove existing `PROXY_MAPS_STATIC_API_KEY` or `PROXY_MAPS_STATIC_SIGNING_SECRET` bindings; to disable Static Maps on an existing service without affecting unrelated secrets, explicitly remove only those two bindings via `gcloud run services update <service> --region=<region> --remove-secrets=PROXY_MAPS_STATIC_API_KEY,PROXY_MAPS_STATIC_SIGNING_SECRET`. Keep a separate localhost-only dev key if you want live Static Maps on `http://localhost:5173`.

Create a dedicated least-privilege runtime service account in that project (`deploy_cloud_run.sh` refuses default Compute Engine `-compute@developer.gserviceaccount.com` and App Engine `@appspot.gserviceaccount.com` service accounts). Because `cloudbank/proxy` sends `x-goog-user-project`, the runtime service account requires both `roles/serviceusage.serviceUsageConsumer` and the CX Agent Studio session role on `--project`: passing `--cxas-role` (for example `--cxas-role roles/ces.client`) binds both roles on `--project`, whereas omitting `--cxas-role` leaves project IAM untouched so you must grant both roles by hand (and if you later point `CLOUDBANK_GCP_PROJECT_ID` at a separate CXAS project manually, grant the CXAS session role in that project by hand as well).

### Mode A: Cloud IAM Direct IAP (`--iap-auth-mode iam`, default)

Use Cloud IAM mode when all reviewers can be granted `roles/iap.httpsResourceAccessor` in Cloud IAM:

```bash
# Deploy with organization-internal Direct IAP access and Secret Manager Maps Static API key
./cloudbank/scripts/deploy_cloud_run.sh \
  --service-account cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com \
  --maps-static-api-key-secret cloudbank-maps-static-api-key \
  --iap-domains example.com \
  --iap-members user:alice@example.com,group:banking-demo@example.com \
  --yes

# Optional: apply a custom OAuth client from Secret Manager (pass a bare secret name; reads version 'latest' in --project)
./cloudbank/scripts/deploy_cloud_run.sh \
  --service-account cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com \
  --iap-members user:external-reviewer@example.com \
  --iap-oauth-client-id <oauth-client-id>.apps.googleusercontent.com \
  --iap-oauth-secret-name <secret-name> \
  --yes
```

### Mode B: Identity Platform External Identities (`--iap-auth-mode gcip`)

Use Identity Platform mode when organization policies prevent external Cloud IAM bindings on `roles/iap.httpsResourceAccessor` and you want invited external reviewers to authenticate through a dedicated Identity Platform tenant and an isolated Firebase Hosting sign-in site (`cloudbank/auth_ui`).

#### Required Governance & Preflight Prerequisites (Both Automated and Manual Paths)

Complete these checks before writing real reviewer data or running either the automated orchestrator or manual commands:
- **Governance approval, expiry & Cloud Run viewer scope:** Obtain explicit approval to store real reviewer emails in Identity Platform and Cloud Run revision environment variables, record a concrete teardown expiry date, and verify project/Cloud Run viewer roles (`roles/run.viewer`) are restricted because `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_DENIED_EMAILS` appear in Cloud Run revision configuration.
- **Traffic & revision tag inspection:** Before opting in to `--route-all-traffic` or `--clear-revision-tags` on an existing Cloud Run service, inspect live traffic splits and revision tags (`gcloud run services describe <service> --project=<project> --region=<region> --format=json`) so you do not unexpectedly divert traffic or drop tagged routes. Note that `deploy_gcip_iap.py` persists both flags in `committed_policy` once set and replays them on subsequent `deploy` and `add-users` calls rather than treating them as one-shot flags.
- **Private files & PII lifecycle:** Keep all private input files, backups, state directories, and deployment manifests outside this repository checkout with owner-only permissions (`0700` directory, `0600` files). Never place real reviewer emails or OAuth secrets on command lines or in shell history (`deploy_gcip_iap.py`, `manage_gcip_users.py`, and `deploy_cloud_run.sh --iap-auth-mode gcip` refuse raw email and secret CLI flags). Because state directories and backups contain reviewer email addresses and survive teardown for audit and rollback, remove them securely once they are no longer needed.

#### Automated Orchestrator (`deploy_gcip_iap.py`)

For standard deployments, reviewer additions, revocations, and rollbacks, use [`cloudbank/scripts/deploy_gcip_iap.py`](../../cloudbank/scripts/deploy_gcip_iap.py) (backed by `gcip_deploy_state.py`, `manage_gcip_users.py`, and `deploy_cloud_run.sh`). On `deploy`, it verifies required local prerequisites (`gcloud`, `uv`, `jq`, and installed `cloudbank/auth_ui` build binaries from `cd cloudbank/auth_ui && npm ci`), runs read-only org ingress and live `roles/run.invoker` preflight checks before writing target-bound `0600` backups under `<state-dir>/backups/*.json` (only after explicit confirmation; contrast the manual reference below, which writes backups directly under `${STATE_DIR}/*.json`), binds immutable target coordinates and Cloud Run service UIDs in an owner-only `0700` `--state-dir` serialized with `fcntl.flock`, and stages grant files so failed redeploys never corrupt `committed_policy` or `committed_grants`.

**1. Prepare a private owner-only workspace with separate `state/` and `inputs/` directories outside this checkout** (keep operator input files outside `--state-dir` because `deploy_gcip_iap.py` rejects unbound files in `--state-dir` before `state.json` exists, and edit the `0600` files directly in a private editor or TTY stdin rather than passing real emails on the command line):

```bash
WORK_DIR="$(umask 077 && mktemp -d /secure/dir/cloudbank-gcip-XXXXXX)" && [ -d "$WORK_DIR" ] && \
  STATE_DIR="${WORK_DIR}/state" && INPUTS_DIR="${WORK_DIR}/inputs" && \
  mkdir -m 700 "${STATE_DIR}" "${INPUTS_DIR}" && \
  install -m 600 /dev/null "${INPUTS_DIR}/password-emails.txt" && \
  install -m 600 /dev/null "${INPUTS_DIR}/google-emails.txt"
# Open "${INPUTS_DIR}/password-emails.txt" (and google-emails.txt when using google.com)
# in a private editor and add one reviewer email per line.
```

**2. Deploy end-to-end (`deploy`):**

For a password-only deployment, pass `--providers password` and omit `--oauth-client-id`, `--oauth-secret-name`, and `--google-emails-file`. On a fresh, unconfigured Cloud Run service, omitting `--maps-static-api-key-secret` and `--maps-static-signing-secret` uses offline SVG maps (on an already-configured target, saved flags persist in `committed_policy` and existing Cloud Run secret bindings survive omission; remove them explicitly with `gcloud run services update --remove-secrets=...` as noted above). When `google.com` is enabled, prefer an interactive initial `deploy` (without `--yes`) so the orchestrator first reserves and verifies ownership of `${ISOLATED_SITE}.web.app` and then pauses after `configure-google-idp` so you can register `https://<isolated-hosting-site-id>.web.app/__/auth/handler` on your OAuth 2.0 Web client. For an unattended (`--yes`) initial deployment with `google.com`, first reserve and verify ownership of the dedicated secondary Hosting site in your project (`npx --yes firebase-tools hosting:sites:create <isolated-hosting-site-id> --project <your-gcp-project-id>`), register the redirect URI only after ownership is verified, and pass `--adopt-existing-site` to `deploy_gcip_iap.py deploy` (note that an adopted site is retained on teardown). Add `--route-all-traffic` and/or `--clear-revision-tags` explicitly only after inspecting existing Cloud Run traffic splits and tags (remembering both flags persist in `committed_policy` for subsequent `deploy` and `add-users` runs), and pass `--tenant-id <id>` only when adopting a preexisting tenant (also retained on teardown):

```bash
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py deploy \
  --state-dir "${STATE_DIR}" \
  --project "<your-gcp-project-id>" \
  --location "eu" \
  --app-id "<your-deployed-app-uuid>" \
  --region "europe-west1" \
  --service "cloudbank" \
  --service-account "cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com" \
  --site "<isolated-hosting-site-id>" \
  --providers "password,google.com" \
  --oauth-client-id "<oauth-client-id>.apps.googleusercontent.com" \
  --oauth-secret-name "<secret-name>" \
  --password-emails-file "${INPUTS_DIR}/password-emails.txt" \
  --google-emails-file "${INPUTS_DIR}/google-emails.txt" \
  --web-api-key "<firebase-public-web-api-key>" \
  --maps-static-api-key-secret "<maps-api-key-secret>" \
  --maps-static-signing-secret "<maps-signing-secret>")
```

**3. Add reviewers later (`add-users`):**

Create a `0600` file inside `${INPUTS_DIR}` (outside `--state-dir` and outside this checkout) containing only the new reviewer email addresses (or omit the file flags in an interactive TTY to be prompted), then run `add-users`. It verifies the live Cloud Run service UID and committed deny snapshot before sending invitations and provisions only pending accounts (never re-submitting already-provisioned accounts):

```bash
install -m 600 /dev/null "${INPUTS_DIR}/new-password-emails.txt"
# Add the new reviewer email(s) to "${INPUTS_DIR}/new-password-emails.txt" in a private editor.

(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py add-users \
  --state-dir "${STATE_DIR}" \
  --password-emails-file "${INPUTS_DIR}/new-password-emails.txt")
```

**4. Revoking a reviewer in orchestrator-managed deployments:**

Unlike direct `deploy_cloud_run.sh` invocations (which replace the container's entire allowlist), `deploy_gcip_iap.py deploy` and `add-users` **union** newly supplied `--password-emails-file` / `--google-emails-file` inputs with `committed_grants`, so omitting an email on an orchestrator redeploy does **not** revoke that user. To revoke access cleanly without mixing manual `deploy_cloud_run.sh` edits against stale orchestrator state, inspect live traffic splits first and re-run `deploy` against the same `--state-dir` with the **complete** owner-only `--iap-denied-emails-file` (preserving any previously denied addresses, because `--iap-denied-emails-file` replaces the deny snapshot and overrides both allowlists; passing `--route-all-traffic` shifts 100% traffic to the updated revision and persists for future `deploy` / `add-users` runs), and optionally disable the tenant account with `manage_gcip_users.py disable-user`:

```bash
install -m 600 /dev/null "${INPUTS_DIR}/all-denied-emails.txt"
# Populate "${INPUTS_DIR}/all-denied-emails.txt" with EVERY denied address (existing + newly revoked).

(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py deploy \
  --state-dir "${STATE_DIR}" \
  --iap-denied-emails-file "${INPUTS_DIR}/all-denied-emails.txt" \
  --route-all-traffic)
```

As in the manual path, disabling an account blocks new sign-ins immediately and fails token refresh after the current ID token expires (up to roughly one hour), while already-open `/ws/agent` sockets stay connected until disconnect, idle/`PROXY_MAX_SESSION_SECONDS` timeout, or old Cloud Run revision drain/deletion.

**5. Teardown and rollback (`teardown`):**

Never pass `--confirm-oauth-redirect-removed` until you have actually removed `https://<isolated-hosting-site-id>.web.app/__/auth/handler` from every relevant OAuth 2.0 Web client in Google Cloud Console and verified its removal. When `google.com` was ever configured on a script-created Hosting site, `teardown` cleans up Cloud Run, the owned tenant, and `authorizedDomains`, then stops safely with `hosting_retained_pending` unless live `authorizedDomains` no longer contains the site AND redirect removal is confirmed (either via `--confirm-oauth-redirect-removed` or by answering an interactive TTY prompt); if the site is still authorized in Identity Platform or you decline the prompt, `teardown` also returns `hosting_retained_pending`. On an adopted preexisting Hosting site (`--adopt-existing-site`), `teardown` retains the site and completes without `hosting_retained_pending`, so remove any OAuth redirect URI in Google Cloud Console yourself. If a partial failure aborted before `configure-google-idp` completed and you had already manually registered an OAuth redirect URI, remove that redirect URI **before** running `teardown` on a script-created site, because `teardown` has no recorded Google IdP state and may delete the script-created site without prompting.

- **Option A: Dedicated Cloud Run service created by this orchestrator.** Run initial teardown without `--confirm-oauth-redirect-removed` to clear IAP, delete the verified owned Cloud Run service, remove the owned tenant and deployment-added `authorizedDomains`, and evaluate the Hosting site release guards above:

```bash
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
  --state-dir "${STATE_DIR}" \
  --delete-service)
```

- **Option B: Preexisting Cloud Run service rolled back to Cloud IAM mode.** First restore Cloud IAM mode and verify the restored IAM policy baseline (never pass `--confirm-iam-access-verified` or `--confirm-oauth-redirect-removed` on the initial rollback). Interactive TTY sessions prompt in place after the IAM rollout so you can test browser access before continuing; non-interactive (`--yes`) invocations always pause at `paused_for_iam_verification` (`awaiting_iam_verification`) even if `--confirm-iam-access-verified` was supplied prematurely:

```bash
# Step 1: Clear GCIP settings, restore backed-up IAM policy, and redeploy in iam mode
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
  --state-dir "${STATE_DIR}" \
  --restore-iam-member "user:<existing-unconditional-principal>")
```

After verifying in a browser that an authorized Cloud IAM user can load Cloudbank, resume teardown to remove the owned tenant and deployment-added `authorizedDomains`:

```bash
# Step 2: Resume destructive tenant/domain cleanup after live browser IAM verification
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
  --state-dir "${STATE_DIR}" \
  --restore-iam-member "user:<existing-unconditional-principal>" \
  --confirm-iam-access-verified)
```

- **Final Hosting site release (only when `teardown` returned `hosting_retained_pending`):** Open Google Cloud Console, remove `https://<isolated-hosting-site-id>.web.app/__/auth/handler` from every OAuth 2.0 Web client that references it, verify the redirect URI is gone, and then run one final teardown pass with `--confirm-oauth-redirect-removed` (which checks live `authorizedDomains` via `manage_gcip_users.py list-authorized-domains` before deleting a script-created site and marking `teardown_stage` `complete`):

```bash
# Dedicated service path (Option A):
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
  --state-dir "${STATE_DIR}" \
  --delete-service \
  --confirm-oauth-redirect-removed)
```

```bash
# Preexisting IAM-rollback path (Option B):
(cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
  --state-dir "${STATE_DIR}" \
  --restore-iam-member "user:<existing-unconditional-principal>" \
  --confirm-iam-access-verified \
  --confirm-oauth-redirect-removed)
```

**Retry, recovery & state lifecycle rules:**
- **Partial failure before first successful cutover (`committed_policy` not yet set):** Retry `deploy` with the **same** `--state-dir` and original inputs so provisioned accounts, Hosting site ownership, and tenant ownership are reconciled rather than duplicated in a fresh directory. To abandon a failed pre-cutover attempt where Cloud Run was never modified, run `teardown --state-dir "${STATE_DIR}"` with neither `--delete-service` nor `--restore-iam-member`. If an initial `deploy_cloud_run.sh` call failed ambiguously after modifying Cloud Run or IAP without recording `committed_policy`, `teardown` stops untouched and directs you to inspect live Cloud Run/IAP ownership manually before taking action.
- **Once teardown starts (`teardown_mode` or `teardown_stage` is set):** `deploy` and `add-users` are blocked for that directory; finish resuming `teardown`. Once `teardown_stage` reaches `complete`, repeated `teardown` calls are safe no-ops and any new deployment must use a fresh `--state-dir`.

#### Manual Step-by-Step Reference (`manage_gcip_users.py` & `deploy_cloud_run.sh`)

If you prefer executing each step manually, set shared shell variables once so every preflight, cutover, and rollback command targets the exact same resource. Create a fresh owner-only state directory outside this Git checkout once per deployment attempt, and retain that original directory path for retries and rollback rather than re-running preflight over it:

```bash
PROJECT="<your-gcp-project-id>"
REGION="europe-west1"
SERVICE="cloudbank"
SA_EMAIL="cloudbank-proxy@${PROJECT}.iam.gserviceaccount.com"
ISOLATED_SITE="<isolated-hosting-site-id>"   # Must differ from $PROJECT

# Checked assignments before export: stops with non-zero status if lookup or mktemp fails
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)' --quiet)" && \
  [[ "$PROJECT_NUMBER" =~ ^[0-9]+$ ]] && \
  STATE_DIR="$(umask 077 && mktemp -d /secure/dir/cloudbank-gcip-XXXXXX)" && \
  [ -d "$STATE_DIR" ] && \
  CLOUD_RUN_HOST="${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app" && \
  export PROJECT PROJECT_NUMBER REGION SERVICE SA_EMAIL ISOLATED_SITE CLOUD_RUN_HOST STATE_DIR
```

0. **Go/No-Go Preflight & Non-Clobbering Owner-Only Backups (before real reviewer data or mutations):**
   Confirm explicit governance approval for storing real reviewer emails in Identity Platform and Cloud Run revision environment variables, record a concrete teardown expiry date, verify that effective organization ingress policy allows Direct IAP on Cloud Run, inspect existing traffic splits, tags, and `roles/run.invoker` bindings, and write validated, non-clobbering `0600` backups (including the current Cloud IAM IAP policy needed for rollback). Running inside a `set -euo pipefail` subshell ensures any failed or empty/non-object JSON export aborts immediately without running later exports or truncating original rollback snapshots:
   ```bash
   (
     set -euo pipefail
     [[ "${PROJECT_NUMBER:-}" =~ ^[0-9]+$ ]] || { echo "Numeric PROJECT_NUMBER is required" >&2; exit 1; }
     [ -n "${STATE_DIR:-}" ] && [ -d "$STATE_DIR" ] || { echo "Usable STATE_DIR is required" >&2; exit 1; }

     gcloud resource-manager org-policies describe constraints/run.allowedIngress \
       --project="$PROJECT" --effective --quiet

     save_json_backup() {
       local dest="$1"; shift
       if [ -e "$dest" ]; then
         echo "Refusing to overwrite existing backup: $dest" >&2
         return 1
       fi
       local tmp
       tmp="$(umask 077 && mktemp "${dest}.tmp.XXXXXX")"
       if "$@" > "$tmp" && jq -se 'length == 1 and (.[0] | type == "object")' "$tmp" >/dev/null; then
         chmod 600 "$tmp"
         mv -n "$tmp" "$dest"
         [ -f "$dest" ] && [ ! -e "$tmp" ]
       else
         rm -f "$tmp"
         return 1
       fi
     }

     save_json_backup "${STATE_DIR}/run-service-backup.json" \
       gcloud run services describe "$SERVICE" --project="$PROJECT" --region="$REGION" --format=json --quiet
     save_json_backup "${STATE_DIR}/run-iam-backup.json" \
       gcloud run services get-iam-policy "$SERVICE" --project="$PROJECT" --region="$REGION" --format=json --quiet
     save_json_backup "${STATE_DIR}/iap-settings-backup.json" \
       gcloud iap settings get --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
     save_json_backup "${STATE_DIR}/iap-iam-backup.json" \
       gcloud iap web get-iam-policy --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
   )
   ```
   Abort if `constraints/run.allowedIngress` restricts ingress to internal load-balancer-only paths that block Direct IAP, if any backup export fails, or if `run-iam-backup.json` contains `allUsers` or `allAuthenticatedUsers` on `roles/run.invoker`.

1. **Reserve and verify the isolated secondary Firebase Hosting site FIRST:**
   List existing Hosting sites and create your dedicated secondary site (distinct from `$PROJECT`) **before** authorizing its hostname in Identity Platform or registering OAuth redirect URIs, so you verify ownership of `${ISOLATED_SITE}.web.app` first:
   ```bash
   npx --yes firebase-tools hosting:sites:list --project "$PROJECT"
   npx --yes firebase-tools hosting:sites:create "$ISOLATED_SITE" --project "$PROJECT"
   ```

2. **Create and harden the tenant (`ensure-tenant`):**
   Snapshots the initial Identity Platform project configuration to `--backup-file`, verifies `allowDuplicateEmails` is `false`, enables multi-tenancy, appends only missing deployment hostnames to `authorizedDomains` while journaling the exact delta to `--manifest-file`, and configures the tenant with `allowPasswordSignup: true`, `enableEmailLinkSignin: false`, `enableAnonymousUser: false`, `disabledUserSignup: true`, and `disabledUserDeletion: true`. Because `gcip-iap` checks `authorizedDomains` for both the sign-in page origin (`${ISOLATED_SITE}.web.app`) and the IAP redirect URL hostname (typically `iap.googleapis.com` or the Cloud Run host, with zero wildcard entries), include `${ISOLATED_SITE}.web.app`, `${CLOUD_RUN_HOST}`, and `iap.googleapis.com` (never a broad parent domain); if any hostname is already authorized, `ensure-tenant` leaves it untouched in the delta manifest so teardown preserves preexisting entries. Serialize project-level `authorizedDomains` updates across operators because Identity Platform `projects.updateConfig` has no optimistic concurrency check.
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py ensure-tenant \
     --project "$PROJECT" \
     --authorized-domains "${ISOLATED_SITE}.web.app,${CLOUD_RUN_HOST},iap.googleapis.com" \
     --backup-file "${STATE_DIR}/gcip-config-backup.gcip-state.json" \
     --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json")
   export TENANT_ID="<tenant-id-from-ensure-tenant-output>"
   ```

3. **Choose authentication providers (`password,google.com` or password-only):**
   Keep the exact same provider selection across Identity Platform, `cloudbank/auth_ui`, and `deploy_cloud_run.sh` (note that `deploy_cloud_run.sh` and `cloudbank/proxy` default to `password,google.com` if `--iap-allowed-providers` is omitted):
   - **Both Email/Password and Google Sign-In:** set `export PROVIDERS="password,google.com"`, run `configure-google-idp` (reading the OAuth client secret via `--client-secret-name` or `--client-secret-stdin`), and add the printed Authorized Redirect URI (`https://${ISOLATED_SITE}.web.app/__/auth/handler`) to your OAuth 2.0 Web client:
     ```bash
     export PROVIDERS="password,google.com"
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py configure-google-idp \
       --project "$PROJECT" \
       --tenant-id "$TENANT_ID" \
       --client-id "<oauth-client-id>.apps.googleusercontent.com" \
       --auth-domain "${ISOLATED_SITE}.web.app" \
       --client-secret-name "<secret-name>")
     ```
   - **Password-only deployment:** skip `configure-google-idp` and set `export PROVIDERS="password"` so `cloudbank/auth_ui` omits `browserPopupRedirectResolver` and external Google script/frame CSP origins while the proxy rejects `google.com` assertions.

4. **Pre-provision invited accounts and build the proxy allowlist file:**
   Because `disabledUserSignup: true` blocks self-registration for both Email/Password and Google Sign-In, pre-provision each account from owner-only (`0600`) newline-delimited email files outside this checkout (blank lines and `#` comments are ignored):
   - `provision-user` creates Email/Password accounts with an unlogged throwaway password and sends an Identity Platform `PASSWORD_RESET` email (`returnOobLink: false`) so setting a password proves mailbox ownership (`email_verified: true`).
   - `provision-google-user` (only when `google.com` is enabled) pre-provisions an unverified tenant record for trusted Google-hosted accounts under `allowDuplicateEmails: false` so Google Sign-In links cleanly without admin-asserted verification. If a managed Google domain does not auto-link under `disabledUserSignup: true`, run `send-reset` explicitly for that user to switch them onto the verified Email/Password flow without relaxing `disabledUserSignup: true`.
   - Combine every intended reviewer's email address from both provisioning files into the proxy grant file (`allowed-emails.txt`, mode `0600`). Use `--iap-allowed-domains` only for deliberate whole-domain grants, and use `--iap-denied-emails-file` (mode `0600`) to override a domain grant for a specific individual.
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py provision-user \
     --project "$PROJECT" \
     --tenant-id "$TENANT_ID" \
     --email-file "${STATE_DIR}/external-reviewers.txt")

   if [[ ",${PROVIDERS}," == *",google.com,"* ]]; then
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py provision-google-user \
       --project "$PROJECT" \
       --tenant-id "$TENANT_ID" \
       --email-file "${STATE_DIR}/google-testers.txt")
   fi

   # Validate every selected 0600 input via gcip_common.read_emails and write allowed-emails.txt atomically
   (cd cloudbank && uv run --locked python - <<'PY'
   import os, sys
   from pathlib import Path
   sys.path.insert(0, str(Path("scripts").resolve()))
   from gcip_common import read_emails, write_private_text

   state_dir = Path(os.environ["STATE_DIR"])
   providers = {p.strip() for p in os.environ["PROVIDERS"].split(",") if p.strip()}
   inputs = [state_dir / "external-reviewers.txt"]
   if "google.com" in providers:
       inputs.append(state_dir / "google-testers.txt")

   merged = sorted(
       {
           addr
           for src in inputs
           for addr in read_emails(
               email_file=str(src),
               email_stdin=False,
               allow_multiple=True,
               build_context_root=Path.cwd(),
               label=src.name,
           )
       }
   )
   write_private_text(
       state_dir / "allowed-emails.txt",
       "\n".join(merged) + "\n",
       build_context_root=Path.cwd(),
       label="allowed-emails.txt",
   )
   PY
   )
   ```

5. **Build and deploy the isolated sign-in UI (`cloudbank/auth_ui`):**
   Export all six `VITE_AUTH_*` variables (using the same provider selection) plus `FIREBASE_HOSTING_SITE`, build, render gitignored `firebase.json` and `.firebaserc` (verified against the build manifest SHA-256), and deploy strictly to the secondary site (see [`cloudbank/auth_ui/README.md`](../../cloudbank/auth_ui/README.md)):
   ```bash
   export VITE_AUTH_API_KEY="<firebase-public-web-api-key>"
   export VITE_AUTH_DOMAIN="${ISOLATED_SITE}.web.app"
   export VITE_AUTH_PROJECT_ID="$PROJECT"
   export VITE_AUTH_TENANT_ID="$TENANT_ID"
   export VITE_AUTH_APP_URL="https://${CLOUD_RUN_HOST}/"
   export VITE_AUTH_ALLOWED_PROVIDERS="$PROVIDERS"
   export FIREBASE_HOSTING_SITE="$ISOLATED_SITE"

   (cd cloudbank/auth_ui && npm run build && npm run render:hosting-config && \
     npx --yes firebase-tools deploy --only "hosting:${ISOLATED_SITE}")
   ```

6. **Deploy Cloud Run and enable scoped IAP `gcipSettings`:**
   Pass the exact same `--iap-allowed-providers "$PROVIDERS"` and the complete grant policy (`--iap-allowed-emails-file`, plus optional `--iap-allowed-domains` and `--iap-denied-emails-file`). Expect a brief temporary access denial window during forward cutover as well, because Cloud Run rolls out the `gcip`-mode container (which rejects IAM assertions) before `set-iap-gcip` updates IAP settings. Every redeploy replaces the container's entire environment-variable policy, so always pass the complete desired allowlists, provider list, and any active `--iap-denied-emails-file` on subsequent updates. In `gcip` mode, `deploy_cloud_run.sh` verifies that the canonical deterministic hostname (`${CLOUD_RUN_HOST}`) is advertised in the live service URLs and prints only `https://${CLOUD_RUN_HOST}`; share only that canonical URL with reviewers (do not substitute Cloud Run's legacy hash alias, which is excluded from `cloudbank/auth_ui`'s strict `connect-src` CSP):
   ```bash
   ./cloudbank/scripts/deploy_cloud_run.sh \
     --project "$PROJECT" \
     --region "$REGION" \
     --service "$SERVICE" \
     --service-account "$SA_EMAIL" \
     --iap-auth-mode gcip \
     --gcip-tenant-id "$TENANT_ID" \
     --gcip-login-page-uri "https://${ISOLATED_SITE}.web.app/?apiKey=${VITE_AUTH_API_KEY}" \
     --iap-allowed-emails-file "${STATE_DIR}/allowed-emails.txt" \
     --iap-allowed-providers "$PROVIDERS" \
     --route-all-traffic \
     --clear-revision-tags \
     --yes
   ```

What `deploy_cloud_run.sh` enforces across both modes:
- Validates non-placeholder project/app IDs, explicit `--service-account`, absence of `PROXY_AUTH_TOKEN`, and strict separation between `iam` flags (`--iap-members`, `--iap-domains`, `--iap-oauth-*`) and `gcip` flags (`--gcip-*`, `--iap-allowed-*`, `--iap-denied-*`).
- Refuses raw email CLI flags (`--iap-allowed-emails`, `--iap-denied-emails`), enforces `0600`/`0400` regular non-symlink email files outside `cloudbank/` (or stdin for at most one email file), and refuses an empty `--iap-denied-emails-file`.
- Checks `gcloud run services get-iam-policy` before cutover and aborts if `allUsers` or `allAuthenticatedUsers` appears on `roles/run.invoker`.
- Builds via Cloud Build into Artifact Registry, deploys with `--no-allow-unauthenticated`, `--iap`, `--session-affinity`, `--max-instances=1`, `--concurrency=80`, `--timeout=3600`, and `PROXY_MAX_SESSION_SECONDS=3300` using a `0600` `--env-vars-file` YAML, and reconciles additional `run.googleapis.com/urls` hostnames when needed.
- Verifies `.status.latestReadyRevisionName` is ready and checks that 100% of Cloud Run traffic (with zero stale revision tags) points to the final deployed revision before mutating IAP settings; stale splits or tags abort by default unless `--route-all-traffic` (and `--clear-revision-tags` when tags exist) is passed explicitly.
- In `gcip` mode, invokes `manage_gcip_users.py set-iap-gcip` to apply a scoped `updateMask` `PATCH` (`iapSettings.accessSettings.gcipSettings.tenantIds,iapSettings.accessSettings.gcipSettings.loginPageUri`) and verifies read-back preservation of unrelated IAP fields (`oauthSettings`, `corsSettings`, `reauthSettings`, `applicationSettings`).
- In `iam` mode, reads current IAP settings first and refuses to deploy an `iam`-mode revision while `gcipSettings` is still active on IAP so a mismatched IAM revision cannot roll out under active GCIP assertions.

### Revocation, Rollback & Teardown (`gcip` Mode)

- **Revoking an individual user:** `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_ALLOWED_DOMAINS` use OR semantics, so removing an email from `PROXY_IAP_ALLOWED_EMAILS` does not block access while its domain stays in `PROXY_IAP_ALLOWED_DOMAINS` (and vice versa). When using `deploy_cloud_run.sh` directly, remove every matching grant or add the exact address to `--iap-denied-emails-file` (`PROXY_IAP_DENIED_EMAILS` overrides both allowlists) and redeploy with the complete desired policy and 100% traffic on the updated revision; when using `deploy_gcip_iap.py`, remember that `deploy` and `add-users` union saved and supplied email allowlists, so revoke via `deploy_gcip_iap.py deploy --state-dir <state-dir> --iap-denied-emails-file <complete-deny-list>` (see the Automated Orchestrator section above) rather than omitting an email or mixing manual `deploy_cloud_run.sh` edits against stale orchestrator state. Disabling a user with `manage_gcip_users.py disable-user` prevents new sign-ins immediately and fails token refresh after the current ID token expires (up to roughly one hour). Already-open `/ws/agent` WebSockets stay connected until disconnect, idle timeout, `PROXY_MAX_SESSION_SECONDS`, or old revision termination; drain or delete the prior Cloud Run revision to cut off an active socket immediately.
- **Rolling back to `iam` mode and tearing down in required order:** Expect a brief temporary access denial window between clearing IAP `gcipSettings` (step 1) and completing the `iam`-mode Cloud Run rollout (step 2), because the `gcip` container rejects IAM assertions and `deploy_cloud_run.sh --iap-auth-mode iam` requires `gcipSettings` to be cleared first. Run all steps against the same `$PROJECT`, `$PROJECT_NUMBER`, `$REGION`, `$SERVICE`, `$SA_EMAIL`, `$TENANT_ID`, `$ISOLATED_SITE`, and `$STATE_DIR`:
  1. Clear IAP `gcipSettings` (preserving unrelated IAP fields via `updateMask`) and restore the service-scoped Cloud IAM IAP policy backed up in Step 0 (if the backup's concurrency tag is stale due to intervening IAM edits, re-read the live policy via `gcloud iap web get-iam-policy` and update it cleanly before calling `set-iam-policy`):
     ```bash
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py clear-iap-gcip \
       --project "$PROJECT" \
       --project-number "$PROJECT_NUMBER" \
       --region "$REGION" \
       --service "$SERVICE" \
       --yes)

     gcloud iap web set-iam-policy "${STATE_DIR}/iap-iam-backup.json" \
       --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --quiet
     ```
  2. Redeploy the same Cloud Run service in `iam` mode without widening its original IAM grants. Because `deploy_cloud_run.sh --iap-auth-mode iam` adds an unconditional `roles/iap.httpsResourceAccessor` binding for every `--iap-members` or `--iap-domains` argument, first inspect `${STATE_DIR}/iap-iam-backup.json` and pass **only** an explicitly selected, already-authorized unconditional principal (`user:...` or `group:...` with no IAM condition) from that backup; do not assume a whole domain or widen a conditional binding. If the backed-up policy contains only conditional bindings and no unconditional principal, do not widen it with `--iap-members`; restore the prior IAM-mode revision and traffic via a reviewed Cloud Run rollback instead:
     ```bash
     # Pass ONLY an already-authorized unconditional principal from iap-iam-backup.json
     ./cloudbank/scripts/deploy_cloud_run.sh \
       --project "$PROJECT" \
       --region "$REGION" \
       --service "$SERVICE" \
       --service-account "$SA_EMAIL" \
       --iap-auth-mode iam \
       --iap-members "user:<existing-unconditional-principal>" \
       --route-all-traffic \
       --yes

     # Verify final IAM bindings and confirm live IAM access BEFORE destructive teardown
     gcloud iap web get-iam-policy \
       --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
     ```
     Confirm the restored IAM policy bindings match your reviewed baseline and verify an authorized IAM user can load the Cloudbank app before proceeding to steps 3 through 5.
  3. Disable or delete tenant users and delete the dedicated Identity Platform tenant:
     ```bash
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py list-users \
       --project "$PROJECT" --tenant-id "$TENANT_ID")

     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py delete-user \
       --project "$PROJECT" --tenant-id "$TENANT_ID" --uid "<user-local-id>" --yes)

     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py delete-tenant \
       --project "$PROJECT" \
       --tenant-id "$TENANT_ID" \
       --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json" \
       --yes)
     ```
  4. Remove deployment-added `authorizedDomains` and OAuth redirects, then verify both removals (never disable project-wide `allowTenants` or remove preexisting domains):
     ```bash
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py remove-authorized-domains \
       --project "$PROJECT" \
       --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json" \
       --yes)
     ```
     Next, if Google Sign-In was configured, remove `https://${ISOLATED_SITE}.web.app/__/auth/handler` from the OAuth 2.0 Web client's Authorized Redirect URIs in Google Cloud Console. Before continuing to step 5, verify that `${ISOLATED_SITE}.web.app` no longer appears in Identity Platform `authorizedDomains` and no longer appears on any OAuth client redirect URI.
  5. Delete the isolated Firebase Hosting site **only after** step 4 is verified complete:
     If a preexisting dependency requires keeping `${ISOLATED_SITE}.web.app` authorized or registered, or if either removal in step 4 fails or cannot be verified, **retain the Hosting site and stop** (releasing a Hosting site ID while it remains trusted in `authorizedDomains` or OAuth redirects creates a subdomain-takeover window). Only once both removals are verified, delete the secondary site:
     ```bash
     npx --yes firebase-tools hosting:sites:delete "$ISOLATED_SITE" --project "$PROJECT"
     ```
- **Partial-failure rollback:**
  - *Failure before any Cloud Run or IAP write* (during `ensure-tenant`, `configure-google-idp`, account provisioning, `auth_ui` deployment, or `deploy_cloud_run.sh` preflight validation): run only the applicable cleanup steps starting with step 3 (`delete-user` / `delete-tenant`) and step 4 (`remove-authorized-domains` and OAuth redirect removal/verification) using the saved `0600` manifest; `ensure-tenant` journals pending domains before mutating `authorizedDomains`, so `remove-authorized-domains --manifest-file` removes partial additions while preserving preexisting entries. Apply the exact same step 5 gate before deleting the Hosting site (if removal from `authorizedDomains` or OAuth redirects cannot be verified, or a preexisting dependency requires keeping the domain, retain the site and stop).
  - *Failure after any Cloud Run deployment/URL sync or during `set-iap-gcip` (including read-back failure after an IAP write)*: first inspect live IAP settings (`gcloud iap settings get`) and live Cloud Run serving traffic (`gcloud run services describe`). If live state cannot be determined, stop and investigate before making further changes. If `gcipSettings` is active on IAP, clear it and restore the backed-up Cloud IAM IAP policy first (step 1); then restore and verify the `iam`-mode Cloud Run service, 100% serving traffic, final IAM bindings, and live IAM access (step 2) **before** running any destructive tenant, domain, or gated Hosting teardown (steps 3, 4, and 5).

> Verification Status:
> - **Offline automated verification (checked in CI):** All repository Python, proxy, web, and `auth_ui` credential-free gates (`make check` and `make e2e`) run offline against mocked REST responses, fake `gcloud` harnesses, and localhost Playwright browsers. In particular, the consolidated Python orchestrator (`cloudbank/scripts/deploy_gcip_iap.py` and `cloudbank/scripts/gcip_deploy_state.py`) has been verified offline only via `cloudbank/tests/test_deploy_gcip_iap.py` (which executes the real `manage_gcip_users` CLI against an offline REST fake alongside mocked `gcloud`/`firebase-tools`/`deploy_cloud_run.sh` commands). Networked dependency advisory audits (`make audit`) query public PyPA/OSV and npmjs registries separately.
> - **Live operator verification:** `cloudbank/Dockerfile`, `cloudbank/auth_ui` isolated secondary Firebase Hosting deployment, `cloudbank/scripts/manage_gcip_users.py` (`ensure-tenant`, `configure-google-idp`, `provision-user`, `provision-google-user`, `set-iap-gcip`, `clear-iap-gcip`, `delete-user`, `delete-tenant`, `remove-authorized-domains`), and `cloudbank/scripts/deploy_cloud_run.sh` (both `iam` mode and `gcip` mode with `--maps-static-api-key-secret` and `--maps-static-signing-secret`) were exercised in live Google Cloud deployments, verifying real Identity Toolkit v2 `multiTenant.allowTenants` sequencing, canonical numeric project config backup handling, isolated Hosting login, and live Maps Static API rendering.
> - **Not yet run live:** End-to-end live execution of `deploy_gcip_iap.py` itself and paired live Cloud Run + CXAS `v2` QA have not yet been run.

### Strict `ui_view_state` Schema & `v3` Protocol Upgrades (Staged Rollout & Rollback)

Because `cloudbank/shared/ui_view_state.schema.json` sets `"additionalProperties": false`, `v3` removes the legacy singular rewards category adapter and the old override-reset field on `ClientLocation`, requires `ClientLocation.grantId` on numeric coordinates, and bumps `MIN_CLIENT_VERSION = 3` (`CLIENT_PROTOCOL_VERSION = 3`), follow the staged rollout and rollback order below:

1. **Snapshot rollback artefacts first:** Export a pre-upgrade CXAS backup via `cxas pull`, snapshot an immutable CXAS version via `(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json create-version <name> "" prod)`, archive the pre-upgrade golden YAML, and record the active Cloud Run revision name.
2. **Forward deploy (`v2 -> v3`), pushing CXAS `v3` first (`./push.sh --yes`):** Push the CXAS bundle and verify live `locations/eu` golden evaluations (`(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json run prod FAKE)`). Because `v3` `assist_rewards` compares strictly increasing `grant_id` values (already transmitted by `v2` clients) against `last_browser_grant_id` and emits `rewards_categories` (already accepted by `v2` proxy and web bundles), most active `v2` sessions continue cleanly during the short rollout window. One mixed-state edge case applies to an already-active `v2` session that shared browser GPS and later set a spoken override before the CXAS push: because its persisted `v2` `rewards_state` has no `last_browser_grant_id` yet, its first `v3` Rewards turn treats the existing browser grant as newly observed, clears the spoken override, and uses the browser location until the customer re-states the spoken area once.
3. **Deploy Cloud Run `v3` (`deploy_cloud_run.sh`) and route 100% single-revision traffic:** The `v3` proxy enforces `ClientStart.clientVersion >= 3` on both fresh and resumed handshakes, immediately rejecting stale `v1` and `v2` browser tabs with `ServerSessionExpired` before opening an upstream stream or accepting location/turn frames.
   - **Operational note for already-open `v2` tabs:** Pre-cutover `v2` browser tabs enter the `paused` state on `ServerSessionExpired` without displaying `session_expired.message`. Ask users with already-open tabs to reload once after cutover to load the `v3` web bundle (`v3` tabs surface `ServerSessionExpired.message` directly in both empty and populated transcripts, including an `"Update available"` reload action for future protocol upgrades).
4. **Rollback (`v3 -> v2`), rolling back Cloud Run first and CXAS second:** If rollback is required, first shift 100% Cloud Run traffic back to the previous `v2` revision and drain/terminate active `v3` WebSocket connections, then restore the pre-upgrade CXAS `v2` snapshot, and ask users with open `v3` tabs to reload so browser, proxy, and controller contracts stay aligned.

---

## 7. GitHub Actions CI & Dependabot (`.github/`)

Every pull request and `main` push runs eight credential-free jobs in `.github/workflows/ci.yml` (`cancel-in-progress` scoped to non-`main` refs so `main` builds never cancel mid-run), with every third-party action pinned to a 40-character commit SHA and `persist-credentials: false`:

| CI Job | Working Directory | Checks Executed |
| :--- | :--- | :--- |
| `privacy-and-hygiene` | Repository root | Runs `make hygiene` (untracked config/Hosting/GCIP state checks, placeholder check, PyPI/npmjs lockfile host allowlists across `web` and `auth_ui`, and zero internal leak patterns across tracked and untracked non-ignored files). |
| `agent` | `cloudbank` | Python `3.12`, `uv sync --locked`, `sync_shared.py --check`, `ruff check .`, `pyright`, `cxas lint` (`E001`-`E011`), `audit_agent.py`, `pytest -v`. |
| `proxy` | `cloudbank/proxy` | Python `3.12`, `uv sync --locked`, `ruff check .`, `pyright`, `pytest -v`. |
| `web` | `cloudbank/web` | `npm ci`, `npm test` (Vitest), `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm run build`. |
| `auth-ui-check` | `cloudbank/auth_ui` | Node `22`, `npm ci`, `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm test` (Vitest), `npm run build:ci`, `npm audit --audit-level=high`, Playwright Chromium E2E, CSP, and `@axe-core/playwright` checks. |
| `e2e` | `cloudbank/{proxy,web}` | Python `3.12` + Node `22`, installs proxy + web + Chromium, builds `vite`, and runs Playwright + `@axe-core/playwright` (`npm run test:e2e`, covering local, token, and hosted GCIP flows). |
| `python-audit` | `cloudbank`, `cloudbank/proxy` | Python `3.12`, exports locked requirements, and runs locked `uv run --locked pip-audit` against PyPA / OSV advisories. |
| `web-audit` | `cloudbank/web` | Runs `npm audit --audit-level=high` in an isolated advisory job. |

`.github/dependabot.yml` monitors `/cloudbank/web` (`npm`), `/cloudbank/auth_ui` (`npm`), `/cloudbank` (`uv`), `/cloudbank/proxy` (`uv`), and `/` (`github-actions`) weekly. Both npm entries ignore `version-update:semver-major` for `typescript` (until `typescript-eslint` widens its peer range) and `@types/node` (so Node.js type definitions move together with `.nvmrc` and `cloudbank/Dockerfile`), and `/cloudbank/auth_ui` also gates `version-update:semver-major` for `firebase` so major Firebase upgrades are validated deliberately against `gcip-iap` E2E tests. Because hosted Dependabot `uv` runners may bump the `uv.lock` format revision (`revision = 5`) ahead of workstation `uv 0.11+` installs (`revision = 3`), prefer applying `uv` upgrades locally with `uv lock --default-index https://pypi.org/simple --upgrade-package <name>` inside `cloudbank/` or `cloudbank/proxy/` followed by `make check`.
