#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Target-bound state, single-path validation, and safety checks for ``deploy_gcip_iap.py``.

Separates immutable target identity, resource ownership (absent/created/preexisting,
service UID, site ownership, tenant ownership, historical Google redirect flag,
hosting deletion terminal bit), checkpoint progress, provisioned identity tracking,
and committed Cloud Run policy/grants so retries, user additions, and rollbacks
never confuse a failed attempt or an adopted resource with an owned live deployment.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import stat
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gcip_common import (  # noqa: E402
    GcipCliError,
    is_valid_email,
    parse_domain_csv,
    parse_host_csv,
    parse_provider_csv,
    read_private_file,
    validate_login_page_uri,
    validate_oauth_client_id,
    validate_project_id,
    validate_project_number,
    validate_region,
    validate_secret_name,
    validate_service_name,
    validate_tenant_id,
    write_private_json,
)

SCRIPT_DIR = Path(__file__).resolve().parent
CLOUDBANK_DIR = SCRIPT_DIR.parent
DEPLOY_CLOUD_RUN_SCRIPT = SCRIPT_DIR / "deploy_cloud_run.sh"

STATE_SCHEMA_VERSION = 1

_HOSTING_SITE_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{2,61}[a-z0-9]\Z")
_LOCATION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_APP_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_AR_REPO_RE = re.compile(r"\A[a-z][a-z0-9-]{0,61}[a-z0-9]\Z")
_IMAGE_TAG_RE = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9._-]{0,127}\Z")
_SA_EMAIL_RE = re.compile(r"\A[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+\.gserviceaccount\.com\Z")
_CXAS_ROLE_RE = re.compile(
    r"\A(?:roles/[A-Za-z0-9._-]+|projects/[A-Za-z0-9._:-]+/roles/[A-Za-z0-9._-]+|"
    r"organizations/[0-9]+/roles/[A-Za-z0-9._-]+)\Z"
)
_IAM_PRINCIPAL_RE = re.compile(r"\A(?:user|group|serviceAccount):[^\s,]+\Z")
_PLACEHOLDER_TOKEN_RE = re.compile(r"<[^>]+>")

_PUBLIC_RUN_INVOKER_PRINCIPALS = frozenset({"allUsers", "allAuthenticatedUsers"})
_VALID_SERVICE_OWNERSHIPS = frozenset({"", "absent_initially", "created", "preexisting"})
_VALID_SITE_OWNERSHIPS = frozenset({"", "created", "reused"})
_VALID_TENANT_OWNERSHIPS = frozenset({"", "created", "reused"})
_PHASE_ORDER = (
    "init",
    "preflight_ok",
    "hosting_ready",
    "tenant_ready",
    "idp_ready",
    "users_ready",
    "auth_ui_ready",
    "cutover_complete",
)
_VALID_PHASES = frozenset(_PHASE_ORDER)
TEARDOWN_STAGE_ORDER = (
    "",
    "iap_cleared",
    "awaiting_iam_verification",
    "service_reconciled",
    "tenant_deleted",
    "domains_removed",
    "complete",
)
_VALID_TEARDOWN_STAGES = frozenset(TEARDOWN_STAGE_ORDER)
_VALID_TEARDOWN_MODES = frozenset({"", "delete_service", "restore_iam", "pre_cutover"})


def advance_phase(doc: dict[str, Any], target_phase: str) -> None:
    """Monotonically advance ``checkpoint.phase`` without ever demoting a higher phase."""
    current = str(doc["checkpoint"].get("phase") or "init")
    if _PHASE_ORDER.index(target_phase) > _PHASE_ORDER.index(current):
        doc["checkpoint"]["phase"] = target_phase


def stage_reached(current: str, milestone: str) -> bool:
    """Return True when ``current`` teardown stage is at or past ``milestone``."""
    return TEARDOWN_STAGE_ORDER.index(current) >= TEARDOWN_STAGE_ORDER.index(milestone)


def reject_blank_explicit_arg(value: str | None, flag: str) -> None:
    """Fail closed when an optional CLI argument is explicitly passed empty or blank."""
    if value is not None and not value.strip():
        raise GcipCliError(f"{flag} must not be blank when specified")


