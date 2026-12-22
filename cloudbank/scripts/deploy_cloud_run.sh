#!/usr/bin/env bash
# Deploy the single-origin Cloudbank web + BidiRunSession proxy container to
# Google Cloud Run behind Direct Identity-Aware Proxy (IAP).
#
# Supports two mutually isolated Direct IAP authentication modes:
#   - iam  (default): Google Cloud IAM (`roles/iap.httpsResourceAccessor`)
#   - gcip:           Identity Platform External Identities (`gcipSettings`)
#
# Zero project IDs, project numbers, `.run.app` URLs, OAuth client IDs, app UUIDs,
# reviewer emails, or organization domains are hardcoded here; all target
# identifiers come from gitignored `cloudbank/gecx-config.json`, environment
# variables, CLI options, or `0600` email files / stdin outside `cloudbank/`.
set -euo pipefail

export CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CLOUDBANK_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${CLOUDBANK_DIR}"

usage() {
  cat <<'EOF'
Usage: ./cloudbank/scripts/deploy_cloud_run.sh [options]

Required parameters (via flags or environment variables):
  --service-account <email>      Dedicated runtime service account email (`SA_EMAIL` or
                                 `CLOUDBANK_SERVICE_ACCOUNT`); default Compute Engine
                                 `*-compute@developer.gserviceaccount.com` is refused.

Mode selection:
  --iap-auth-mode <iam|gcip>     Direct IAP authentication mode (`IAP_AUTH_MODE`,
                                 default: `iam`). Modes are strictly mutually isolated.

IAM mode (`--iap-auth-mode iam`, default):
  --iap-members <csv>            Comma-separated IAM principals granted
                                 `roles/iap.httpsResourceAccessor` (`IAP_MEMBERS`).
  --iap-domains <csv>            Comma-separated Workspace/Cloud Identity domains granted
                                 `roles/iap.httpsResourceAccessor` (`IAP_DOMAINS`).
  --iap-oauth-client-id <id>     Optional custom IAP OAuth 2.0 client ID
                                 (`IAP_OAUTH_CLIENT_ID`); requires `--iap-oauth-secret-name`.
  --iap-oauth-secret-name <name> Secret Manager secret holding the custom IAP OAuth client
                                 secret (`IAP_OAUTH_SECRET_NAME`).

Identity Platform / GCIP mode (`--iap-auth-mode gcip`):
  --gcip-project-id <id>         Identity Platform GCP project ID (`GCIP_PROJECT_ID`,
                                 defaults to `--project` when omitted).
  --gcip-tenant-id <id>          Case-preserving Identity Platform tenant ID
                                 (`GCIP_TENANT_ID`, required).
  --gcip-login-page-uri <url>    HTTPS Firebase Hosting login page URI including a
                                 non-empty `apiKey=` query parameter (`GCIP_LOGIN_PAGE_URI`).
  --iap-allowed-emails-file <p>  Path to a `0600` file outside `cloudbank/` (or `-` for
                                 stdin) listing allowed email addresses (`IAP_ALLOWED_EMAILS_FILE`).
  --iap-allowed-domains <csv>    Comma-separated allowed email domains (`IAP_ALLOWED_DOMAINS`).
  --iap-denied-emails-file <p>   Optional path to a `0600` file outside `cloudbank/` (or `-`
                                 for stdin) listing denied email addresses (`IAP_DENIED_EMAILS_FILE`).
  --iap-allowed-providers <csv>  Comma-separated allowed GCIP providers
                                 (`IAP_ALLOWED_PROVIDERS`, default: `password,google.com`).

Revision traffic reconciliation:
  --route-all-traffic            Explicitly shift 100% traffic to the deployed revision
                                 if stale splits or pinned revisions exist.
  --clear-revision-tags          Explicitly clear stale Cloud Run revision traffic tags
                                 before enabling or updating IAP settings.

Optional parameters:
  --config <path>                Path to CXAS config JSON (default: `gecx-config.json`,
                                 falling back to `gecx-config.example.json`).
  --project <id>                 GCP project ID (`CLOUDBANK_GCP_PROJECT_ID`).
  --location <loc>               CX Agent Studio (GECX) app location (`CLOUDBANK_LOCATION`).
  --app-id <uuid>                Deployed CXAS app ID (`CLOUDBANK_APP_ID`).
  --region <region>              Cloud Run & Artifact Registry region
                                 (`CLOUDBANK_CLOUD_RUN_REGION`, default: `europe-west1`).
  --service <name>               Cloud Run service name (`CLOUDBANK_CLOUD_RUN_SERVICE`,
                                 default: `cloudbank`).
  --ar-repo <name>               Artifact Registry Docker repository (`CLOUDBANK_AR_REPO`,
                                 default: `cloudbank`).
  --image-tag <tag>              Container image tag (`CLOUDBANK_IMAGE_TAG`, default: UTC
                                 timestamp).
  --cxas-role <role>             Optional IAM role ID for CXAS BidiRunSession access
                                 (`CLOUDBANK_CXAS_ROLE`); when set, binds both this role
                                 and `roles/serviceusage.serviceUsageConsumer` to
                                 `--service-account`.
  --extra-hosts <csv>            Optional comma-separated custom domain hostnames to allow
                                 alongside `.run.app` URLs (`CLOUDBANK_EXTRA_ALLOWED_HOSTS`).
  --maps-static-api-key-secret <name>
                                 Optional Secret Manager secret holding the HTTP-referrer
                                 and Static-API-restricted key bound to
                                 `PROXY_MAPS_STATIC_API_KEY` via `--update-secrets`
                                 (`MAPS_STATIC_API_KEY_SECRET`).
  --maps-static-signing-secret <name>
                                 Optional Secret Manager secret holding the base64url
                                 HMAC-SHA1 URL signing secret bound to
                                 `PROXY_MAPS_STATIC_SIGNING_SECRET` via `--update-secrets`
                                 (`MAPS_STATIC_SIGNING_SECRET`); requires
                                 `--maps-static-api-key-secret`.
  --max-instances <n>            Cloud Run `--max-instances` (`CLOUDBANK_MAX_INSTANCES`,
                                 default: `1`).
  --concurrency <n>              Cloud Run `--concurrency` (`CLOUDBANK_CONCURRENCY`,
                                 default: `80`).
  --max-sessions <n>             Per-instance `PROXY_MAX_SESSIONS` (default: `4`).
  --max-sessions-per-user <n>    Per-user `PROXY_MAX_SESSIONS_PER_USER` (default: `2`).
  --max-session-seconds <n>      `PROXY_MAX_SESSION_SECONDS` (default: `3300`, < `3600`).
  -y, --yes                      Confirm deployment without interactive TTY prompt.
  -h, --help                     Show this help message and exit.
EOF
}

CONFIG_FILE=""
CLI_PROJECT=""
CLI_LOCATION=""
CLI_APP_ID=""
REGION="${CLOUDBANK_CLOUD_RUN_REGION:-europe-west1}"
SERVICE_NAME="${CLOUDBANK_CLOUD_RUN_SERVICE:-cloudbank}"
AR_REPO="${CLOUDBANK_AR_REPO:-cloudbank}"
IMAGE_TAG="${CLOUDBANK_IMAGE_TAG:-}"
SA_EMAIL_VAL="${SA_EMAIL:-${CLOUDBANK_SERVICE_ACCOUNT:-}}"
CXAS_ROLE="${CLOUDBANK_CXAS_ROLE:-}"
IAP_AUTH_MODE="${IAP_AUTH_MODE:-iam}"
IAP_MEMBERS_RAW="${IAP_MEMBERS:-}"
IAP_DOMAINS_RAW="${IAP_DOMAINS:-}"
EXTRA_HOSTS_RAW="${CLOUDBANK_EXTRA_ALLOWED_HOSTS:-}"
OAUTH_CLIENT_ID="${IAP_OAUTH_CLIENT_ID:-}"
OAUTH_SECRET_NAME="${IAP_OAUTH_SECRET_NAME:-}"
MAPS_STATIC_API_KEY_SECRET_VAL="${MAPS_STATIC_API_KEY_SECRET:-}"
MAPS_STATIC_SIGNING_SECRET_VAL="${MAPS_STATIC_SIGNING_SECRET:-}"

# Preserve explicit-empty distinction for GCIP env vars so blank exports fail closed
if [ "${GCIP_PROJECT_ID+x}" = "x" ]; then
  GCIP_PROJECT_ID_SET="true"
else
  GCIP_PROJECT_ID=""
  GCIP_PROJECT_ID_SET="false"
fi
if [ "${GCIP_TENANT_ID+x}" = "x" ]; then
  GCIP_TENANT_ID_SET="true"
else
  GCIP_TENANT_ID=""
  GCIP_TENANT_ID_SET="false"
fi
if [ "${GCIP_LOGIN_PAGE_URI+x}" = "x" ]; then
  GCIP_LOGIN_PAGE_URI_SET="true"
else
  GCIP_LOGIN_PAGE_URI=""
  GCIP_LOGIN_PAGE_URI_SET="false"
