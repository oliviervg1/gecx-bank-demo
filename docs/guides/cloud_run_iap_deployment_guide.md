# Cloud Run Direct IAP Deployment and GCIP Operator Guide

This operator guide explains how to host Cloudbank as a single HTTPS web application on Google Cloud Run behind [Direct Identity-Aware Proxy (IAP)](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run), without deploying a separate Global External Application Load Balancer.

## How Single-Origin Hosting Works (and Choosing Mode A vs. Mode B)

`cloudbank/Dockerfile` builds both the React workbench (`cloudbank/web/dist`) and the FastAPI bridge proxy (`cloudbank/proxy`) into one non-root container (`PROXY_STATIC_DIR=/app/web/dist`, listening on Cloud Run's injected `PORT` when `K_SERVICE` is set). Putting both runtimes behind one HTTPS origin keeps IAP cookies, `AudioWorklet` scripts, `/api/auth/ping`, Static Maps URL requests, and live WebSockets (`wss://<host>/ws/agent`) strictly same-origin. Both `cloudbank/.dockerignore` and `cloudbank/.gcloudignore` keep local secrets, test suites, `gecx-config.json`, `*.gcip-state.json`, and `/auth_ui/` out of container builds and Cloud Build staging uploads.

Choose the authentication mode that matches your organization's access policy:

| Mode | Best For | How It Works |
| :--- | :--- | :--- |
| **Mode A: Cloud IAM (`--iap-auth-mode iam`, default)** | Internal teammates or external Google accounts that your organization allows you to add to Cloud IAM. | Reviewers sign in with Google and IAP enforces Cloud IAM `roles/iap.httpsResourceAccessor`. Simplest setup with no extra Firebase site. |
| **Mode B: Identity Platform External Identities (`--iap-auth-mode gcip`)** | External reviewers when organization policies (such as Domain Restricted Sharing) forbid adding external principals to Cloud IAM. | Reviewers authenticate through a dedicated [Identity Platform multi-tenant](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy) pool using the standalone public sign-in page (`cloudbank/auth_ui`) on a separate Firebase Hosting site. |

For full trust boundaries, JWT verification details, and location-privacy rules, see [SECURITY.md](../../SECURITY.md). For local workstation setup, `make check`, and `./push.sh`, see the [Developer Workflow & CI/CD Guide](developer_workflow_and_cicd_guide.md). Official Google Cloud references: [Cloud Run Direct IAP](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run), [IAP External Identities](https://docs.cloud.google.com/iap/docs/external-identities), [Authenticating External Users](https://docs.cloud.google.com/iap/docs/authenticate-users-external-identities), and [Identity Platform Multi-Tenancy](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy).

---

## 1. Prerequisites: APIs, Tooling, Service Accounts, and Secrets

`cloudbank/scripts/deploy_cloud_run.py` deploys the Cloud Run service and targets the CX Agent Studio app (`CLOUDBANK_GCP_PROJECT_ID`) in the same Google Cloud project (`--project` or `gcp_project_id` in gitignored `cloudbank/gecx-config.json`).

### Required Google Cloud APIs

Enable these APIs in your Google Cloud project before deploying:

1. Cloud Run Admin API (`run.googleapis.com`)
2. Cloud Build API (`cloudbuild.googleapis.com`)
3. Artifact Registry API (`artifactregistry.googleapis.com`)
4. Cloud Identity-Aware Proxy API (`iap.googleapis.com`)
5. Service Usage API (`serviceusage.googleapis.com`)
6. CX Agent Studio API (`ces.googleapis.com`)
7. Google Maps MCP API (`mapstools.googleapis.com`, plus `gcloud beta services mcp enable mapstools.googleapis.com` where required) for live Local Rewards places, routes, and weather
8. Maps Static API (`static-maps-backend.googleapis.com`) when showing live Google Static Maps on the Rewards screen
9. Identity Toolkit API (`identitytoolkit.googleapis.com`) with Identity Platform enabled in the project (Mode B `gcip` only)
10. Firebase Management API (`firebase.googleapis.com`) and Firebase Hosting API (`firebasehosting.googleapis.com`) for the isolated secondary sign-in site (Mode B `gcip` only; initialize Firebase Hosting once in Firebase Console under **Build → Hosting → Get started** before running `hosting:sites:create`, otherwise the API returns `404`)
11. Secret Manager API (`secretmanager.googleapis.com`), needed for Static Maps secrets, custom IAP OAuth secrets in `iam` mode, or `--client-secret-name` on `manage_gcip_users.py configure-google-idp`

Sign in with Google Cloud CLI and ADC (`gcloud auth login` and `gcloud auth application-default login`). For Mode B (`gcip`), Node.js 22.13+ is required (matching `cloudbank/auth_ui/package.json` and `firebase-tools@16.0.1`). Install dependencies (`make install` at the repository root, or `(cd cloudbank/auth_ui && npm ci)`, because `deploy_gcip_iap.py` invokes local `auth_ui` build scripts), and copy the project's browser-public Firebase Web API key from Identity Platform or Firebase project settings (the same key configures `cloudbank/auth_ui` and `--gcip-login-page-uri`).

`deploy_gcip_iap.py` pins `firebase-tools@16.0.1` and runs `npx` against a temporary `npm_config_cache` directory deleted on exit so registries with stale `latest` dist-tags do not resolve older releases and packages do not accumulate under `~/.npm/_npx`. Define the matching shell helper once per terminal session, then use it for Firebase login and any manual Hosting commands below (clearing any conflicting `NPM_CONFIG_CACHE` / `npm_config_cache` env vars and passing `--cache="$c"` explicitly):

```bash
run_firebase_tools() {
  (
    c="$(mktemp -d)" && trap 'rm -rf -- "$c"' EXIT &&
    env -u NPM_CONFIG_CACHE -u npm_config_cache npx --cache="$c" --yes firebase-tools@16.0.1 "$@"
  )
}
run_firebase_tools login
```

### Service Accounts and Optional Static Maps Secrets

- **Cloud Run runtime service account (`--service-account`):** Create a dedicated least-privilege service account in `--project`. `deploy_cloud_run.py` deliberately refuses default Compute Engine (`-compute@developer.gserviceaccount.com`) and App Engine (`@appspot.gserviceaccount.com`) accounts because they carry overly broad permissions. Because `cloudbank/proxy` sends `x-goog-user-project`, this account needs both `roles/serviceusage.serviceUsageConsumer` and the CX Agent Studio session role on `--project`. Passing `--cxas-role` (such as `--cxas-role roles/ces.client`) grants both roles on `--project`; omitting `--cxas-role` leaves project IAM untouched so you can grant both manually. Because `deploy_cloud_run.py` deploys Cloud Run and configures `CLOUDBANK_GCP_PROJECT_ID` against a single resolved project (`--project` takes precedence over `gecx-config.json`), confirm that your `--app-id` and `--location` belong to that same project.
- **Maps MCP service account (`maps_mcp_service_account`):** Reuse the dedicated account created before pushing the CXAS bundle: it holds `roles/mcp.toolUser` on `--project`, and `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com` holds `roles/iam.serviceAccountTokenCreator` **on that Maps MCP service account**.
- **Optional Static Maps secrets:** Provision a production API key restricted strictly to `static-maps-backend.googleapis.com` and exact HTTPS `.run.app` referrers (never adding `localhost`), store it in Secret Manager with no trailing newline, and pass `--maps-static-api-key-secret "<name>"` (plus optional `--maps-static-signing-secret "<name>"` for server-side HMAC-SHA1 signing). On a fresh service with no prior Maps secret bindings, omitting both flags cleanly uses the coordinate-free stop summary card. Because `deploy_cloud_run.py` uses `--update-secrets` to preserve unrelated secret bindings on existing services, omitting those flags on an already-configured service will **not** remove existing Maps bindings; remove them explicitly if you want to turn Static Maps off:
  ```bash
  gcloud run services update "<service>" \
    --project="<your-gcp-project-id>" \
    --region="<region>" \
    --remove-secrets=PROXY_MAPS_STATIC_API_KEY,PROXY_MAPS_STATIC_SIGNING_SECRET
  ```

---

## 2. Mode A: Cloud IAM Direct IAP (`--iap-auth-mode iam`, Default)

Use Cloud IAM mode when all reviewers can be granted `roles/iap.httpsResourceAccessor` directly in Cloud IAM. Always quote placeholder values in shell commands. Note that `deploy_cloud_run.py` calls additive `add-iam-policy-binding` (it never deletes older bindings on an existing service). If you tighten an existing service from domain-wide access to member-only access, either deploy a fresh `--service` or remove preexisting domain bindings with `gcloud iap web remove-iam-policy-binding`, check direct bindings with `gcloud iap web get-iam-policy`, and audit inherited project, folder, and organization IAP grants.

### Option A1: Organization Domain Plus Individual Members

```bash
(cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
  --service "cloudbank-org-ui" \
  --service-account "cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com" \
  --maps-static-api-key-secret "cloudbank-maps-static-api-key" \
  --iap-domains "example.com" \
  --iap-members "user:alice@example.com,group:banking-demo@example.com" \
  --yes)
```

### Option A2: Member-Only Service (With Optional Custom OAuth Client)

Use a fresh `--service` name (or clear preexisting domain bindings first) and explicitly run `unset IAP_DOMAINS` with `--iap-domains ""` because `deploy_cloud_run.py` merges `IAP_DOMAINS` from the environment with `--iap-members`:

```bash
(unset IAP_DOMAINS && cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
  --project "<your-gcp-project-id>" \
  --region "europe-west1" \
  --service "cloudbank-external-ui" \
  --service-account "cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com" \
  --iap-domains "" \
  --iap-members "user:external-reviewer@example.com" \
  --iap-oauth-client-id "<oauth-client-id>.apps.googleusercontent.com" \
  --iap-oauth-secret-name "<secret-name>" \
  --yes)

# Inspect direct service-level IAM bindings (also review inherited project/folder/org IAP grants before sharing)
gcloud iap web get-iam-policy \
  --project="<your-gcp-project-id>" --resource-type=cloud-run \
  --region="europe-west1" --service="cloudbank-external-ui" --format=json --quiet
```

---

## 3. Mode B: Identity Platform External Identities (`--iap-auth-mode gcip`)

Use Mode B when organization policies prevent adding external reviewers to Cloud IAM. Invited reviewers authenticate on your isolated Firebase Hosting sign-in site (`cloudbank/auth_ui`) against a dedicated Identity Platform tenant, and Cloudbank's proxy enforces your exact allowlist, denylist, and allowed sign-in providers.

### Governance and Preflight Checklist

Before handling real reviewer email addresses or running either workflow below:

- Obtain approval to store reviewer email addresses in Identity Platform and Cloud Run revision environment variables, record a concrete teardown date, and keep project and Cloud Run viewer roles (`roles/run.viewer`) restricted because `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_DENIED_EMAILS` are visible on Cloud Run revisions.
- Before passing `--route-all-traffic` or `--clear-revision-tags` on an existing Cloud Run service, inspect live traffic splits and revision tags (`gcloud run services describe "<service>" --project="<project>" --region="<region>" --format=json`) so you do not divert traffic or drop tagged routes unintentionally.
- Store all private email files, backups, state directories, and manifests **outside this repository checkout** with owner-only permissions (`0700` directory, `0600` files). Never pass real reviewer emails or OAuth secrets on CLI flags (the GCIP scripts reject raw email and secret arguments). Delete state directories and backups securely once no longer needed for audit or rollback.

### Option 1 (Recommended): Sequential Driver (`deploy_gcip_iap.py`)

[`cloudbank/scripts/deploy_gcip_iap.py`](../../cloudbank/scripts/deploy_gcip_iap.py) drives `manage_gcip_users.py`, `cloudbank/auth_ui`, and `deploy_cloud_run.py` in sequence while keeping owner-only `0600` deployment records (`deployment.gcip-state.json`), pre-mutation backups, and delta manifests (`*.gcip-state.json`) under an owner-only `0700` `--state-dir` outside this checkout.

1. **Create an owner-only working directory outside this repository checkout** (for example under `${HOME}/cloudbank-private`) and fill in the `0600` email files in a private editor with one reviewer email address per line:
   ```bash
   PRIVATE_PARENT="${HOME}/cloudbank-private"
   mkdir -p -m 700 "${PRIVATE_PARENT}"
   WORK_DIR="$(umask 077 && mktemp -d "${PRIVATE_PARENT}/cloudbank-gcip-XXXXXX")" && [ -d "$WORK_DIR" ] && \
     STATE_DIR="${WORK_DIR}/state" && INPUTS_DIR="${WORK_DIR}/inputs" && \
     mkdir -m 700 "${STATE_DIR}" "${INPUTS_DIR}" && \
     install -m 600 /dev/null "${INPUTS_DIR}/password-emails.txt" && \
     install -m 600 /dev/null "${INPUTS_DIR}/google-emails.txt"
   ```

2. **Deploy end to end (`deploy`):** `deploy` requires an empty `0700` `--state-dir` (use `add-users`, `revoke-users`, or `teardown` on an existing deployment directory). If an earlier `deploy` failed partway, preserve the original backups and manifest and follow the partial-failure recovery checklist in Section 4 instead of starting fresh against a half-configured target. For password-only deployments, pass `--providers "password"` and omit `--oauth-client-id`, `--oauth-secret-name`, and `--google-emails-file`. When enabling `google.com`, omit `--yes` on the initial interactive run so the driver pauses for you to register `https://<isolated-hosting-site-id>.web.app/__/auth/handler` on your OAuth 2.0 Web client. Pass `--adopt-existing-site` when reusing an existing secondary Hosting site and `--tenant-id "<id>"` when adopting an existing tenant (adopted resources are kept on teardown):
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

3. **Add or revoke reviewers (`add-users`, `revoke-users`):** Always use `revoke-users` on driver-managed deployments so `${STATE_DIR}/deployment.gcip-state.json` stays aligned with Cloud Run's live allowlist and denylist. Pass `--route-all-traffic` (and `--clear-revision-tags` if revision tags exist) explicitly when traffic is pinned. Note that if revoking would remove the last positive allowlist grant, `revoke-users` refuses to deploy an empty allowlist and directs you to run `teardown` instead.

   To add reviewers, first create a new `0600` file `${INPUTS_DIR}/new-password-emails.txt` outside this checkout (one email per line in a private editor), then run:
   ```bash
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py add-users \
     --state-dir "${STATE_DIR}" \
     --password-emails-file "${INPUTS_DIR}/new-password-emails.txt")
   ```

   To revoke reviewers, first create a new `0600` file `${INPUTS_DIR}/revoke-emails.txt` outside this checkout (one revoked email per line in a private editor), then run:
   ```bash
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py revoke-users \
     --state-dir "${STATE_DIR}" \
     --emails-file "${INPUTS_DIR}/revoke-emails.txt" \
     --disable-accounts)
   ```

4. **Tear down, roll back to IAM, and release Hosting (`teardown`, `release-hosting`):** Pick **one** teardown mode matching how the Cloud Run service was created. Note that `teardown` deletes all users and the tenant when script-created, and deletes an eligible script-created Hosting site directly; when `google.com` was enabled on a script-created Hosting site, `teardown` retains the site until you remove `https://<isolated-hosting-site-id>.web.app/__/auth/handler` from your OAuth Web client and run `release-hosting` separately (which verifies both `<site>.web.app` and `<site>.firebaseapp.com` are gone from live `authorizedDomains` without touching Cloud Run, IAP, or tenants).

   **Teardown Option A** (only for a dedicated script-created Cloud Run service):
   ```bash
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
     --state-dir "${STATE_DIR}" \
     --delete-service)
   ```

   **Teardown Option B** (roll back a preexisting Cloud Run service to Cloud IAM mode using an unconditional principal verified against `${STATE_DIR}/iap-iam-backup.gcip-state.json`):
   ```bash
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
     --state-dir "${STATE_DIR}" \
     --restore-iam-member "user:<existing-unconditional-principal>")
   ```

   **Final Hosting-only release** (run **only** after `teardown` retained a script-created Hosting site and you have removed the Google Sign-In OAuth redirect URI from your OAuth Web client):
   ```bash
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py release-hosting \
     --state-dir "${STATE_DIR}" \
     --confirm-oauth-redirect-removed)
   ```

### Option 2: Manual Existing-Service Cutover Reference (`manage_gcip_users.py` and `deploy_cloud_run.py`)

This manual path assumes you are cutting over an **already existing** Cloud Run service (Step 0 saves backups of the existing service and IAP policy). If you are creating a brand-new dedicated GCIP Cloud Run service, use Option 1 (`deploy_gcip_iap.py`) instead.

Export shared shell variables once so every preflight, cutover, and rollback command targets the exact same resources and keeps one owner-only `STATE_DIR` outside this checkout:

```bash
PROJECT="<your-gcp-project-id>"
LOCATION="eu"
APP_ID="<your-deployed-app-uuid>"
REGION="europe-west1"
SERVICE="cloudbank"
SA_EMAIL="cloudbank-proxy@${PROJECT}.iam.gserviceaccount.com"
ISOLATED_SITE="<isolated-hosting-site-id>"   # Must differ from $PROJECT

PRIVATE_PARENT="${HOME}/cloudbank-private"
mkdir -p -m 700 "${PRIVATE_PARENT}"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)' --quiet)" && \
  [[ "$PROJECT_NUMBER" =~ ^[0-9]+$ ]] && \
  STATE_DIR="$(umask 077 && mktemp -d "${PRIVATE_PARENT}/cloudbank-gcip-XXXXXX")" && \
  [ -d "$STATE_DIR" ] && \
  CLOUD_RUN_HOST="${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app" && \
  export PROJECT LOCATION APP_ID PROJECT_NUMBER REGION SERVICE SA_EMAIL ISOLATED_SITE CLOUD_RUN_HOST STATE_DIR
```

0. **Preflight checks and non-clobbering `0600` backups:** Confirm effective org ingress policy permits Direct IAP, inspect live `roles/run.invoker` bindings, and save pre-cutover JSON backups. Stop if `constraints/run.allowedIngress` blocks Direct IAP, any backup fails, or `run-iam-backup.json` grants `roles/run.invoker` to `allUsers` or `allAuthenticatedUsers`:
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
       if "$@" > "$tmp" && python3 -c 'import json, sys; sys.exit(not isinstance(json.load(open(sys.argv[1], encoding="utf-8")), dict))' "$tmp" >/dev/null; then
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
     save_json_backup "${STATE_DIR}/iap-iam-backup.gcip-state.json" \
       gcloud iap web get-iam-policy --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
   )
   ```

1. **Reserve the isolated secondary Firebase Hosting site first** (distinct from `$PROJECT`) so you own the hostname before authorizing it in Identity Platform or OAuth (using `run_firebase_tools` from Section 1; redefine it if you opened a new shell):
   ```bash
   run_firebase_tools hosting:sites:list --project "$PROJECT"
   run_firebase_tools hosting:sites:create "$ISOLATED_SITE" --project "$PROJECT"
   ```

2. **Create and harden the Identity Platform tenant (`ensure-tenant`):** Snapshots project config, verifies `allowDuplicateEmails: false`, enables multi-tenancy, journals only newly added `authorizedDomains` into `--manifest-file` (`${ISOLATED_SITE}.web.app`, `${CLOUD_RUN_HOST}`, `iap.googleapis.com`), and disables self-signup, self-deletion, email-link sign-in, and anonymous users. Note that backups written by `manage_gcip_users.py` record `_backup_resource_name` bound to the target resource and fail closed if reused without it (unlike raw `gcloud` JSON exports). Serialize project-level `authorizedDomains` updates across concurrent operators because `projects.updateConfig` has no optimistic concurrency check:
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py ensure-tenant \
     --project "$PROJECT" \
     --authorized-domains "${ISOLATED_SITE}.web.app,${CLOUD_RUN_HOST},iap.googleapis.com" \
     --backup-file "${STATE_DIR}/gcip-config-backup.gcip-state.json" \
     --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json")
   export TENANT_ID="<tenant-id-from-ensure-tenant-output>"
   ```

3. **Choose sign-in providers (`password,google.com` or `password`)** and keep the exact same list across Identity Platform, `cloudbank/auth_ui`, and `deploy_cloud_run.py`:
   - For Email/Password plus Google Sign-In, set `export PROVIDERS="password,google.com"`, run `configure-google-idp`, and register `https://${ISOLATED_SITE}.web.app/__/auth/handler` on your OAuth 2.0 Web client:
     ```bash
     export PROVIDERS="password,google.com"
     (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py configure-google-idp \
       --project "$PROJECT" \
       --tenant-id "$TENANT_ID" \
       --client-id "<oauth-client-id>.apps.googleusercontent.com" \
       --auth-domain "${ISOLATED_SITE}.web.app" \
       --client-secret-name "<secret-name>")
     ```
   - For password-only deployments, skip `configure-google-idp` and set `export PROVIDERS="password"`.

4. **Create `0600` email files, pre-provision invited accounts, and assemble `allowed-emails.txt`:** First create `${STATE_DIR}/external-reviewers.txt` (and `${STATE_DIR}/google-testers.txt` if `google.com` is enabled) with `0600` permissions and add one reviewer email address per line in a private editor:
   ```bash
   install -m 600 /dev/null "${STATE_DIR}/external-reviewers.txt"
   # If PROVIDERS includes google.com, also create and populate google-testers.txt:
   install -m 600 /dev/null "${STATE_DIR}/google-testers.txt"
   ```
   Then run `provision-user` (which sends an Identity Platform `PASSWORD_RESET` email with `returnOobLink: false` so choosing a password proves mailbox ownership and sets `email_verified: true`) and optional `provision-google-user` (pre-provisioning unverified records for trusted Google accounts under `allowDuplicateEmails: false`; if a managed Google domain does not auto-link under `disabledUserSignup: true`, run `send-reset` for that user rather than relaxing `disabledUserSignup`):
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

5. **Build and deploy `cloudbank/auth_ui` to the secondary Hosting site** (see [`cloudbank/auth_ui/README.md`](../../cloudbank/auth_ui/README.md)):
   ```bash
   export VITE_AUTH_API_KEY="<firebase-public-web-api-key>"
   export VITE_AUTH_DOMAIN="${ISOLATED_SITE}.web.app"
   export VITE_AUTH_PROJECT_ID="$PROJECT"
   export VITE_AUTH_TENANT_ID="$TENANT_ID"
   export VITE_AUTH_APP_URL="https://${CLOUD_RUN_HOST}/"
   export VITE_AUTH_ALLOWED_PROVIDERS="$PROVIDERS"
   export FIREBASE_HOSTING_SITE="$ISOLATED_SITE"

   (cd cloudbank/auth_ui && npm run build && npm run render:hosting-config && \
     run_firebase_tools deploy --only "hosting:${ISOLATED_SITE}")
   ```

6. **Deploy Cloud Run and enable scoped IAP `gcipSettings`:** Expect a brief access denial window while the new `gcip` Cloud Run revision serves before `set-iap-gcip` switches IAP over. Because each redeploy replaces the container's complete environment-variable policy, unset inherited IAP shell variables (including `IAP_ALLOWED_DOMAINS`, which is OR-ed with `--iap-allowed-emails-file`), pin `--project`, `--location`, `--app-id`, and `--gcip-project-id` explicitly, and supply the full allowlist, provider list, and any active `--iap-denied-emails-file` on every update. Share only the canonical URL `https://${CLOUD_RUN_HOST}` with reviewers (never Cloud Run's legacy hash alias):
   ```bash
   (unset IAP_MEMBERS IAP_DOMAINS IAP_ALLOWED_DOMAINS IAP_ALLOWED_EMAILS_FILE IAP_DENIED_EMAILS_FILE && \
     cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
     --project "$PROJECT" \
     --location "$LOCATION" \
     --app-id "$APP_ID" \
     --region "$REGION" \
     --service "$SERVICE" \
     --service-account "$SA_EMAIL" \
     --iap-auth-mode gcip \
     --gcip-project-id "$PROJECT" \
     --gcip-tenant-id "$TENANT_ID" \
     --gcip-login-page-uri "https://${ISOLATED_SITE}.web.app/?apiKey=${VITE_AUTH_API_KEY}" \
     --iap-allowed-emails-file "${STATE_DIR}/allowed-emails.txt" \
     --iap-allowed-providers "$PROVIDERS" \
     --route-all-traffic \
     --clear-revision-tags \
     --yes)
   ```

