# Developer Workflow & CI/CD Guide

This guide covers local environment setup via the root `Makefile`, the zero-warning verification gates, shared callback and evaluation synchronisation, localhost and Cloud Run Direct IAP proxy hardening, CXAS bundle deployment via `./cloudbank/push.sh` and `manage_app.py`, single-origin Cloud Run Direct IAP deployment via `./cloudbank/scripts/deploy_cloud_run.sh`, and SHA-pinned GitHub Actions CI.

## 1. Local Setup

Prerequisites:
- Python `3.11+` and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Node.js `22.13+` (see `cloudbank/web/.nvmrc`)
- `jq` (used by `cloudbank/push.sh`)

Install all locked Python and Node dependencies from committed public PyPI and npm lockfiles:

```bash
# Offline bootstrap (zero GCP credentials required)
make install
```

Both `cloudbank/pyproject.toml` and `cloudbank/proxy/pyproject.toml` use PEP 735 `[dependency-groups]` and pin `[[tool.uv.index]]` to `https://pypi.org/simple` so `uv.lock` resolves exclusively to public PyPI registries.

---

## 2. Local Verification Gates (`make check` & `make e2e`)

Run `make check` before committing or deploying. Every gate runs offline with zero GCP credentials, and `.github/workflows/ci.yml` enforces the exact same commands on every pull request:

```bash
# Run lint, test, production build, and privacy/lockfile hygiene gates together
make check

# Or invoke individual gates in isolated subshells:
# Gate 1: CXAS structural & evaluation lint (from cloudbank/ WITHOUT --app-dir so E001-E011 run), Composite v2 audit, shared sync, Ruff, Pyright
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report)
(cd cloudbank && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright)

# Gate 2: Offline Python agent suite (bundle AST/schema checks, controllers, state matrix, callback chains, parity, push checks)
(cd cloudbank && uv run --locked pytest -v)

# Gate 3: Bidi WebSocket proxy Ruff, Pyright, and pytest suite
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)

# Gate 4: Web unit/parity/state-machine tests, TypeScript check, zero-warning ESLint, and production build
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)

# Gate 5: Live-browser Playwright + axe-core WCAG 2.1 AA end-to-end suite
make e2e
```

