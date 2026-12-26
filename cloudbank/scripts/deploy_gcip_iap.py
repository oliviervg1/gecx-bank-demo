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

"""Sequential CLI driver for Cloudbank Identity Platform (GCIP) Direct IAP.

Directly composes ``manage_gcip_users``, ``cloudbank/auth_ui``, and
``deploy_cloud_run`` across five explicit subcommands while persisting one
private ``0600`` last-successful deployment record (``deployment.gcip-state.json``)
containing validated coordinates, ownership, and effective grants:

- ``deploy``: Requires an empty ``0700`` ``--state-dir``, runs full read-only
  validation and Cloud Run preflight before any cloud writes, reserves/verifies
  an isolated secondary Firebase Hosting site, hardens the tenant, configures
  optional ``google.com`` IdP, provisions reviewers, deploys ``cloudbank/auth_ui``,
  rolls out Cloud Run in ``gcip`` mode, and persists state only after rollout succeeds.
- ``add-users``: Provisions additional reviewers and rolls out Cloud Run while
  preserving recorded denies and explicit ``--route-all-traffic`` consent.
- ``revoke-users``: Removes revoked emails from the allowlist, appends them to
  recorded denies, optionally disables accounts, and rolls out Cloud Run.
- ``teardown``: Verifies live project number, manifest ownership, live IAP
  ``gcipSettings``, and pre-cutover ``iap-iam-backup.gcip-state.json`` before
  any destructive call, clears IAP, deletes a script-created service or restores
  and verifies IAM mode, removes owned tenant/domains, records completion, and
  optionally releases Hosting.
- ``release-hosting``: Hosting-only final release after ``teardown`` once both
  ``{site}.web.app`` and ``{site}.firebaseapp.com`` are absent from live
  ``authorizedDomains`` and OAuth redirect removal is confirmed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any, TextIO, TypeVar

SCRIPT_DIR = Path(__file__).resolve().parent
CLOUDBANK_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import deploy_cloud_run as dcr  # noqa: E402
import manage_gcip_users as gcip_mgr  # noqa: E402
from gcip_common import (  # noqa: E402
    GcipCliError,
    is_valid_domain,
    is_valid_email,
    parse_domain_csv,
    parse_provider_csv,
    read_emails,
    read_private_file,
    redact_sensitive,
    reject_forbidden_argv_flags,
    reject_synthetic_ci_identifier,
    require_confirmation,
    resolve_project_number_gcloud,
    run_subprocess,
    validate_distinct_secret_names,
    validate_firebase_web_api_key,
    validate_oauth_client_id,
    validate_project_id,
    validate_project_number,
    validate_region,
    validate_secret_name,
    validate_service_account,
    validate_service_name,
    validate_tenant_id,
    write_private_json,
)
from gcip_rest import GcpRestClient  # noqa: E402

_HOSTING_SITE_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{2,61}[a-z0-9]\Z")
_LOCATION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_APP_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_REQUIRED_GCIP_APIS = (
    "identitytoolkit.googleapis.com",
    "firebase.googleapis.com",
    "firebasehosting.googleapis.com",
)
# Pin explicitly so registries with stale "latest" dist-tags do not resolve older vulnerable releases.
_FIREBASE_TOOLS_SPEC = "firebase-tools@16.0.1"
_FORBIDDEN_CLI_FLAGS = frozenset(
    {
        "--email",
        "--emails",
        "--password",
        "--client-secret",
        "--oauth-secret",
        "--iap-allowed-emails",
        "--iap-denied-emails",
        "--auth-token",
        "--allow-unauthenticated",
    }
)
_DEPLOYMENT_STATE_FILENAME = "deployment.gcip-state.json"
_MANIFEST_FILENAME = "gcip-manifest.gcip-state.json"
_CONFIG_BACKUP_FILENAME = "gcip-config-backup.gcip-state.json"
_IAP_IAM_BACKUP_FILENAME = "iap-iam-backup.gcip-state.json"
_STRIPPED_DEPLOY_ENV_PREFIXES = ("IAP_", "GCIP_", "MAPS_STATIC_", "CLOUDBANK_", "PROXY_")
_STRIPPED_DEPLOY_ENV_KEYS = frozenset({"SA_EMAIL"})


def _clean_deploy_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Strip ambient deploy/IAP/GCIP env vars so explicit parameters remain authoritative."""
    source = os.environ if base_env is None else base_env
    cleaned = {
        k: v
        for k, v in source.items()
        if k not in _STRIPPED_DEPLOY_ENV_KEYS and not k.startswith(_STRIPPED_DEPLOY_ENV_PREFIXES)
    }
    cleaned["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    return cleaned


def _require_auth_ui_installed(cb_dir: Path) -> None:
    """Verify ``cloudbank/auth_ui`` build binaries exist before performing cloud writes."""
    for bin_name in ("tsc", "vite"):
        bin_path = cb_dir / "auth_ui" / "node_modules" / ".bin" / bin_name
        if not (bin_path.is_file() and os.access(bin_path, os.X_OK)):
            raise GcipCliError(
                f"Missing executable '{bin_path}'; run 'cd cloudbank/auth_ui && npm ci' first"
            )


def _ensure_state_dir(raw_path: str, *, cb_dir: Path = CLOUDBANK_DIR) -> Path:
    """Create or validate an owner-only (``0700``), non-symlink state dir outside ``cloudbank/``."""
    trimmed = raw_path.strip()
    if not trimmed:
        raise GcipCliError("--state-dir must not be blank")
    candidate = Path(trimmed).expanduser()
    state_dir = candidate.parent.resolve() / candidate.name
    resolved_root = cb_dir.resolve()
    if state_dir == resolved_root or state_dir.is_relative_to(resolved_root):
        raise GcipCliError(
            f"Refusing --state-dir inside Cloud Run build context '{resolved_root}'; "
            "store state files outside cloudbank/"
        )
    if state_dir.is_symlink():
        raise GcipCliError(f"Refusing symlink for --state-dir: '{state_dir}'")
    if state_dir.exists():
        st = os.lstat(state_dir)
        if not stat.S_ISDIR(st.st_mode):
            raise GcipCliError(f"--state-dir must be a directory: '{state_dir}'")
        if st.st_uid != os.getuid():
            raise GcipCliError(f"Refusing --state-dir not owned by current user: '{state_dir}'")
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise GcipCliError(
                f"Refusing insecure permissions on --state-dir '{state_dir}'; run 'chmod 700' first"
            )
    else:
        state_dir.mkdir(parents=True, mode=0o700)
        os.chmod(state_dir, 0o700)
    return state_dir


def _require_empty_state_dir(state_dir: Path) -> None:
    """Refuse initial ``deploy`` against any populated state dir to prevent stale-file or policy clobbering."""
    if any(state_dir.iterdir()):
        raise GcipCliError(
            f"Refusing deploy into non-empty --state-dir '{state_dir}'; "
            "use 'add-users', 'revoke-users', or 'teardown' for an existing deployment, "
            "follow the manual recovery procedure for leftover files from an incomplete run, "
            "or create a fresh owner-only state directory"
        )


def _validate_hosting_site(site_id: str, project: str) -> str:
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


def _resolve_node_tool(tool_name: str, *, env: Mapping[str, str]) -> list[str]:
    path_env = env.get("PATH")
    if shutil.which(tool_name, path=path_env):
        return [tool_name]
    if shutil.which("corepack", path=path_env):
        return ["corepack", tool_name]
    raise GcipCliError(f"Neither '{tool_name}' nor 'corepack' found on PATH; install Node.js 22+")


def _run_firebase_tools(
    *,
    npx_cmd: Sequence[str],
    firebase_args: Sequence[str],
    env: Mapping[str, str],
    cache_dir: str | None = None,
    cwd: Path | None = None,
    capture: bool = False,
    stdout_to_stderr: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run pinned ``firebase-tools`` via ``npx`` using a temporary ``npm_config_cache``."""
    # Remove any case variant so npm always uses the isolated temporary cache directory.
    fb_env = {k: v for k, v in env.items() if k.lower() != "npm_config_cache"}
    cmd = [*npx_cmd, "--yes", _FIREBASE_TOOLS_SPEC, *firebase_args]
    cache_ctx = (
        nullcontext(cache_dir)
        if cache_dir is not None
        else tempfile.TemporaryDirectory(prefix="cloudbank-npx-cache-")
    )
    with cache_ctx as active_cache:
        return run_subprocess(
            cmd,
            cwd=cwd,
            base_env=fb_env,
            env_overrides={"npm_config_cache": active_cache},
            capture=capture,
            stdout_to_stderr=stdout_to_stderr,
        )


def _verify_adopted_hosting_site(
    *,
    npx_cmd: Sequence[str],
    site: str,
    project: str,
    project_number: str,
    env: Mapping[str, str],
    cache_dir: str | None = None,
) -> None:
    """Verify via ``firebase-tools hosting:sites:list --json`` that ``site`` belongs to ``project``."""
    proc = _run_firebase_tools(
        npx_cmd=npx_cmd,
        firebase_args=["hosting:sites:list", "--project", project, "--json"],
        env=env,
        cache_dir=cache_dir,
        capture=True,
    )
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        raise GcipCliError(f"Unable to verify adopted Hosting site '{site}': malformed JSON") from None
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise GcipCliError(f"Unable to verify adopted Hosting site '{site}' in project '{project}'")
    result = payload.get("result")
    sites: Any = result.get("sites") if isinstance(result, Mapping) else result
    if not isinstance(sites, list):
        raise GcipCliError(f"Unable to verify adopted Hosting site '{site}': missing sites list")
    expected = {f"projects/{project}/sites/{site}".lower(), f"projects/{project_number}/sites/{site}".lower()}
    if not any(isinstance(s, Mapping) and str(s.get("name") or "").strip().lower() in expected for s in sites):
        raise GcipCliError(
            f"Refusing --adopt-existing-site: Hosting site '{site}' was not found in project '{project}'"
        )


def _site_host_aliases(site: str) -> tuple[str, str]:
    lowered = site.strip().lower()
    return (f"{lowered}.web.app", f"{lowered}.firebaseapp.com")


def _validate_string_list(raw: Any, *, field: str, validator: Any) -> list[str]:
    if not isinstance(raw, list):
        raise GcipCliError(f"State field '{field}' must be a JSON list")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise GcipCliError(f"State field '{field}' must contain strings only")
        cleaned = item.strip().lower()
        if not validator(cleaned):
            raise GcipCliError(f"State field '{field}' contains an invalid entry")
        if cleaned not in out:
            out.append(cleaned)
    return out


def _load_deployment_state(state_dir: Path, *, cb_dir: Path) -> dict[str, Any]:
    """Read and strictly schema-validate ``deployment.gcip-state.json``."""
    state_path = state_dir / _DEPLOYMENT_STATE_FILENAME
    raw = read_private_file(state_path, build_context_root=cb_dir, label=_DEPLOYMENT_STATE_FILENAME)
    try:
        data = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"Malformed JSON in '{state_path}'") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Expected JSON object in '{state_path}'")
    if data.get("schema_version") != 1:
        raise GcipCliError(
            f"Unsupported or missing schema_version in '{state_path}' (expected 1)"
        )

    def req_str(key: str) -> str:
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            raise GcipCliError(f"State file missing valid string field '{key}'")
        return val.strip()

    def opt_str(key: str) -> str:
        val = data.get(key, "")
        if not isinstance(val, str):
            raise GcipCliError(f"State field '{key}' must be a string")
        return val.strip()

    def req_bool(key: str) -> bool:
        val = data.get(key)
        if not isinstance(val, bool):
            raise GcipCliError(f"State file missing boolean field '{key}'")
        return val

    project = validate_project_id(req_str("project"))
    project_number = validate_project_number(req_str("project_number"))
    location = req_str("location")
    if not _LOCATION_RE.fullmatch(location):
        raise GcipCliError("State file contains invalid 'location'")
    app_id = req_str("app_id")
    if not _APP_ID_RE.fullmatch(app_id):
        raise GcipCliError("State file contains invalid 'app_id'")
    service_ownership = req_str("service_ownership")
    if service_ownership not in ("created", "preexisting"):
        raise GcipCliError(f"Invalid state service_ownership '{service_ownership}'")
    site_ownership = req_str("site_ownership")
    if site_ownership not in ("created", "reused"):
        raise GcipCliError(f"Invalid state site_ownership '{site_ownership}'")

    raw_providers = data.get("providers")
    if not isinstance(raw_providers, list) or not all(isinstance(p, str) for p in raw_providers):
        raise GcipCliError("State field 'providers' must be a list of strings")
    providers = parse_provider_csv(",".join(raw_providers))
    allowed_emails = _validate_string_list(data.get("allowed_emails"), field="allowed_emails", validator=is_valid_email)
    allowed_domains = _validate_string_list(data.get("allowed_domains"), field="allowed_domains", validator=is_valid_domain)
    denied_emails = _validate_string_list(data.get("denied_emails"), field="denied_emails", validator=is_valid_email)
    if not allowed_emails and not allowed_domains:
        raise GcipCliError("State file must retain at least one allowed email or domain")

    maps_key = opt_str("maps_static_api_key_secret")
    maps_sign = opt_str("maps_static_signing_secret")
    if maps_key:
        validate_secret_name(maps_key)
    if maps_sign:
        validate_secret_name(maps_sign)

    return {
        "schema_version": 1,
        "project": project,
        "project_number": project_number,
        "location": location,
        "app_id": app_id,
        "region": validate_region(req_str("region")),
        "service": validate_service_name(req_str("service")),
        "service_account": validate_service_account(req_str("service_account")),
        "service_ownership": service_ownership,
        "site": _validate_hosting_site(req_str("site"), project),
        "site_ownership": site_ownership,
        "tenant_id": validate_tenant_id(req_str("tenant_id")),
        "providers": providers,
        "web_api_key": validate_firebase_web_api_key(req_str("web_api_key"), label="state web_api_key"),
        "allowed_emails": allowed_emails,
        "allowed_domains": allowed_domains,
        "denied_emails": denied_emails,
        "maps_static_api_key_secret": maps_key,
        "maps_static_signing_secret": maps_sign,
        "cxas_role": opt_str("cxas_role"),
        "extra_hosts": opt_str("extra_hosts"),
        "teardown_complete": req_bool("teardown_complete"),
        "hosting_site_deleted": req_bool("hosting_site_deleted"),
    }


def _normalized_iam_bindings(policy: Mapping[str, Any]) -> set[tuple[str, str, frozenset[str]]]:
    """Normalize IAM bindings into a comparable set ignoring ``etag`` and ordering."""
    bindings = policy.get("bindings")
    if bindings is None:
        return set()
    if not isinstance(bindings, list):
        raise GcipCliError("IAM policy JSON 'bindings' field must be a list")
    normalized: set[tuple[str, str, frozenset[str]]] = set()
    for item in bindings:
        if not isinstance(item, Mapping):
            raise GcipCliError("IAM policy contains malformed binding entry")
        members = item.get("members") or []
        if not isinstance(members, list):
            raise GcipCliError("IAM policy binding 'members' must be a list")
        cond = item.get("condition")
        cond_key = json.dumps(cond, sort_keys=True) if isinstance(cond, Mapping) and cond else ""
        normalized.add((str(item.get("role") or ""), cond_key, frozenset(str(m) for m in members)))
    return normalized


def _load_and_verify_iam_backup(
    state_dir: Path, *, restore_member: str, cb_dir: Path
) -> tuple[Path, dict[str, Any]]:
    """Verify ``iap-iam-backup.gcip-state.json`` exists and includes ``restore_member`` unconditionally."""
    backup_path = state_dir / _IAP_IAM_BACKUP_FILENAME
    if not backup_path.exists():
        raise GcipCliError(
            f"Missing pre-cutover '{backup_path}'; refusing automatic IAM rollback without a "
            "reviewed pre-cutover IAP IAM baseline (use --delete-service for a dedicated service "
            "or follow the manual IAM rollback procedure)"
        )
    raw = read_private_file(backup_path, build_context_root=cb_dir, label=_IAP_IAM_BACKUP_FILENAME)
    try:
        policy = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"Malformed JSON in '{backup_path}'") from None
    if not isinstance(policy, dict) or not isinstance(policy.get("bindings", []), list):
        raise GcipCliError(f"Invalid IAP IAM policy structure in '{backup_path}'")

    has_unconditional = any(
        isinstance(b, Mapping)
        and b.get("role") == "roles/iap.httpsResourceAccessor"
        and not b.get("condition")
        and isinstance(b.get("members"), list)
        and restore_member in b["members"]
        for b in (policy.get("bindings") or [])
    )
    if not has_unconditional:
        raise GcipCliError(
            f"Refusing --restore-iam-member '{restore_member}': principal is not present in an "
            f"unconditional roles/iap.httpsResourceAccessor binding in '{backup_path}' "
            "(never widen conditional bindings or grant new IAM access during rollback)"
        )
    return backup_path, policy


_T = TypeVar("_T")


def _build_plan_from_state(
    state: Mapping[str, Any],
    *,
    cb_dir: Path,
    env: Mapping[str, str],
    route_all_traffic: bool,
    clear_revision_tags: bool,
    iap_auth_mode: str = "gcip",
    restore_iam_member: str | None = None,
) -> dcr.CloudRunDeployPlan:
    """Build a GCIP or IAM rollback CloudRunDeployPlan from validated deployment state."""
    common_kwargs: dict[str, Any] = {
        "cloudbank_dir": cb_dir,
        "env": env,
        "project": str(state["project"]),
        "location": str(state["location"]),
        "app_id": str(state["app_id"]),
        "region": str(state["region"]),
        "service": str(state["service"]),
        "service_account": str(state["service_account"]),
        "cxas_role": str(state.get("cxas_role") or ""),
        "extra_hosts": str(state.get("extra_hosts") or ""),
        "maps_static_api_key_secret": str(state.get("maps_static_api_key_secret") or ""),
        "maps_static_signing_secret": str(state.get("maps_static_signing_secret") or ""),
        "route_all_traffic": route_all_traffic,
        "clear_revision_tags": clear_revision_tags,
        "assume_yes": True,
    }
    if iap_auth_mode == "iam":
        return dcr.build_cloud_run_deploy_plan(
            **common_kwargs,
            iap_auth_mode="iam",
            iap_members=restore_iam_member,
        )
    return dcr.build_cloud_run_deploy_plan(
        **common_kwargs,
        iap_auth_mode="gcip",
        gcip_project_id=str(state["project"]),
        gcip_tenant_id=str(state["tenant_id"]),
        gcip_login_page_uri=f"https://{state['site']}.web.app/?apiKey={state['web_api_key']}",
        in_memory_gcip_policy={
            "allowed_emails": list(state["allowed_emails"]),
            "denied_emails": list(state["denied_emails"]),
            "allowed_domains": list(state["allowed_domains"]),
            "allowed_providers": list(state["providers"]),
        },
    )


def _load_active_deployment_state(
    raw_state_dir: str,
    *,
    cb_dir: Path,
    command: str,
) -> tuple[Path, dict[str, Any]]:
    """Load deployment state and fail closed if the deployment has already been torn down."""
    state_dir = _ensure_state_dir(raw_state_dir, cb_dir=cb_dir)
    state = _load_deployment_state(state_dir, cb_dir=cb_dir)
    if state["teardown_complete"]:
        raise GcipCliError(
            f"Refusing {command}: deployment in --state-dir has already been torn down"
        )
    return state_dir, state


def _apply_gcip_policy_update(
    state_dir: Path,
    candidate_state: Mapping[str, Any],
    *,
    cb_dir: Path,
    deploy_env: Mapping[str, str],
    rest_client: GcpRestClient | None,
    route_all_traffic: bool,
    clear_revision_tags: bool,
    confirm_action_desc: str,
    assume_yes: bool,
    stdin_stream: TextIO | None,
    stdout_stream: TextIO | None,
    mutate_accounts: Callable[[GcpRestClient], _T],
) -> _T:
    """Preflight, confirm, run account mutations, roll out Cloud Run, and persist ``candidate_state``."""
    candidate_plan = _build_plan_from_state(
        candidate_state,
        cb_dir=cb_dir,
        env=deploy_env,
        route_all_traffic=route_all_traffic,
        clear_revision_tags=clear_revision_tags,
    )
    preflight = dcr.run_cloud_run_preflight(
        candidate_plan, env=deploy_env, check_existing_traffic=True
    )
    if preflight.project_number != candidate_state["project_number"]:
        raise GcipCliError("Live project number does not match recorded deployment state")
    client = (
        rest_client
        if rest_client is not None
        else GcpRestClient(quota_project=str(candidate_state["project"]))
    )
    _verify_live_iap_matches_state(client, candidate_state)

    require_confirmation(
        confirm_action_desc,
        assume_yes=assume_yes,
        stdin_stream=stdin_stream,
    )
    account_result = mutate_accounts(client)
    dcr.execute_cloud_run_deploy(
        candidate_plan,
        preflight=preflight,
        env=deploy_env,
        stdout_stream=stdout_stream,
        rest_client=client,
    )
    write_private_json(
        state_dir / _DEPLOYMENT_STATE_FILENAME,
        candidate_state,
        build_context_root=cb_dir,
        label=_DEPLOYMENT_STATE_FILENAME,
    )
    return account_result


def _check_provider_email_alignment(
    *,
    providers: Sequence[str],
    password_emails_file: str | None,
    google_emails_file: str | None,
    oauth_client_id: str | None = None,
    oauth_secret_name: str | None = None,
    oauth_secret_stdin: bool = False,
) -> None:
    if "password" not in providers and password_emails_file is not None:
        raise GcipCliError("Refusing --password-emails-file when 'password' provider is disabled")
    if "google.com" not in providers:
        if google_emails_file is not None:
            raise GcipCliError("Refusing --google-emails-file when 'google.com' provider is disabled")
        if oauth_client_id is not None or oauth_secret_name is not None or oauth_secret_stdin:
            raise GcipCliError("Refusing OAuth flags (--oauth-*) when 'google.com' provider is disabled")


def _verify_live_iap_matches_state(client: GcpRestClient, state: Mapping[str, Any]) -> None:
    """Verify live Cloud Run IAP ``gcipSettings`` targets this state directory's tenant and login site."""
    live_iap = gcip_mgr.get_iap_settings(
        client,
        project=str(state["project"]),
        project_number=str(state["project_number"]),
        region=str(state["region"]),
        service=str(state["service"]),
    )
    raw_access = live_iap.get("accessSettings")
    live_access: Mapping[str, Any] = raw_access if isinstance(raw_access, Mapping) else {}
    raw_gcip = live_access.get("gcipSettings")
    live_gcip: Mapping[str, Any] = raw_gcip if isinstance(raw_gcip, Mapping) else {}
    expected_login_uri = f"https://{state['site']}.web.app/?apiKey={state['web_api_key']}"
    if (
        live_gcip.get("tenantIds") != [state["tenant_id"]]
        or live_gcip.get("loginPageUri") != expected_login_uri
    ):
        raise GcipCliError(
            f"Live IAP gcipSettings on '{state['service']}' does not match this state directory's "
            f"tenant '{state['tenant_id']}' and sign-in site '{state['site']}'; refusing operation "
            "on a mismatched or stale target"
        )


def _hosting_release_blocker(
    client: GcpRestClient,
    state: Mapping[str, Any],
    *,
    confirm_oauth_redirect_removed: bool,
) -> tuple[str, str] | None:
    """Return ``(status_code, error_message)`` if Hosting site cannot be safely deleted, else ``None``."""
    if state["site_ownership"] != "created":
        return (
            "retained_reused_site",
            f"Refusing to delete adopted/reused Hosting site '{state['site']}' "
            "(only script-created Hosting sites are deleted by release-hosting)",
        )
    live_domains = {d.lower() for d in gcip_mgr.list_authorized_domains(client, project=state["project"])}
    still_authorized = [alias for alias in _site_host_aliases(state["site"]) if alias in live_domains]
    if still_authorized:
        return (
            "retained_domains_still_authorized",
            f"Refusing to release Hosting site '{state['site']}': Firebase host alias(es) "
            f"{', '.join(still_authorized)} are still present in Identity Platform authorizedDomains",
        )
    if "google.com" in state["providers"] and not confirm_oauth_redirect_removed:
        return (
            "retained_pending_oauth_redirect_removal",
            f"Refusing to release Hosting site '{state['site']}': remove "
            f"'https://{state['site']}.web.app/__/auth/handler' from your OAuth 2.0 Web client "
            "and re-run with --confirm-oauth-redirect-removed",
        )
    return None


def _delete_hosting_site(state: Mapping[str, Any], *, env: Mapping[str, str]) -> None:
    npx_cmd = _resolve_node_tool("npx", env=env)
    _run_firebase_tools(
        npx_cmd=npx_cmd,
        firebase_args=["hosting:sites:delete", state["site"], "--project", state["project"], "--force"],
        env=env,
        stdout_to_stderr=True,
    )


def cmd_deploy(
    args: argparse.Namespace,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> dict[str, Any]:
    """Validate everything upfront against an empty state dir, then deploy Hosting, tenant, auth_ui, and Cloud Run."""
    cb_dir = cloudbank_dir.resolve()
    deploy_env = _clean_deploy_env(env)
    raw_env = os.environ if env is None else env
    state_dir = _ensure_state_dir(args.state_dir, cb_dir=cb_dir)
    _require_empty_state_dir(state_dir)

    providers = parse_provider_csv(args.providers)
    _check_provider_email_alignment(
        providers=providers,
        password_emails_file=args.password_emails_file,
        google_emails_file=args.google_emails_file,
        oauth_client_id=args.oauth_client_id,
        oauth_secret_name=args.oauth_secret_name,
        oauth_secret_stdin=bool(args.oauth_secret_stdin),
    )

    has_google = "google.com" in providers
    oauth_secret_stdin_val: str | None = None
    if has_google:
        if not args.oauth_client_id:
            raise GcipCliError("--oauth-client-id is required when 'google.com' is enabled")
        validate_oauth_client_id(args.oauth_client_id)
        if bool(args.oauth_secret_name) == bool(args.oauth_secret_stdin):
            raise GcipCliError(
                "Specify exactly one of --oauth-secret-name or --oauth-secret-stdin when 'google.com' is enabled"
            )
        if not args.oauth_secret_name:
            if not args.yes:
                raise GcipCliError("--yes is required when reading the OAuth client secret from stdin")
            oauth_secret_stdin_val = (stdin_stream if stdin_stream is not None else sys.stdin).read().strip()
            if not oauth_secret_stdin_val:
                raise GcipCliError("Empty OAuth client secret received on stdin")

    validate_distinct_secret_names(
        [
            ("--oauth-secret-name", args.oauth_secret_name or ""),
            ("--maps-static-api-key-secret", args.maps_static_api_key_secret or ""),
            ("--maps-static-signing-secret", args.maps_static_signing_secret or ""),
        ]
    )
    web_api_key = validate_firebase_web_api_key(
        args.web_api_key if args.web_api_key is not None else raw_env.get("VITE_AUTH_API_KEY", ""),
        label="--web-api-key",
    )

    pw_emails = (
        read_emails(email_file=args.password_emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--password-emails-file")
        if args.password_emails_file is not None
        else []
    )
    google_emails = (
        read_emails(email_file=args.google_emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--google-emails-file")
        if args.google_emails_file is not None
        else []
    )
    if set(pw_emails) & set(google_emails):
        raise GcipCliError(
            "Refusing overlapping Email/Password and Google Sign-In addresses "
            "(use distinct addresses per provider when allowDuplicateEmails=false)"
        )
    allowed_domains = parse_domain_csv(args.iap_allowed_domains, "--iap-allowed-domains") if args.iap_allowed_domains is not None else []
    denied_emails = (
        read_emails(email_file=args.iap_denied_emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--iap-denied-emails-file")
        if args.iap_denied_emails_file is not None
        else []
    )
    merged_emails = sorted(set(pw_emails) | set(google_emails))
    if not merged_emails and not allowed_domains:
        raise GcipCliError(
            "Provide at least one reviewer via --password-emails-file, --google-emails-file, or --iap-allowed-domains"
        )

    requested_tid = validate_tenant_id(args.tenant_id) if args.tenant_id is not None else None
    prelim_site = args.site.strip().lower()
    if not _HOSTING_SITE_RE.fullmatch(prelim_site):
        raise GcipCliError(f"Invalid --site '{args.site}': expected 4-63 lowercase letters, digits, or hyphens")

    preflight_plan = dcr.build_cloud_run_deploy_plan(
        cloudbank_dir=cb_dir,
        env=deploy_env,
        config_path=args.config,
        project=args.project,
        location=args.location,
        app_id=args.app_id,
        region=args.region,
        service=args.service,
        service_account=args.service_account,
        cxas_role=args.cxas_role,
        extra_hosts=args.extra_hosts,
        maps_static_api_key_secret=args.maps_static_api_key_secret,
        maps_static_signing_secret=args.maps_static_signing_secret,
        iap_auth_mode="gcip",
        gcip_project_id=args.project,
        gcip_tenant_id=requested_tid,
        gcip_login_page_uri=f"https://{prelim_site}.web.app/?apiKey={web_api_key}",
        in_memory_gcip_policy={
            "allowed_emails": merged_emails,
            "denied_emails": denied_emails,
            "allowed_domains": allowed_domains,
            "allowed_providers": providers,
        },
        require_gcip_tenant=False,
        route_all_traffic=bool(args.route_all_traffic),
        clear_revision_tags=bool(args.clear_revision_tags),
        assume_yes=True,
    )
    site = _validate_hosting_site(args.site, preflight_plan.project)
    for label, val in (
        ("--project", preflight_plan.project),
        ("--site", site),
        ("auth_domain", f"{site}.web.app"),
        ("--tenant-id", requested_tid or ""),
    ):
        if val:
            reject_synthetic_ci_identifier(val, label=label)
    _require_auth_ui_installed(cb_dir)
    npm_cmd = _resolve_node_tool("npm", env=deploy_env)
    npx_cmd = _resolve_node_tool("npx", env=deploy_env)

    preflight = dcr.run_cloud_run_preflight(
        preflight_plan, env=deploy_env, capture_iap_iam_policy=True, check_existing_traffic=True
    )
    reject_synthetic_ci_identifier(preflight.deterministic_host, label="Cloud Run host")
    # Reuse one temporary npm cache across all firebase-tools calls in this deploy and delete it on exit.
    with tempfile.TemporaryDirectory(prefix="cloudbank-npx-cache-") as npx_cache:
        if args.adopt_existing_site:
            _verify_adopted_hosting_site(
                npx_cmd=npx_cmd,
                site=site,
                project=preflight_plan.project,
                project_number=preflight.project_number,
                env=deploy_env,
                cache_dir=npx_cache,
            )

        require_confirmation(
            f"deploying Cloudbank GCIP Direct IAP to {preflight_plan.project}/{preflight_plan.service} "
            f"(https://{preflight.deterministic_host}/, sign-in https://{site}.web.app/)",
            assume_yes=bool(args.yes),
            stdin_stream=stdin_stream,
        )

        service_ownership = "preexisting" if preflight.service_exists else "created"
        if preflight.service_exists and preflight.preexisting_iap_iam_policy is not None:
            write_private_json(
                state_dir / _IAP_IAM_BACKUP_FILENAME,
                preflight.preexisting_iap_iam_policy,
                build_context_root=cb_dir,
                label=_IAP_IAM_BACKUP_FILENAME,
            )

        if not args.skip_api_enable:
            run_subprocess(
                ["gcloud", "services", "enable", *_REQUIRED_GCIP_APIS, f"--project={preflight_plan.project}", "--quiet"],
                base_env=deploy_env,
                stdout_to_stderr=True,
            )

        site_ownership = "reused" if args.adopt_existing_site else "created"
        if not args.adopt_existing_site:
            _run_firebase_tools(
                npx_cmd=npx_cmd,
                firebase_args=["hosting:sites:create", site, "--project", preflight_plan.project],
                env=deploy_env,
                cache_dir=npx_cache,
                stdout_to_stderr=True,
            )

        client = rest_client if rest_client is not None else GcpRestClient(quota_project=preflight_plan.project)
        tenant_res = gcip_mgr.ensure_tenant(
            client,
            project=preflight_plan.project,
            display_name=args.tenant_display_name,
            authorized_domains=(f"{site}.web.app", preflight.deterministic_host, "iap.googleapis.com"),
            backup_file=state_dir / _CONFIG_BACKUP_FILENAME,
            manifest_file=state_dir / _MANIFEST_FILENAME,
            tenant_id=requested_tid,
        )
        tenant_id = validate_tenant_id(str(tenant_res["tenant_id"]))
        reject_synthetic_ci_identifier(tenant_id, label="tenant_id")

        if has_google:
            gcip_mgr.configure_google_idp(
                client,
                project=preflight_plan.project,
                tenant_id=tenant_id,
                client_id=args.oauth_client_id,
                auth_domain=f"{site}.web.app",
                client_secret_name=args.oauth_secret_name,
                client_secret_value=oauth_secret_stdin_val,
            )
            if not args.yes:
                require_confirmation(
                    f"confirming 'https://{site}.web.app/__/auth/handler' is added to your OAuth 2.0 Web client",
                    assume_yes=False,
                    stdin_stream=stdin_stream,
                )

        if pw_emails:
            gcip_mgr.provision_password_accounts(client, project=preflight_plan.project, tenant_id=tenant_id, emails=pw_emails)
        if google_emails:
            gcip_mgr.provision_google_accounts(
                client,
                project=preflight_plan.project,
                tenant_id=tenant_id,
                emails=google_emails,
                allow_existing_google_placeholder=True,
            )

        auth_ui_dir = cb_dir / "auth_ui"
        auth_env = {
            "VITE_AUTH_API_KEY": web_api_key,
            "VITE_AUTH_DOMAIN": f"{site}.web.app",
            "VITE_AUTH_PROJECT_ID": preflight_plan.project,
            "VITE_AUTH_TENANT_ID": tenant_id,
            "VITE_AUTH_APP_URL": f"https://{preflight.deterministic_host}/",
            "VITE_AUTH_ALLOWED_PROVIDERS": ",".join(providers),
            "FIREBASE_HOSTING_SITE": site,
        }
        run_subprocess([*npm_cmd, "run", "build"], cwd=auth_ui_dir, base_env=deploy_env, env_overrides=auth_env, stdout_to_stderr=True)
        run_subprocess([*npm_cmd, "run", "render:hosting-config"], cwd=auth_ui_dir, base_env=deploy_env, env_overrides=auth_env, stdout_to_stderr=True)
        _run_firebase_tools(
            npx_cmd=npx_cmd,
            firebase_args=["deploy", "--only", f"hosting:{site}", "--project", preflight_plan.project],
            cwd=auth_ui_dir,
            env=deploy_env,
            cache_dir=npx_cache,
            stdout_to_stderr=True,
        )

    final_plan = preflight_plan.with_gcip_tenant(tenant_id)
    dcr.execute_cloud_run_deploy(
        final_plan, preflight=preflight, env=deploy_env, stdout_stream=stdout_stream, rest_client=client
    )

    state: dict[str, Any] = {
        "schema_version": 1,
        "project": final_plan.project,
        "project_number": preflight.project_number,
        "location": final_plan.location,
        "app_id": final_plan.app_id,
        "region": final_plan.region,
        "service": final_plan.service,
        "service_account": final_plan.service_account,
        "service_ownership": service_ownership,
        "site": site,
        "site_ownership": site_ownership,
        "tenant_id": tenant_id,
        "providers": providers,
        "web_api_key": web_api_key,
        "allowed_emails": merged_emails,
        "allowed_domains": allowed_domains,
        "denied_emails": denied_emails,
        "maps_static_api_key_secret": final_plan.maps_static_api_key_secret,
        "maps_static_signing_secret": final_plan.maps_static_signing_secret,
        "cxas_role": final_plan.cxas_role,
        "extra_hosts": ",".join(final_plan.extra_hosts),
        "teardown_complete": False,
        "hosting_site_deleted": False,
    }
    write_private_json(state_dir / _DEPLOYMENT_STATE_FILENAME, state, build_context_root=cb_dir, label=_DEPLOYMENT_STATE_FILENAME)
    return {
        "command": "deploy",
        "project": final_plan.project,
        "service": final_plan.service,
        "tenant_id": tenant_id,
        "site": site,
        "cloud_run_url": f"https://{preflight.deterministic_host}",
        "login_page_url": f"https://{site}.web.app/",
    }


def cmd_add_users(
    args: argparse.Namespace,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> dict[str, Any]:
    """Provision newly added reviewers and roll out Cloud Run without losing denies or traffic consent."""
    cb_dir = cloudbank_dir.resolve()
    deploy_env = _clean_deploy_env(env)
    state_dir, state = _load_active_deployment_state(args.state_dir, cb_dir=cb_dir, command="add-users")
    if args.password_emails_file is None and args.google_emails_file is None:
        raise GcipCliError("Specify at least one of --password-emails-file or --google-emails-file")

    _check_provider_email_alignment(
        providers=state["providers"],
        password_emails_file=args.password_emails_file,
        google_emails_file=args.google_emails_file,
    )
    new_pw = (
        read_emails(email_file=args.password_emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--password-emails-file")
        if args.password_emails_file is not None
        else []
    )
    new_google = (
        read_emails(email_file=args.google_emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--google-emails-file")
        if args.google_emails_file is not None
        else []
    )
    if set(new_pw) & set(new_google):
        raise GcipCliError("Refusing overlapping Email/Password and Google Sign-In addresses")
    if (set(new_pw) | set(new_google)) & set(state["denied_emails"]):
        raise GcipCliError(
            "Refusing add-users: one or more submitted email(s) are currently in recorded denied_emails; "
            "explicitly update the deployment policy rather than silently overriding a revocation"
        )

    candidate_allowed = sorted(set(state["allowed_emails"]) | set(new_pw) | set(new_google))
    candidate_state = {**state, "allowed_emails": candidate_allowed}

    def _provision_added(client: GcpRestClient) -> None:
        if new_pw:
            gcip_mgr.provision_password_accounts(
                client, project=state["project"], tenant_id=state["tenant_id"], emails=new_pw
            )
        if new_google:
            gcip_mgr.provision_google_accounts(
                client,
                project=state["project"],
                tenant_id=state["tenant_id"],
                emails=new_google,
                allow_existing_google_placeholder=True,
            )

    _apply_gcip_policy_update(
        state_dir,
        candidate_state,
        cb_dir=cb_dir,
        deploy_env=deploy_env,
        rest_client=rest_client,
        route_all_traffic=bool(args.route_all_traffic),
        clear_revision_tags=bool(args.clear_revision_tags),
        confirm_action_desc=f"adding {len(new_pw) + len(new_google)} reviewer(s) and redeploying {state['project']}/{state['service']}",
        assume_yes=bool(args.yes),
        stdin_stream=stdin_stream,
        stdout_stream=stdout_stream,
        mutate_accounts=_provision_added,
    )
    return {
        "command": "add-users",
        "project": state["project"],
        "service": state["service"],
        "total_allowed_emails": len(candidate_allowed),
        "total_denied_emails": len(state["denied_emails"]),
    }


def cmd_revoke_users(
    args: argparse.Namespace,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> dict[str, Any]:
    """Revoke reviewer(s) in Cloud Run policy (blocking domain grants too) and persist after rollout."""
    cb_dir = cloudbank_dir.resolve()
    deploy_env = _clean_deploy_env(env)
    state_dir, state = _load_active_deployment_state(args.state_dir, cb_dir=cb_dir, command="revoke-users")

    revoked = read_emails(email_file=args.emails_file, email_stdin=False, allow_multiple=True, build_context_root=cb_dir, label="--emails-file")
    revoked_set = set(revoked)
    candidate_allowed = sorted(e for e in state["allowed_emails"] if e not in revoked_set)
    candidate_denied = sorted(set(state["denied_emails"]) | revoked_set)
    if not candidate_allowed and not state["allowed_domains"]:
        raise GcipCliError(
            "Revoking these address(es) would leave zero remaining positive allowlist grants; "
            "run 'deploy_gcip_iap.py teardown' instead to decommission the GCIP deployment"
        )

    candidate_state = {
        **state,
        "allowed_emails": candidate_allowed,
        "denied_emails": candidate_denied,
    }

    def _disable_revoked(client: GcpRestClient) -> int:
        if not args.disable_accounts:
            return 0
        return sum(
            1
            for email in revoked
            if gcip_mgr.disable_account_by_email(
                client, project=state["project"], tenant_id=state["tenant_id"], email=email
            ).get("disabled")
        )

    disabled_count = _apply_gcip_policy_update(
        state_dir,
        candidate_state,
        cb_dir=cb_dir,
        deploy_env=deploy_env,
        rest_client=rest_client,
        route_all_traffic=bool(args.route_all_traffic),
        clear_revision_tags=bool(args.clear_revision_tags),
        confirm_action_desc=f"revoking {len(revoked)} reviewer(s) and redeploying {state['project']}/{state['service']}",
        assume_yes=bool(args.yes),
        stdin_stream=stdin_stream,
        stdout_stream=stdout_stream,
        mutate_accounts=_disable_revoked,
    )
    return {
        "command": "revoke-users",
        "project": state["project"],
        "service": state["service"],
        "revoked_count": len(revoked),
        "disabled_accounts": disabled_count,
        "total_allowed_emails": len(candidate_allowed),
        "total_denied_emails": len(candidate_denied),
    }


def cmd_teardown(
    args: argparse.Namespace,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> dict[str, Any]:
    """Verify targets/backups, clear IAP, delete/restore Cloud Run, and remove owned GCIP resources."""
    cb_dir = cloudbank_dir.resolve()
    deploy_env = _clean_deploy_env(env)
    state_dir = _ensure_state_dir(args.state_dir, cb_dir=cb_dir)
    state = _load_deployment_state(state_dir, cb_dir=cb_dir)

    if state["teardown_complete"]:
        return {
            "command": "teardown",
            "status": "already_torn_down",
            "project": state["project"],
            "service": state["service"],
            "service_deleted": False,
            "tenant_deleted": False,
            "domains_removed": False,
            "hosting_site_deleted": state["hosting_site_deleted"],
            "hosting_site_pending_release": state["site_ownership"] == "created" and not state["hosting_site_deleted"],
        }

    if bool(args.delete_service) == (args.restore_iam_member is not None):
        raise GcipCliError("Specify exactly one of --delete-service or --restore-iam-member")

    project, project_number = state["project"], state["project_number"]
    region, service, tenant_id = state["region"], state["service"], state["tenant_id"]

    if args.delete_service and state["service_ownership"] != "created":
        raise GcipCliError(
            f"Refusing --delete-service on preexisting Cloud Run service '{service}'; "
            "use --restore-iam-member to roll back a preexisting service to Cloud IAM mode"
        )

    manifest_path = state_dir / _MANIFEST_FILENAME
    manifest = gcip_mgr.load_validated_manifest(manifest_path, project, require_existing=True)
    if manifest.get("tenant_id") != tenant_id or manifest.get("tenant_ownership") not in ("created", "reused"):
        raise GcipCliError(
            f"Manifest '{manifest_path}' tenant_id/ownership does not match deployment state "
            f"('{tenant_id}'); refusing teardown to protect unrelated tenants and domains"
        )

    live_project_number = resolve_project_number_gcloud(project, check_env_hint=False, env=deploy_env)
    if live_project_number != project_number:
        raise GcipCliError(
            f"Live project number '{live_project_number}' for '{project}' does not match "
            f"recorded state '{project_number}'; refusing teardown"
        )

    client = rest_client if rest_client is not None else GcpRestClient(quota_project=project)
    _verify_live_iap_matches_state(client, state)

    iam_backup_path: Path | None = None
    iam_backup_policy: dict[str, Any] | None = None
    iam_plan: dcr.CloudRunDeployPlan | None = None
    if args.restore_iam_member is not None:
        restore_member = dcr.validate_single_unconditional_iam_principal(args.restore_iam_member)
        iam_backup_path, iam_backup_policy = _load_and_verify_iam_backup(
            state_dir, restore_member=restore_member, cb_dir=cb_dir
        )
        iam_plan = _build_plan_from_state(
            state,
            cb_dir=cb_dir,
            env=deploy_env,
            iap_auth_mode="iam",
            restore_iam_member=restore_member,
            route_all_traffic=bool(args.route_all_traffic),
            clear_revision_tags=bool(args.clear_revision_tags),
        )
        dcr.run_cloud_run_preflight(iam_plan, env=deploy_env, check_existing_traffic=True, check_iam_gcip_clear=False)

    require_confirmation(
        f"tearing down GCIP Direct IAP deployment for {project}/{service}",
        assume_yes=bool(args.yes),
        stdin_stream=stdin_stream,
    )

    gcip_mgr.clear_iap_gcip(
        client, project=project, project_number=project_number, region=region, service=service, assume_yes=True
    )

    if args.delete_service:
        run_subprocess(
            ["gcloud", "run", "services", "delete", service, f"--project={project}", f"--region={region}", "--quiet"],
            base_env=deploy_env,
            stdout_to_stderr=True,
        )
    else:
        if iam_backup_path is None or iam_backup_policy is None or iam_plan is None:
            raise GcipCliError("Internal error: IAM rollback plan and backup must be initialized before teardown")
        run_subprocess(
            [
                "gcloud", "iap", "web", "set-iam-policy", str(iam_backup_path),
                f"--project={project}", "--resource-type=cloud-run", f"--region={region}", f"--service={service}", "--quiet",
            ],
            base_env=deploy_env,
            capture=True,
        )
        dcr.execute_cloud_run_deploy(iam_plan, env=deploy_env, stdout_stream=stdout_stream, rest_client=client)
        post_iam_proc = run_subprocess(
            [
                "gcloud", "iap", "web", "get-iam-policy",
                f"--project={project}", "--resource-type=cloud-run", f"--region={region}", f"--service={service}",
                "--format=json", "--quiet",
            ],
            base_env=deploy_env,
            capture=True,
        )
        try:
            live_iam_policy = json.loads(post_iam_proc.stdout)
        except ValueError:
            raise GcipCliError("Post-rollback IAP IAM policy verification returned malformed JSON") from None
        if not isinstance(live_iam_policy, dict) or (
            _normalized_iam_bindings(live_iam_policy) != _normalized_iam_bindings(iam_backup_policy)
        ):
            raise GcipCliError(
                f"Post-rollback IAP IAM policy bindings drifted from reviewed baseline in '{iam_backup_path}'; "
                "aborting before deleting tenant users or tenant"
            )

    tenant_deleted = False
    if manifest["tenant_ownership"] == "created":
        for user in gcip_mgr.list_users(client, project=project, tenant_id=tenant_id):
            uid = str(user.get("uid") or "")
            if uid:
                gcip_mgr.delete_user(client, project=project, tenant_id=tenant_id, uid=uid, assume_yes=True)
        gcip_mgr.delete_tenant(client, project=project, tenant_id=tenant_id, manifest_file=manifest_path, assume_yes=True)
        tenant_deleted = True

    gcip_mgr.remove_authorized_domains(client, project=project, manifest_file=manifest_path, assume_yes=True)

    # Record core teardown completion BEFORE attempting optional Hosting release so a transient Hosting
    # failure never strands cleanup; operators can safely retry via 'release-hosting'.
    completed_state = {**state, "teardown_complete": True, "hosting_site_deleted": False}
    write_private_json(state_dir / _DEPLOYMENT_STATE_FILENAME, completed_state, build_context_root=cb_dir, label=_DEPLOYMENT_STATE_FILENAME)

    blocker = _hosting_release_blocker(
        client, completed_state, confirm_oauth_redirect_removed=bool(args.confirm_oauth_redirect_removed)
    )
    if blocker is None:
        _delete_hosting_site(completed_state, env=deploy_env)
        hosting_deleted, hosting_status = True, "deleted"
        write_private_json(
            state_dir / _DEPLOYMENT_STATE_FILENAME,
            {**completed_state, "hosting_site_deleted": True},
            build_context_root=cb_dir,
            label=_DEPLOYMENT_STATE_FILENAME,
        )
    else:
        hosting_deleted, hosting_status = False, blocker[0]

    return {
        "command": "teardown",
        "status": "completed",
        "project": project,
        "service": service,
        "service_deleted": bool(args.delete_service),
        "tenant_deleted": tenant_deleted,
        "domains_removed": True,
        "hosting_site_deleted": hosting_deleted,
        "hosting_status": hosting_status,
    }


def cmd_release_hosting(
    args: argparse.Namespace,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> dict[str, Any]:
    """Hosting-only final release after teardown (never touches Cloud Run, IAP, or tenants)."""
    cb_dir = cloudbank_dir.resolve()
    deploy_env = _clean_deploy_env(env)
    state_dir = _ensure_state_dir(args.state_dir, cb_dir=cb_dir)
    state = _load_deployment_state(state_dir, cb_dir=cb_dir)

    if not state["teardown_complete"]:
        raise GcipCliError("Refusing release-hosting before 'teardown' completes; run 'deploy_gcip_iap.py teardown' first")
    if state["hosting_site_deleted"]:
        return {
            "command": "release-hosting",
            "status": "already_deleted",
            "project": state["project"],
            "site": state["site"],
            "hosting_site_deleted": True,
        }

    client = rest_client if rest_client is not None else GcpRestClient(quota_project=state["project"])
    blocker = _hosting_release_blocker(
        client, state, confirm_oauth_redirect_removed=bool(args.confirm_oauth_redirect_removed)
    )
    if blocker is not None:
        raise GcipCliError(blocker[1])

    require_confirmation(
        f"permanently releasing Firebase Hosting site '{state['site']}' in project '{state['project']}'",
        assume_yes=bool(args.yes),
        stdin_stream=stdin_stream,
    )
    _delete_hosting_site(state, env=deploy_env)
    write_private_json(
        state_dir / _DEPLOYMENT_STATE_FILENAME,
        {**state, "hosting_site_deleted": True},
        build_context_root=cb_dir,
        label=_DEPLOYMENT_STATE_FILENAME,
    )
    return {
        "command": "release-hosting",
        "status": "deleted",
        "project": state["project"],
        "site": state["site"],
        "hosting_site_deleted": True,
    }


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for the sequential GCIP Direct IAP driver."""
    parser = argparse.ArgumentParser(
        prog="deploy_gcip_iap.py",
        description="Sequential CLI driver for Cloudbank Identity Platform (GCIP) Direct IAP.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_dep = sub.add_parser("deploy", help="Deploy Hosting site, tenant, auth_ui, and Cloud Run in gcip mode.")
    p_dep.add_argument("--state-dir", required=True, help="Empty owner-only (0700) state dir outside cloudbank/.")
    p_dep.add_argument("--config", default=None, help="Optional path to gecx-config.json.")
    p_dep.add_argument("--project", default=None, help="GCP project ID.")
    p_dep.add_argument("--location", default=None, help="CXAS app location.")
    p_dep.add_argument("--app-id", default=None, help="Deployed CXAS app ID.")
    p_dep.add_argument("--region", default="europe-west1", help="Cloud Run & Artifact Registry region.")
    p_dep.add_argument("--service", default="cloudbank", help="Cloud Run service name.")
    p_dep.add_argument("--service-account", required=True, help="Dedicated least-privilege Cloud Run runtime SA email.")
    p_dep.add_argument("--site", required=True, help="Isolated secondary Firebase Hosting site ID.")
    p_dep.add_argument("--adopt-existing-site", action="store_true", help="Adopt an existing secondary Hosting site.")
    p_dep.add_argument("--providers", default="password,google.com", help="CSV GCIP providers.")
    p_dep.add_argument("--tenant-display-name", default="cloudbank-external-reviewers", help="Tenant display name.")
    p_dep.add_argument("--tenant-id", default=None, help="Optional existing tenant ID to adopt.")
    p_dep.add_argument("--oauth-client-id", default=None, help="OAuth 2.0 Web client ID (when google.com enabled).")
    p_dep.add_argument("--oauth-secret-name", default=None, help="Secret Manager secret holding OAuth client secret.")
    p_dep.add_argument("--oauth-secret-stdin", action="store_true", help="Read OAuth client secret from stdin.")
    p_dep.add_argument("--password-emails-file", default=None, help="0600 Email/Password reviewers file outside cloudbank/.")
    p_dep.add_argument("--google-emails-file", default=None, help="0600 Google Sign-In reviewers file outside cloudbank/.")
    p_dep.add_argument("--iap-allowed-domains", default=None, help="Optional CSV allowed email domains.")
    p_dep.add_argument("--iap-denied-emails-file", default=None, help="Optional 0600 denied emails file outside cloudbank/.")
    p_dep.add_argument("--web-api-key", default=None, help="Firebase public Web API key (or VITE_AUTH_API_KEY).")
    p_dep.add_argument("--maps-static-api-key-secret", default=None, help="Optional Maps Static API key secret.")
    p_dep.add_argument("--maps-static-signing-secret", default=None, help="Optional Maps Static signing secret.")
    p_dep.add_argument("--cxas-role", default=None, help="Optional CXAS IAM role to bind.")
    p_dep.add_argument("--extra-hosts", default=None, help="Optional CSV custom hostnames.")
    p_dep.add_argument("--route-all-traffic", action="store_true", help="Shift 100%% traffic to new revision.")
    p_dep.add_argument("--clear-revision-tags", action="store_true", help="Clear stale revision tags.")
    p_dep.add_argument("--skip-api-enable", action="store_true", help="Skip gcloud services enable step.")
    p_dep.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")

    p_add = sub.add_parser("add-users", help="Provision additional reviewers and redeploy Cloud Run.")
    p_add.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from deploy.")
    p_add.add_argument("--password-emails-file", default=None, help="0600 Email/Password reviewers file.")
    p_add.add_argument("--google-emails-file", default=None, help="0600 Google Sign-In reviewers file.")
    p_add.add_argument("--route-all-traffic", action="store_true", help="Authorize shifting 100%% traffic over pinned splits.")
    p_add.add_argument("--clear-revision-tags", action="store_true", help="Authorize clearing stale revision tags.")
    p_add.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")

    p_rev = sub.add_parser("revoke-users", help="Revoke reviewer(s) cleanly and persist denies across future updates.")
    p_rev.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from deploy.")
    p_rev.add_argument("--emails-file", required=True, help="0600 file of reviewer email(s) to revoke.")
    p_rev.add_argument("--disable-accounts", action="store_true", help="Also disable matching Identity Platform tenant account(s).")
    p_rev.add_argument("--route-all-traffic", action="store_true", help="Authorize shifting 100%% traffic over pinned splits.")
    p_rev.add_argument("--clear-revision-tags", action="store_true", help="Authorize clearing stale revision tags.")
    p_rev.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")

    p_td = sub.add_parser("teardown", help="Roll back or delete Cloud Run and clean up owned GCIP resources.")
    p_td.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from deploy.")
    p_td.add_argument("--delete-service", action="store_true", help="Delete a script-created Cloud Run service after clearing IAP.")
    p_td.add_argument("--restore-iam-member", default=None, help="Roll back a preexisting service using an unconditional principal from iap-iam-backup.gcip-state.json.")
    p_td.add_argument("--route-all-traffic", action="store_true", help="Authorize shifting 100%% traffic during IAM rollback.")
    p_td.add_argument("--clear-revision-tags", action="store_true", help="Authorize clearing stale revision tags during IAM rollback.")
    p_td.add_argument("--confirm-oauth-redirect-removed", action="store_true", help="Confirm Hosting redirect URI was removed from your OAuth Web client.")
    p_td.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")

    p_rel = sub.add_parser("release-hosting", help="Delete a retained script-created Hosting site after teardown.")
    p_rel.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from deploy/teardown.")
    p_rel.add_argument("--confirm-oauth-redirect-removed", action="store_true", help="Confirm Hosting redirect URI was removed from your OAuth Web client.")
    p_rel.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")
    return parser


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    cloudbank_dir: Path = CLOUDBANK_DIR,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    deploy_log_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
) -> int:
    """Parse arguments, execute the selected subcommand, and emit redacted JSON summary."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    reject_forbidden_argv_flags(
        raw_args,
        _FORBIDDEN_CLI_FLAGS,
        "pass emails via 0600 files outside cloudbank/ and OAuth secrets via --oauth-secret-name or --oauth-secret-stdin",
    )
    args = build_parser().parse_args(raw_args)
    log_out = deploy_log_stream if deploy_log_stream is not None else sys.stderr
    common_kw: dict[str, Any] = {
        "cloudbank_dir": cloudbank_dir,
        "env": env,
        "stdin_stream": stdin_stream,
        "rest_client": rest_client,
    }
    if args.command == "deploy":
        result = cmd_deploy(args, stdout_stream=log_out, **common_kw)
    elif args.command == "add-users":
        result = cmd_add_users(args, stdout_stream=log_out, **common_kw)
    elif args.command == "revoke-users":
        result = cmd_revoke_users(args, stdout_stream=log_out, **common_kw)
    elif args.command == "teardown":
        result = cmd_teardown(args, stdout_stream=log_out, **common_kw)
    elif args.command == "release-hosting":
        result = cmd_release_hosting(args, **common_kw)
    else:
        raise GcipCliError(f"Unsupported command: {args.command}")

    (stdout_stream if stdout_stream is not None else sys.stdout).write(
        json.dumps(result, indent=2, sort_keys=True) + "\n"
    )
    return 0


def main() -> None:
    """CLI entrypoint printing redacted diagnostics on failure."""
    try:
        raise SystemExit(run_cli())
    except GcipCliError as exc:
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