### What `deploy_cloud_run.py` Enforces in Both Modes

- Checks non-placeholder project and app IDs, an explicit non-default `--service-account`, absence of `PROXY_AUTH_TOKEN`, and strict isolation between `iam` and `gcip` flags (refusing raw email CLI arguments and enforcing `0600`/`0400` regular non-symlink files outside `cloudbank/`).
- Audits `gcloud run services get-iam-policy` before rollout and aborts if `allUsers` or `allAuthenticatedUsers` holds `roles/run.invoker`.
- Builds via Cloud Build into Artifact Registry, deploys with `--no-allow-unauthenticated`, `--iap`, `--session-affinity`, `--max-instances=1`, `--concurrency=80`, `--timeout=3600`, and `PROXY_MAX_SESSION_SECONDS=3300` via a `0600` `--env-vars-file` YAML, and verifies 100% traffic sits on `.status.latestReadyRevisionName` (with zero stale revision tags) before touching IAP settings.
- In `gcip` mode, invokes `manage_gcip_users.py set-iap-gcip` via a scoped `updateMask` `PATCH` and verifies unrelated IAP fields (`oauthSettings`, `corsSettings`, `reauthSettings`, `applicationSettings`) remain untouched.
- In `iam` mode, reads live IAP settings first and refuses to roll out an `iam` revision while `gcipSettings` is still enabled on IAP.