> Zero-Warning Policy: `cxas lint`, Ruff, Pyright, TypeScript, and ESLint (`--max-warnings 0`) treat warnings as blockers. Edit shared callbacks (`capture_utterance`, `release_line`) in `cloudbank/cxas_shared/callbacks/`, shared controller helpers in `cloudbank/cxas_shared/controller_common.py`, canonical polyline helpers in `cloudbank/cxas_shared/polyline_utils.py`, official help hosts in `cloudbank/shared/official_help_hosts.json`, local rewards merchants in `cloudbank/shared/rewards_merchants.json`, and persona fixtures in `cloudbank/shared/personas/*.json`, then run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)` so all five agents, controller common regions, `maps_static_url.py`, Google Maps fakes, multi-turn rewards examples, and evaluation snapshots stay byte-identical.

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

`make hygiene` (invoked directly by the `privacy-and-hygiene` job in `.github/workflows/ci.yml` with zero duplicated script logic) verifies that `cloudbank/gecx-config.json` is never tracked in Git, verifies that `cloudbank/gecx-config.example.json` retains `<your-gcp-project-id>` and `<your-maps-mcp-service-account>` placeholders and `cloudbank/shared/rewards_merchants.json` keeps `catalog_mode: "sample_demo"`, validates that every URL in `cloudbank/uv.lock`, `cloudbank/proxy/uv.lock`, and `cloudbank/web/package-lock.json` points to public PyPI or npmjs hosts, and scans all tracked files (`git ls-files`) for internal domains, shortlinks, legacy product names, or workstation paths.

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
- Vite Upstream Override & Server-Side Auth Injection: `cloudbank/web/vite.config.ts` proxies `/ws/agent` and `/api/maps` to `ws://127.0.0.1:8765` / `http://127.0.0.1:8765` by default (`VITE_PROXY_TARGET` overrides Vite's server-side upstream URL) and injects `x-proxy-token` server-side whenever `PROXY_AUTH_TOKEN` is set so bearer secrets never enter browser JavaScript. When running `vite preview` manually on `http://127.0.0.1:4173`, explicitly include `http://127.0.0.1:4173` in `PROXY_ALLOWED_ORIGINS`. `proxy/__main__.py` honors `PORT` only when `PROXY_PORT` is unset and `K_SERVICE` is non-empty, preserving `8765` in local shells.
- Stateless Direct Google Static Map URL Builder (`POST /api/maps/static-url`): validates `merchantIds` strictly against server-owned `cloudbank/shared/rewards_merchants.json` (max 6 IDs), up to 6 walking polylines (arrival leg plus up to 5 inter-stop legs) progressively compacted with bounded-error RDP simplification via synced `cxas_shared/polyline_utils.py` to stay under the `8,192`-character signed URL cap, and optional 3-decimal origin (included only when `showOriginPin: true`, covering either opt-in browser GPS pins or confirmed spoken/city itinerary anchors). Returns `200 {"url": null}` (`Cache-Control: no-store`) when `PROXY_MAPS_STATIC_API_KEY` is unset so offline dev and E2E render the editorial SVG fallback cleanly; otherwise returns a direct `https://maps.googleapis.com/maps/api/staticmap?...` URL (optionally HMAC-SHA1 signed via `PROXY_MAPS_STATIC_SIGNING_SECRET`) without proxying or caching map bytes. For live Static Maps during local development, use a separate localhost-only API key restricted strictly to `static-maps-backend.googleapis.com` and `http://localhost:5173/*` / `http://127.0.0.1:5173/*` (never widen the production Cloud Run key's HTTPS referrers to `localhost`).
- Server-Owned Personas & `(persona, iap_sub)` Session Binding: loads `cloudbank/shared/personas/{persona}.json` on the server, derives `first_name` from `snapshot.user.first_name`, records `(persona, iap_sub)` bindings only after upstream connection succeeds (logging `sub` only), enforces `PROXY_MAX_SESSIONS_PER_USER` (`2` default) in IAP mode, skips variable re-seeding only on verified active resumes for the same `persona` and `iap_sub`, mints a fresh server UUID (`is_resume=False`) when a `sessionId` is unrecognized, cross-user, or post-restart, and seeds `Relay._max_ui_seq` from `lastUiSeq`.
- Loopback Peer, ASGI Host, Direct IAP, Static CSP, Frame & Lifetime Guards: runs Uvicorn with `proxy_headers=False`, fails closed at startup if `PROXY_ALLOW_REMOTE=1` or non-loopback `PROXY_HOST` lacks `PROXY_AUTH_TOKEN` or a valid `PROXY_IAP_AUDIENCE` (requiring `PROXY_IAP_AUDIENCE` whenever `PROXY_STATIC_DIR` is combined with remote/non-loopback exposure, and enforcing both checks if both are configured), validates HTTP/WebSocket `Host` headers cleanly in `_ProxyTrustedHostMiddleware` (zero `*` wildcard support) before pure ASGI `_ProxyIapMiddleware` (`ES256` `x-goog-iap-jwt-assertion` verification, exempting only exact HTTP `/health`), enforces exact `Origin` (`PROXY_ALLOWED_ORIGINS`), disables `/docs`, `/redoc`, and `/openapi.json` with `redirect_slashes=False`, serves `/` and `/assets/*` (`GET`/`HEAD`) with a startup-validated HTTP Content Security Policy (`frame-ancestors 'none'`) when `PROXY_STATIC_DIR` is set, rejects binary frames (`1003`), caps PCM16 audio frames at `64 KB` (`87,384` base64 chars) and disconnects after `5` malformed frames (`1008`), caps concurrent sessions via `asyncio.Semaphore` (`PROXY_MAX_SESSIONS`), resets `PROXY_MAX_IDLE_SECONDS` (`900 s`) strictly on `ClientText`, non-empty speech transcripts, or `sessionOutput` events, and enforces `PROXY_MAX_SESSION_SECONDS` (`3600 s` default, `3300 s` in Cloud Run).
- IAP Session-Expiry Detection in `cloudbank/web`: after a pre-`ready` WebSocket close, the browser probes same-origin `/health` with `X-Requested-With: XMLHttpRequest` and `redirect: 'manual'`, halting automatic reconnects and prompting a page reload if Direct IAP responds with `401`, `403`, or an opaque redirect.
- Cloud Shell & GitHub Codespaces: keep **both** the proxy port (`8765`) and Vite's dev-server port (`5173`) set to **Private** (authenticated to your account), because Vite proxies `/ws/agent` to `127.0.0.1:8765` over loopback while forwarding the workspace `Origin` header (`WEB_HOST` or `CODESPACE_NAME`).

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

# Deploy, sync goldens, and snapshot an immutable CXAS version
(cd cloudbank && ./push.sh --yes --create-version v-release-1)
```

What `./push.sh` enforces in chronological order:
1. Confirms `OVERWRITE` intent whenever the resolved target matches `prod` (`--yes` or interactive terminal prompt, whether invoked as `prod`, app display name, UUID, or full resource path).
2. Runs `scripts/sync_shared.py --check`, `uv run --locked cxas lint`, `scripts/audit_agent.py`, and `uv run --locked pytest -v` in sequence.
3. Runs `scripts/manage_app.py --config "${CONFIG_FILE}" push "${TARGET}"`, which imports `cxas_app/Cloudbank` with `conflict_strategy="OVERWRITE"`, fails closed on any `ImportAppResponse.warnings`, and calls `verify_expected_tools` so neither missing tools nor orphaned legacy tools remain on the server.
4. Runs `scripts/run_golden_evals.py --config "${CONFIG_FILE}" sync "${TARGET}"`, compiling multi-agent turns in execution order (`toolCall -> agentResponse -> agentTransfer`) to re-populate server-side evaluations cleared by `OVERWRITE`.
5. Optionally snapshots an immutable version via `scripts/manage_app.py --config "${CONFIG_FILE}" create-version`.

To inspect versions, manage channel deployments, or execute live platform NAIVE golden evaluations:

```bash
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-versions prod)
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-deployments prod)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json run prod FAKE)
```

---

## 6. Deploying a Single-Origin Demo to Cloud Run Behind Direct IAP (`cloudbank/scripts/deploy_cloud_run.sh`)

To host a shared demo without a Global External Application Load Balancer, `cloudbank/Dockerfile` packages the compiled React SPA (`cloudbank/web/dist`) and `cloudbank/proxy` into a single non-root container (`PROXY_STATIC_DIR=/app/web/dist`, listening on Cloud Run's injected `PORT` when `K_SERVICE` is set) so HTML, `AudioWorklet` modules, WebSockets (`wss://<host>/ws/agent`), and Direct IAP cookies stay strictly same-origin. Both `cloudbank/.dockerignore` and `cloudbank/.gcloudignore` exclude `gecx-config.json`, `.env*`, `.venv`, and `node_modules` from build contexts and Cloud Build staging uploads.