def normalize_private_path(
    raw_path: str,
    *,
    label: str,
    build_context_root: Path = CLOUDBANK_DIR,
    base_dir: Path | None = None,
) -> Path:
    """Anchor a private path against invocation cwd without following a final symlink."""
    trimmed = raw_path.strip()
    if not trimmed:
        raise GcipCliError(f"{label} must not be blank")
    if trimmed == "-":
        raise GcipCliError(f"{label} does not support '-' stdin; pass a 0600 file outside cloudbank/")

    expanded = Path(trimmed).expanduser()
    if not expanded.is_absolute():
        anchor = base_dir if base_dir is not None else Path.cwd()
        expanded = anchor / expanded

    resolved_parent = expanded.parent.resolve()
    normalized = resolved_parent / expanded.name
    resolved_root = build_context_root.resolve()
    if normalized == resolved_root or normalized.is_relative_to(resolved_root):
        raise GcipCliError(
            f"Refusing {label} inside Cloud Run build context '{resolved_root}'; "
            "store private inputs and state outside cloudbank/"
        )
    if normalized.is_symlink():
        raise GcipCliError(f"Refusing symlink for {label}: '{normalized}'")
    return normalized


def ensure_state_dir(raw_path: str, *, base_dir: Path | None = None) -> Path:
    """Create or verify an owner-only (``0700``), non-symlink state directory outside ``cloudbank/``."""
    state_dir = normalize_private_path(raw_path, label="--state-dir", base_dir=base_dir)
    if state_dir.exists():
        st = os.lstat(state_dir)
        if not stat.S_ISDIR(st.st_mode):
            raise GcipCliError(f"--state-dir must be a directory: '{state_dir}'")
        if st.st_uid != os.getuid():
            raise GcipCliError(f"Refusing --state-dir not owned by current user: '{state_dir}'")
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o077:
            raise GcipCliError(
                f"Refusing insecure permissions ({oct(mode)}) on --state-dir '{state_dir}'; "
                "run 'chmod 700' first"
            )
    else:
        state_dir.mkdir(parents=True, mode=0o700)
        os.chmod(state_dir, 0o700)

    backups_dir = state_dir / "backups"
    if backups_dir.is_symlink():
        raise GcipCliError(f"Refusing symlink for backups directory: '{backups_dir}'")
    if backups_dir.exists():
        b_st = os.lstat(backups_dir)
        if not stat.S_ISDIR(b_st.st_mode):
            raise GcipCliError(f"Backups path must be a directory: '{backups_dir}'")
        if b_st.st_uid != os.getuid():
            raise GcipCliError(f"Refusing backups dir not owned by current user: '{backups_dir}'")
        if stat.S_IMODE(b_st.st_mode) & 0o077:
            raise GcipCliError(
                f"Refusing insecure permissions on backups dir '{backups_dir}'; run 'chmod 700' first"
            )
    return state_dir