fi
if [ "${IAP_ALLOWED_EMAILS_FILE+x}" = "x" ]; then
  IAP_ALLOWED_EMAILS_FILE_SET="true"
else
  IAP_ALLOWED_EMAILS_FILE=""
  IAP_ALLOWED_EMAILS_FILE_SET="false"
fi
if [ "${IAP_DENIED_EMAILS_FILE+x}" = "x" ]; then
  IAP_DENIED_EMAILS_FILE_SET="true"
else
  IAP_DENIED_EMAILS_FILE=""
  IAP_DENIED_EMAILS_FILE_SET="false"
fi
if [ "${IAP_ALLOWED_DOMAINS+x}" = "x" ]; then
  IAP_ALLOWED_DOMAINS_RAW="${IAP_ALLOWED_DOMAINS}"
  IAP_ALLOWED_DOMAINS_SET="true"
else
  IAP_ALLOWED_DOMAINS_RAW=""
  IAP_ALLOWED_DOMAINS_SET="false"
fi
if [ "${IAP_ALLOWED_PROVIDERS+x}" = "x" ]; then
  IAP_ALLOWED_PROVIDERS_RAW="${IAP_ALLOWED_PROVIDERS}"
  IAP_ALLOWED_PROVIDERS_SET="true"
else
  IAP_ALLOWED_PROVIDERS_RAW=""
  IAP_ALLOWED_PROVIDERS_SET="false"
fi

ROUTE_ALL_TRAFFIC="false"
CLEAR_REVISION_TAGS="false"
MAX_INSTANCES="${CLOUDBANK_MAX_INSTANCES:-1}"
CONCURRENCY="${CLOUDBANK_CONCURRENCY:-80}"
MAX_SESSIONS="${PROXY_MAX_SESSIONS:-4}"
MAX_SESSIONS_PER_USER="${PROXY_MAX_SESSIONS_PER_USER:-2}"
MAX_SESSION_SECONDS="${PROXY_MAX_SESSION_SECONDS:-3300}"
ASSUME_YES="false"

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    -y|--yes)
      ASSUME_YES="true"
      shift
      ;;
    --route-all-traffic)
      ROUTE_ALL_TRAFFIC="true"
      shift
      ;;
    --clear-revision-tags)
      CLEAR_REVISION_TAGS="true"
      shift
      ;;
    --config)
      [ $# -ge 2 ] || { echo "error: --config requires a path" >&2; exit 1; }
      CONFIG_FILE="$2"
      shift 2
      ;;
    --config=*)
      CONFIG_FILE="${1#*=}"
      shift
      ;;
    --project)
      [ $# -ge 2 ] || { echo "error: --project requires a value" >&2; exit 1; }
      CLI_PROJECT="$2"
      shift 2
      ;;
    --project=*)
      CLI_PROJECT="${1#*=}"
      shift
      ;;
    --location)
      [ $# -ge 2 ] || { echo "error: --location requires a value" >&2; exit 1; }
      CLI_LOCATION="$2"
      shift 2
      ;;
    --location=*)
      CLI_LOCATION="${1#*=}"
      shift
      ;;
    --app-id)
      [ $# -ge 2 ] || { echo "error: --app-id requires a value" >&2; exit 1; }
      CLI_APP_ID="$2"
      shift 2
      ;;
    --app-id=*)
      CLI_APP_ID="${1#*=}"
      shift
      ;;
    --region)
      [ $# -ge 2 ] || { echo "error: --region requires a value" >&2; exit 1; }
      REGION="$2"
      shift 2
      ;;
    --region=*)
      REGION="${1#*=}"
      shift
      ;;
    --service)
      [ $# -ge 2 ] || { echo "error: --service requires a value" >&2; exit 1; }
      SERVICE_NAME="$2"
      shift 2
      ;;
    --service=*)
      SERVICE_NAME="${1#*=}"
      shift
      ;;
    --ar-repo)
      [ $# -ge 2 ] || { echo "error: --ar-repo requires a value" >&2; exit 1; }
      AR_REPO="$2"
      shift 2
      ;;
    --ar-repo=*)
      AR_REPO="${1#*=}"
      shift
      ;;
    --image-tag)
      [ $# -ge 2 ] || { echo "error: --image-tag requires a value" >&2; exit 1; }
      IMAGE_TAG="$2"
      shift 2
      ;;
    --image-tag=*)
      IMAGE_TAG="${1#*=}"
      shift
      ;;
    --service-account)
      [ $# -ge 2 ] || { echo "error: --service-account requires an email" >&2; exit 1; }
      SA_EMAIL_VAL="$2"
      shift 2
      ;;
    --service-account=*)
      SA_EMAIL_VAL="${1#*=}"
      shift
      ;;
    --cxas-role)
      [ $# -ge 2 ] || { echo "error: --cxas-role requires a role ID" >&2; exit 1; }
      CXAS_ROLE="$2"
      shift 2
      ;;
    --cxas-role=*)
      CXAS_ROLE="${1#*=}"
      shift
      ;;
    --iap-auth-mode)
      [ $# -ge 2 ] || { echo "error: --iap-auth-mode requires 'iam' or 'gcip'" >&2; exit 1; }
      IAP_AUTH_MODE="$2"
      shift 2
      ;;
    --iap-auth-mode=*)
      IAP_AUTH_MODE="${1#*=}"
      shift
      ;;
    --iap-members)
      [ $# -ge 2 ] || { echo "error: --iap-members requires a comma-separated value" >&2; exit 1; }
      IAP_MEMBERS_RAW="$2"
      shift 2
      ;;
    --iap-members=*)
      IAP_MEMBERS_RAW="${1#*=}"
      shift
      ;;
    --iap-domains)
      [ $# -ge 2 ] || { echo "error: --iap-domains requires a comma-separated value" >&2; exit 1; }
      IAP_DOMAINS_RAW="$2"
      shift 2
      ;;
    --iap-domains=*)
      IAP_DOMAINS_RAW="${1#*=}"
      shift
      ;;
    --gcip-project-id)
      [ $# -ge 2 ] || { echo "error: --gcip-project-id requires a value" >&2; exit 1; }
      GCIP_PROJECT_ID="$2"
      GCIP_PROJECT_ID_SET="true"
      shift 2
      ;;
    --gcip-project-id=*)
      GCIP_PROJECT_ID="${1#*=}"
      GCIP_PROJECT_ID_SET="true"
      shift
      ;;
    --gcip-tenant-id)
      [ $# -ge 2 ] || { echo "error: --gcip-tenant-id requires a value" >&2; exit 1; }
      GCIP_TENANT_ID="$2"
      GCIP_TENANT_ID_SET="true"
      shift 2
      ;;
    --gcip-tenant-id=*)
      GCIP_TENANT_ID="${1#*=}"
      GCIP_TENANT_ID_SET="true"
      shift
      ;;
    --gcip-login-page-uri)
      [ $# -ge 2 ] || { echo "error: --gcip-login-page-uri requires a value" >&2; exit 1; }
      GCIP_LOGIN_PAGE_URI="$2"
      GCIP_LOGIN_PAGE_URI_SET="true"
      shift 2
      ;;
    --gcip-login-page-uri=*)
      GCIP_LOGIN_PAGE_URI="${1#*=}"
      GCIP_LOGIN_PAGE_URI_SET="true"
      shift
      ;;
    --iap-allowed-emails-file)
      [ $# -ge 2 ] || { echo "error: --iap-allowed-emails-file requires a path or '-'" >&2; exit 1; }
      IAP_ALLOWED_EMAILS_FILE="$2"
      IAP_ALLOWED_EMAILS_FILE_SET="true"
      shift 2
      ;;
    --iap-allowed-emails-file=*)
      IAP_ALLOWED_EMAILS_FILE="${1#*=}"
      IAP_ALLOWED_EMAILS_FILE_SET="true"
      shift
      ;;
    --iap-denied-emails-file)
      [ $# -ge 2 ] || { echo "error: --iap-denied-emails-file requires a path or '-'" >&2; exit 1; }
      IAP_DENIED_EMAILS_FILE="$2"
      IAP_DENIED_EMAILS_FILE_SET="true"
      shift 2
      ;;
    --iap-denied-emails-file=*)
      IAP_DENIED_EMAILS_FILE="${1#*=}"
      IAP_DENIED_EMAILS_FILE_SET="true"
      shift
      ;;
    --iap-allowed-domains)
      [ $# -ge 2 ] || { echo "error: --iap-allowed-domains requires a comma-separated value" >&2; exit 1; }
      IAP_ALLOWED_DOMAINS_RAW="$2"
      IAP_ALLOWED_DOMAINS_SET="true"
      shift 2
      ;;
    --iap-allowed-domains=*)
      IAP_ALLOWED_DOMAINS_RAW="${1#*=}"
      IAP_ALLOWED_DOMAINS_SET="true"
      shift
      ;;
    --iap-allowed-providers)
      [ $# -ge 2 ] || { echo "error: --iap-allowed-providers requires a comma-separated value" >&2; exit 1; }
      IAP_ALLOWED_PROVIDERS_RAW="$2"
      IAP_ALLOWED_PROVIDERS_SET="true"
      shift 2
      ;;
    --iap-allowed-providers=*)
      IAP_ALLOWED_PROVIDERS_RAW="${1#*=}"
      IAP_ALLOWED_PROVIDERS_SET="true"
      shift
      ;;
    --iap-allowed-emails|--iap-allowed-emails=*|--iap-denied-emails|--iap-denied-emails=*)
      FLAG_NAME="${1%%=*}"
      echo "error: passing private email addresses via CLI flag '${FLAG_NAME}' is forbidden; use --iap-allowed-emails-file or --iap-denied-emails-file (0600 file outside cloudbank/ or '-')" >&2
      exit 1
      ;;
    --extra-hosts)
      [ $# -ge 2 ] || { echo "error: --extra-hosts requires a comma-separated value" >&2; exit 1; }
      EXTRA_HOSTS_RAW="$2"
      shift 2
      ;;
    --extra-hosts=*)
      EXTRA_HOSTS_RAW="${1#*=}"
      shift
      ;;
    --iap-oauth-client-id)
      [ $# -ge 2 ] || { echo "error: --iap-oauth-client-id requires a value" >&2; exit 1; }
      OAUTH_CLIENT_ID="$2"
      shift 2
      ;;
    --iap-oauth-client-id=*)
      OAUTH_CLIENT_ID="${1#*=}"
      shift
      ;;
    --iap-oauth-secret-name)
      [ $# -ge 2 ] || { echo "error: --iap-oauth-secret-name requires a value" >&2; exit 1; }
      OAUTH_SECRET_NAME="$2"
      shift 2
      ;;
    --iap-oauth-secret-name=*)
      OAUTH_SECRET_NAME="${1#*=}"
      shift
      ;;
    --maps-static-api-key-secret)
      [ $# -ge 2 ] || { echo "error: --maps-static-api-key-secret requires a secret name" >&2; exit 1; }
      MAPS_STATIC_API_KEY_SECRET_VAL="$2"
      shift 2
      ;;
    --maps-static-api-key-secret=*)
      MAPS_STATIC_API_KEY_SECRET_VAL="${1#*=}"
      shift
      ;;
    --maps-static-signing-secret)
      [ $# -ge 2 ] || { echo "error: --maps-static-signing-secret requires a secret name" >&2; exit 1; }
      MAPS_STATIC_SIGNING_SECRET_VAL="$2"
      shift 2
      ;;
    --maps-static-signing-secret=*)
      MAPS_STATIC_SIGNING_SECRET_VAL="${1#*=}"
      shift
      ;;
    --max-instances)
      [ $# -ge 2 ] || { echo "error: --max-instances requires an integer" >&2; exit 1; }
      MAX_INSTANCES="$2"
      shift 2
      ;;
    --max-instances=*)
      MAX_INSTANCES="${1#*=}"
      shift
      ;;
    --concurrency)
      [ $# -ge 2 ] || { echo "error: --concurrency requires an integer" >&2; exit 1; }
      CONCURRENCY="$2"
      shift 2
      ;;
    --concurrency=*)
      CONCURRENCY="${1#*=}"
      shift
      ;;
    --max-sessions)
      [ $# -ge 2 ] || { echo "error: --max-sessions requires an integer" >&2; exit 1; }
      MAX_SESSIONS="$2"
      shift 2
      ;;
    --max-sessions=*)
      MAX_SESSIONS="${1#*=}"
      shift
      ;;
    --max-sessions-per-user)
      [ $# -ge 2 ] || { echo "error: --max-sessions-per-user requires an integer" >&2; exit 1; }
      MAX_SESSIONS_PER_USER="$2"
      shift 2
      ;;
    --max-sessions-per-user=*)
      MAX_SESSIONS_PER_USER="${1#*=}"
      shift
      ;;
    --max-session-seconds)
      [ $# -ge 2 ] || { echo "error: --max-session-seconds requires an integer" >&2; exit 1; }
      MAX_SESSION_SECONDS="$2"
      shift 2
      ;;
    --max-session-seconds=*)
      MAX_SESSION_SECONDS="${1#*=}"
      shift
      ;;
    --auth-token|--auth-token=*|--allow-unauthenticated)
      FLAG_NAME="${1%%=*}"
      echo "error: option '${FLAG_NAME}' is forbidden for Cloud Run Direct IAP deployments" >&2
      exit 1
      ;;
    *)
      FLAG_NAME="${1%%=*}"
      echo "error: unknown option: ${FLAG_NAME}" >&2
      exit 1
      ;;
  esac