---

## 4. Manual Revocation, Rollback, and Teardown (`gcip` Mode)

> [!IMPORTANT]
> **Manual deployments only:** The revocation and rollback commands in this section are for **manual** Mode B deployments (or partial-failure recovery before `deployment.gcip-state.json` exists). If you deployed with `deploy_gcip_iap.py` (Section 3, Option 1), always use `deploy_gcip_iap.py revoke-users` and `deploy_gcip_iap.py teardown` instead so `${STATE_DIR}/deployment.gcip-state.json` stays synchronized with Cloud Run.

### Revoking an Individual Reviewer (Manual Deployments)

See [SECURITY.md](../../SECURITY.md) §1 for complete revocation details. Because `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_ALLOWED_DOMAINS` use OR logic, remove every matching grant or add the exact email to `--iap-denied-emails-file` (`PROXY_IAP_DENIED_EMAILS` always wins) and confirm 100% traffic serves from the new revision. Run `manage_gcip_users.py disable-user` to block new sign-ins and token refreshes immediately (already-issued ID tokens may remain valid until natural expiry, up to roughly one hour), and drain or delete the prior Cloud Run revision if you need to terminate an already-open `/ws/agent` socket immediately.

### Rolling Back to `iam` Mode and Tearing Down in Safe Order

Why does teardown order matter so much? Clearing IAP `gcipSettings` before redeploying Cloud Run in `iam` mode prevents a mode mismatch, and removing `authorizedDomains` and OAuth redirect URIs **before** deleting a newly created Firebase Hosting site prevents a subdomain-takeover window where someone else could reclaim `<site>.web.app` while your project still trusts it.