@contextlib.contextmanager
def state_dir_lock(state_dir: Path) -> Iterator[None]:
    """Acquire an exclusive non-blocking ``0600`` flock to serialize same-directory CLI writers."""
    lock_path = state_dir / ".lock"
    if lock_path.is_symlink():
        raise GcipCliError(f"Refusing symlink lock file: '{lock_path}'")
    flags = os.O_CREAT | os.O_RDWR
    try:
        flags |= os.O_NOFOLLOW
    except AttributeError:
        pass
    fd = os.open(lock_path, flags, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise GcipCliError(
                f"Another deploy_gcip_iap.py process holds the lock on '{state_dir}'; "
                "wait for it to finish before retrying"
            ) from None
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def assert_no_unbound_backups(state_dir: Path) -> None:
    """Reject a state directory that contains backup or manifest files without ``state.json``."""
    backups_dir = state_dir / "backups"
    stray_backups = (
        [p.name for p in backups_dir.iterdir()] if backups_dir.is_dir() else []
    )
    stray_manifests = [
        name
        for name in (
            "gcip-manifest.gcip-state.json",
            "gcip-config-backup.gcip-state.json",
            "allowed-emails.txt",
            "denied-emails.txt",
            "password-emails.txt",
            "google-emails.txt",
            ".staged-allowed-emails.txt",
            ".staged-denied-emails.txt",
        )
        if (state_dir / name).exists()
    ]
    if stray_backups or stray_manifests:
        raise GcipCliError(
            f"State directory '{state_dir}' contains unbound backup/manifest files "
            f"({sorted(stray_backups + stray_manifests)}) without state.json; "
            "use a clean --state-dir"
        )


def validate_hosting_site_id(site_id: str, project: str) -> str:
    """Validate an isolated secondary Firebase Hosting site ID distinct from ``project``."""
    candidate = site_id.strip().lower()
    if not _HOSTING_SITE_RE.fullmatch(candidate):
        raise GcipCliError(
            f"Invalid --site '{site_id}': expected 4-63 lowercase letters, digits, or hyphens"
        )
    if candidate == project.lower():
        raise GcipCliError(
            f"Refusing --site '{candidate}' equal to GCP project ID '{project}': "
            "use a dedicated secondary Firebase Hosting site"
        )
    return candidate


def validate_service_account(sa_email: str) -> str:
    """Validate a dedicated Cloud Run service account matching ``deploy_cloud_run.sh``."""
    candidate = sa_email.strip()
    if not candidate or _PLACEHOLDER_TOKEN_RE.search(candidate):
        raise GcipCliError("--service-account is required and must be a dedicated service account")
    lower = candidate.lower()
    if lower.endswith("-compute@developer.gserviceaccount.com") or lower.endswith(
        "@appspot.gserviceaccount.com"
    ):
        raise GcipCliError(
            "Refusing default Compute Engine or App Engine service account; "
            "provide a dedicated least-privilege --service-account"
        )
    if not _SA_EMAIL_RE.fullmatch(candidate):
        raise GcipCliError(
            f"Invalid --service-account '{sa_email}' (expected '*@*.gserviceaccount.com')"
        )
    return candidate


def validate_iam_principal(principal: str) -> str:
    """Validate a single Cloud IAM principal string for ``--restore-iam-member``."""
    candidate = principal.strip()
    if not _IAM_PRINCIPAL_RE.fullmatch(candidate):
        raise GcipCliError(
            "Invalid --restore-iam-member; expected 'user:<email>', 'group:<email>', "
            "or 'serviceAccount:<email>'"
        )
    return candidate


def _validate_positive_int(raw: Any, label: str, *, maximum: int | None = None) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise GcipCliError(f"{label} must be a positive integer") from None
    if value < 1:
        raise GcipCliError(f"{label} must be >= 1")
    if maximum is not None and value > maximum:
        raise GcipCliError(f"{label} must be <= {maximum}")
    return value


def _validate_pattern(value: str, pattern: re.Pattern[str], label: str, *, required: bool = False) -> str:
    if not value:
        if required:
            raise GcipCliError(f"Missing required '{label}'")
        return ""
    if _PLACEHOLDER_TOKEN_RE.search(value) or not pattern.fullmatch(value):
        raise GcipCliError(f"Invalid {label}: '{value}'")
    return value


def validate_target(raw: Mapping[str, Any]) -> dict[str, str]:
    """Validate immutable target coordinates ``(project, location, app_id, region, service, site)``."""
    project = validate_project_id(str(raw.get("project") or ""))
    project_number = str(raw.get("project_number") or "")
    if project_number:
        validate_project_number(project_number)
    location = _validate_pattern(str(raw.get("location") or ""), _LOCATION_RE, "location", required=True)
    app_id = _validate_pattern(str(raw.get("app_id") or ""), _APP_ID_RE, "app_id", required=True)
    region = validate_region(str(raw.get("region") or ""))
    service = validate_service_name(str(raw.get("service") or ""))
    site = validate_hosting_site_id(str(raw.get("site") or ""), project)
    return {
        "project": project,
        "project_number": project_number,
        "location": location,
        "app_id": app_id,
        "region": region,
        "service": service,
        "site": site,
    }


def validate_policy(raw: Mapping[str, Any], *, site: str) -> dict[str, Any]:
    """Single shared validator matching ``deploy_cloud_run.sh`` invariants upfront."""
    sa_email = validate_service_account(str(raw.get("service_account") or ""))
    providers_list = parse_provider_csv(
        str(raw["providers"]) if raw.get("providers") is not None else None
    )
    providers_csv = ",".join(providers_list)

    maps_api = str(raw.get("maps_static_api_key_secret") or "")
    maps_sign = str(raw.get("maps_static_signing_secret") or "")
    oauth_secret_name = str(raw.get("oauth_secret_name") or "")
    if maps_api:
        validate_secret_name(maps_api)
    if maps_sign:
        if not maps_api:
            raise GcipCliError("--maps-static-signing-secret requires --maps-static-api-key-secret")
        validate_secret_name(maps_sign)
    if oauth_secret_name:
        validate_secret_name(oauth_secret_name)
    if maps_api and maps_sign and maps_api == maps_sign:
        raise GcipCliError(
            "--maps-static-api-key-secret and --maps-static-signing-secret must be distinct secrets"
        )
    if maps_api and oauth_secret_name and maps_api == oauth_secret_name:
        raise GcipCliError(
            "--maps-static-api-key-secret and --oauth-secret-name must be distinct secrets"
        )
    if maps_sign and oauth_secret_name and maps_sign == oauth_secret_name:
        raise GcipCliError(
            "--maps-static-signing-secret and --oauth-secret-name must be distinct secrets"
        )

    oauth_client_id = str(raw.get("oauth_client_id") or "")
    if oauth_client_id:
        validate_oauth_client_id(oauth_client_id)

    web_api_key = str(raw.get("web_api_key") or "")
    if web_api_key:
        validate_login_page_uri(f"https://{site}.web.app/?apiKey={web_api_key}")

    allowed_domains_raw = str(raw.get("allowed_domains") or "")
    allowed_domains = (
        ",".join(parse_domain_csv(allowed_domains_raw, "--iap-allowed-domains"))
        if allowed_domains_raw
        else ""
    )
    extra_hosts_raw = str(raw.get("extra_hosts") or "")
    extra_hosts = ",".join(parse_host_csv(extra_hosts_raw, "--extra-hosts")) if extra_hosts_raw else ""

    cxas_role = _validate_pattern(str(raw.get("cxas_role") or ""), _CXAS_ROLE_RE, "--cxas-role")
    ar_repo = _validate_pattern(
        str(raw.get("ar_repo") or "cloudbank"), _AR_REPO_RE, "--ar-repo", required=True
    )
    image_tag = _validate_pattern(str(raw.get("image_tag") or ""), _IMAGE_TAG_RE, "--image-tag")

    max_instances = _validate_positive_int(raw.get("max_instances", 1), "--max-instances")
    concurrency = _validate_positive_int(raw.get("concurrency", 80), "--concurrency")
    max_sessions = _validate_positive_int(raw.get("max_sessions", 4), "--max-sessions")
    max_sessions_per_user = _validate_positive_int(
        raw.get("max_sessions_per_user", 2), "--max-sessions-per-user"
    )
    max_session_seconds = _validate_positive_int(
        raw.get("max_session_seconds", 3300), "--max-session-seconds", maximum=3599
    )
    if concurrency <= max_sessions:
        raise GcipCliError(
            f"--concurrency ({concurrency}) must strictly exceed --max-sessions ({max_sessions}) "
            "to leave static asset headroom"
        )

    return {
        "service_account": sa_email,
        "providers": providers_csv,
        "oauth_client_id": oauth_client_id,
        "oauth_secret_name": oauth_secret_name,
        "web_api_key": web_api_key,
        "maps_static_api_key_secret": maps_api,
        "maps_static_signing_secret": maps_sign,
        "allowed_domains": allowed_domains,
        "has_denied_emails": bool(raw.get("has_denied_emails", False)),
        "extra_hosts": extra_hosts,
        "cxas_role": cxas_role,
        "ar_repo": ar_repo,
        "image_tag": image_tag,
        "max_instances": max_instances,
        "concurrency": concurrency,
        "max_sessions": max_sessions,
        "max_sessions_per_user": max_sessions_per_user,
        "max_session_seconds": max_session_seconds,
        "route_all_traffic": bool(raw.get("route_all_traffic", False)),
        "clear_revision_tags": bool(raw.get("clear_revision_tags", False)),
    }


def _validate_email_list(raw: Any, label: str) -> list[str]:
    if not isinstance(raw, list):
        raise GcipCliError(f"State field '{label}' must be a list")
    cleaned: list[str] = []
    for item in raw:
        email = str(item).strip().lower()
        if not is_valid_email(email):
            raise GcipCliError(f"Invalid email in state field '{label}'")
        if email not in cleaned:
            cleaned.append(email)
    return sorted(cleaned)


def load_state_doc(state_dir: Path) -> dict[str, Any] | None:
    """Load and validate ``state_dir/state.json`` if present, else return ``None``."""
    state_path = state_dir / "state.json"
    if not state_path.exists():
        return None
    raw = read_private_file(state_path, build_context_root=CLOUDBANK_DIR, label="state.json")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"State file '{state_path}' contains malformed JSON") from None
    if not isinstance(parsed, dict):
        raise GcipCliError(f"State file '{state_path}' must contain a JSON object")
    if parsed.get("schema_version") != STATE_SCHEMA_VERSION:
        raise GcipCliError(
            f"Unsupported state schema_version '{parsed.get('schema_version')}' in '{state_path}'"
        )

    target = validate_target(parsed.get("target") or {})
    ownership_raw = parsed.get("ownership") or {}
    if not isinstance(ownership_raw, Mapping):
        raise GcipCliError("State field 'ownership' must be an object")
    svc_own = str(ownership_raw.get("service_ownership") or "")
    site_own = str(ownership_raw.get("site_ownership") or "")
    ten_own = str(ownership_raw.get("tenant_ownership") or "")
    if svc_own not in _VALID_SERVICE_OWNERSHIPS:
        raise GcipCliError(f"Invalid ownership.service_ownership: '{svc_own}'")
    if site_own not in _VALID_SITE_OWNERSHIPS:
        raise GcipCliError(f"Invalid ownership.site_ownership: '{site_own}'")
    if ten_own not in _VALID_TENANT_OWNERSHIPS:
        raise GcipCliError(f"Invalid ownership.tenant_ownership: '{ten_own}'")
    tenant_id = str(ownership_raw.get("tenant_id") or "")
    if tenant_id:
        validate_tenant_id(tenant_id)

    checkpoint_raw = parsed.get("checkpoint") or {}
    if not isinstance(checkpoint_raw, Mapping):
        raise GcipCliError("State field 'checkpoint' must be an object")
    phase = str(checkpoint_raw.get("phase") or "init")
    teardown_stage = str(checkpoint_raw.get("teardown_stage") or "")
    teardown_mode = str(checkpoint_raw.get("teardown_mode") or "")
    teardown_restore_member = str(checkpoint_raw.get("teardown_restore_member") or "")
    if phase not in _VALID_PHASES:
        raise GcipCliError(f"Invalid checkpoint.phase: '{phase}'")
    if teardown_stage not in _VALID_TEARDOWN_STAGES:
        raise GcipCliError(f"Invalid checkpoint.teardown_stage: '{teardown_stage}'")
    if teardown_mode not in _VALID_TEARDOWN_MODES:
        raise GcipCliError(f"Invalid checkpoint.teardown_mode: '{teardown_mode}'")
    if teardown_restore_member:
        validate_iam_principal(teardown_restore_member)

    identities_raw = parsed.get("identities") or {}
    if not isinstance(identities_raw, Mapping):
        raise GcipCliError("State field 'identities' must be an object")
    identities = {
        "provisioned_password_emails": _validate_email_list(
            identities_raw.get("provisioned_password_emails", []),
            "identities.provisioned_password_emails",
        ),
        "provisioned_google_emails": _validate_email_list(
            identities_raw.get("provisioned_google_emails", []),
            "identities.provisioned_google_emails",
        ),
    }

    committed_raw = parsed.get("committed_policy")
    committed_policy = (
        validate_policy(committed_raw, site=target["site"])
        if isinstance(committed_raw, Mapping) and committed_raw
        else None
    )

    grants_raw = parsed.get("committed_grants")
    if isinstance(grants_raw, Mapping) and grants_raw:
        committed_grants: dict[str, list[str]] | None = {
            "password_emails": _validate_email_list(
                grants_raw.get("password_emails", []), "committed_grants.password_emails"
            ),
            "google_emails": _validate_email_list(
                grants_raw.get("google_emails", []), "committed_grants.google_emails"
            ),
            "denied_emails": _validate_email_list(
                grants_raw.get("denied_emails", []), "committed_grants.denied_emails"
            ),
        }
    else:
        committed_grants = None

    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "target": target,
        "ownership": {
            "service_ownership": svc_own,
            "service_uid": str(ownership_raw.get("service_uid") or ""),
            "site_ownership": site_own,
            "hosting_site_deleted": bool(ownership_raw.get("hosting_site_deleted", False)),
            "tenant_id": tenant_id,
            "tenant_display_name": str(
                ownership_raw.get("tenant_display_name") or "cloudbank-external-reviewers"
            ),
            "tenant_ownership": ten_own,
            "google_idp_configured": bool(ownership_raw.get("google_idp_configured", False)),
            "google_idp_ever_configured": bool(
                ownership_raw.get("google_idp_ever_configured", False)
            ),
        },
        "checkpoint": {
            "phase": phase,
            "teardown_stage": teardown_stage,
            "teardown_mode": teardown_mode,
            "teardown_restore_member": teardown_restore_member,
        },
        "identities": identities,
        "committed_policy": committed_policy,
        "committed_grants": committed_grants,
    }


