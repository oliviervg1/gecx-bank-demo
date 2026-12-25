# Cloud Run Direct IAP Deployment & GCIP Operator Guide

This runbook covers hosting the compiled React workbench (`cloudbank/web/dist`) and FastAPI proxy (`cloudbank/proxy`) from a single HTTPS origin on Google Cloud Run behind [Direct Identity-Aware Proxy (IAP)](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run) without a Global External Application Load Balancer.

`cloudbank/Dockerfile` builds both runtimes into one non-root container (`PROXY_STATIC_DIR=/app/web/dist`, listening on Cloud Run's injected `PORT` when `K_SERVICE` is set) so HTML, `AudioWorklet` modules, `/api/auth/ping`, WebSockets (`wss://<host>/ws/agent`), and Direct IAP cookies stay strictly same-origin. Both `cloudbank/.dockerignore` and `cloudbank/.gcloudignore` exclude `gecx-config.json`, `.env*`, `*.gcip-state.json`, `/auth_ui/`, `/web/e2e/`, `/web/src/__tests__/`, test configs, `.venv`, and `node_modules` from build contexts and Cloud Build staging uploads.

For trust boundaries, JWT verification rules, and location-privacy invariants, see [SECURITY.md](../../SECURITY.md). For local development, `make check`, CXAS bundle deployment (`./push.sh`), and CI, see the [Developer Workflow & CI/CD Guide](developer_workflow_and_cicd_guide.md). For Google Cloud platform details, see [Cloud Run Direct IAP](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run), [IAP External Identities](https://docs.cloud.google.com/iap/docs/external-identities), [authenticating external users](https://docs.cloud.google.com/iap/docs/authenticate-users-external-identities), and [Identity Platform multi-tenancy](https://docs.cloud.google.com/identity-platform/docs/multi-tenancy).

---

## 1. Required Google Cloud APIs, Tooling & Service Accounts

`cloudbank/scripts/deploy_cloud_run.py` deploys the Cloud Run service and targets the CXAS application (`CLOUDBANK_GCP_PROJECT_ID`) in the same Google Cloud project (`--project` or `gcp_project_id` in gitignored `cloudbank/gecx-config.json`). Enable these Google Cloud APIs before deploying:

1. Cloud Run Admin API (`run.googleapis.com`)
2. Cloud Build API (`cloudbuild.googleapis.com`)
3. Artifact Registry API (`artifactregistry.googleapis.com`)
4. Cloud Identity-Aware Proxy API (`iap.googleapis.com`)
5. Service Usage API (`serviceusage.googleapis.com`)
6. CX Agent Studio API (`ces.googleapis.com`)
7. Google Maps MCP API (`mapstools.googleapis.com`, plus `gcloud beta services mcp enable mapstools.googleapis.com` when required in your project) for live Local Rewards places, routes, and weather
8. Maps Static API (`static-maps-backend.googleapis.com`) when rendering live Google Static Maps on the Rewards screen
9. Identity Toolkit API (`identitytoolkit.googleapis.com`, required for `--iap-auth-mode gcip`, with Identity Platform enabled in the project)
10. Firebase Management API (`firebase.googleapis.com`) and Firebase Hosting API (`firebasehosting.googleapis.com`), required for `--iap-auth-mode gcip` to link Firebase and deploy the isolated secondary Hosting site (initialize Firebase Hosting once in Firebase Console under **Build -> Hosting -> Get started** before running `hosting:sites:create`, otherwise the API returns `404`)
11. Secret Manager API (`secretmanager.googleapis.com`), required when passing `--maps-static-api-key-secret` / `--maps-static-signing-secret`, custom IAP OAuth credentials (`--iap-oauth-client-id` and `--iap-oauth-secret-name` in `iam` mode), or `--client-secret-name` to `manage_gcip_users.py configure-google-idp`

Authenticate Google Cloud CLI and ADC (`gcloud auth login` and `gcloud auth application-default login`), plus Firebase Hosting tooling (`npx --yes firebase-tools login`) when using `gcip` mode. For `gcip` mode, retrieve the project's browser-public Firebase Web API key from Identity Platform or Firebase project settings; the same key is passed to `cloudbank/auth_ui` and `--gcip-login-page-uri`.

### Service Accounts & Optional Static Maps Secrets

- **Runtime service account (`--service-account`):** Create a dedicated least-privilege service account in `--project` (`deploy_cloud_run.py` refuses default Compute Engine `-compute@developer.gserviceaccount.com` and App Engine `@appspot.gserviceaccount.com` service accounts). Because `cloudbank/proxy` sends `x-goog-user-project`, the runtime service account needs both `roles/serviceusage.serviceUsageConsumer` and the CX Agent Studio session role on `--project`. Passing `--cxas-role` (such as `--cxas-role roles/ces.client`) binds both roles on `--project`; omitting `--cxas-role` leaves project IAM untouched so you grant both roles manually (and if you point `CLOUDBANK_GCP_PROJECT_ID` at a separate CXAS project, grant the CXAS session role in that project manually as well).
- **Maps MCP service account (`maps_mcp_service_account`):** Reuse the dedicated least-privilege service account configured before pushing the CXAS bundle (`roles/mcp.toolUser` on `--project` and `roles/iam.serviceAccountTokenCreator` granted to `service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`).
- **Optional production Static Maps secrets:** Provision a production API key restricted strictly to `static-maps-backend.googleapis.com` and exact HTTPS `.run.app` referrers (never adding `localhost`), store it in Secret Manager without a trailing newline, and pass `--maps-static-api-key-secret "<name>"` (plus optional `--maps-static-signing-secret "<name>"` for server-side HMAC-SHA1 signing). On a fresh service with no prior Maps secret bindings, omitting both flags uses the offline coordinate-free stop summary card. Because `deploy_cloud_run.py` applies `--update-secrets` to preserve unrelated secret bindings, omitting those flags on an already-configured service does **not** remove existing `PROXY_MAPS_STATIC_API_KEY` or `PROXY_MAPS_STATIC_SIGNING_SECRET` bindings; to disable Static Maps on an existing service without affecting unrelated secrets, remove only those two bindings explicitly:
  ```bash
  gcloud run services update "<service>" \
    --region="<region>" \
    --remove-secrets=PROXY_MAPS_STATIC_API_KEY,PROXY_MAPS_STATIC_SIGNING_SECRET
  ```

---

## 2. Mode A: Cloud IAM Direct IAP (`--iap-auth-mode iam`, Default)

Use Cloud IAM mode when all reviewers can be granted `roles/iap.httpsResourceAccessor` in Cloud IAM. Always quote placeholder values in shell commands, and note that `deploy_cloud_run.py` calls additive `add-iam-policy-binding` (never removing prior IAM bindings on an existing service). Pick one option below; if switching an existing service from domain-wide access to member-only access, either deploy a fresh `--service` or remove preexisting domain bindings with `gcloud iap web remove-iam-policy-binding`, verify direct service-level bindings with `gcloud iap web get-iam-policy`, and review inherited project/folder/org IAP grants.

### Option A1: Organization Domain + Individual Members

```bash
(cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
  --service "cloudbank-org-ui" \
  --service-account "cloudbank-proxy@<your-gcp-project-id>.iam.gserviceaccount.com" \
  --maps-static-api-key-secret "cloudbank-maps-static-api-key" \
  --iap-domains "example.com" \
  --iap-members "user:alice@example.com,group:banking-demo@example.com" \
  --yes)
```

### Option A2: Member-Only Service (with Optional Custom OAuth Client)

Use a fresh `--service` name (or clear preexisting domain IAM bindings first) and explicitly `unset IAP_DOMAINS` + `--iap-domains ""` because `deploy_cloud_run.py` merges `IAP_DOMAINS` from the environment with `--iap-members`:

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

Use Identity Platform mode when organization policies prevent external Cloud IAM bindings on `roles/iap.httpsResourceAccessor` and invited external reviewers authenticate through a dedicated Identity Platform tenant and an isolated Firebase Hosting sign-in site (`cloudbank/auth_ui`).

### Governance & Preflight Prerequisites

Complete these checks before writing real reviewer data or running either the sequential driver or manual steps:

- Obtain explicit approval to store real reviewer emails in Identity Platform and Cloud Run revision environment variables, record a concrete teardown expiry date, and restrict project and Cloud Run viewer roles (`roles/run.viewer`) because `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_DENIED_EMAILS` appear in Cloud Run revision configuration.
- Before opting in to `--route-all-traffic` or `--clear-revision-tags` on an existing Cloud Run service, inspect live traffic splits and revision tags (`gcloud run services describe "<service>" --project="<project>" --region="<region>" --format=json`) so you do not divert traffic or drop tagged routes unexpectedly.
- Keep all private email files, backups, state directories, and deployment manifests outside this repository checkout with owner-only permissions (`0700` directory, `0600` files). Never pass real reviewer emails or OAuth secrets on command lines (`deploy_gcip_iap.py`, `manage_gcip_users.py`, and `deploy_cloud_run.py --iap-auth-mode gcip` refuse raw email and secret CLI flags). Delete state directories and backups securely once they are no longer needed for audit or rollback.

### Option 1: Sequential Driver (`deploy_gcip_iap.py`)

[`cloudbank/scripts/deploy_gcip_iap.py`](../../cloudbank/scripts/deploy_gcip_iap.py) sequentially drives `manage_gcip_users.py`, `cloudbank/auth_ui`, and `deploy_cloud_run.py`, persisting owner-only `0600` deployment coordinates (`deployment.gcip-state.json`), pre-mutation project backups, and delta manifests (`*.gcip-state.json`) under an owner-only `0700` `--state-dir` outside this checkout.

1. Prepare an owner-only workspace outside this checkout and populate the `0600` email files in a private editor:
   ```bash
   WORK_DIR="$(umask 077 && mktemp -d /secure/dir/cloudbank-gcip-XXXXXX)" && [ -d "$WORK_DIR" ] && \
     STATE_DIR="${WORK_DIR}/state" && INPUTS_DIR="${WORK_DIR}/inputs" && \
     mkdir -m 700 "${STATE_DIR}" "${INPUTS_DIR}" && \
     install -m 600 /dev/null "${INPUTS_DIR}/password-emails.txt" && \
     install -m 600 /dev/null "${INPUTS_DIR}/google-emails.txt"
   ```

2. Deploy end-to-end (`deploy`):
   `deploy` requires an empty owner-only `--state-dir` (use `add-users`, `revoke-users`, or `teardown` on an already-deployed directory). If an earlier `deploy` failed mid-flight, keep the original backups and manifest and follow the partial-failure recovery checklist in Section 4 rather than restarting from a fresh directory against an active target. For password-only deployments, pass `--providers "password"` and omit `--oauth-client-id`, `--oauth-secret-name`, and `--google-emails-file`. When `google.com` is enabled, omit `--yes` on the initial interactive run so the driver pauses for you to register `https://<isolated-hosting-site-id>.web.app/__/auth/handler` on your OAuth 2.0 Web client. Pass `--adopt-existing-site` when reusing an existing secondary Hosting site and `--tenant-id "<id>"` when adopting an existing tenant (adopted resources are retained on teardown):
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

3. Add or revoke reviewers (`add-users`, `revoke-users`):
   Always use `revoke-users` on driver-managed deployments so `${STATE_DIR}/deployment.gcip-state.json` stays aligned with the live Cloud Run allowlist and denylist. Pass `--route-all-traffic` (and `--clear-revision-tags` when tags exist) explicitly if the Cloud Run service has pinned traffic splits:
   ```bash
   install -m 600 /dev/null "${INPUTS_DIR}/new-password-emails.txt"
   # Populate with one new reviewer email per line before running add-users
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py add-users \
     --state-dir "${STATE_DIR}" \
     --password-emails-file "${INPUTS_DIR}/new-password-emails.txt")

   install -m 600 /dev/null "${INPUTS_DIR}/revoke-emails.txt"
   # Populate with one revoked email per line before running revoke-users
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py revoke-users \
     --state-dir "${STATE_DIR}" \
     --emails-file "${INPUTS_DIR}/revoke-emails.txt" \
     --disable-accounts)
   ```

4. Teardown, IAM rollback, and hosting-only release (`teardown`, `release-hosting`):
   Use `--delete-service` strictly for a script-created dedicated GCIP Cloud Run service, or `--restore-iam-member` to roll back a preexisting service to Cloud IAM mode using an unconditional principal verified against `${STATE_DIR}/iap-iam-backup.gcip-state.json`. When `google.com` was enabled on a script-created Hosting site, `teardown` retains the site until you remove `https://<isolated-hosting-site-id>.web.app/__/auth/handler` from your OAuth Web client and run `release-hosting` (which verifies both `<site>.web.app` and `<site>.firebaseapp.com` are absent from live `authorizedDomains` without touching Cloud Run, IAP, or tenants):
   ```bash
   # Option A: Delete a script-created Cloud Run service and clean up tenant/domains
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
     --state-dir "${STATE_DIR}" \
     --delete-service)

   # Option B: Roll back a preexisting Cloud Run service to Cloud IAM mode
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py teardown \
     --state-dir "${STATE_DIR}" \
     --restore-iam-member "user:<existing-unconditional-principal>")

   # Final hosting-only release (after removing the OAuth redirect URI)
   (cd cloudbank && uv run --locked python scripts/deploy_gcip_iap.py release-hosting \
     --state-dir "${STATE_DIR}" \
     --confirm-oauth-redirect-removed)
   ```

### Option 2: Manual Step-by-Step Reference (`manage_gcip_users.py` & `deploy_cloud_run.py`)

Set shared shell variables once so every preflight, cutover, and rollback step targets the exact same resource, keeping one owner-only `STATE_DIR` outside this checkout across retries and rollback:

```bash
PROJECT="<your-gcp-project-id>"
REGION="europe-west1"
SERVICE="cloudbank"
SA_EMAIL="cloudbank-proxy@${PROJECT}.iam.gserviceaccount.com"
ISOLATED_SITE="<isolated-hosting-site-id>"   # Must differ from $PROJECT

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)' --quiet)" && \
  [[ "$PROJECT_NUMBER" =~ ^[0-9]+$ ]] && \
  STATE_DIR="$(umask 077 && mktemp -d /secure/dir/cloudbank-gcip-XXXXXX)" && \
  [ -d "$STATE_DIR" ] && \
  CLOUD_RUN_HOST="${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app" && \
  export PROJECT PROJECT_NUMBER REGION SERVICE SA_EMAIL ISOLATED_SITE CLOUD_RUN_HOST STATE_DIR
```

0. **Go/No-Go preflight & non-clobbering `0600` backups:**
   Verify effective org ingress policy allows Direct IAP, inspect live `roles/run.invoker` bindings, and write non-clobbering JSON backups. Abort if `constraints/run.allowedIngress` blocks Direct IAP, any export fails, or `run-iam-backup.json` contains `allUsers` or `allAuthenticatedUsers` on `roles/run.invoker`:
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

1. **Reserve and verify the isolated secondary Firebase Hosting site first** (distinct from `$PROJECT`) before authorizing its hostname or OAuth redirect URI:
   ```bash
   npx --yes firebase-tools hosting:sites:list --project "$PROJECT"
   npx --yes firebase-tools hosting:sites:create "$ISOLATED_SITE" --project "$PROJECT"
   ```

2. **Create and harden the tenant (`ensure-tenant`):**
   Snapshots project config, checks `allowDuplicateEmails: false`, enables multi-tenancy, journals only newly added `authorizedDomains` into `--manifest-file` (`${ISOLATED_SITE}.web.app`, `${CLOUD_RUN_HOST}`, `iap.googleapis.com`), and disables self-signup, self-deletion, email-link sign-in, and anonymous users. Script-generated backups written by `manage_gcip_users.py` (`gcip-config-backup.gcip-state.json` and optional `--backup-file` on `set-iap-gcip` / `clear-iap-gcip`) always record `_backup_resource_name` bound to the target resource and fail closed on name-only backups lacking `_backup_resource_name` (distinct from raw `gcloud` JSON exports such as `iap-iam-backup.gcip-state.json`, `run-service-backup.json`, `run-iam-backup.json`, and `iap-settings-backup.json`). Serialize project-level `authorizedDomains` updates across operators because Identity Platform `projects.updateConfig` has no optimistic concurrency check:
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py ensure-tenant \
     --project "$PROJECT" \
     --authorized-domains "${ISOLATED_SITE}.web.app,${CLOUD_RUN_HOST},iap.googleapis.com" \
     --backup-file "${STATE_DIR}/gcip-config-backup.gcip-state.json" \
     --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json")
   export TENANT_ID="<tenant-id-from-ensure-tenant-output>"
   ```

3. **Choose providers (`password,google.com` or password-only)** and keep the same selection across Identity Platform, `cloudbank/auth_ui`, and `deploy_cloud_run.py`:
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

4. **Pre-provision invited accounts and build `allowed-emails.txt` (`0600`):**
   `provision-user` sends an Identity Platform `PASSWORD_RESET` email (`returnOobLink: false`) so choosing a password proves mailbox ownership (`email_verified: true`). `provision-google-user` (when `google.com` is enabled) pre-provisions unverified records for trusted Google accounts under `allowDuplicateEmails: false`; if a managed Google domain does not auto-link under `disabledUserSignup: true`, run `send-reset` for that user without relaxing `disabledUserSignup`:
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

5. **Build and deploy `cloudbank/auth_ui` to the isolated secondary Hosting site** (see [`cloudbank/auth_ui/README.md`](../../cloudbank/auth_ui/README.md)):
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
   Expect a brief denial window during forward cutover while the new `gcip` revision serves before `set-iap-gcip` updates IAP. Every redeploy replaces the container's complete environment-variable policy, so unset inherited IAP environment variables (including `IAP_ALLOWED_DOMAINS`, which is OR-ed with `--iap-allowed-emails-file`), pin `--gcip-project-id "$PROJECT"`, and pass the full allowlist, provider list, and any active `--iap-denied-emails-file` (plus `--iap-allowed-domains` only if you deliberately want whole-domain grants) on every update. Share only the canonical URL `https://${CLOUD_RUN_HOST}` with reviewers (never Cloud Run's legacy hash alias):
   ```bash
   (unset IAP_MEMBERS IAP_DOMAINS IAP_ALLOWED_DOMAINS IAP_ALLOWED_EMAILS_FILE IAP_DENIED_EMAILS_FILE && \
     cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
     --project "$PROJECT" \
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

### What `deploy_cloud_run.py` Enforces Across Both Modes

- Validates non-placeholder project/app IDs, explicit non-default `--service-account`, absence of `PROXY_AUTH_TOKEN`, and strict separation between `iam` and `gcip` flags (refusing raw email CLI flags and enforcing `0600`/`0400` regular non-symlink files outside `cloudbank/`).
- Checks `gcloud run services get-iam-policy` before cutover and aborts if `allUsers` or `allAuthenticatedUsers` appears on `roles/run.invoker`.
- Builds via Cloud Build into Artifact Registry, deploys with `--no-allow-unauthenticated`, `--iap`, `--session-affinity`, `--max-instances=1`, `--concurrency=80`, `--timeout=3600`, and `PROXY_MAX_SESSION_SECONDS=3300` via a `0600` `--env-vars-file` YAML, and verifies 100% traffic on `.status.latestReadyRevisionName` (zero stale revision tags) before mutating IAP settings.
- In `gcip` mode, invokes `manage_gcip_users.py set-iap-gcip` with a scoped `updateMask` `PATCH` and verifies unrelated IAP fields (`oauthSettings`, `corsSettings`, `reauthSettings`, `applicationSettings`) stay intact.
- In `iam` mode, reads live IAP settings first and refuses to roll out an `iam` revision while `gcipSettings` is still active on IAP.

---

## 4. Revocation, Rollback & Teardown (`gcip` Mode)

### Revoking an Individual Reviewer

See [SECURITY.md](../../SECURITY.md) §1 for full three-layer revocation semantics. Because `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_ALLOWED_DOMAINS` use OR semantics, remove all matching grants or add the exact email to `--iap-denied-emails-file` (`PROXY_IAP_DENIED_EMAILS` takes precedence) and verify 100% traffic on the updated revision. Run `manage_gcip_users.py disable-user` to block new sign-ins immediately and fail token refresh once the current ID token expires (up to roughly one hour), and drain or delete the previous Cloud Run revision to cut off an already-open `/ws/agent` socket immediately.

### Rolling Back to `iam` Mode & Tearing Down in Required Order

Expect a brief access denial window between clearing IAP `gcipSettings` (step 1) and completing the `iam` Cloud Run rollout (step 2). Run all steps against the same `$PROJECT`, `$PROJECT_NUMBER`, `$REGION`, `$SERVICE`, `$SA_EMAIL`, `$TENANT_ID`, `$ISOLATED_SITE`, and `$STATE_DIR`:

1. Clear IAP `gcipSettings` and restore the backed-up service-scoped Cloud IAM IAP policy (if the backup's concurrency tag is stale, re-read live policy with `gcloud iap web get-iam-policy` and update cleanly):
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

2. Redeploy the same Cloud Run service in `iam` mode without widening its original grants. Inspect `${STATE_DIR}/iap-iam-backup.gcip-state.json` and pass **only** an already-authorized unconditional principal (`user:...` or `group:...` with no IAM condition). Explicitly `unset IAP_DOMAINS` and pass `--iap-domains ""` so an inherited shell variable cannot add a broad domain grant. If the backup contains only conditional bindings and no unconditional principal, restore the prior IAM revision and traffic via a reviewed Cloud Run rollback instead:
   ```bash
   (unset IAP_DOMAINS && cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
     --project "$PROJECT" \
     --region "$REGION" \
     --service "$SERVICE" \
     --service-account "$SA_EMAIL" \
     --iap-auth-mode iam \
     --iap-domains "" \
     --iap-members "user:<existing-unconditional-principal>" \
     --route-all-traffic \
     --yes)

   # Verify restored IAM bindings and confirm live IAM access before destructive teardown
   gcloud iap web get-iam-policy \
     --project="$PROJECT" --resource-type=cloud-run --region="$REGION" --service="$SERVICE" --format=json --quiet
   ```

3. Delete tenant users and delete the dedicated Identity Platform tenant (only if owned by this deployment):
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

4. Remove deployment-added `authorizedDomains` and OAuth redirect URIs, then verify both removals (never disable project-wide `allowTenants` or remove preexisting domains):
   ```bash
   (cd cloudbank && uv run --locked python scripts/manage_gcip_users.py remove-authorized-domains \
     --project "$PROJECT" \
     --manifest-file "${STATE_DIR}/gcip-manifest.gcip-state.json" \
     --yes)
   ```
   If Google Sign-In was enabled, remove `https://${ISOLATED_SITE}.web.app/__/auth/handler` from your OAuth 2.0 Web client in Google Cloud Console. Verify that neither `${ISOLATED_SITE}.web.app` nor `${ISOLATED_SITE}.firebaseapp.com` appears in live Identity Platform `authorizedDomains` and that the redirect URI no longer appears on any OAuth client before proceeding.

5. Delete a newly created isolated Firebase Hosting site **only after** step 4 is verified complete. Retain any adopted Hosting site (`--adopt-existing-site`). If a preexisting dependency requires keeping either `${ISOLATED_SITE}.web.app` or `${ISOLATED_SITE}.firebaseapp.com` authorized or registered, or if either step 4 removal cannot be verified, retain the Hosting site and stop to avoid a subdomain-takeover window:
   ```bash
   npx --yes firebase-tools hosting:sites:delete "$ISOLATED_SITE" --project "$PROJECT"
   ```

### Partial-Failure Recovery (Manual or Interrupted `deploy_gcip_iap.py deploy`)

- **Identify coordinates and ownership first:** If `deploy_gcip_iap.py deploy` failed before writing `deployment.gcip-state.json`, take `$PROJECT`, `$REGION`, `$SERVICE`, `$SA_EMAIL`, and `$ISOLATED_SITE` from your original CLI flags and `cloudbank/gecx-config.json`, read `$TENANT_ID`, `tenant_ownership`, and `added_authorized_domains` from `${STATE_DIR}/gcip-manifest.gcip-state.json`, and check whether `${STATE_DIR}/iap-iam-backup.gcip-state.json` exists (present only for a preexisting Cloud Run service). Preserve original pre-mutation backups without overwriting them and verify resource ownership before retrying: `manage_gcip_users.py` rejects any pre-existing `--backup-file` missing `_backup_resource_name` (even if `name` matches, distinguishing script-generated backups from raw `gcloud` exports), and fails closed if `${STATE_DIR}/gcip-manifest.gcip-state.json` contains a non-empty legacy `pending_authorized_domains` list (inspect live domains via `manage_gcip_users.py list-authorized-domains`, reconcile deployment-added hosts into `added_authorized_domains`, and remove `pending_authorized_domains` before retrying).
  - *Cloud Run service:* Restore `${STATE_DIR}/iap-iam-backup.gcip-state.json` and redeploy `iam` mode (steps 1 and 2, with `unset IAP_DOMAINS`) only for a verified preexisting service with a saved baseline; for a verified newly created dedicated service, clear IAP `gcipSettings` and delete only that service; if ownership is uncertain, stop and inspect live revisions and IAM bindings first.
  - *Tenant, users & Hosting site:* Delete tenant users and the tenant (step 3) only when `tenant_ownership == "created"` (retain `"reused"` tenants and unrelated users). Always retain an adopted Hosting site, and verify both `.web.app` and `.firebaseapp.com` aliases plus OAuth redirects are cleared (steps 4 and 5) before deleting a newly created site.
- **Failure before any Cloud Run or IAP write:** Run only ownership-verified cleanup starting at step 3 (`tenant_ownership == "created"`), step 4 (`remove-authorized-domains --manifest-file` plus OAuth redirect removal and dual-alias verification), and the gated step 5 Hosting check.
- **Failure after any Cloud Run deployment or during `set-iap-gcip`:** Inspect live IAP settings (`gcloud iap settings get`) and live Cloud Run serving traffic (`gcloud run services describe`). If live state cannot be determined, stop and investigate first. If `gcipSettings` is active on IAP, clear it first; then restore the verified preexisting IAM baseline (steps 1 and 2) or delete the verified newly created dedicated service **before** running ownership-verified tenant, domain, or gated Hosting cleanup (steps 3–5).

---

## 5. Verification Status & Deployment Coupling

- **Offline automated CI verification:** All Python, proxy, web, and `auth_ui` credential-free gates (`make check` and `make e2e`) run offline against mocked REST responses, fake `gcloud` / `firebase-tools` harnesses, and localhost Playwright browsers. Specifically, `deploy_cloud_run.py` is tested in `cloudbank/tests/test_deploy_cloud_run.py`, and `deploy_gcip_iap.py` is tested in `cloudbank/tests/test_deploy_gcip_iap.py` executing real `manage_gcip_users` handlers and `deploy_cloud_run` planning/preflight logic against fake CLIs.
- **Live component verification on Google Cloud:** `cloudbank/Dockerfile`, `cloudbank/auth_ui` (`auth_ui_cli.mjs` deploying to an isolated secondary Firebase Hosting site), `cloudbank/scripts/deploy_cloud_run.py --iap-auth-mode gcip`, and `cloudbank/scripts/manage_gcip_users.py` (`ensure-tenant`, `configure-google-idp`, `provision-user`, `provision-google-user`, `set-iap-gcip`, `clear-iap-gcip`, `delete-user`, `delete-tenant`, `remove-authorized-domains`) have been verified live on Google Cloud across real Identity Toolkit v2 multi-tenant sequencing, isolated Hosting login, Cloud Run revision cutover, and live Static Maps rendering.
- **Not yet executed live on Google Cloud:** `deploy_cloud_run.py --iap-auth-mode iam` (Python rewrite of IAM mode) and end-to-end live execution of the sequential `deploy_gcip_iap.py` driver remain offline-verified only.
- **Coupled SPA and proxy container:** `cloudbank/Dockerfile` builds and deploys the React SPA and FastAPI proxy as one image. Deploy and roll back the container image as a single unit; if the WebSocket wire contract changes between revisions, reload open browser tabs so they fetch the matching SPA bundle.