### Required Google Cloud APIs & Runtime Service Account Permissions

`deploy_cloud_run.sh` deploys the Cloud Run service and targets the CXAS application (`CLOUDBANK_GCP_PROJECT_ID`) in the same Google Cloud project (`--project` or `gcp_project_id` in gitignored `cloudbank/gecx-config.json`). Before running `deploy_cloud_run.sh` in that project, enable these Google Cloud APIs:
1. Cloud Run Admin API (`run.googleapis.com`)
2. Cloud Build API (`cloudbuild.googleapis.com`)
3. Artifact Registry API (`artifactregistry.googleapis.com`)
4. Cloud Identity-Aware Proxy API (`iap.googleapis.com`)
5. Service Usage API (`serviceusage.googleapis.com`)
6. CX Agent Studio API (`ces.googleapis.com`)
7. Google Maps MCP API (`mapstools.googleapis.com`, plus `gcloud beta services mcp enable mapstools.googleapis.com` when required in your project) for live Local Rewards places, routes, and weather
8. Maps Static API (`static-maps-backend.googleapis.com`) when rendering live Google Static Maps on the Rewards screen
9. Secret Manager API (`secretmanager.googleapis.com`), required when passing `--maps-static-api-key-secret` / `--maps-static-signing-secret` or custom IAP OAuth credentials (`--iap-oauth-client-id` and `--iap-oauth-secret-name`)

For live Google Maps MCP calls from CX Agent Studio, reuse the dedicated least-privilege service account configured before pushing (`maps_mcp_service_account` in gitignored `cloudbank/gecx-config.json` or `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`, with `roles/mcp.toolUser` on `--project` and `roles/iam.serviceAccountTokenCreator` granted to `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`). For live Static Maps on Cloud Run, provision a separate optional production API key restricted strictly to `static-maps-backend.googleapis.com` and exact HTTPS `.run.app` HTTP referrers (never adding `localhost`), store it in Secret Manager without a trailing newline, and pass `--maps-static-api-key-secret <name>` (plus optional `--maps-static-signing-secret <name>` for server-side URL signing). On a fresh service with no prior Maps secret bindings, omitting both flags uses the offline SVG fallback. Because `deploy_cloud_run.sh` binds `roles/secretmanager.secretAccessor` on those secrets only and applies them with `--update-secrets` to preserve unrelated bindings on the Cloud Run service, omitting the flags on an already-configured service does **not** remove existing `PROXY_MAPS_STATIC_API_KEY` or `PROXY_MAPS_STATIC_SIGNING_SECRET` bindings; to disable Static Maps on an existing service without affecting unrelated secrets, explicitly remove only those two bindings via `gcloud run services update <service> --region=<region> --remove-secrets=PROXY_MAPS_STATIC_API_KEY,PROXY_MAPS_STATIC_SIGNING_SECRET`. Keep a separate localhost-only dev key if you want live Static Maps on `http://localhost:5173`.