def save_state_doc(state_dir: Path, doc: Mapping[str, Any]) -> None:
    """Atomically write ``state_dir/state.json`` with ``0600`` permissions."""
    write_private_json(
        state_dir / "state.json",
        dict(doc),
        build_context_root=CLOUDBANK_DIR,
        label="state.json",
    )


def assert_target_binding(existing_target: Mapping[str, str], requested: Mapping[str, str]) -> None:
    """Refuse reusing one state directory across different target coordinates."""
    for key in ("project", "location", "app_id", "region", "service", "site"):
        recorded = existing_target.get(key, "")
        desired = requested.get(key, "")
        if recorded and desired and recorded != desired:
            raise GcipCliError(
                f"State directory is bound to {key}='{recorded}', not '{desired}'; "
                "use a separate --state-dir for another deployment target"
            )


def assert_effective_ingress_allows_direct_iap(raw_json: str) -> None:
    """Parse ``constraints/run.allowedIngress --effective --format=json`` and fail closed if blocked."""
    try:
        payload = json.loads(raw_json)
    except ValueError:
        raise GcipCliError(
            "Unable to parse effective constraints/run.allowedIngress JSON; refusing to proceed"
        ) from None
    if not isinstance(payload, dict):
        raise GcipCliError("Effective constraints/run.allowedIngress response must be a JSON object")

    if "restoreDefault" in payload and "listPolicy" not in payload and "spec" not in payload:
        return

    if "listPolicy" in payload:
        lp = payload["listPolicy"]
        if not isinstance(lp, Mapping):
            raise GcipCliError("Malformed listPolicy in constraints/run.allowedIngress")
        all_values = str(lp.get("allValues") or "").upper()
        if all_values == "DENY":
            raise GcipCliError(
                "Organization policy constraints/run.allowedIngress denies all ingress values; "
                "Cloud Run Direct IAP requires 'all' ingress"
            )
        if all_values == "ALLOW":
            return
        allowed = lp.get("allowedValues")
        denied = lp.get("deniedValues")
        if allowed is not None:
            if not isinstance(allowed, list):
                raise GcipCliError("Malformed listPolicy.allowedValues in constraints/run.allowedIngress")
            allowed_norm = {str(v).strip().lower() for v in allowed}
            if "all" not in allowed_norm:
                raise GcipCliError(
                    "Organization policy constraints/run.allowedIngress restricts ingress to "
                    f"{sorted(allowed_norm)}; Cloud Run Direct IAP requires 'all' ingress"
                )
            return
        if denied is not None:
            if not isinstance(denied, list):
                raise GcipCliError("Malformed listPolicy.deniedValues in constraints/run.allowedIngress")
            denied_norm = {str(v).strip().lower() for v in denied}
            if "all" in denied_norm:
                raise GcipCliError(
                    "Organization policy constraints/run.allowedIngress explicitly denies 'all' "
                    "ingress; Cloud Run Direct IAP cannot be enabled"
                )
            return
        raise GcipCliError(
            "Indeterminate listPolicy in constraints/run.allowedIngress; refusing to proceed"
        )

    allowed_empty_keys = {"constraint", "etag", "updateTime", "version"}
    if set(payload.keys()).issubset(allowed_empty_keys):
        return

    raise GcipCliError(
        "Unrecognized constraints/run.allowedIngress policy structure; inspect manually before cutover"
    )