done

if [ -n "${PROXY_AUTH_TOKEN:-}" ]; then
  echo "error: PROXY_AUTH_TOKEN must not be set for Cloud Run Direct IAP deployments (browser WebSockets authenticate via Direct IAP)" >&2
  exit 1
fi

IAP_AUTH_MODE=$(printf '%s' "${IAP_AUTH_MODE}" | tr '[:upper:]' '[:lower:]')
if [ "${IAP_AUTH_MODE}" != "iam" ] && [ "${IAP_AUTH_MODE}" != "gcip" ]; then
  echo "error: invalid --iap-auth-mode '${IAP_AUTH_MODE}' (expected 'iam' or 'gcip')" >&2
  exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
  echo "error: jq is required to parse gecx-config.json and Cloud Run service metadata" >&2
  exit 1
fi

if [ -z "${CONFIG_FILE}" ]; then
  if [ -f "gecx-config.json" ]; then
    CONFIG_FILE="gecx-config.json"
  elif [ -f "gecx-config.example.json" ]; then
    CONFIG_FILE="gecx-config.example.json"
  else
    echo "error: neither gecx-config.json nor gecx-config.example.json found in $(pwd)" >&2
    exit 1
  fi
elif [ ! -f "${CONFIG_FILE}" ]; then
  echo "error: config file not found: ${CONFIG_FILE}" >&2
  exit 1
fi

CFG_PROJECT=$(jq -r '.gcp_project_id // empty' "${CONFIG_FILE}")
CFG_LOCATION=$(jq -r '.location // empty' "${CONFIG_FILE}")
CFG_APP_ID=$(jq -r '.deployed_app_id // empty' "${CONFIG_FILE}")

PROJECT="${CLI_PROJECT:-${CLOUDBANK_GCP_PROJECT_ID:-$CFG_PROJECT}}"
LOCATION="${CLI_LOCATION:-${CLOUDBANK_LOCATION:-$CFG_LOCATION}}"
APP_ID="${CLI_APP_ID:-${CLOUDBANK_APP_ID:-$CFG_APP_ID}}"

if [ -z "${PROJECT}" ] || [ "${PROJECT}" = "null" ] || [[ "${PROJECT}" == \<*\> ]] || \
   [ -z "${LOCATION}" ] || [ "${LOCATION}" = "null" ] || [[ "${LOCATION}" == \<*\> ]] || \
   [ -z "${APP_ID}" ] || [ "${APP_ID}" = "null" ] || [[ "${APP_ID}" == \<*\> ]]; then
  echo "error: set real gcp_project_id, location, and deployed_app_id in gecx-config.json or CLOUDBANK_GCP_PROJECT_ID / CLOUDBANK_LOCATION / CLOUDBANK_APP_ID" >&2
  exit 1
fi

