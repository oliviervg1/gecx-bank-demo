# Developer Workflow and CI/CD Guide

This guide walks through day-to-day engineering work on Cloudbank: installing locked environments, running offline verification gates, keeping local cloud identifiers out of Git, running the local proxy and web app, deploying safely to CX Agent Studio, running evaluations, and understanding GitHub Actions CI.

For hosted single-origin Google Cloud Run Direct IAP deployment (both Cloud IAM and Identity Platform External Identities modes, revocation, and rollback), see the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](cloud_run_iap_deployment_guide.md). For trust boundaries and security invariants, see [SECURITY.md](../../SECURITY.md).

## 1. Local Setup

Cloudbank requires Python `3.11+`, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js `22.13+` (matching `cloudbank/web/.nvmrc`).

From the repository root, install all locked Python and npm dependencies in one command:

```bash
make install
```

Why are dependencies locked strictly to public hosts? Both `cloudbank/pyproject.toml` and `cloudbank/proxy/pyproject.toml` use PEP 735 `[dependency-groups]` and pin `[[tool.uv.index]]` to `https://pypi.org/simple`. That ensures `uv.lock` and both `package-lock.json` files install cleanly for any external developer or GitHub Actions runner without internal registry mirrors. Installing packages, downloading Playwright's Chromium binary, and running vulnerability audits (`make audit`) need network access to PyPI, npmjs, and OSV; once installed, every local lint, unit test, build, and browser E2E test runs completely offline with zero cloud credentials.

## 2. Local Verification Gates (`make check`, `make e2e`, and `make audit`)

Run `make check` from the repository root before committing or deploying. GitHub Actions (`.github/workflows/ci.yml`) runs these exact same gates on every pull request so surprises stay rare.

```bash
# Run all lint, sync, unit, parity, build, and privacy/lockfile hygiene checks
make check

# Install Playwright Chromium once per web package, then run WCAG 2.1 AA browser E2E suites
(cd cloudbank/web && npx playwright install --with-deps chromium)
(cd cloudbank/auth_ui && npx playwright install chromium)
make e2e

# Check locked Python and npm packages against public vulnerability advisories
make audit
```

If you are iterating on one component and want faster feedback, run individual gates in isolated subshells:

```bash
# Gate 1: CXAS structural & eval lint (run from cloudbank/ WITHOUT --app-dir so E001-E011 execute), sync check, Ruff, Pyright
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright)

# Gate 2: Offline Python agent suite (bundle integrity, controllers, state matrix, callbacks, parity, push & GCIP CLIs)
(cd cloudbank && uv run --locked pytest -v)

# Gate 3: Bridge proxy Ruff, Pyright, and pytest suite
(cd cloudbank/proxy && uv run --locked ruff check . && uv run --locked pyright && uv run --locked pytest -v)

# Gate 4: React workbench tests, TypeScript check, zero-warning ESLint, and production build
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)

# Gate 5: Standalone sign-in UI typecheck, zero-warning ESLint, unit tests, and offline CI build
(cd cloudbank/auth_ui && npm run typecheck && npm run lint && npm test && npm run build:ci)
```

### Zero-Warning Policy and Canonical Editing Flow

`cxas lint`, Ruff, Pyright, TypeScript, and ESLint (`--max-warnings 0`) all treat warnings as failures so small issues do not pile up silently over time.

Because CX Agent Studio imports each agent callback and Python tool as a standalone file, always edit the single canonical source and let `sync_shared.py` propagate it:

| What You Are Changing | Edit Here (Canonical Source) | How Changes Propagate |
| :--- | :--- | :--- |
| Shared model callbacks | `cloudbank/cxas_shared/callbacks/` (`before_model_guard.py`, `after_model_guard.py`) | Run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)` |
| Shared controller helpers | `cloudbank/cxas_shared/controller_common.py` | Run `sync_shared.py --write` (add any new runtime import to `_REWARDS_IMPORTS` and the four standalone controller headers) |
| Local Rewards controller | `cloudbank/cxas_shared/rewards/*.py` | Run `sync_shared.py --write` |
| Static Rewards prompt examples | `cloudbank/cxas_shared/prompts/` | Run `sync_shared.py --write` |
| Official help hosts & merchant catalogue | `cloudbank/shared/official_help_hosts.json`, `cloudbank/shared/rewards_merchants.json` | Run `sync_shared.py --write` |
| Customer persona snapshots | `cloudbank/shared/personas/*.json` | Hydrated automatically at runtime by `run_golden_evals.py` (`preflight`/`sync`) and `run_simulations.py` (`preflight`/`run`); re-run `run_golden_evals.py sync` or `./push.sh` after persona edits so remote goldens update |

## 3. Configuration and Privacy Hygiene

Never hardcode a real Google Cloud project ID, region, app UUID, or Maps MCP service account email in tracked code, tests, scripts, or Markdown docs. Instead, keep placeholders in `cloudbank/gecx-config.example.json` and copy it locally to gitignored `cloudbank/gecx-config.json` (or pass `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT` via environment variables):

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
  "goldens_dir": "evals/goldens",
  "simulations_dir": "evals/simulations"
}
```

Running `make hygiene` executes standalone `python3 cloudbank/scripts/check_hygiene.py` (which uses only Python's standard library and `git` so CI runs it without `uv sync`). It checks that local config files, rendered Firebase Hosting files (`cloudbank/auth_ui/firebase.json`, `.firebaserc`), and `*.gcip-state.json` files are never tracked in Git, that `gecx-config.example.json` keeps its placeholders, that public `rewards_merchants.json` stays on `catalog_mode: "sample_demo"`, that every lockfile resolves only to public PyPI or npmjs hosts, and that zero internal domains, shortlinks, legacy product names, or workstation paths appear in any tracked or non-ignored file.

## 4. Running the Local Proxy and Web App

To run Cloudbank locally against a provisioned CX Agent Studio app, you need the Google Cloud CLI (`gcloud`), a Google Cloud identity permitted to open CX Agent Studio sessions on your target project, and real target identifiers in gitignored `cloudbank/gecx-config.json` (or `CLOUDBANK_*` environment variables).

1. Sign in with Application Default Credentials (`ADC`):
   ```bash
   gcloud auth application-default login
   ```
2. Start `cloudbank/proxy` bound strictly to loopback (`127.0.0.1:8765`) in Terminal 1:
   ```bash
   # Recommended package entrypoint (127.0.0.1:8765, proxy_headers=False, 1 MiB WebSocket frame cap)
   (cd cloudbank/proxy && uv run --locked python -m proxy)
   ```
   *(If you are actively editing proxy code and want auto-reload, run this instead of `python -m proxy`:)*
   ```bash
   (cd cloudbank/proxy && uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576)
   ```
3. Start the React development server in Terminal 2 and open `http://localhost:5173/` in Chrome (see the root [README.md](../../README.md) for persona switching and Push-to-Talk tips):
   ```bash
   (cd cloudbank/web && npm run dev)
   ```

Three practical notes for local workstation runs (see [`cloudbank/proxy/README.md`](../../cloudbank/proxy/README.md) and [SECURITY.md](../../SECURITY.md) for the full variable reference):

- **Vite loopback proxying:** `cloudbank/web/vite.config.ts` (via `cloudbank/web/src/proxyTarget.ts`) proxies `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `127.0.0.1:8765` on both `vite dev` (`:5173`) and `vite preview` (`:4173`), overridable server-side via `VITE_PROXY_TARGET`. If you set `PROXY_AUTH_TOKEN` locally, Vite injects `x-proxy-token` server-side so bearer tokens never enter browser JavaScript. When running `vite preview` manually on `http://127.0.0.1:4173`, add `http://127.0.0.1:4173` to `PROXY_ALLOWED_ORIGINS`.
- **Optional local Static Maps:** Leaving `PROXY_MAPS_STATIC_API_KEY` unset makes `POST /api/maps/static-url` return `200 {"url": null}` (`Cache-Control: no-store`), so local development displays the coordinate-free stop summary card cleanly. If you want live Google Static Maps locally, provision a separate localhost-only API key restricted strictly to `static-maps-backend.googleapis.com` and `http://localhost:5173/*` / `http://127.0.0.1:5173/*` rather than widening a production Cloud Run key to `localhost`.
- **Cloud Shell and Codespaces:** In Google Cloud Shell (`WEB_HOST`) or GitHub Codespaces (`CODESPACE_NAME`), keep **both** port `8765` (proxy) and port `5173` (Vite) set to **Private** because Vite forwards requests over loopback to `127.0.0.1:8765`.

## 5. Deploying and Evaluating the CX Agent Studio Bundle

Always deploy the CX Agent Studio bundle through `./cloudbank/push.sh` rather than calling raw `cxas push` or `cxas push-eval`. Why? Raw `cxas push-eval` mis-orders multi-agent transfer steps in golden evaluations, and raw pushes skip offline preflight gates, active-run checks, overwrite confirmation, and orphan tool detection. See [`cloudbank/scripts/VENDORED.md`](../../cloudbank/scripts/VENDORED.md) for script provenance.

### Prerequisites Before Your First Push

*(If you are only connecting your local proxy and web app to an already provisioned demo app, you do not need to push the bundle; just set `gcp_project_id`, `location`, and `deployed_app_id` and skip to Section 4.)*

1. **Prepare a clean target or take a verified backup:** Point `gecx-config.json` at a dedicated empty CX Agent Studio app. If you must reuse an existing app, inspect its overwrite inventory and active runs first, pull a verified private backup, **and** export any custom evaluations outside this repository with `cxas export` because `manage_app.py push` imports with `OVERWRITE` semantics and clears **all** remote evaluations on the target before `run_golden_evals.py sync`. Stop immediately if backup verification fails (see also Step 5 of [`docs/tools/assist_rewards.md`](../tools/assist_rewards.md)):
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json resolve-resource --show-overwrite-inventory prod)

   (
     BACKUP_DIR="$(mktemp -d "${HOME}/cloudbank-backup.XXXXXX")" && \
       chmod 700 "${BACKUP_DIR}" && \
       (cd cloudbank && uv run --locked cxas pull --target-dir "${BACKUP_DIR}" --app-dir-name Cloudbank "projects/<project>/locations/<location>/apps/<app-uuid>") && \
       test -f "${BACKUP_DIR}/Cloudbank/app.json"
   ) || { echo "Backup pull or verification failed; stopping before overwrite." >&2; exit 1; }
   ```
2. **Enable Google Maps MCP prerequisites:** Confirm applicable Google Maps Platform billing-region and voice-channel terms, enable `mapstools.googleapis.com` (plus `gcloud beta services mcp enable mapstools.googleapis.com` where required), create a dedicated Maps MCP service account, grant it `roles/mcp.toolUser` on your Google Cloud project, grant `roles/iam.serviceAccountTokenCreator` to `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com` **on that Maps MCP service account**, and record its email in `maps_mcp_service_account` (`cloudbank/gecx-config.json` or `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`).

### Running `./push.sh`

Run `./push.sh` interactively on a terminal so you can review the target's overwrite inventory and confirm before writing to `prod`:

```bash
# Interactive deploy to prod target in gecx-config.json (shows overwrite inventory and asks to confirm)
(cd cloudbank && ./push.sh)
```

For alternate targets or automation flags, pass options explicitly rather than chaining multiple deploys together:

| Option or Target | When to Use It |
| :--- | :--- |
| `./push.sh dev` | Deploy to `dev_deployed_app_id` instead of `prod`. |
| `./push.sh <app-uuid>` | Deploy to an explicit CX Agent Studio app UUID (positional argument). |
| `--yes` | Skip the interactive confirmation prompt on `prod` in non-interactive automation after verifying your target and backups. |
| `--create-version` / `--version-name <name>` | Snapshot an immutable CXAS version after import and golden sync succeed (for example `--create-version=v-release-1`). |
| `--force-active-runs` | Override the safety block when active `RUNNING` or `QUEUED` evaluation runs exist on the target. |

In order, `./push.sh` runs seven (or eight, with version snapshotting) safety steps:

1. Fails fast if `gcp_project_id`, `location`, `deployed_app_id`, or `maps_mcp_service_account` is missing or still a placeholder, resolves the canonical app resource once via `manage_app.py resolve-resource`, and requires confirmation whenever the resolved target matches `prod`.
2. Runs `sync_shared.py --check`, `cxas lint`, offline `run_golden_evals.py preflight`, offline `run_simulations.py preflight`, and `pytest -v` before making any remote cloud write.
3. Calls `manage_app.py push`, which refuses to overwrite while `RUNNING` or `QUEUED` evaluation runs are active (unless `--force-active-runs` is passed), preserves an existing pilot app's `display_name`, imports `cxas_app/Cloudbank` with `OVERWRITE`, fails closed on any `ImportAppResponse.warnings`, and verifies exact custom tool/toolset declarations with zero orphans.
4. Calls `run_golden_evals.py sync`, which hydrates current `shared/personas/*.json` snapshots into the compiled goldens, binds remote tool and agent IDs, refuses to touch unrelated evaluations or dataset-linked goldens, replaces only matched managed goldens, verifies the remote set, and skips version creation with a recovery command if upload fails partway.
5. Optionally snapshots an immutable CXAS version via `manage_app.py create-version`.

### Golden Evaluations vs. Client-Side Simulations

Cloudbank pairs two complementary evaluation suites because they catch different classes of bugs:

- **NAIVE Golden Evaluations (`run_golden_evals.py`)** test exact turn-by-turn determinism (tool calls, arguments, expected responses, and silent specialist handoffs). `preflight` compiles locally with zero RPCs, `sync` uploads hydrated goldens onto CX Agent Studio, and `run` replays the last synced remote goldens in batched server-side LROs (supporting opt-in `--retry-failed`; remember to re-run `sync` after editing local personas).
- **Goal-Oriented Simulations (`run_simulations.py`)** test natural multi-turn conversations end to end where a simulated customer improvises phrasing. `preflight` validates YAML, manifests, and personas offline with zero RPCs; `run <target> [FAKE|REAL]` hydrates local `shared/personas/*.json` directly into live billed CXAS `RunSession` turns and sends traces to Vertex AI `global` for judging (`run_on_platform=False` leaves remote evaluation resources untouched).

Read-only inspection, offline preflight, and evaluation execution commands:

```bash
# Inspect remote versions and deployments
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-versions prod)
(cd cloudbank && uv run --locked python scripts/manage_app.py --config gecx-config.json list-deployments prod)

# Compile NAIVE goldens offline (zero RPCs), then run the last synced remote goldens
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json preflight)
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json run prod FAKE)

# Validate simulations offline (zero RPCs), then run client-side simulations
(cd cloudbank && uv run --locked python scripts/run_simulations.py --config gecx-config.json preflight)
(cd cloudbank && uv run --locked python scripts/run_simulations.py --config gecx-config.json run prod FAKE)
```

To replace managed golden evaluations on the target (for example after editing local personas in `cloudbank/shared/personas/*.json`), run `sync` interactively so you can confirm the target and number of managed evaluations to replace (add `--yes` only in non-interactive automation):

```bash
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json sync prod)
```

> [!WARNING]
> **Destructive cleanup of active evaluation runs:** Only run `cleanup-runs` when stale evaluation runs are blocking a target. It cancels **and deletes** all active `RUNNING` and `QUEUED` evaluation runs on that target:
> ```bash
> (cd cloudbank && uv run --locked python scripts/run_golden_evals.py --config gecx-config.json cleanup-runs prod)
> ```

## 6. Cloud Run Direct IAP Deployment

For hosting the single-origin Cloud Run container behind Google Cloud IAM (`iam`) or Identity Platform External Identities (`gcip`), follow the dedicated [Cloud Run Direct IAP Deployment & GCIP Operator Guide](cloud_run_iap_deployment_guide.md).

## 7. GitHub Actions CI and Dependabot

Every pull request and push to `main` runs eight credential-free CI jobs in `.github/workflows/ci.yml`. All third-party actions are pinned to full 40-character commit SHAs with `persist-credentials: false` to protect against supply-chain tampering, and `cancel-in-progress` applies only to non-`main` branches so `main` builds never get cancelled mid-run.

| CI Job | Working Directory | What It Verifies |
| :--- | :--- | :--- |
| `privacy-and-hygiene` | Repository root | Runs `make hygiene` (`python3 cloudbank/scripts/check_hygiene.py`) and `shellcheck cloudbank/push.sh`. |
| `docker-build` | Repository root | Verifies the single-origin container builds cleanly (`docker build --file cloudbank/Dockerfile --tag cloudbank-ci-check cloudbank`) against `.dockerignore`. |
| `agent` | `cloudbank` | Python `3.12`, `uv sync --locked`, `sync_shared.py --check`, `ruff check .`, `pyright`, `cxas lint` (`A013`, `I017`, `I018`, `E001`–`E011`), and `pytest -v`. |
| `proxy` | `cloudbank/proxy` | Python `3.12`, `uv sync --locked`, `ruff check .`, `pyright`, and `pytest -v`. |
| `web` | `cloudbank/web` | `npm ci`, `npm test`, `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm run build`, and `npm audit --audit-level=high`. |
| `auth-ui-check` | `cloudbank/auth_ui` | Node `22`, `npm ci`, `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm test`, `npm run build:ci`, `npm audit --audit-level=high`, and Playwright Chromium E2E + CSP + `@axe-core/playwright`. |
| `e2e` | `cloudbank/{proxy,web}` | Python `3.12` + Node `22`, installs proxy, web, and Chromium, builds Vite, and runs `npm run test:e2e` (local, token, and hosted GCIP flows + WCAG 2.1 AA). |
| `python-audit` | `cloudbank`, `cloudbank/proxy` | Python `3.12`, exports locked requirements, and runs `uv run --locked pip-audit` against PyPA / OSV advisories. |

`.github/dependabot.yml` checks `/cloudbank/web`, `/cloudbank/auth_ui`, `/cloudbank`, `/cloudbank/proxy`, and `/` (`github-actions`) weekly. Both npm ecosystems ignore major `typescript` and `@types/node` bumps, and `/cloudbank/auth_ui` also ignores major `firebase` upgrades so `gcip-iap` compatibility is always validated intentionally. Because hosted Dependabot `uv` runners may bump `uv.lock` past workstation `uv 0.11+` (`revision = 3`), apply Python package upgrades locally with `uv lock --default-index https://pypi.org/simple --upgrade-package <name>` inside `cloudbank/` or `cloudbank/proxy/`, then run `make check`.