def assert_no_public_run_invoker(run_iam_policy: Mapping[str, Any], service: str) -> None:
    """Abort if Cloud Run IAM policy grants ``roles/run.invoker`` to public principals."""
    bindings = run_iam_policy.get("bindings", [])
    if not isinstance(bindings, list):
        raise GcipCliError("Malformed Cloud Run IAM policy JSON: 'bindings' must be a list")
    for binding in bindings:
        if not isinstance(binding, Mapping):
            continue
        if binding.get("role") != "roles/run.invoker":
            continue
        members = binding.get("members", [])
        if not isinstance(members, list):
            continue
        for member in members:
            if str(member) in _PUBLIC_RUN_INVOKER_PRINCIPALS:
                raise GcipCliError(
                    f"Refusing cutover: Cloud Run service '{service}' grants "
                    f"roles/run.invoker to '{member}'"
                )


def _normalize_iam_bindings(policy: Mapping[str, Any]) -> set[tuple[str, tuple[str, ...], str]]:
    """Normalize IAM bindings into a canonical comparable set across roles, members, and conditions."""
    bindings = policy.get("bindings", [])
    if not isinstance(bindings, list):
        raise GcipCliError("Malformed IAM policy JSON: 'bindings' must be a list")
    grouped: dict[tuple[str, str], set[str]] = {}
    for binding in bindings:
        if not isinstance(binding, Mapping):
            raise GcipCliError("Malformed IAM policy binding entry")
        role = str(binding.get("role") or "")
        cond = binding.get("condition")
        cond_key = json.dumps(cond, sort_keys=True) if isinstance(cond, Mapping) and cond else ""
        members = binding.get("members", [])
        if not isinstance(members, list):
            raise GcipCliError("Malformed IAM policy binding 'members'")
        bucket = grouped.setdefault((role, cond_key), set())
        for member in members:
            bucket.add(str(member))
    return {(role, tuple(sorted(mems)), cond_key) for (role, cond_key), mems in grouped.items() if mems}