Create a dedicated least-privilege runtime service account in that project (`deploy_cloud_run.sh` refuses default Compute Engine `-compute@developer.gserviceaccount.com` and App Engine `@appspot.gserviceaccount.com` service accounts). Because `cloudbank/proxy` sends `x-goog-user-project`, the runtime service account requires both `roles/serviceusage.serviceUsageConsumer` and the CX Agent Studio session role on `--project`: passing `--cxas-role` (for example `--cxas-role roles/ces.client`) binds both roles on `--project`, whereas omitting `--cxas-role` leaves project IAM untouched so you must grant both roles by hand (and if you later point `CLOUDBANK_GCP_PROJECT_ID` at a separate CXAS project manually, grant the CXAS session role in that project by hand as well).

### Running `deploy_cloud_run.sh`

```bash
# Deploy with organization-internal Direct IAP access and Secret Manager Maps Static API key
./cloudbank/scripts/deploy_cloud_run.sh \
  --service-account cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com \
  --maps-static-api-key-secret cloudbank-maps-static-api-key \
  --iap-domains example.com \
  --iap-members user:alice@example.com,group:banking-demo@example.com \
  --yes

# Optional: apply a custom OAuth client from Secret Manager (pass a bare secret name; the script always reads version 'latest' in --project)
./cloudbank/scripts/deploy_cloud_run.sh \
  --service-account cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com \
  --iap-members user:external-reviewer@example.com \
  --iap-oauth-client-id <oauth-client-id>.apps.googleusercontent.com \
  --iap-oauth-secret-name <secret-name> \
  --yes
```

