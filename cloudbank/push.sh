#!/usr/bin/env bash
# Deploy the Cloudbank CX Agent Studio bundle with full verification,
# zero-RPC golden preflight, OVERWRITE import, and managed golden sync.
#
# Usage:
#   ./push.sh [target] [--yes] [--create-version] [--version-name NAME] [--force-active-runs]
#
# Examples:
#   ./push.sh dev
#   ./push.sh dev --create-version=v-20261222
#   ./push.sh prod --yes --version-name v-release-1
#   ./push.sh <pilot-uuid> --create-version

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

if [ -f "gecx-config.json" ]; then
  CONFIG_FILE="gecx-config.json"
elif [ -f "gecx-config.example.json" ]; then
  CONFIG_FILE="gecx-config.example.json"
else
  echo "error: neither gecx-config.json nor gecx-config.example.json found in ${SCRIPT_DIR}" >&2
  exit 1
fi

read_cfg_key() {
  python3 - "$CONFIG_FILE" "$1" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
val = data.get(sys.argv[2], "")
print("" if val is None else str(val))
PY
}

CFG_PROJECT="$(read_cfg_key gcp_project_id)"
CFG_LOCATION="$(read_cfg_key location)"
CFG_APP_ID="$(read_cfg_key deployed_app_id)"
CFG_APP_NAME="$(read_cfg_key app_name)"
CFG_MAPS_SA="$(read_cfg_key maps_mcp_service_account)"

PROJECT="${CLOUDBANK_GCP_PROJECT_ID:-$CFG_PROJECT}"
LOCATION="${CLOUDBANK_LOCATION:-$CFG_LOCATION}"
APP_ID="${CLOUDBANK_APP_ID:-$CFG_APP_ID}"
MAPS_SA="${CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT:-$CFG_MAPS_SA}"

if [ -z "$PROJECT" ] || [ "$PROJECT" = "null" ] || [[ "$PROJECT" == \<*\> ]] || \
   [ -z "$LOCATION" ] || [ "$LOCATION" = "null" ] || [[ "$LOCATION" == \<*\> ]] || \
   [ -z "$APP_ID" ] || [ "$APP_ID" = "null" ] || [[ "$APP_ID" == \<*\> ]]; then
  echo "error: set real gcp_project_id, location, and deployed_app_id in gecx-config.json or CLOUDBANK_GCP_PROJECT_ID / CLOUDBANK_LOCATION / CLOUDBANK_APP_ID" >&2
  exit 1
fi

if [ -z "$MAPS_SA" ] || [ "$MAPS_SA" = "null" ] || [[ "$MAPS_SA" == \<*\> ]]; then
  echo "error: set real maps_mcp_service_account in gecx-config.json or CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT before pushing" >&2
  exit 1
fi

export GOOGLE_CLOUD_QUOTA_PROJECT="${GOOGLE_CLOUD_QUOTA_PROJECT:-$PROJECT}"

TARGET="prod"
TARGET_SET="false"
ASSUME_YES="false"
CREATE_VERSION="false"
VERSION_NAME=""
FORCE_ACTIVE_RUNS="false"

validate_version_name() {
  local raw="$1"
  local trimmed
  trimmed="$(printf '%s' "$raw" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
  local lowered
  lowered="$(printf '%s' "$trimmed" | tr '[:upper:]' '[:lower:]')"
  case "$lowered" in
    ""|prod|production|dev|-*)
      echo "error: invalid version name '$raw' (must be non-empty, must not start with '-', and must not be prod/production/dev)" >&2
      exit 1
      ;;
  esac
  VERSION_NAME="$trimmed"
}

while [ $# -gt 0 ]; do
  case "$1" in
    -y|--yes)
      ASSUME_YES="true"
      shift
      ;;
    --force-active-runs)
      FORCE_ACTIVE_RUNS="true"
      shift
      ;;
    --create-version)
      CREATE_VERSION="true"
      shift
      ;;
    --create-version=*)
      CREATE_VERSION="true"
      VERSION_NAME="${1#*=}"
      validate_version_name "$VERSION_NAME"
      shift
      ;;
    --version-name)
      if [ $# -lt 2 ]; then
        echo "error: --version-name requires a value" >&2
        exit 1
      fi
      CREATE_VERSION="true"
      VERSION_NAME="$2"
      validate_version_name "$VERSION_NAME"
      shift 2
      ;;
    --version-name=*)
      CREATE_VERSION="true"
      VERSION_NAME="${1#*=}"
      validate_version_name "$VERSION_NAME"
      shift
      ;;
    -*)
      echo "error: unknown option: $1" >&2
      exit 1
      ;;
    *)
      if [ "$TARGET_SET" = "true" ]; then
        echo "error: unexpected extra positional argument '$1' (target already set to '${TARGET}'). Use --version-name NAME or --create-version=NAME to specify a version name." >&2
        exit 1
      fi
      TARGET="$1"
      TARGET_SET="true"
      shift
      ;;
  esac