def _unconditional_iap_accessor_members(policy: Mapping[str, Any]) -> set[str]:
    """Return all unconditional ``roles/iap.httpsResourceAccessor`` principals in an IAM policy."""
    members_out: set[str] = set()
    for role, members, cond_key in _normalize_iam_bindings(policy):
        if role == "roles/iap.httpsResourceAccessor" and not cond_key:
            members_out.update(members)
    return members_out


def validate_iap_iam_restore_baseline(
    backup_path: Path,
    restore_member: str,
) -> dict[str, Any]:
    """Require a valid ``0600`` IAM backup containing an exact unconditional match for ``restore_member``."""
    raw = read_private_file(
        backup_path,
        build_context_root=CLOUDBANK_DIR,
        label="backups/iap-iam-backup.json",
    )
    try:
        policy = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"IAM backup '{backup_path}' contains malformed JSON") from None
    if not isinstance(policy, dict):
        raise GcipCliError(f"IAM backup '{backup_path}' must contain a JSON object")

    unconditional = _unconditional_iap_accessor_members(policy)
    if restore_member not in unconditional:
        raise GcipCliError(
            f"Refusing --restore-iam-member '{restore_member}': principal does not appear as an "
            f"unconditional roles/iap.httpsResourceAccessor binding in '{backup_path}' "
            "(refusing to widen or invent IAM grants during rollback)"
        )
    return policy