if [[ ! "${PROJECT}" =~ ^([a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]]; then
  echo "error: invalid GCP project ID '${PROJECT}'" >&2
  exit 1
fi
if [[ ! "${LOCATION}" =~ ^[a-z0-9-]+$ ]]; then
  echo "error: invalid CXAS location '${LOCATION}'" >&2
  exit 1
fi
if [[ ! "${APP_ID}" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$ ]]; then
  echo "error: invalid CXAS deployed_app_id '${APP_ID}'" >&2
  exit 1
fi
if [[ ! "${REGION}" =~ ^[a-z0-9-]+$ ]]; then
  echo "error: invalid Cloud Run region '${REGION}'" >&2
  exit 1
fi
if [[ ! "${SERVICE_NAME}" =~ ^[a-z][a-z0-9-]{0,48}$ ]] || [[ "${SERVICE_NAME}" == *- ]]; then
  echo "error: invalid Cloud Run service name '${SERVICE_NAME}'" >&2
  exit 1
fi
if [[ ! "${AR_REPO}" =~ ^[a-z][a-z0-9-]{0,61}[a-z0-9]$ ]]; then
  echo "error: invalid Artifact Registry repository name '${AR_REPO}'" >&2
  exit 1
fi

if [ -z "${SA_EMAIL_VAL}" ] || [[ "${SA_EMAIL_VAL}" == \<*\> ]]; then
  echo "error: --service-account (or SA_EMAIL) is required and must be a dedicated least-privilege service account" >&2
  exit 1
fi
if [[ "${SA_EMAIL_VAL}" == *-compute@developer.gserviceaccount.com ]] || \
   [[ "${SA_EMAIL_VAL}" == *@appspot.gserviceaccount.com ]]; then
  echo "error: refusing default Compute Engine or App Engine service account '${SA_EMAIL_VAL}'; create and pass a dedicated service account" >&2
  exit 1
fi
if [[ ! "${SA_EMAIL_VAL}" =~ ^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+\.gserviceaccount\.com$ ]]; then
  echo "error: invalid --service-account email '${SA_EMAIL_VAL}' (expected *@*.gserviceaccount.com)" >&2
  exit 1
fi

if [ -n "${CXAS_ROLE}" ] && [[ ! "${CXAS_ROLE}" =~ ^(roles/[A-Za-z0-9._-]+|projects/[A-Za-z0-9._:-]+/roles/[A-Za-z0-9._-]+|organizations/[0-9]+/roles/[A-Za-z0-9._-]+)$ ]]; then
  echo "error: invalid --cxas-role '${CXAS_ROLE}'" >&2
  exit 1
fi

if [ -n "${MAPS_STATIC_SIGNING_SECRET_VAL}" ] && [ -z "${MAPS_STATIC_API_KEY_SECRET_VAL}" ]; then
  echo "error: --maps-static-signing-secret requires --maps-static-api-key-secret" >&2
  exit 1
fi
if [ -n "${MAPS_STATIC_API_KEY_SECRET_VAL}" ] && [[ ! "${MAPS_STATIC_API_KEY_SECRET_VAL}" =~ ^[A-Za-z0-9_-]{1,255}$ ]]; then
  echo "error: invalid --maps-static-api-key-secret" >&2
  exit 1
fi
if [ -n "${MAPS_STATIC_SIGNING_SECRET_VAL}" ] && [[ ! "${MAPS_STATIC_SIGNING_SECRET_VAL}" =~ ^[A-Za-z0-9_-]{1,255}$ ]]; then
  echo "error: invalid --maps-static-signing-secret" >&2
  exit 1
fi
if [ -n "${MAPS_STATIC_API_KEY_SECRET_VAL}" ] && [ -n "${MAPS_STATIC_SIGNING_SECRET_VAL}" ] && \
   [ "${MAPS_STATIC_API_KEY_SECRET_VAL}" = "${MAPS_STATIC_SIGNING_SECRET_VAL}" ]; then
  echo "error: --maps-static-api-key-secret and --maps-static-signing-secret must be distinct secrets" >&2
  exit 1
fi
if [ -n "${MAPS_STATIC_API_KEY_SECRET_VAL}" ] && [ -n "${OAUTH_SECRET_NAME}" ] && \
   [ "${MAPS_STATIC_API_KEY_SECRET_VAL}" = "${OAUTH_SECRET_NAME}" ]; then
  echo "error: --maps-static-api-key-secret and --iap-oauth-secret-name must be distinct secrets" >&2
  exit 1
fi
if [ -n "${MAPS_STATIC_SIGNING_SECRET_VAL}" ] && [ -n "${OAUTH_SECRET_NAME}" ] && \
   [ "${MAPS_STATIC_SIGNING_SECRET_VAL}" = "${OAUTH_SECRET_NAME}" ]; then
  echo "error: --maps-static-signing-secret and --iap-oauth-secret-name must be distinct secrets" >&2
  exit 1
fi

# Validate numeric tuning flags
for num_pair in \
  "max-instances:${MAX_INSTANCES}" \
  "concurrency:${CONCURRENCY}" \
  "max-sessions:${MAX_SESSIONS}" \
  "max-sessions-per-user:${MAX_SESSIONS_PER_USER}" \
  "max-session-seconds:${MAX_SESSION_SECONDS}"; do
  num_label="${num_pair%%:*}"
  num_val="${num_pair#*:}"
  if [[ ! "${num_val}" =~ ^[1-9][0-9]*$ ]]; then
    echo "error: --${num_label} must be a positive integer (got '${num_val}')" >&2
    exit 1
  fi
done

if [ "${MAX_SESSION_SECONDS}" -ge 3600 ]; then
  echo "error: --max-session-seconds (${MAX_SESSION_SECONDS}) must be strictly below Cloud Run --timeout=3600" >&2
  exit 1
fi
if [ "${CONCURRENCY}" -le "${MAX_SESSIONS}" ]; then
  echo "error: --concurrency (${CONCURRENCY}) must exceed --max-sessions (${MAX_SESSIONS}) to leave static asset headroom" >&2
  exit 1
fi

validate_bare_non_loopback_host() {
  local host="$1"
  local lower_host
  lower_host=$(printf '%s' "${host}" | tr '[:upper:]' '[:lower:]')
  case "${lower_host}" in
    localhost|*.localhost|*.invalid|127.*|::1|"[::1]"|testserver|testclient|*"*"*|*:*|*/*|*\<*|*\>*|*"'"*)
      echo "error: invalid or loopback hostname '${host}'" >&2
      exit 1
      ;;
  esac
  if [[ ! "${lower_host}" =~ ^[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]$ ]]; then
    echo "error: malformed hostname '${host}'" >&2
    exit 1
  fi
  printf '%s' "${lower_host}"
}

validate_bare_domain() {
  local dom="$1"
  local lower_dom
  lower_dom=$(printf '%s' "${dom}" | tr '[:upper:]' '[:lower:]')
  if [ "${#lower_dom}" -gt 253 ] || [[ "${lower_dom}" == *"*"* ]] || [[ "${lower_dom}" == *"@"* ]] || [[ "${lower_dom}" == *"'"* ]]; then
    return 1
  fi
  if [[ ! "${lower_dom}" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]; then
    return 1
  fi
  return 0
}

PRINCIPAL_LIST=()

if [ "${IAP_AUTH_MODE}" = "iam" ]; then
  if [ "${GCIP_PROJECT_ID_SET}" = "true" ] || [ "${GCIP_TENANT_ID_SET}" = "true" ] || \
     [ "${GCIP_LOGIN_PAGE_URI_SET}" = "true" ] || [ "${IAP_ALLOWED_EMAILS_FILE_SET}" = "true" ] || \
     [ "${IAP_DENIED_EMAILS_FILE_SET}" = "true" ] || [ "${IAP_ALLOWED_DOMAINS_SET}" = "true" ] || \
     [ "${IAP_ALLOWED_PROVIDERS_SET}" = "true" ]; then
    echo "error: GCIP options (--gcip-*, --iap-allowed-*, --iap-denied-*) are forbidden when --iap-auth-mode=iam" >&2
    exit 1
  fi

  if { [ -n "${OAUTH_CLIENT_ID}" ] && [ -z "${OAUTH_SECRET_NAME}" ]; } || \
     { [ -z "${OAUTH_CLIENT_ID}" ] && [ -n "${OAUTH_SECRET_NAME}" ]; }; then
    echo "error: --iap-oauth-client-id and --iap-oauth-secret-name must be provided together" >&2
    exit 1
  fi
  if [ -n "${OAUTH_CLIENT_ID}" ] && [[ ! "${OAUTH_CLIENT_ID}" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "error: invalid --iap-oauth-client-id" >&2
    exit 1
  fi
  if [ -n "${OAUTH_SECRET_NAME}" ] && [[ ! "${OAUTH_SECRET_NAME}" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "error: invalid --iap-oauth-secret-name" >&2
    exit 1
  fi

  append_unique_principal() {
    local candidate="$1"
    local existing
    for existing in ${PRINCIPAL_LIST[@]+"${PRINCIPAL_LIST[@]}"}; do
      if [ "${existing}" = "${candidate}" ]; then
        return 0
      fi
    done
    PRINCIPAL_LIST+=("${candidate}")
  }

  check_not_public_principal() {
    local raw_entry="$1"
    local lowered
    lowered=$(printf '%s' "${raw_entry}" | tr '[:upper:]' '[:lower:]')
    case "${lowered}" in
      allusers|allauthenticatedusers|*:allusers|*:allauthenticatedusers|*"*"*|*\<*\>*)
        echo "error: public or placeholder IAP principal '${raw_entry}' is forbidden (allUsers and allAuthenticatedUsers are refused)" >&2
        exit 1
        ;;
    esac
  }

  if [ -n "${IAP_MEMBERS_RAW}" ]; then
    IFS=',' read -r -a RAW_MEMBERS <<< "${IAP_MEMBERS_RAW}"
    for entry in "${RAW_MEMBERS[@]}"; do
      trimmed="${entry#"${entry%%[![:space:]]*}"}"
      trimmed="${trimmed%"${trimmed##*[![:space:]]}"}"
      if [ -z "${trimmed}" ]; then
        echo "error: empty entry in --iap-members / IAP_MEMBERS" >&2
        exit 1
      fi
      check_not_public_principal "${trimmed}"
      if [[ ! "${trimmed}" =~ ^(user|group|domain|serviceAccount|principal|principalSet):[A-Za-z0-9._@/:+-]+$ ]]; then
        echo "error: invalid IAP member '${trimmed}' (expected user:, group:, domain:, or serviceAccount: prefix)" >&2
        exit 1
      fi
      append_unique_principal "${trimmed}"
    done
  fi

  if [ -n "${IAP_DOMAINS_RAW}" ]; then
    IFS=',' read -r -a RAW_DOMAINS <<< "${IAP_DOMAINS_RAW}"
    for dom in "${RAW_DOMAINS[@]}"; do
      trimmed="${dom#"${dom%%[![:space:]]*}"}"
      trimmed="${trimmed%"${trimmed##*[![:space:]]}"}"
      trimmed="${trimmed#domain:}"
      if [ -z "${trimmed}" ]; then
        echo "error: empty entry in --iap-domains / IAP_DOMAINS" >&2
        exit 1
      fi
      check_not_public_principal "${trimmed}"
      if ! validate_bare_domain "${trimmed}"; then
        echo "error: invalid IAP domain '${trimmed}'" >&2
        exit 1
      fi
      append_unique_principal "domain:${trimmed}"
    done
  fi

  if [ "${#PRINCIPAL_LIST[@]}" -eq 0 ]; then
    echo "error: at least one IAP principal is required via --iap-members / IAP_MEMBERS or --iap-domains / IAP_DOMAINS" >&2
    exit 1
  fi
else
  # GCIP mode: refuse Cloud IAM IAP flags and delegate policy parsing to shared gcip_common.py
  if [ -n "${IAP_MEMBERS_RAW}" ] || [ -n "${IAP_DOMAINS_RAW}" ] || \
     [ -n "${OAUTH_CLIENT_ID}" ] || [ -n "${OAUTH_SECRET_NAME}" ]; then
    echo "error: --iap-members, --iap-domains, and --iap-oauth-* cannot be combined with --iap-auth-mode=gcip" >&2
    exit 1
  fi
  if [ "${GCIP_PROJECT_ID_SET}" != "true" ]; then
    GCIP_PROJECT_ID="${PROJECT}"
  fi
  if { [ "${IAP_ALLOWED_EMAILS_FILE_SET}" = "true" ] && [ "${IAP_ALLOWED_EMAILS_FILE}" = "-" ]; } || \
     { [ "${IAP_DENIED_EMAILS_FILE_SET}" = "true" ] && [ "${IAP_DENIED_EMAILS_FILE}" = "-" ]; }; then
    if [ "${ASSUME_YES}" != "true" ]; then
      echo "error: --yes is required when reading email lists from stdin ('-')" >&2
      exit 1
    fi
  fi
fi

EXTRA_HOSTS=()
if [ -n "${EXTRA_HOSTS_RAW}" ]; then
  IFS=',' read -r -a RAW_EXTRA_HOSTS <<< "${EXTRA_HOSTS_RAW}"
  for raw_h in "${RAW_EXTRA_HOSTS[@]}"; do
    trimmed="${raw_h#"${raw_h%%[![:space:]]*}"}"
    trimmed="${trimmed%"${trimmed##*[![:space:]]}"}"
    if [[ "${trimmed}" == http://* ]]; then
      echo "error: non-HTTPS origin '${trimmed}' is forbidden in --extra-hosts" >&2
      exit 1
    fi
    stripped="${trimmed#https://}"
    stripped="${stripped%/}"
    norm_host=$(validate_bare_non_loopback_host "${stripped}")
    EXTRA_HOSTS+=("${norm_host}")
  done
fi

if [ ! -f "Dockerfile" ] || [ ! -f ".gcloudignore" ]; then
  echo "error: Dockerfile and .gcloudignore must exist in ${CLOUDBANK_DIR}" >&2
  exit 1
fi

if [ -z "${IMAGE_TAG}" ]; then
  IMAGE_TAG="v-$(date -u +%Y%m%d-%H%M%S)"
fi
if [[ ! "${IMAGE_TAG}" =~ ^[A-Za-z0-9._-]{1,128}$ ]]; then
  echo "error: invalid --image-tag '${IMAGE_TAG}'" >&2
  exit 1
fi

if ! command -v gcloud >/dev/null 2>&1; then
  echo "error: gcloud CLI is required to deploy to Cloud Run" >&2
  exit 1
fi

if [ "${IAP_AUTH_MODE}" = "gcip" ] && ! command -v uv >/dev/null 2>&1; then
  echo "error: uv is required to invoke scripts/gcip_common.py and scripts/manage_gcip_users.py in --iap-auth-mode=gcip" >&2
  exit 1
fi

assert_dir_outside_build_context() {
  local target_dir="$1"
  local resolved_dir resolved_root
  resolved_dir="$(cd "${target_dir}" && pwd -P)"
  resolved_root="$(cd "${CLOUDBANK_DIR}" && pwd -P)"
  case "${resolved_dir}" in
    "${resolved_root}"|"${resolved_root}/"*)
      echo "error: refusing temporary directory '${resolved_dir}' inside Cloud Run build context '${resolved_root}'; set TMPDIR outside cloudbank/" >&2
      exit 1
      ;;
  esac
}

assert_temp_outside_build_context() {
  local temp_path="$1"
  assert_dir_outside_build_context "$(dirname "${temp_path}")"
}

if [ -d "${TMPDIR:-/tmp}" ]; then
  assert_dir_outside_build_context "${TMPDIR:-/tmp}"
fi

ENV_FILE="$(mktemp)"
GCIP_POLICY_FILE=""
IAP_SETTINGS_FILE=""
STDERR_TMP="$(mktemp)"
cleanup_temp_files() {
  rm -f "${ENV_FILE}" "${STDERR_TMP}"
  if [ -n "${GCIP_POLICY_FILE}" ]; then
    rm -f "${GCIP_POLICY_FILE}"
  fi
  if [ -n "${IAP_SETTINGS_FILE}" ]; then
    rm -f "${IAP_SETTINGS_FILE}"
  fi
}
trap cleanup_temp_files EXIT
chmod 600 "${ENV_FILE}" "${STDERR_TMP}"
assert_temp_outside_build_context "${ENV_FILE}"
assert_temp_outside_build_context "${STDERR_TMP}"

if [ "${IAP_AUTH_MODE}" = "gcip" ]; then
  GCIP_POLICY_FILE="$(mktemp)"
  chmod 600 "${GCIP_POLICY_FILE}"
  assert_temp_outside_build_context "${GCIP_POLICY_FILE}"
  GCIP_PREP_ARGS=(
    run --locked python scripts/gcip_common.py prepare-gcip-policy
    --output "${GCIP_POLICY_FILE}"
    --gcip-project-id "${GCIP_PROJECT_ID}"
    --gcip-tenant-id "${GCIP_TENANT_ID}"
    --gcip-login-page-uri "${GCIP_LOGIN_PAGE_URI}"
    --build-context-dir "${CLOUDBANK_DIR}"
  )
  if [ "${IAP_ALLOWED_EMAILS_FILE_SET}" = "true" ]; then
    GCIP_PREP_ARGS+=(--allowed-emails-file "${IAP_ALLOWED_EMAILS_FILE}")
  fi
  if [ "${IAP_DENIED_EMAILS_FILE_SET}" = "true" ]; then
    GCIP_PREP_ARGS+=(--denied-emails-file "${IAP_DENIED_EMAILS_FILE}")
  fi
  if [ "${IAP_ALLOWED_DOMAINS_SET}" = "true" ]; then
    GCIP_PREP_ARGS+=(--allowed-domains "${IAP_ALLOWED_DOMAINS_RAW}")
  fi
  if [ "${IAP_ALLOWED_PROVIDERS_SET}" = "true" ]; then
    GCIP_PREP_ARGS+=(--allowed-providers "${IAP_ALLOWED_PROVIDERS_RAW}")
  fi
  uv "${GCIP_PREP_ARGS[@]}"
fi

if [ "${ASSUME_YES}" != "true" ]; then
  if [ -t 0 ]; then
    printf "Confirm Cloud Run Direct IAP (%s mode) deployment of '%s' in project '%s' (%s)? [y/N]: " \
      "${IAP_AUTH_MODE}" "${SERVICE_NAME}" "${PROJECT}" "${REGION}" >&2
    read -r REPLY
    case "${REPLY}" in
      y|Y|yes|YES)
        ASSUME_YES="true"
        ;;
      *)
        echo "Aborted Cloud Run deployment." >&2
        exit 1
        ;;
    esac
  else
    echo "error: Cloud Run deployment requires --yes in non-interactive mode" >&2
    exit 1
  fi
fi

write_env_vars_yaml() {
  local target_file="$1"
  local hosts_csv="$2"
  local origins_csv="$3"
  local iap_aud="$4"
  if [ "${IAP_AUTH_MODE}" = "gcip" ]; then
    uv run --locked python scripts/gcip_common.py render-env-yaml \
      --output "${target_file}" \
      --project "${PROJECT}" \
      --location "${LOCATION}" \
      --app-id "${APP_ID}" \
      --max-sessions "${MAX_SESSIONS}" \
      --max-sessions-per-user "${MAX_SESSIONS_PER_USER}" \
      --max-session-seconds "${MAX_SESSION_SECONDS}" \
      --iap-audience "${iap_aud}" \
      --iap-auth-mode "${IAP_AUTH_MODE}" \
      --hosts-csv "${hosts_csv}" \
      --origins-csv "${origins_csv}" \
      --gcip-policy-file "${GCIP_POLICY_FILE}" \
      --build-context-dir "${CLOUDBANK_DIR}"
  else
    cat > "${target_file}" <<EOF
CLOUDBANK_GCP_PROJECT_ID: '${PROJECT}'
CLOUDBANK_LOCATION: '${LOCATION}'
CLOUDBANK_APP_ID: '${APP_ID}'
PROXY_HOST: '0.0.0.0'
PROXY_ALLOW_REMOTE: '1'
PROXY_STATIC_DIR: '/app/web/dist'
PROXY_MAX_SESSIONS: '${MAX_SESSIONS}'
PROXY_MAX_SESSIONS_PER_USER: '${MAX_SESSIONS_PER_USER}'
PROXY_MAX_SESSION_SECONDS: '${MAX_SESSION_SECONDS}'
PROXY_IAP_AUDIENCE: '${iap_aud}'
PROXY_IAP_AUTH_MODE: '${IAP_AUTH_MODE}'
PROXY_ALLOWED_HOSTS: '${hosts_csv}'
PROXY_ALLOWED_ORIGINS: '${origins_csv}'
EOF
  fi
}

build_hosts_and_origins_csv() {
  local -a merged_hosts=()
  local candidate existing
  for candidate in "$@"; do
    [ -n "${candidate}" ] || continue
    local seen="false"
    for existing in ${merged_hosts[@]+"${merged_hosts[@]}"}; do
      if [ "${existing}" = "${candidate}" ]; then
        seen="true"
        break
      fi
    done
    if [ "${seen}" = "false" ]; then
      merged_hosts+=("${candidate}")
    fi
  done

  local hosts_csv=""
  local origins_csv=""
  local h
  for h in "${merged_hosts[@]}"; do
    hosts_csv="${hosts_csv:+${hosts_csv},}${h}"
    origins_csv="${origins_csv:+${origins_csv},}https://${h}"
  done
  printf '%s\n%s\n' "${hosts_csv}" "${origins_csv}"
}

assert_valid_json_object() {
  local payload="$1"
  local label="$2"
  if [ -z "${payload}" ] || ! printf '%s' "${payload}" | jq -e 'type == "object"' >/dev/null 2>&1; then
    echo "error: ${label} returned empty or malformed JSON" >&2
    exit 1
  fi
}

verify_no_public_run_invoker() {
  local policy_json
  policy_json=$(gcloud run services get-iam-policy "${SERVICE_NAME}" \
    --project="${PROJECT}" \
    --region="${REGION}" \
    --format=json \
    --quiet)
  assert_valid_json_object "${policy_json}" "Cloud Run service IAM policy lookup"
  local public_members
  public_members=$(printf '%s' "${policy_json}" | jq -r '
    (.bindings // [])
    | map(select(.role == "roles/run.invoker") | (.members // [])[])
    | map(select((ascii_downcase == "allusers") or (ascii_downcase == "allauthenticatedusers")))
    | .[]
  ')
  if [ -n "${public_members}" ]; then
    echo "error: Cloud Run service '${SERVICE_NAME}' grants roles/run.invoker to public principals (${public_members}); remove allUsers / allAuthenticatedUsers before IAP deployment" >&2
    exit 1
  fi
}

verify_and_reconcile_traffic() {
  local expected_rev="$1"
  local expected_gen="$2"
  local expected_img="$3"

  local svc_json
  svc_json=$(gcloud run services describe "${SERVICE_NAME}" \
    --project="${PROJECT}" \
    --region="${REGION}" \
    --format=json \
    --quiet)
  assert_valid_json_object "${svc_json}" "Cloud Run service describe"

  local pre_identity_ok
  pre_identity_ok=$(printf '%s' "${svc_json}" | jq -r \
    --arg rev "${expected_rev}" \
    --arg gen "${expected_gen}" \
    --arg img "${expected_img}" '
    (.status.latestCreatedRevisionName == $rev)
    and (.status.latestReadyRevisionName == $rev)
    and (((.metadata.generation // 0) | tostring) == $gen)
    and (((.status.observedGeneration // 0) | tostring) == $gen)
    and (((.spec.template.spec.containers // [])[0].image // "") == $img)
    and ((.status.conditions // [] | map(select(.type == "Ready")) | .[0].status) == "True")
  ')
  if [ "${pre_identity_ok}" != "true" ]; then
    echo "error: Cloud Run service '${SERVICE_NAME}' is not reconciled to expected revision '${expected_rev}' (generation '${expected_gen}', Ready=True); aborting before IAP mutation" >&2
    exit 1
  fi

  local stale_splits stale_tags
  stale_splits=$(printf '%s' "${svc_json}" | jq -r --arg rev "${expected_rev}" '
    (.status.traffic // []) as $st
    | (.spec.traffic // []) as $sp
    | [
        ($st[] | select(((.revisionName // "") != $rev and (.percent // 0) > 0) or ((.revisionName // "") == $rev and (.percent // 0) != 100 and ((.tag // "") == ""))) | "status:\(.revisionName // "unknown")=\(.percent // 0)%"),
        (if ([ $st[] | select((.revisionName // "") == $rev and (.percent // 0) == 100 and ((.tag // "") == "")) ] | length) != 1
         then "status:unreconciled-traffic"
         else empty end),
        ($sp[] | select(((.tag // "") == "") and (((.percent // 0) != 100) or (((.latestRevision // false) != true) and ((.revisionName // "") != $rev)))) | "spec:\(.revisionName // "latest")=\(.percent // 0)%"),
        (if ([ $sp[] | select((.tag // "") == "") ] | length) != 1
         then "spec:multiple-or-missing-traffic"
         else empty end)
      ]
    | unique
    | join(", ")
  ')
  stale_tags=$(printf '%s' "${svc_json}" | jq -r '
    [(.status.traffic // [])[], (.spec.traffic // [])[]]
    | map(select((.tag // "") != "") | "\(.tag)->\(.revisionName // "latest")")
    | unique
    | join(", ")
  ')

  if [ -n "${stale_splits}" ] && [ "${ROUTE_ALL_TRAFFIC}" != "true" ]; then
    echo "error: Cloud Run service '${SERVICE_NAME}' has stale traffic splits/pins (${stale_splits}) not routing 100% to '${expected_rev}'; re-run with --route-all-traffic to reconcile before IAP mutation" >&2
    exit 1
  fi
  if [ -n "${stale_tags}" ] && [ "${CLEAR_REVISION_TAGS}" != "true" ]; then
    echo "error: Cloud Run service '${SERVICE_NAME}' has revision traffic tags (${stale_tags}); re-run with --clear-revision-tags to clear stale tagged routes before IAP mutation" >&2
    exit 1
  fi

  if [ -n "${stale_splits}" ] || [ -n "${stale_tags}" ]; then
    local -a extra_traffic_flags=()
    if [ -n "${stale_tags}" ]; then
      extra_traffic_flags=(--clear-tags)
    fi
    CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud run services update-traffic "${SERVICE_NAME}" \
      --project="${PROJECT}" \
      --region="${REGION}" \
      --to-revisions="${expected_rev}=100" \
      ${extra_traffic_flags[@]+"${extra_traffic_flags[@]}"} \
      --quiet
  fi

  # Fresh final read immediately before IAP mutation verifying revision, Ready, generation, spec & status traffic
  local final_json
  final_json=$(gcloud run services describe "${SERVICE_NAME}" \
    --project="${PROJECT}" \
    --region="${REGION}" \
    --format=json \
    --quiet)
  assert_valid_json_object "${final_json}" "final Cloud Run service describe"

  local verified_ok
  verified_ok=$(printf '%s' "${final_json}" | jq -r \
    --arg rev "${expected_rev}" \
    --argjson min_gen "${expected_gen}" \
    --arg img "${expected_img}" '
    (.status.latestCreatedRevisionName == $rev)
    and (.status.latestReadyRevisionName == $rev)
    and ((.metadata.generation // 0) >= $min_gen)
    and ((.status.observedGeneration // 0) == (.metadata.generation // -1))
    and (((.spec.template.spec.containers // [])[0].image // "") == $img)
    and ((.status.conditions // [] | map(select(.type == "Ready")) | .[0].status) == "True")
    and ((.status.traffic // [] | length) == 1)
    and ((.status.traffic[0].revisionName // "") == $rev)
    and ((.status.traffic[0].percent // 0) == 100)
    and ((.spec.traffic // [] | length) == 1)
    and ((.spec.traffic[0].percent // 0) == 100)
    and (((.spec.traffic[0].latestRevision // false) == true) or ((.spec.traffic[0].revisionName // "") == $rev))
    and (([(.status.traffic // [])[], (.spec.traffic // [])[]] | map(select((.tag // "") != "")) | length) == 0)
  ')
  if [ "${verified_ok}" != "true" ]; then
    echo "error: post-reconciliation Cloud Run traffic and readiness assertion failed for '${SERVICE_NAME}' (expected sole 100% untagged Ready route to '${expected_rev}')" >&2
    exit 1
  fi
  SERVICE_JSON="${final_json}"
}

echo "==> [1/6] Resolving authoritative project number for '${PROJECT}'..."
AUTHORITATIVE_PROJECT_NUMBER=$(gcloud projects describe "${PROJECT}" --format='value(projectNumber)' --quiet)
if [[ ! "${AUTHORITATIVE_PROJECT_NUMBER}" =~ ^[0-9]+$ ]]; then
  echo "error: failed to resolve numeric project number for '${PROJECT}'" >&2
  exit 1
fi
if [ -n "${CLOUDBANK_GCP_PROJECT_NUMBER:-}" ] && \
   [ "${CLOUDBANK_GCP_PROJECT_NUMBER}" != "${AUTHORITATIVE_PROJECT_NUMBER}" ]; then
  echo "error: CLOUDBANK_GCP_PROJECT_NUMBER ('${CLOUDBANK_GCP_PROJECT_NUMBER}') does not match authoritative project number ('${AUTHORITATIVE_PROJECT_NUMBER}') for project '${PROJECT}'" >&2
  exit 1
fi
PROJECT_NUMBER="${AUTHORITATIVE_PROJECT_NUMBER}"

IAP_AUDIENCE="/projects/${PROJECT_NUMBER}/locations/${REGION}/services/${SERVICE_NAME}"
DETERMINISTIC_HOST="${SERVICE_NAME}-${PROJECT_NUMBER}.${REGION}.run.app"

extract_service_hosts() {
  local svc_json="$1"
  [ -n "${svc_json}" ] || return 0
  local urls_nl raw_url bare_h valid_h
  urls_nl=$(
    printf '%s' "${svc_json}" | jq -r '
      if type != "object" then error("expected service JSON object") else . end
      | [
          (.status.url // empty),
          ((.metadata.annotations["run.googleapis.com/urls"] // "[]") | fromjson? // [] | .[])
        ]
      | map(select(type == "string" and length > 0))
      | .[]
    '
  ) || exit 1
  [ -n "${urls_nl}" ] || return 0
  while IFS= read -r raw_url; do
    [ -n "${raw_url}" ] || continue
    if [[ "${raw_url}" != https://* ]]; then
      echo "error: refusing non-HTTPS Cloud Run URL '${raw_url}'" >&2
      exit 1
    fi
    bare_h="${raw_url#https://}"
    bare_h="${bare_h%%/*}"
    valid_h=$(validate_bare_non_loopback_host "${bare_h}") || exit 1
    printf '%s\n' "${valid_h}"
  done <<< "${urls_nl}"
}

PREEXISTING_HOSTS=()
EXISTING_SERVICE_JSON=""
DESCRIBE_RC=0
EXISTING_SERVICE_JSON=$(gcloud run services describe "${SERVICE_NAME}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --format=json \
  --quiet 2>"${STDERR_TMP}") || DESCRIBE_RC=$?

if [ "${DESCRIBE_RC}" -eq 0 ]; then
  assert_valid_json_object "${EXISTING_SERVICE_JSON}" "pre-deploy Cloud Run service describe"
  if ! printf '%s' "${EXISTING_SERVICE_JSON}" | jq -e '(.metadata.name // "") | length > 0' >/dev/null 2>&1; then
    echo "error: pre-deploy Cloud Run service describe returned JSON missing metadata.name" >&2
    exit 1
  fi
  verify_no_public_run_invoker
  if [ "${IAP_AUTH_MODE}" = "iam" ]; then
    CURRENT_IAP_SETTINGS=$(gcloud iap settings get \
      --project="${PROJECT}" \
      --resource-type=cloud-run \
      --region="${REGION}" \
      --service="${SERVICE_NAME}" \
      --format=json \
      --quiet)
    assert_valid_json_object "${CURRENT_IAP_SETTINGS}" "Cloud Run IAP settings lookup"
    GCIP_ACTIVE=$(printf '%s' "${CURRENT_IAP_SETTINGS}" | jq -r '
      ((.accessSettings.gcipSettings.tenantIds // [] | length) > 0)
      or ((.accessSettings.gcipSettings.loginPageUri // "" | length) > 0)
    ')
    if [ "${GCIP_ACTIVE}" = "true" ]; then
      echo "error: IAP gcipSettings is still active on '${SERVICE_NAME}'; clear it first with 'uv run --locked python scripts/manage_gcip_users.py clear-iap-gcip --project ${PROJECT} --project-number ${PROJECT_NUMBER} --region ${REGION} --service ${SERVICE_NAME} --yes' before redeploying --iap-auth-mode=iam" >&2
      exit 1
    fi
  fi

  EXISTING_HOSTS_NL=$(extract_service_hosts "${EXISTING_SERVICE_JSON}")
  if [ -n "${EXISTING_HOSTS_NL}" ]; then
    while IFS= read -r existing_h; do
      [ -n "${existing_h}" ] && PREEXISTING_HOSTS+=("${existing_h}")
    done <<< "${EXISTING_HOSTS_NL}"
  fi
else
  DESCRIBE_ERR=$(cat "${STDERR_TMP}")
  DESCRIBE_ERR_LOWER=$(printf '%s' "${DESCRIBE_ERR}" | tr '[:upper:]' '[:lower:]')
  SERVICE_LOWER=$(printf '%s' "${SERVICE_NAME}" | tr '[:upper:]' '[:lower:]')
  case "${DESCRIBE_ERR_LOWER}" in
    *"cannot find service [${SERVICE_LOWER}]"*)
      EXISTING_SERVICE_JSON=""
      ;;
    *)
      echo "error: unable to inspect Cloud Run service '${SERVICE_NAME}' (refusing to treat lookup error as new service): ${DESCRIBE_ERR}" >&2
      exit 1
      ;;
  esac
fi

if ! gcloud beta services identity create \
  --service=iap.googleapis.com \
  --project="${PROJECT}" \
  --quiet >/dev/null 2>&1; then
  echo "warning: unable to verify or create iap.googleapis.com service identity; continuing..." >&2
fi

if [ -n "${CXAS_ROLE}" ]; then
  echo "==> Binding least-privilege runtime roles on '${SA_EMAIL_VAL}'..."
  gcloud projects add-iam-policy-binding "${PROJECT}" \
    --member="serviceAccount:${SA_EMAIL_VAL}" \
    --role="${CXAS_ROLE}" \
    --condition=None \
    --quiet >/dev/null
  gcloud projects add-iam-policy-binding "${PROJECT}" \
    --member="serviceAccount:${SA_EMAIL_VAL}" \
    --role="roles/serviceusage.serviceUsageConsumer" \
    --condition=None \
    --quiet >/dev/null
fi

MAPS_SECRET_ARGS=()
MAPS_UPDATE_SECRETS_CSV=""
if [ -n "${MAPS_STATIC_API_KEY_SECRET_VAL}" ]; then
  echo "==> Granting per-secret accessor on '${MAPS_STATIC_API_KEY_SECRET_VAL}' to '${SA_EMAIL_VAL}'..."
  gcloud secrets add-iam-policy-binding "${MAPS_STATIC_API_KEY_SECRET_VAL}" \
    --project="${PROJECT}" \
    --member="serviceAccount:${SA_EMAIL_VAL}" \
    --role="roles/secretmanager.secretAccessor" \
    --condition=None \
    --quiet >/dev/null
  MAPS_UPDATE_SECRETS_CSV="PROXY_MAPS_STATIC_API_KEY=${MAPS_STATIC_API_KEY_SECRET_VAL}:latest"
fi
if [ -n "${MAPS_STATIC_SIGNING_SECRET_VAL}" ]; then
  echo "==> Granting per-secret accessor on '${MAPS_STATIC_SIGNING_SECRET_VAL}' to '${SA_EMAIL_VAL}'..."
  gcloud secrets add-iam-policy-binding "${MAPS_STATIC_SIGNING_SECRET_VAL}" \
    --project="${PROJECT}" \
    --member="serviceAccount:${SA_EMAIL_VAL}" \
    --role="roles/secretmanager.secretAccessor" \
    --condition=None \
    --quiet >/dev/null
  MAPS_UPDATE_SECRETS_CSV="${MAPS_UPDATE_SECRETS_CSV:+${MAPS_UPDATE_SECRETS_CSV},}PROXY_MAPS_STATIC_SIGNING_SECRET=${MAPS_STATIC_SIGNING_SECRET_VAL}:latest"
fi
if [ -n "${MAPS_UPDATE_SECRETS_CSV}" ]; then
  MAPS_SECRET_ARGS=("--update-secrets=${MAPS_UPDATE_SECRETS_CSV}")
fi

echo "==> [2/6] Ensuring Artifact Registry Docker repository '${AR_REPO}' exists in '${REGION}'..."
if ! gcloud artifacts repositories describe "${AR_REPO}" \
  --project="${PROJECT}" \
  --location="${REGION}" \
  --quiet >/dev/null 2>&1; then
  CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud artifacts repositories create "${AR_REPO}" \
    --project="${PROJECT}" \
    --location="${REGION}" \
    --repository-format=docker \
    --description="Cloudbank single-origin web and BidiRunSession proxy images" \
    --quiet
fi

AR_PROJECT_PATH="${PROJECT//://}"
IMAGE_URI="${REGION}-docker.pkg.dev/${AR_PROJECT_PATH}/${AR_REPO}/${SERVICE_NAME}:${IMAGE_TAG}"
echo "==> [3/6] Building single-origin container image via Cloud Build..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud builds submit . \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --tag="${IMAGE_URI}" \
  --quiet

INITIAL_PAIR=$(build_hosts_and_origins_csv \
  "${DETERMINISTIC_HOST}" \
  ${PREEXISTING_HOSTS[@]+"${PREEXISTING_HOSTS[@]}"} \
  ${EXTRA_HOSTS[@]+"${EXTRA_HOSTS[@]}"})
INITIAL_HOSTS_CSV=$(printf '%s\n' "${INITIAL_PAIR}" | sed -n '1p')
INITIAL_ORIGINS_CSV=$(printf '%s\n' "${INITIAL_PAIR}" | sed -n '2p')
write_env_vars_yaml "${ENV_FILE}" "${INITIAL_HOSTS_CSV}" "${INITIAL_ORIGINS_CSV}" "${IAP_AUDIENCE}"

echo "==> [4/6] Deploying Cloud Run service '${SERVICE_NAME}' with Direct IAP (${IAP_AUTH_MODE} mode) and session affinity..."
DEPLOYED_JSON=$(CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud run deploy "${SERVICE_NAME}" \
  --image="${IMAGE_URI}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --service-account="${SA_EMAIL_VAL}" \
  --env-vars-file="${ENV_FILE}" \
  ${MAPS_SECRET_ARGS[@]+"${MAPS_SECRET_ARGS[@]}"} \
  --max-instances="${MAX_INSTANCES}" \
  --concurrency="${CONCURRENCY}" \
  --timeout=3600 \
  --no-allow-unauthenticated \
  --iap \
  --session-affinity \
  --format=json \
  --quiet)
assert_valid_json_object "${DEPLOYED_JSON}" "Cloud Run deploy response"

echo "==> [5/6] Syncing deployed Cloud Run URLs and verifying reconciled 100% traffic..."
SERVICE_JSON=$(gcloud run services describe "${SERVICE_NAME}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --format=json \
  --quiet)
assert_valid_json_object "${SERVICE_JSON}" "post-deploy Cloud Run service describe"

DISCOVERED_HOSTS=()
DISCOVERED_HOSTS_NL=$(extract_service_hosts "${SERVICE_JSON}")
if [ -n "${DISCOVERED_HOSTS_NL}" ]; then
  while IFS= read -r disc_h; do
    [ -n "${disc_h}" ] && DISCOVERED_HOSTS+=("${disc_h}")
  done <<< "${DISCOVERED_HOSTS_NL}"
fi

if [ "${IAP_AUTH_MODE}" = "gcip" ]; then
  DETERMINISTIC_HOST_ADVERTISED="false"
  for disc_h in ${DISCOVERED_HOSTS[@]+"${DISCOVERED_HOSTS[@]}"}; do
    if [ "${disc_h}" = "${DETERMINISTIC_HOST}" ]; then
      DETERMINISTIC_HOST_ADVERTISED="true"
      break
    fi
  done
  if [ "${DETERMINISTIC_HOST_ADVERTISED}" != "true" ]; then
    echo "error: Cloud Run service did not advertise canonical deterministic host '${DETERMINISTIC_HOST}' in its live URLs; refusing to activate IAP GCIP with a potentially CSP-incompatible alias" >&2
    exit 1
  fi
fi

FINAL_PAIR=$(build_hosts_and_origins_csv \
  "${DETERMINISTIC_HOST}" \
  ${DISCOVERED_HOSTS[@]+"${DISCOVERED_HOSTS[@]}"} \
  ${EXTRA_HOSTS[@]+"${EXTRA_HOSTS[@]}"})
FINAL_HOSTS_CSV=$(printf '%s\n' "${FINAL_PAIR}" | sed -n '1p')
FINAL_ORIGINS_CSV=$(printf '%s\n' "${FINAL_PAIR}" | sed -n '2p')

LAST_WRITE_JSON="${DEPLOYED_JSON}"
if [ "${FINAL_HOSTS_CSV}" != "${INITIAL_HOSTS_CSV}" ] || \
   [ "${FINAL_ORIGINS_CSV}" != "${INITIAL_ORIGINS_CSV}" ]; then
  write_env_vars_yaml "${ENV_FILE}" "${FINAL_HOSTS_CSV}" "${FINAL_ORIGINS_CSV}" "${IAP_AUDIENCE}"
  LAST_WRITE_JSON=$(CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud run services update "${SERVICE_NAME}" \
    --project="${PROJECT}" \
    --region="${REGION}" \
    --env-vars-file="${ENV_FILE}" \
    --format=json \
    --quiet)
  assert_valid_json_object "${LAST_WRITE_JSON}" "Cloud Run service update response"
fi

EXPECTED_REVISION=$(printf '%s' "${LAST_WRITE_JSON}" | jq -r '.status.latestCreatedRevisionName // empty')
EXPECTED_GENERATION=$(printf '%s' "${LAST_WRITE_JSON}" | jq -r '.metadata.generation // empty')
if [ -z "${EXPECTED_REVISION}" ] || [[ ! "${EXPECTED_GENERATION}" =~ ^[0-9]+$ ]]; then
  echo "error: Cloud Run deploy/update response did not return expected revision identity and generation" >&2
  exit 1
fi

verify_and_reconcile_traffic "${EXPECTED_REVISION}" "${EXPECTED_GENERATION}" "${IMAGE_URI}"
verify_no_public_run_invoker

echo "==> [6/6] Binding IAP Service Agent invoker role and IAP access policy (${IAP_AUTH_MODE} mode)..."
IAP_SERVICE_AGENT="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com"
gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --member="${IAP_SERVICE_AGENT}" \
  --role="roles/run.invoker" \
  --condition=None \
  --quiet >/dev/null

if [ "${IAP_AUTH_MODE}" = "gcip" ]; then
  uv run --locked python scripts/manage_gcip_users.py set-iap-gcip \
    --project "${PROJECT}" \
    --project-number "${PROJECT_NUMBER}" \
    --region "${REGION}" \
    --service "${SERVICE_NAME}" \
    --tenant-id "${GCIP_TENANT_ID}" \
    --login-page-uri "${GCIP_LOGIN_PAGE_URI}" >/dev/null
else
  if [ -n "${OAUTH_CLIENT_ID}" ] && [ -n "${OAUTH_SECRET_NAME}" ]; then
    OAUTH_SECRET_VAL=$(gcloud secrets versions access latest \
      --secret="${OAUTH_SECRET_NAME}" \
      --project="${PROJECT}" \
      --quiet)
    if [ -z "${OAUTH_SECRET_VAL}" ]; then
      echo "error: Secret Manager secret '${OAUTH_SECRET_NAME}' returned an empty value" >&2
      exit 1
    fi
    IAP_SETTINGS_FILE="$(mktemp)"
    chmod 600 "${IAP_SETTINGS_FILE}"
    assert_temp_outside_build_context "${IAP_SETTINGS_FILE}"
    printf '%s' "${OAUTH_SECRET_VAL}" | jq -Rs \
      --arg cid "${OAUTH_CLIENT_ID}" \
      '{accessSettings: {oauthSettings: {clientId: $cid, clientSecret: .}}}' \
      > "${IAP_SETTINGS_FILE}"
    unset OAUTH_SECRET_VAL
    gcloud iap settings set "${IAP_SETTINGS_FILE}" \
      --project="${PROJECT}" \
      --resource-type=cloud-run \
      --region="${REGION}" \
      --service="${SERVICE_NAME}" \
      --quiet >/dev/null
    rm -f "${IAP_SETTINGS_FILE}"
    IAP_SETTINGS_FILE=""
  fi

  for member in "${PRINCIPAL_LIST[@]}"; do
    gcloud iap web add-iam-policy-binding \
      --project="${PROJECT}" \
      --resource-type=cloud-run \
      --region="${REGION}" \
      --service="${SERVICE_NAME}" \
      --member="${member}" \
      --role="roles/iap.httpsResourceAccessor" \
      --condition=None \
      --quiet >/dev/null
  done
fi

if [ "${IAP_AUTH_MODE}" = "gcip" ]; then
  echo "==> Cloud Run Direct IAP (gcip mode) deployment complete: https://${DETERMINISTIC_HOST}"
else
  PRIMARY_URL=$(printf '%s' "${SERVICE_JSON}" | jq -r '.status.url // empty')
  echo "==> Cloud Run Direct IAP (${IAP_AUTH_MODE} mode) deployment complete: ${PRIMARY_URL:-https://${DETERMINISTIC_HOST}}"
fi