done

TARGET_RESOURCE="$(uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" resolve-resource "${TARGET}")"
if [ -z "$TARGET_RESOURCE" ]; then
  echo "error: failed to resolve canonical target resource for '${TARGET}'" >&2
  exit 1
fi

PROD_RESOURCE="projects/${PROJECT}/locations/${LOCATION}/apps/${APP_ID}"
IS_PROD_TARGET="false"
if [ "$TARGET_RESOURCE" = "$PROD_RESOURCE" ] || \
   [ "$TARGET" = "prod" ] || [ "$TARGET" = "production" ] || \
   [ "$TARGET" = "$CFG_APP_NAME" ] || [ "$TARGET" = "$APP_ID" ] || \
   [[ "$TARGET" == */apps/"$APP_ID" ]]; then
  IS_PROD_TARGET="true"
fi

if [ "$IS_PROD_TARGET" = "true" ]; then
  if [ "$ASSUME_YES" != "true" ]; then
    if [ -t 0 ]; then
      uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" resolve-resource --show-overwrite-inventory "${TARGET_RESOURCE}" >/dev/null
      printf "Confirm full OVERWRITE import to prod app '%s' (replaces entire app and clears remote evaluations)? [y/N]: " "$TARGET_RESOURCE" >&2
      read -r REPLY
      case "$REPLY" in
        y|Y|yes|YES)
          ASSUME_YES="true"
          ;;
        *)
          echo "Aborted prod OVERWRITE deployment." >&2
          exit 1
          ;;
      esac
    else
      echo "error: prod OVERWRITE deployment requires --yes in non-interactive mode" >&2
      exit 1
    fi
  fi
fi

PUSH_EXTRA_ARGS=()
SYNC_EXTRA_ARGS=(--yes)
if [ "$ASSUME_YES" = "true" ]; then
  PUSH_EXTRA_ARGS+=(--yes)
fi
if [ "$FORCE_ACTIVE_RUNS" = "true" ]; then
  PUSH_EXTRA_ARGS+=(--force-active-runs)
  SYNC_EXTRA_ARGS+=(--force-active-runs)
fi

TOTAL_STEPS=8
if [ "$CREATE_VERSION" = "true" ]; then
  TOTAL_STEPS=9
fi

echo "==> Canonical deployment target: ${TARGET_RESOURCE}"

echo "==> [1/${TOTAL_STEPS}] Verifying canonical callbacks and persona evaluation sync..."
uv run --locked python scripts/sync_shared.py --check

echo "==> [2/${TOTAL_STEPS}] Running CXAS structural & evaluation lint..."
uv run --locked cxas lint

echo "==> [3/${TOTAL_STEPS}] Running Composite v2 readiness audit..."
uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report

echo "==> [4/${TOTAL_STEPS}] Running zero-RPC golden evaluation preflight..."
uv run --locked python scripts/run_golden_evals.py --config "${CONFIG_FILE}" preflight

echo "==> [5/${TOTAL_STEPS}] Running zero-RPC simulation evaluation preflight..."
uv run --locked python scripts/run_simulations.py --config "${CONFIG_FILE}" preflight

echo "==> [6/${TOTAL_STEPS}] Running offline Python agent test suite..."
uv run --locked pytest -v

echo "==> [7/${TOTAL_STEPS}] Performing OVERWRITE import & tool declaration check (${TARGET_RESOURCE})..."
uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" push "${TARGET_RESOURCE}" ${PUSH_EXTRA_ARGS[@]+"${PUSH_EXTRA_ARGS[@]}"}

echo "==> [8/${TOTAL_STEPS}] Syncing multi-segment NAIVE golden evaluations to '${TARGET_RESOURCE}'..."
if ! uv run --locked python scripts/run_golden_evals.py --config "${CONFIG_FILE}" sync "${TARGET_RESOURCE}" ${SYNC_EXTRA_ARGS[@]+"${SYNC_EXTRA_ARGS[@]}"}; then
  echo "error: golden evaluation sync failed after OVERWRITE import; skipping version snapshot. Recover with:" >&2
  echo "  uv run --locked python scripts/run_golden_evals.py --config ${CONFIG_FILE} sync ${TARGET_RESOURCE} --yes" >&2
  exit 1
fi

if [ "$CREATE_VERSION" = "true" ]; then
  if [ -z "$VERSION_NAME" ]; then
    VERSION_NAME="v-$(date -u +%Y%m%d-%H%M%S)"
  fi
  echo "==> [9/${TOTAL_STEPS}] Creating immutable CXAS version '${VERSION_NAME}' on '${TARGET_RESOURCE}'..."
  uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" create-version "${VERSION_NAME}" "" "${TARGET_RESOURCE}"
fi

echo "==> Deployment and golden evaluation sync complete."
