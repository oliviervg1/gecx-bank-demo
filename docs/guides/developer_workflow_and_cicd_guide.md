# Developer Workflow & CI/CD Guide

This guide covers local setup via the root `Makefile`, offline verification gates, configuration and privacy hygiene, localhost proxy development, CXAS bundle deployment and evaluation commands (`./cloudbank/push.sh`, `manage_app.py`, `run_golden_evals.py`, `run_simulations.py`), and SHA-pinned GitHub Actions CI.

For hosted single-origin Google Cloud Run Direct IAP deployment (both Cloud IAM and Identity Platform External Identities modes, revocation, and rollback), see the dedicated [Cloud Run Direct IAP Deployment & GCIP Operator Guide](cloud_run_iap_deployment_guide.md). For full security boundaries, see [SECURITY.md](../../SECURITY.md).

---

## 1. Local Setup

Prerequisites:
- Python `3.11+` and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Node.js `22.13+` (see `cloudbank/web/.nvmrc`)

Install all locked Python and Node dependencies from committed public PyPI and npm lockfiles (network access to public PyPI and npmjs registries is needed for installation and advisory audits, while local tests require zero GCP credentials):

```bash
make install
```

Both `cloudbank/pyproject.toml` and `cloudbank/proxy/pyproject.toml` use PEP 735 `[dependency-groups]` and pin `[[tool.uv.index]]` to `https://pypi.org/simple` so `uv.lock` resolves exclusively to public PyPI hosts.

---

## 2. Local Verification Gates (`make check`, `make e2e` & `make audit`)

Run `make check` before committing or deploying. Once dependencies and Playwright Chromium are installed, `make check` and `make e2e` run completely offline with zero GCP credentials (`make audit` queries public PyPA/OSV and npmjs advisory endpoints), and `.github/workflows/ci.yml` enforces the same gates on every pull request:

```bash
# Run lint, test, production build, and privacy/lockfile hygiene gates together
make check

# Or invoke individual gates in isolated subshells:
# Gate 1: CXAS structural, Composite v2 & evaluation lint (from cloudbank/ WITHOUT --app-dir so E001-E011 run), shared sync, Ruff, Pyright
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/sync_shared.py --check && uv run --locked ruff check . && uv run --locked pyright)

# Gate 2: Offline Python agent suite (bundle integrity, controllers, state matrix, callbacks, parity, push & GCIP CLI checks)
(cd cloudbank && uv run --locked pytest -v)

# Gate 3: Bidi WebSocket proxy Ruff, Pyright, and pytest suite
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

> Zero-Warning Policy: `cxas lint`, Ruff, Pyright, TypeScript, and ESLint (`--max-warnings 0`) treat warnings as blockers. Edit shared callbacks (`before_model_guard`, `after_model_guard`) in `cloudbank/cxas_shared/callbacks/`, modular rewards helpers in `cloudbank/cxas_shared/rewards/`, static rewards prompt examples in `cloudbank/cxas_shared/prompts/`, shared controller helpers in `cloudbank/cxas_shared/controller_common.py`, official help hosts in `cloudbank/shared/official_help_hosts.json`, and local rewards merchants in `cloudbank/shared/rewards_merchants.json`, then run `(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)`. Persona fixtures in `cloudbank/shared/personas/*.json` are hydrated during `run_golden_evals.py preflight` and `sync` (re-run `sync` or `./push.sh` after editing personas so `run` replays the updated remote goldens), while client-side `run_simulations.py` hydrates local personas directly on both `preflight` and `run`.

---

## 3. Configuration & Privacy Hygiene (`cloudbank/gecx-config.example.json`)

Never hardcode a GCP project ID, region, app UUID, or Maps MCP service account email in tracked code, tests, scripts, or Markdown documentation. Commit only placeholders in `cloudbank/gecx-config.example.json`, and copy it locally to gitignored `cloudbank/gecx-config.json` (or export `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, and `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`):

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
  "default_language_code": "en-GB",
  "goldens_dir": "evals/goldens",
  "simulations_dir": "evals/simulations"
}
```

`make hygiene` runs standalone `python3 cloudbank/scripts/check_hygiene.py` (invoked directly by the `privacy-and-hygiene` CI job without needing `uv sync`) to verify that `cloudbank/gecx-config.json`, `cloudbank/auth_ui/firebase.json`, `.firebaserc`, and `*.gcip-state.json` files are never tracked in Git, that `cloudbank/gecx-config.example.json` retains `<your-gcp-project-id>` and `<your-maps-mcp-service-account>` placeholders, that `cloudbank/shared/rewards_merchants.json` keeps `catalog_mode: "sample_demo"`, that every lockfile URL across `cloudbank`, `cloudbank/proxy`, `cloudbank/web`, and `cloudbank/auth_ui` resolves to public PyPI or npmjs hosts, and that zero internal domains, shortlinks, legacy product names, or workstation paths appear in any tracked or non-ignored file.

---

## 4. Running `cloudbank/proxy` Locally

For local workstation development using Application Default Credentials (`ADC`), always bind `cloudbank/proxy` strictly to loopback (`127.0.0.1:8765`):

```bash
# Recommended package entrypoint (binds 127.0.0.1:8765 with proxy_headers=False and ws_max_size=1048576)
(cd cloudbank/proxy && uv run --locked python -m proxy)

# Or run with Uvicorn auto-reload behind Vite dev server (:5173 -> ws://127.0.0.1:8765/ws/agent)
(cd cloudbank/proxy && uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576)
```

Local workflow notes (see [`cloudbank/proxy/README.md`](../../cloudbank/proxy/README.md) and [SECURITY.md](../../SECURITY.md) for the complete environment-variable reference and security controls):
- `cloudbank/web/vite.config.ts` resolves upstream targets via `cloudbank/web/src/proxyTarget.ts`, proxying `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `127.0.0.1:8765` on Vite dev (`:5173`) and preview (`:4173`), overridable server-side via `VITE_PROXY_TARGET`. When `PROXY_AUTH_TOKEN` is set locally, Vite injects `x-proxy-token` server-side so bearer secrets never enter browser JavaScript. When running `vite preview` manually on `http://127.0.0.1:4173`, include `http://127.0.0.1:4173` in `PROXY_ALLOWED_ORIGINS`.
- `POST /api/maps/static-url` returns `200 {"url": null}` (`Cache-Control: no-store`) when `PROXY_MAPS_STATIC_API_KEY` is unset so local dev renders the coordinate-free stop summary card cleanly. For live Static Maps during local development, use a separate localhost-only API key restricted strictly to `static-maps-backend.googleapis.com` and `http://localhost:5173/*` / `http://127.0.0.1:5173/*` (never widen a production Cloud Run key to `localhost`).
- In Google Cloud Shell (`WEB_HOST`) or GitHub Codespaces (`CODESPACE_NAME`), keep **both** port `8765` (proxy) and port `5173` (Vite) set to **Private** (authenticated to your account), because Vite forwards requests to `127.0.0.1:8765` over loopback.

---

## 5. Deploying & Evaluating the CXAS Bundle (`cloudbank/push.sh`, `manage_app.py` & Eval Runners)

Always deploy the CXAS bundle through `./cloudbank/push.sh` rather than calling `cxas push` or `cxas push-eval` directly. Provenance for all scripts in `cloudbank/scripts/` is documented in [`cloudbank/scripts/VENDORED.md`](../../cloudbank/scripts/VENDORED.md).

Before your first push:
- Point `gecx-config.json` at a dedicated empty CXAS app, or inspect active runs and take a verified private backup before overwriting an existing app because `manage_app.py push` imports with `conflict_strategy="OVERWRITE"` and clears **all** server-side evaluations on the target (including custom evaluations outside this repository) before `run_golden_evals.py sync`. Use `cxas export` first if you need to save custom evaluations, and stop immediately if backup verification fails (see also Step 5 of [`docs/tools/assist_rewards.md`](../tools/assist_rewards.md)):
  ```bash
  (
    BACKUP_DIR="$(mktemp -d "${HOME}/cloudbank-backup.XXXXXX")" && \
      chmod 700 "${BACKUP_DIR}" && \
      (cd cloudbank && uv run --locked cxas pull --target-dir "${BACKUP_DIR}" --app-dir-name Cloudbank "projects/<project>/locations/<location>/apps/<app-uuid>") && \
      test -f "${BACKUP_DIR}/Cloudbank/app.json"
  ) || { echo "Backup pull or verification failed; stopping before overwrite." >&2; exit 1; }
  ```
- Confirm applicable Google Maps Platform billing-region and voice-channel terms, enable `mapstools.googleapis.com` (plus `gcloud beta services mcp enable mapstools.googleapis.com` when required), create a dedicated Maps MCP service account with `roles/mcp.toolUser` on your project and `roles/iam.serviceAccountTokenCreator` granted to `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`, and set `maps_mcp_service_account` in gitignored `cloudbank/gecx-config.json` (or `CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`).

*(If you are only connecting `cloudbank/proxy` and `cloudbank/web` to an already provisioned demo app, skip `./push.sh` and set `gcp_project_id`, `location`, and `deployed_app_id` directly.)*

```bash
# Deploy to prod target in gecx-config.json (prompts on TTY, or pass --yes non-interactively)
(cd cloudbank && ./push.sh --yes)

# Deploy to dev target (dev_deployed_app_id) or an explicit app UUID
(cd cloudbank && ./push.sh dev)

# Deploy, sync goldens, and snapshot an immutable CXAS version
(cd cloudbank && ./push.sh --yes --create-version)
(cd cloudbank && ./push.sh --yes --version-name v-release-1)
(cd cloudbank && ./push.sh --yes --create-version=v-release-1 dev)
```

What `./push.sh` enforces in chronological order:
1. Fails fast if `gcp_project_id`, `location`, `deployed_app_id`, or `maps_mcp_service_account` is missing or placeholder, resolves the canonical `projects/<project>/locations/<location>/apps/<id>` resource once via `manage_app.py resolve-resource`, and confirms `OVERWRITE` intent whenever the resolved target matches `prod`.
2. Runs `sync_shared.py --check`, `cxas lint`, offline `run_golden_evals.py preflight`, offline `run_simulations.py preflight`, and `pytest -v` before any remote write.
3. Runs `manage_app.py push`, which blocks while active `RUNNING`/`QUEUED` evaluation runs exist (unless `--force-active-runs` is explicitly passed), preserves existing `display_name` on pilot UUIDs, imports `cxas_app/Cloudbank` with `OVERWRITE`, fails closed on any `ImportAppResponse.warnings`, and verifies exact expected tool declarations with zero orphans.
4. Runs `run_golden_evals.py sync`, which hydrates current `shared/personas/*.json` snapshots into the compiled golden payloads, binds remote tool/agent IDs, refuses to touch unrelated goldens or non-golden scenarios (aborting on collisions, dataset links, or active runs), replaces only exact matched managed goldens, verifies the synced remote set, and skips version creation with a recovery command if upload fails partway.
5. Optionally snapshots an immutable CXAS version via `manage_app.py create-version`.

To inspect versions or deployments, run platform NAIVE golden evaluations (`preflight` compiles locally with zero RPCs, `sync` embeds current `shared/personas/*.json` into uploaded server-side goldens, and `run` replays the last synced remote versions in batched LRO runs with opt-in `--retry-failed`, so re-run `sync` after editing local personas), run client-side simulations via `run_simulations.py` (`preflight` is strictly offline with zero RPCs; `run <target> [FAKE|REAL]` hydrates local `shared/personas/*.json` directly into live billed CXAS `RunSession` turns and sends traces to Vertex AI `global` for judging while `run_on_platform=False` leaves remote evaluation resources untouched), or cancel every active evaluation run on a target explicitly:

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

## 6. Cloud Run Direct IAP Deployment

For full single-origin Cloud Run Direct IAP deployment (required APIs, Mode A Cloud IAM, Mode B Identity Platform External Identities via `deploy_gcip_iap.py` or manual `manage_gcip_users.py` + `deploy_cloud_run.py`, revocation, rollback, and teardown), follow the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](cloud_run_iap_deployment_guide.md).

---

## 7. GitHub Actions CI & Dependabot (`.github/`)

Every pull request and `main` push runs eight credential-free jobs in `.github/workflows/ci.yml` (`cancel-in-progress` scoped to non-`main` refs so `main` builds never cancel mid-run), with every third-party action pinned to a 40-character commit SHA and `persist-credentials: false`:

| CI Job | Working Directory | Checks Executed |
| :--- | :--- | :--- |
| `privacy-and-hygiene` | Repository root | Runs `make hygiene` (`python3 cloudbank/scripts/check_hygiene.py`) and `shellcheck cloudbank/push.sh`. |
| `docker-build` | Repository root | Validates the single-origin Cloud Run container build (`docker build --file cloudbank/Dockerfile --tag cloudbank-ci-check cloudbank`) against `.dockerignore`. |
| `agent` | `cloudbank` | Python `3.12`, `uv sync --locked`, `sync_shared.py --check`, `ruff check .`, `pyright`, `cxas lint` (`A013`, `I017`, `I018`, `E001`-`E011`), `pytest -v`. |
| `proxy` | `cloudbank/proxy` | Python `3.12`, `uv sync --locked`, `ruff check .`, `pyright`, `pytest -v`. |
| `web` | `cloudbank/web` | `npm ci`, `npm test` (Vitest), `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm run build`, `npm audit --audit-level=high`. |
| `auth-ui-check` | `cloudbank/auth_ui` | Node `22`, `npm ci`, `npm run typecheck`, `npm run lint` (`--max-warnings 0`), `npm test` (Vitest), `npm run build:ci`, `npm audit --audit-level=high`, Playwright Chromium E2E, CSP, and `@axe-core/playwright` checks. |
| `e2e` | `cloudbank/{proxy,web}` | Python `3.12` + Node `22`, installs proxy + web + Chromium, builds `vite`, and runs Playwright + `@axe-core/playwright` (`npm run test:e2e`, covering local, token, and hosted GCIP flows). |
| `python-audit` | `cloudbank`, `cloudbank/proxy` | Python `3.12`, exports locked requirements, and runs `uv run --locked pip-audit` against PyPA / OSV advisories. |

`.github/dependabot.yml` monitors `/cloudbank/web` (`npm`), `/cloudbank/auth_ui` (`npm`), `/cloudbank` (`uv`), `/cloudbank/proxy` (`uv`), and `/` (`github-actions`) weekly. Both npm entries ignore `version-update:semver-major` for `typescript` and `@types/node`, and `/cloudbank/auth_ui` also gates major `firebase` upgrades so `gcip-iap` compatibility is validated explicitly. Because hosted Dependabot `uv` runners may bump `uv.lock` past workstation `uv 0.11+` (`revision = 3`), apply `uv` upgrades locally with `uv lock --default-index https://pypi.org/simple --upgrade-package <name>` inside `cloudbank/` or `cloudbank/proxy/` followed by `make check`.