What `deploy_cloud_run.sh` enforces:
- Validates non-placeholder project/app IDs, explicit `--service-account`, non-empty `--iap-members` / `--iap-domains` (refusing `allUsers` and `allAuthenticatedUsers`), and absence of `PROXY_AUTH_TOKEN`.
- Resolves the numeric project number to compute the exact IAP audience (`/projects/<PROJECT_NUMBER>/locations/<REGION>/services/<SERVICE_NAME>`) and deterministic `.run.app` hostname (`<service>-<project_number>.<region>.run.app`) up front, writing comma-safe YAML via `--env-vars-file` with bare `PROXY_ALLOWED_HOSTS`, `https://` `PROXY_ALLOWED_ORIGINS`, and `PROXY_MAX_SESSION_SECONDS=3300` (below `--timeout=3600`).
- Builds the image via Cloud Build into Artifact Registry and deploys Cloud Run with `--no-allow-unauthenticated`, `--iap`, `--session-affinity`, `--max-instances=1`, `--concurrency=80`, and `--timeout=3600` (keeping Cloud Run's default TCP startup probe so internal probe `Host` headers never collide with `_ProxyTrustedHostMiddleware`).
- Provisions the IAP Service Agent (`gcloud beta services identity create --service=iap.googleapis.com`), binds `roles/run.invoker` (`--condition=None`), reconciles any additional `.run.app` URLs from `run.googleapis.com/urls` via a second `gcloud run services update --env-vars-file` pass when needed, optionally applies custom IAP OAuth settings, and binds each `--iap-domains` / `--iap-members` principal with `roles/iap.httpsResourceAccessor` (`--resource-type=cloud-run --condition=None`).

> Verification Status: `cloudbank/Dockerfile` and `cloudbank/scripts/deploy_cloud_run.sh` passed offline verification (`cloudbank/tests/test_docs_and_pipeline_integrity.py` fake `gcloud` harness, offline multi-stage layout checks, and Playwright E2E serving `web/dist` directly from `proxy.main:app` with `PROXY_STATIC_DIR=dist`) and were previously exercised live on the prior 5-agent deployment (Cloud Build assembly, Cloud Run Direct IAP deploy with `--no-allow-unauthenticated` and `--iap`, `--maps-static-api-key-secret` via `--update-secrets`, IAP unauthenticated redirect gate, and clean Uvicorn startup). The latest Conversational-First Local Rewards v2 changes passed offline gates (`make check` and `make e2e`) only, with paired live Cloud Run + CXAS `v2` cutover, live `locations/eu` golden revalidation, and authenticated browser and live voice QA outstanding.

### Strict `ui_view_state` Schema & `v2` Protocol Upgrades (Paired Cutover)

Because `cloudbank/shared/ui_view_state.schema.json` sets `"additionalProperties": false`, `v2` readers require `rewards_location_grant_id` on browser-sourced updates, and updated merchant reward variants apply to shared merchant IDs, never run a mixed `v1`/`v2` Cloud Run and CXAS pair. Deploy `v2` as a paired cutover:

1. **Snapshot rollback artefacts first:** Export a pre-upgrade CXAS backup via `cxas pull`, snapshot an immutable CXAS version via `(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json create-version <name> "" prod)`, archive the pre-upgrade golden YAML, and record the active Cloud Run revision name.
2. **Deploy Cloud Run `v2` (`deploy_cloud_run.sh`) and drain to 100% single-revision traffic:** The `v2` proxy requires `ClientStart.clientVersion >= 2` on both fresh and resumed handshakes, immediately rejecting any stale `v1` browser tab with `ServerSessionExpired` before opening an upstream stream or accepting location/turn frames.
   - **Operational note for already-open `v1` tabs:** Pre-cutover `v1` browser tabs enter the `paused` state on `ServerSessionExpired` and do not display `session_expired.message` onscreen. Ask users with already-open tabs to reload the page manually after cutover to load the `v2` web bundle.
3. **Immediately push CXAS `v2` (`./push.sh --yes`) and sync goldens:** Wait until Cloud Run `v2` is serving 100% traffic, then push the matching CXAS `v2` bundle and run live `locations/eu` golden evaluations (`(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json run prod FAKE)`) plus authenticated browser and live voice QA (verifying 4-stage conversational flow, natural 12-hour spoken opening hours including noon, midnight, split shifts, unconfirmed, and closed venues, and complete Static Map walking paths).
4. **Paired rollback:** If rollback is required, revert **both** the Cloud Run revision and the CXAS application version together so browser, proxy, and controller contracts remain matched.

---

## 7. GitHub Actions CI & Dependabot (`.github/`)

Every pull request and `main` push runs seven credential-free jobs in `.github/workflows/ci.yml` (`cancel-in-progress` scoped to non-`main` refs so `main` builds never cancel mid-run), with every third-party action pinned to a 40-character commit SHA and `persist-credentials: false`:

| CI Job | Working Directory | Checks Executed |
| :--- | :--- | :--- |
| `privacy-and-hygiene` | Repository root | Runs `make hygiene` (`gecx-config.json` untracked, placeholder check, PyPI/npmjs lockfile host allowlists, and zero internal leak patterns across `git ls-files`). |
| `agent` | `cloudbank` | Python `3.12`, `uv sync --locked`, `sync_shared.py --check`, `ruff check .`, `pyright`, `cxas lint` (`E001`-`E011`), `audit_agent.py`, `pytest -v`. |
| `proxy` | `cloudbank/proxy` | Python `3.12`, `uv sync --locked`, `ruff check .`, `pyright`, `pytest -v`. |
| `web` | `cloudbank/web` | `npm ci`, `npm test` (Vitest), `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm run build`. |
| `e2e` | `cloudbank/{proxy,web}` | Python `3.12` + Node `22`, installs proxy + web + Chromium, builds `vite`, and runs Playwright + `@axe-core/playwright` (`npm run test:e2e`). |
| `python-audit` | `cloudbank`, `cloudbank/proxy` | Python `3.12`, exports locked requirements, and runs locked `uv run --locked pip-audit` against PyPA / OSV advisories. |
| `web-audit` | `cloudbank/web` | Runs `npm audit --audit-level=high` in an isolated advisory job. |

`.github/dependabot.yml` monitors `/cloudbank/web` (`npm`), `/cloudbank` (`uv`), `/cloudbank/proxy` (`uv`), and `/` (`github-actions`) weekly, ignoring `version-update:semver-major` for `typescript` (until `typescript-eslint` widens its peer range) and `@types/node` (so Node.js type definitions move together with `cloudbank/web/.nvmrc` and `cloudbank/Dockerfile`). Because hosted Dependabot `uv` runners may bump the `uv.lock` format revision (`revision = 5`) ahead of workstation `uv 0.11+` installs (`revision = 3`), prefer applying `uv` upgrades locally with `uv lock --default-index https://pypi.org/simple --upgrade-package <name>` inside `cloudbank/` or `cloudbank/proxy/` followed by `make check`.