Expect a brief access denial window between Step 1 and Step 2. Keep the exact same `$PROJECT`, `$LOCATION`, `$APP_ID`, `$PROJECT_NUMBER`, `$REGION`, `$SERVICE`, `$SA_EMAIL`, `$TENANT_ID`, `$ISOLATED_SITE`, and `$STATE_DIR`:

1. **Clear IAP `gcipSettings` and restore the backed-up Cloud IAM IAP policy** (if the backup's concurrency `etag` is stale, fetch the live policy with `gcloud iap web get-iam-policy` and update cleanly):
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py clear-iap-gcip \
     --project "$PROJECT" \
     --project-number "$PROJECT_NUMBER" \
     --region "$REGION" \
     --service "$SERVICE" \
     --yes)

   gcloud iap web set-iam-policy "${STATE_DIR}/iap-iam-backup.gcip-state.json" \
     --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --quiet
   ```

2. **Redeploy Cloud Run in `iam` mode without widening its original grants:** Inspect `${STATE_DIR}/iap-iam-backup.gcip-state.json` and pass **only** an already-authorized unconditional principal (`user:...` or `group:...` with no IAM condition). Run `unset IAP_DOMAINS` with `--iap-domains ""` so an inherited shell variable cannot widen access, and pin `--location` and `--app-id` explicitly. If the backup contains only conditional bindings and no unconditional principal, restore the prior IAM revision and traffic via a reviewed Cloud Run rollback instead:
   ```bash
   (unset IAP_DOMAINS && cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
     --project "$PROJECT" \
     --location "$LOCATION" \
     --app-id "$APP_ID" \
     --region "$REGION" \
     --service "$SERVICE" \
     --service-account "$SA_EMAIL" \
     --iap-auth-mode iam \
     --iap-domains "" \
     --iap-members "user:<existing-unconditional-principal>" \
     --route-all-traffic \
     --yes)

   # Confirm restored IAM bindings and live IAM sign-in before deleting GCIP resources
   gcloud iap web get-iam-policy \
     --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
   ```

3. **Delete tenant users and the dedicated tenant** (only when owned by this deployment):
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

4. **Remove deployment-added `authorizedDomains` and OAuth redirect URIs, then verify both removals** (never disable project-wide `allowTenants` or delete preexisting domains):
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py remove-authorized-domains \
     --project "$PROJECT" \
     --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json" \
     --yes)
   ```
   If Google Sign-In was enabled, delete `https://${ISOLATED_SITE}.web.app/__/auth/handler` from your OAuth 2.0 Web client in Google Cloud Console. Verify neither `${ISOLATED_SITE}.web.app` nor `${ISOLATED_SITE}.firebaseapp.com` appears in live `authorizedDomains` and that the redirect URI is gone from every OAuth client before moving to Step 5.