def validate_restored_iap_iam_policy(
    live_policy: Mapping[str, Any],
    backup_policy: Mapping[str, Any],
    restore_member: str,
) -> None:
    """Verify post-rollback live IAP IAM bindings match the reviewed baseline in both directions."""
    expected_uncond = _unconditional_iap_accessor_members(backup_policy)
    actual_uncond = _unconditional_iap_accessor_members(live_policy)
    if restore_member not in actual_uncond:
        raise GcipCliError(
            f"Post-rollback verification failed: '{restore_member}' missing from live "
            "unconditional roles/iap.httpsResourceAccessor bindings"
        )
    expected_norm = _normalize_iam_bindings(backup_policy)
    actual_norm = _normalize_iam_bindings(live_policy)
    if actual_norm != expected_norm:
        raise GcipCliError(
            "Post-rollback verification failed: live IAP IAM bindings differ from backed-up "
            f"baseline (dropped_unconditional={sorted(expected_uncond - actual_uncond)}, "
            f"added_unconditional={sorted(actual_uncond - expected_uncond)})"
        )


def read_project_manifest(manifest_path: Path, *, project: str) -> dict[str, Any]:
    """Read and validate ``gcip-manifest.gcip-state.json`` bound to ``project``."""
    raw = read_private_file(
        manifest_path,
        build_context_root=CLOUDBANK_DIR,
        label="gcip-manifest.gcip-state.json",
    )
    try:
        data = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"Manifest '{manifest_path}' contains malformed JSON") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Manifest '{manifest_path}' must contain a JSON object")
    if data.get("project") != project:
        raise GcipCliError(
            f"Manifest '{manifest_path}' is bound to project '{data.get('project')}', not '{project}'"
        )
    return data


def validate_owned_tenant_manifest(
    manifest_path: Path,
    *,
    project: str,
    tenant_id: str,
) -> str:
    """Validate ``gcip-manifest.gcip-state.json`` before any user or tenant deletion."""
    data = read_project_manifest(manifest_path, project=project)
    if data.get("tenant_id") != tenant_id:
        raise GcipCliError(
            f"Manifest '{manifest_path}' records tenant_id '{data.get('tenant_id')}', not '{tenant_id}'"
        )
    ownership = str(data.get("tenant_ownership") or "")
    if ownership not in ("created", "reused"):
        raise GcipCliError(
            f"Manifest '{manifest_path}' has invalid tenant_ownership '{ownership}'"
        )
    return ownership