5. **Delete a newly created secondary Firebase Hosting site only after Step 4 is verified complete.** Always retain any adopted Hosting site (`--adopt-existing-site`). If a preexisting dependency requires keeping either `${ISOLATED_SITE}.web.app` or `${ISOLATED_SITE}.firebaseapp.com` authorized or registered, or if Step 4 cannot be verified, keep the Hosting site and stop to prevent subdomain takeover:
   ```bash
   run_firebase_tools hosting:sites:delete "$ISOLATED_SITE" --project "$PROJECT"
   ```

### Partial-Failure Recovery (Manual or Interrupted `deploy_gcip_iap.py deploy`)

If a deployment stops partway before writing `deployment.gcip-state.json`, determine exact ownership before touching any live resource:

- **Recover coordinates and ownership first:** Read `$PROJECT`, `$LOCATION`, `$APP_ID`, `$REGION`, `$SERVICE`, `$SA_EMAIL`, and `$ISOLATED_SITE` from your original CLI flags and `cloudbank/gecx-config.json` (and re-export them if you opened a new shell), read `$TENANT_ID`, `tenant_ownership`, and `added_authorized_domains` from `${STATE_DIR}/gcip-manifest.gcip-state.json`, and check whether `${STATE_DIR}/iap-iam-backup.gcip-state.json` exists (present only for preexisting Cloud Run services). Keep original pre-mutation backups untouched: `manage_gcip_users.py` refuses any preexisting `--backup-file` missing `_backup_resource_name`, and fails closed if `gcip-manifest.gcip-state.json` contains a non-empty legacy `pending_authorized_domains` list (inspect live domains via `manage_gcip_users.py list-authorized-domains`, reconcile deployment-added hosts into `added_authorized_domains`, and remove `pending_authorized_domains` before retrying).
- **If failure occurred before any Cloud Run or IAP write:** Run only ownership-verified cleanup starting at Step 3 (`tenant_ownership == "created"` only; keep `"reused"` tenants and unrelated users), Step 4 (`remove-authorized-domains --manifest-file` plus OAuth redirect removal and dual-alias verification), and the gated Step 5 Hosting check (always retaining adopted sites).
- **If failure occurred after Cloud Run deployment or during `set-iap-gcip`:** Inspect live IAP settings (`gcloud iap settings get`) and live Cloud Run traffic (`gcloud run services describe`). If live state cannot be confirmed, stop and investigate first. If `gcipSettings` is active on IAP, clear it first; then either restore the verified preexisting IAM baseline (Steps 1–2 with `unset IAP_DOMAINS`) or delete the verified newly created dedicated service (stopping if ownership is uncertain) **before** running ownership-verified tenant, domain, and gated Hosting cleanup (Steps 3–5).