def validate_bound_backup_file(
    backup_path: Path,
    *,
    label: str,
    expected_service: str | None = None,
    expected_resource_name: str | None = None,
) -> dict[str, Any]:
    """Read and validate an existing ``0600`` backup JSON file against the target resource."""
    raw = read_private_file(backup_path, build_context_root=CLOUDBANK_DIR, label=label)
    try:
        data = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"Existing backup '{backup_path}' is malformed JSON") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Existing backup '{backup_path}' must be a JSON object")
    if expected_service is not None:
        meta = data.get("metadata")
        actual_svc = meta.get("name") if isinstance(meta, Mapping) else None
        if actual_svc != expected_service:
            raise GcipCliError(
                f"Existing backup '{backup_path}' is bound to service '{actual_svc}', "
                f"not expected '{expected_service}'"
            )
    if expected_resource_name is not None:
        actual_res = data.get("name")
        if actual_res != expected_resource_name:
            raise GcipCliError(
                f"Existing backup '{backup_path}' is bound to resource '{actual_res}', "
                f"not expected '{expected_resource_name}'"
            )
    return data


def build_deploy_cloud_run_args(
    *,
    target: Mapping[str, str],
    policy: Mapping[str, Any],
    auth_mode: str,
    tenant_id: str = "",
    allowed_emails_file: Path | None = None,
    denied_emails_file: Path | None = None,
    restore_iam_member: str = "",
    force_route_all_traffic: bool = False,
) -> list[str]:
    """Build deterministic ``scripts/deploy_cloud_run.sh`` arguments for ``gcip`` or ``iam`` mode."""
    cmd: list[str] = [
        str(DEPLOY_CLOUD_RUN_SCRIPT),
        "--project",
        target["project"],
        "--location",
        target["location"],
        "--app-id",
        target["app_id"],
        "--region",
        target["region"],
        "--service",
        target["service"],
        "--service-account",
        str(policy["service_account"]),
        "--iap-auth-mode",
        auth_mode,
        "--max-instances",
        str(policy["max_instances"]),
        "--concurrency",
        str(policy["concurrency"]),
        "--max-sessions",
        str(policy["max_sessions"]),
        "--max-sessions-per-user",
        str(policy["max_sessions_per_user"]),
        "--max-session-seconds",
        str(policy["max_session_seconds"]),
        "--ar-repo",
        str(policy["ar_repo"]),
    ]

    if auth_mode == "gcip":
        login_uri = validate_login_page_uri(
            f"https://{target['site']}.web.app/?apiKey={policy['web_api_key']}"
        )
        cmd.extend(
            [
                "--gcip-tenant-id",
                validate_tenant_id(tenant_id),
                "--gcip-login-page-uri",
                login_uri,
                "--iap-allowed-providers",
                str(policy["providers"]),
            ]
        )
        if allowed_emails_file is not None:
            cmd.extend(["--iap-allowed-emails-file", str(allowed_emails_file)])
        if policy.get("allowed_domains"):
            cmd.extend(["--iap-allowed-domains", str(policy["allowed_domains"])])
        if denied_emails_file is not None:
            cmd.extend(["--iap-denied-emails-file", str(denied_emails_file)])
    elif auth_mode == "iam":
        cmd.extend(["--iap-members", validate_iam_principal(restore_iam_member)])
    else:
        raise GcipCliError(f"Unsupported auth_mode: '{auth_mode}'")

    if policy.get("maps_static_api_key_secret"):
        cmd.extend(["--maps-static-api-key-secret", str(policy["maps_static_api_key_secret"])])
    if policy.get("maps_static_signing_secret"):
        cmd.extend(["--maps-static-signing-secret", str(policy["maps_static_signing_secret"])])
    if policy.get("extra_hosts"):
        cmd.extend(["--extra-hosts", str(policy["extra_hosts"])])
    if policy.get("cxas_role"):
        cmd.extend(["--cxas-role", str(policy["cxas_role"])])
    if policy.get("image_tag") and auth_mode == "gcip":
        cmd.extend(["--image-tag", str(policy["image_tag"])])
    if force_route_all_traffic or policy.get("route_all_traffic"):
        cmd.append("--route-all-traffic")
    if policy.get("clear_revision_tags") and auth_mode == "gcip":
        cmd.append("--clear-revision-tags")

    cmd.append("--yes")
    return cmd