---

## 5. Verification Status and Container Coupling

- **Offline automated CI verification:** Every credential-free check (`make check` and `make e2e`) runs offline against mocked REST responses, fake `gcloud` and `firebase-tools` harnesses, and localhost Playwright browsers. `deploy_cloud_run.py` is tested in `cloudbank/tests/test_deploy_cloud_run.py`, and `deploy_gcip_iap.py` is tested in `cloudbank/tests/test_deploy_gcip_iap.py` exercising real `manage_gcip_users` handlers and `deploy_cloud_run` planning/preflight logic against fake CLIs.
- **Verified live on Google Cloud:** `cloudbank/Dockerfile`, `cloudbank/auth_ui` (`auth_ui_cli.mjs` deployed to an isolated secondary Firebase Hosting site), `cloudbank/scripts/deploy_cloud_run.py --iap-auth-mode gcip`, and `cloudbank/scripts/manage_gcip_users.py` (`ensure-tenant`, `configure-google-idp`, `provision-user`, `provision-google-user`, `set-iap-gcip`, `clear-iap-gcip`, `delete-user`, `delete-tenant`, `remove-authorized-domains`) have been verified live on Google Cloud across Identity Toolkit v2 multi-tenancy, isolated Hosting sign-in, Cloud Run cutover, and live Static Maps rendering.
- **Offline-verified only so far:** `deploy_cloud_run.py --iap-auth-mode iam` (Python rewrite of IAM mode) and end-to-end live execution of the sequential `deploy_gcip_iap.py` driver have not yet been executed live against Google Cloud.
- **Coupled container updates:** Because `cloudbank/Dockerfile` packages the React SPA and FastAPI proxy together in one image, deploy and roll back the container as a single unit. If the WebSocket frame format changes between revisions, refresh open browser tabs so they pick up the matching web bundle.
