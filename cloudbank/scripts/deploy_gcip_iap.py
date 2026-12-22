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

"""End-to-end resumable orchestrator for Cloudbank Identity Platform (GCIP) Direct IAP.

Thin CLI orchestrator backed by ``gcip_deploy_state.py``, ``manage_gcip_users.py``,
and ``deploy_cloud_run.sh`` across three subcommands:

- ``deploy``: Validates all inputs, executables, and ``cloudbank/auth_ui``
  dependencies before cloud writes; checks effective org ingress and live Cloud
  Run IAM invoker policies; captures target-bound ``0600`` backups only after
  explicit confirmation; reserves (or explicitly adopts) an isolated Firebase
  Hosting site; hardens an Identity Platform tenant; configures optional Google
  Sign-In; provisions pending accounts incrementally; stages candidate allow/deny
  files and promotes them atomically with committed policy only after Cloud Run
  cutover succeeds (binding the live service UID).
- ``add-users``: Provisions only newly added Email/Password or Google Sign-In
  accounts (never re-submitting already-provisioned Google accounts), stages
  updated allowlists against the committed policy and deny snapshot, redeploys
  Cloud Run, and commits the updated grants only on success.
- ``teardown``: Persists rollback mode and resumable teardown stages (including
  an explicit ``awaiting_iam_verification`` pause before destructive cleanup),
  verifies service UID / IAM baseline / manifest ownership before any writes,
  checks live ``authorizedDomains`` absence and historical Google redirect
  clearance before releasing script-created Hosting sites, and treats completed
  teardown as a terminal no-op.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gcip_common import (  # noqa: E402
    GcipCliError,
    is_valid_email,
    parse_provider_csv,
    read_emails,
    redact_sensitive,
    validate_login_page_uri,
    validate_project_number,
    validate_tenant_id,
    write_private_json,
    write_private_text,
)
from gcip_deploy_state import (  # noqa: E402
    CLOUDBANK_DIR,
    SCRIPT_DIR,
    STATE_SCHEMA_VERSION,
    advance_phase,
    assert_effective_ingress_allows_direct_iap,
    assert_no_public_run_invoker,
    assert_no_unbound_backups,
    assert_target_binding,
    build_deploy_cloud_run_args,
    ensure_state_dir,
    load_state_doc,
    normalize_private_path,
    read_project_manifest,
    reject_blank_explicit_arg,
    save_state_doc,
    stage_reached,
    state_dir_lock,
    validate_bound_backup_file,
    validate_iam_principal,
    validate_iap_iam_restore_baseline,
    validate_owned_tenant_manifest,
    validate_policy,
    validate_restored_iap_iam_policy,
    validate_target,
)

AUTH_UI_DIR = CLOUDBANK_DIR / "auth_ui"
MANAGE_GCIP_SCRIPT = SCRIPT_DIR / "manage_gcip_users.py"

_FORBIDDEN_PRIVATE_ARGV_FLAGS = frozenset(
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
_REQUIRED_GCIP_APIS = (
    "identitytoolkit.googleapis.com",
    "firebase.googleapis.com",
    "firebasehosting.googleapis.com",
)
_STRIPPED_DEPLOY_ENV_PREFIXES = ("IAP_", "GCIP_", "MAPS_STATIC_", "CLOUDBANK_", "PROXY_")
_STRIPPED_DEPLOY_ENV_KEYS = frozenset({"SA_EMAIL"})
_PRE_CUTOVER_NO_RUN_WRITE_PHASES = frozenset(
    {"init", "preflight_ok", "hosting_ready", "tenant_ready", "idp_ready", "users_ready"}
)


def _clean_deploy_env() -> dict[str, str]:
    """Strip ambient deploy/IAP/GCIP env vars so explicit CLI args remain authoritative."""
    cleaned = {
        k: v
        for k, v in os.environ.items()
        if k not in _STRIPPED_DEPLOY_ENV_KEYS and not k.startswith(_STRIPPED_DEPLOY_ENV_PREFIXES)
    }
    cleaned["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    return cleaned


def _reject_forbidden_argv_flags(argv: Sequence[str]) -> None:
    """Fail fast with a value-free error if private secrets or forbidden flags appear in argv."""
    for token in argv:
        flag = token.split("=", 1)[0]
        if flag in _FORBIDDEN_PRIVATE_ARGV_FLAGS:
            raise GcipCliError(
                f"Refusing forbidden CLI flag '{flag}': pass emails via 0600 files "
                "outside cloudbank/ and OAuth secrets via --oauth-secret-name, "
                "--oauth-secret-stdin, or interactive hidden prompt"
            )


def _resolve_node_tool(tool_name: str) -> list[str]:
    """Resolve ``npm`` or ``npx`` directly, falling back to ``corepack <tool>`` when needed."""
    if shutil.which(tool_name):
        return [tool_name]
    if shutil.which("corepack"):
        return ["corepack", tool_name]
    raise GcipCliError(
        f"Neither '{tool_name}' nor 'corepack' was found on PATH; install Node.js 22+"
    )


def _require_executables(*names: str) -> None:
    for name in names:
        if not shutil.which(name):
            raise GcipCliError(f"Required executable not found on PATH: '{name}'")


def _require_auth_ui_installed() -> None:
    """Verify ``cloudbank/auth_ui`` build binaries (``tsc`` and ``vite``) exist before cloud writes."""
    for bin_name in ("tsc", "vite"):
        bin_path = AUTH_UI_DIR / "node_modules" / ".bin" / bin_name
        if not (bin_path.is_file() and os.access(bin_path, os.X_OK)):
            raise GcipCliError(
                f"Missing executable '{bin_path}'; run 'cd cloudbank/auth_ui && npm ci' first"
            )


def _run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Path | None = None,
    env_overrides: Mapping[str, str] | None = None,
    base_env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
    capture: bool = False,
    sensitive_values: Sequence[str] = (),
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Execute a subprocess without a shell, enforcing non-interactive gcloud and redaction."""
    env = dict(base_env if base_env is not None else os.environ)
    env["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    if env_overrides:
        env.update(env_overrides)

    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            input=stdin_text,
            text=True,
            capture_output=capture,
            check=False,
        )
    except FileNotFoundError:
        raise GcipCliError(f"Required executable not found on PATH: '{cmd[0]}'") from None

    if check and proc.returncode != 0:
        detail_parts = []
        if capture:
            if proc.stderr and proc.stderr.strip():
                detail_parts.append(proc.stderr.strip())
            elif proc.stdout and proc.stdout.strip():
                detail_parts.append(proc.stdout.strip())
        detail = redact_sensitive(" | ".join(detail_parts), sensitive_values)
        rendered = redact_sensitive(" ".join(cmd[:4]), sensitive_values)
        suffix = f": {detail}" if detail else ""
        raise GcipCliError(
            f"Command '{rendered} ...' failed with exit code {proc.returncode}{suffix}"
        )
    return proc


def _run_manage_gcip(
    sub_args: Sequence[str],
    *,
    stdin_text: str | None = None,
    sensitive_values: Sequence[str] = (),
) -> dict[str, Any]:
    """Execute ``scripts/manage_gcip_users.py`` via locked ``uv`` and parse its JSON stdout."""
    cmd = ["uv", "run", "--locked", "python", str(MANAGE_GCIP_SCRIPT), *sub_args]
    proc = _run_cmd(
        cmd,
        cwd=CLOUDBANK_DIR,
        stdin_text=stdin_text,
        capture=True,
        sensitive_values=sensitive_values,
    )
    try:
        parsed = json.loads(proc.stdout)
    except ValueError:
        raise GcipCliError("manage_gcip_users.py returned non-JSON output") from None
    if not isinstance(parsed, dict):
        raise GcipCliError("manage_gcip_users.py returned a non-object JSON payload")
    return parsed


def _require_confirmation(
    action: str,
    *,
    assume_yes: bool,
    stdin_stream: TextIO | None = None,
) -> None:
    """Require explicit ``--yes`` or interactive TTY confirmation before cloud mutations."""
    if assume_yes:
        return
    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if not stream.isatty():
        raise GcipCliError(f"{action} requires --yes in non-interactive mode")
    print(f"Confirm {action}? [y/N]: ", end="", file=sys.stderr, flush=True)
    reply = stream.readline().strip().lower()
    if reply not in ("y", "yes"):
        raise GcipCliError(f"Aborted: {action}")


def _load_cxas_config(config_arg: str | None, *, invocation_cwd: Path) -> dict[str, str]:
    """Read project, location, and deployed_app_id from gecx-config.json (or example fallback)."""
    if config_arg:
        raw_cfg = Path(config_arg).expanduser()
        cfg_path = raw_cfg if raw_cfg.is_absolute() else (invocation_cwd / raw_cfg)
        if not cfg_path.is_file():
            raise GcipCliError(f"Config file not found: '{cfg_path}'")
    else:
        local_cfg = CLOUDBANK_DIR / "gecx-config.json"
        example_cfg = CLOUDBANK_DIR / "gecx-config.example.json"
        if local_cfg.is_file():
            cfg_path = local_cfg
        elif example_cfg.is_file():
            cfg_path = example_cfg
        else:
            return {}

    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except ValueError:
        raise GcipCliError(f"Invalid JSON in config file '{cfg_path}'") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Config file '{cfg_path}' must contain a JSON object")
    return {
        "project": str(data.get("gcp_project_id") or ""),
        "location": str(data.get("location") or ""),
        "app_id": str(data.get("deployed_app_id") or ""),
    }


def _read_required_email_set(path: Path, *, label: str) -> set[str]:
    """Read a required ``0600`` email file (fails closed if missing or unreadable)."""
    return set(
        read_emails(
            email_file=str(path),
            email_stdin=False,
            allow_multiple=True,
            build_context_root=CLOUDBANK_DIR,
            label=label,
        )
    )


def _prompt_new_emails(
    prompt_text: str,
    *,
    stdin_stream: TextIO | None = None,
) -> set[str]:
    """Prompt interactively for comma-separated email addresses in a TTY."""
    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if not stream.isatty():
        return set()
    print(f"\n{prompt_text} (comma-separated, blank to skip):", file=sys.stderr)
    print("> ", end="", file=sys.stderr, flush=True)
    raw = stream.readline().strip()
    if not raw:
        return set()
    entries = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if any(not is_valid_email(e) for e in entries):
        raise GcipCliError("Invalid email address entered interactively")
    return set(entries)


def _run_gcloud_json(cmd: Sequence[str], *, label: str) -> dict[str, Any]:
    proc = _run_cmd(cmd, capture=True)
    try:
        parsed = json.loads(proc.stdout)
    except ValueError:
        raise GcipCliError(f"gcloud command for {label} returned malformed JSON") from None
    if not isinstance(parsed, dict):
        raise GcipCliError(f"gcloud command for {label} returned a non-object JSON payload")
    return parsed


def _resolve_project_number(project: str) -> str:
    proc = _run_cmd(
        ["gcloud", "projects", "describe", project, "--format=value(projectNumber)", "--quiet"],
        capture=True,
    )
    return validate_project_number(proc.stdout.strip())


def _describe_cloud_run_service(
    *, project: str, region: str, service: str
) -> dict[str, Any] | None:
    """Describe live Cloud Run service JSON, returning ``None`` only on exact not-found."""
    desc = _run_cmd(
        [
            "gcloud",
            "run",
            "services",
            "describe",
            service,
            f"--project={project}",
            f"--region={region}",
            "--format=json",
            "--quiet",
        ],
        capture=True,
        check=False,
    )
    if desc.returncode != 0:
        err_lower = (desc.stderr or desc.stdout or "").lower()
        if f"cannot find service [{service.lower()}]" in err_lower:
            return None
        raise GcipCliError(
            f"Unable to inspect Cloud Run service '{service}': "
            f"{redact_sensitive((desc.stderr or desc.stdout).strip())}"
        )
    try:
        parsed = json.loads(desc.stdout)
    except ValueError:
        raise GcipCliError("Cloud Run service describe returned malformed JSON") from None
    if not isinstance(parsed, dict):
        raise GcipCliError("Cloud Run service describe returned non-object JSON")
    return parsed


def _extract_service_uid(svc_payload: Mapping[str, Any]) -> str:
    meta = svc_payload.get("metadata")
    return str(meta.get("uid") or "") if isinstance(meta, Mapping) else ""


def _assert_live_service_identity(
    *,
    project: str,
    region: str,
    service: str,
    ownership: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Verify live Cloud Run service presence and UID match recorded ownership before writes."""
    live_svc = _describe_cloud_run_service(project=project, region=region, service=service)
    rec_own = str(ownership.get("service_ownership") or "")
    rec_uid = str(ownership.get("service_uid") or "")

    if rec_own == "absent_initially":
        if live_svc is not None:
            raise GcipCliError(
                f"Cloud Run service '{service}' appeared unexpectedly before this orchestrator "
                "completed its first deployment; refusing to treat it as owned"
            )
        return None

    if live_svc is None:
        raise GcipCliError(
            f"Previously recorded Cloud Run service '{service}' no longer exists; "
            "inspect project state or use a fresh --state-dir"
        )
    live_uid = _extract_service_uid(live_svc)
    if not live_uid:
        raise GcipCliError(
            f"Cloud Run service '{service}' describe response missing metadata.uid; "
            "refusing to proceed with ambiguous service ownership"
        )
    if rec_uid and live_uid != rec_uid:
        raise GcipCliError(
            f"Cloud Run service '{service}' UID changed ('{rec_uid}' -> '{live_uid}'); "
            "refusing to deploy over a replaced service with the same state directory"
        )
    return live_svc


def _read_only_preflight(
    *,
    project: str,
    project_number: str,
    region: str,
    service: str,
    existing_doc: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run strictly read-only preflight checks without writing any disk or cloud state."""
    print(f"==> [1/7] Checking effective ingress policy and live Cloud Run state for '{project}/{service}'...")
    ingress_proc = _run_cmd(
        [
            "gcloud",
            "resource-manager",
            "org-policies",
            "describe",
            "constraints/run.allowedIngress",
            f"--project={project}",
            "--effective",
            "--format=json",
            "--quiet",
        ],
        capture=True,
    )
    assert_effective_ingress_allows_direct_iap(ingress_proc.stdout)

    live_svc = _describe_cloud_run_service(project=project, region=region, service=service)
    if live_svc is None:
        if existing_doc is not None and existing_doc["ownership"]["service_ownership"] in (
            "created",
            "preexisting",
        ):
            raise GcipCliError(
                f"Previously recorded Cloud Run service '{service}' no longer exists; "
                "inspect project state or use a fresh --state-dir"
            )
        return {
            "service_ownership": "absent_initially",
            "service_uid": "",
            "backups": None,
        }

    live_uid = _extract_service_uid(live_svc)
    if not live_uid:
        raise GcipCliError(
            f"Cloud Run service '{service}' describe response missing metadata.uid; "
            "refusing to proceed with ambiguous service ownership"
        )
    if existing_doc is not None:
        rec_own = existing_doc["ownership"]["service_ownership"]
        rec_uid = existing_doc["ownership"]["service_uid"]
        if rec_own == "absent_initially":
            raise GcipCliError(
                f"Cloud Run service '{service}' appeared unexpectedly before this orchestrator "
                "completed its first deployment; refusing to treat it as owned"
            )
        if rec_uid and rec_uid != live_uid:
            raise GcipCliError(
                f"Cloud Run service '{service}' UID changed ('{rec_uid}' -> '{live_uid}'); "
                "refusing to deploy over a replaced service with the same state directory"
            )

    # Always inspect LIVE roles/run.invoker independently of any preexisting backup file
    live_run_iam = _run_gcloud_json(
        [
            "gcloud",
            "run",
            "services",
            "get-iam-policy",
            service,
            f"--project={project}",
            f"--region={region}",
            "--format=json",
            "--quiet",
        ],
        label="live run IAM policy",
    )
    assert_no_public_run_invoker(live_run_iam, service)

    iap_settings = _run_gcloud_json(
        [
            "gcloud",
            "iap",
            "settings",
            "get",
            f"--project={project}",
            "--resource-type=cloud-run",
            f"--region={region}",
            f"--service={service}",
            "--format=json",
            "--quiet",
        ],
        label="IAP settings",
    )
    iap_iam = _run_gcloud_json(
        [
            "gcloud",
            "iap",
            "web",
            "get-iam-policy",
            f"--project={project}",
            "--resource-type=cloud-run",
            f"--region={region}",
            f"--service={service}",
            "--format=json",
            "--quiet",
        ],
        label="IAP IAM policy",
    )
    expected_iap_res = f"projects/{project_number}/iap_web/cloud_run-{region}/services/{service}"
    return {
        "service_ownership": "preexisting",
        "service_uid": live_uid,
        "backups": {
            "run-service-backup.json": (live_svc, service, None),
            "run-iam-backup.json": (live_run_iam, None, None),
            "iap-settings-backup.json": (iap_settings, None, expected_iap_res),
            "iap-iam-backup.json": (iap_iam, None, None),
        },
    }


def _persist_or_validate_target_backups(
    state_dir: Path,
    backups_map: Mapping[str, tuple[dict[str, Any], str | None, str | None]] | None,
) -> None:
    """Write initial target-bound ``0600`` backups after confirmation, validating any existing ones."""
    if not backups_map:
        return
    backups_dir = state_dir / "backups"
    backups_dir.mkdir(exist_ok=True, mode=0o700)
    os.chmod(backups_dir, 0o700)
    for filename, (payload, expected_service, expected_res) in backups_map.items():
        dest = backups_dir / filename
        if dest.exists():
            validate_bound_backup_file(
                dest,
                label=filename,
                expected_service=expected_service,
                expected_resource_name=expected_res,
            )
        else:
            write_private_json(dest, payload, build_context_root=CLOUDBANK_DIR, label=filename)


def _firebase_site_exists(sites_json: str, site_id: str) -> bool:
    try:
        payload = json.loads(sites_json)
    except ValueError:
        raise GcipCliError("firebase-tools hosting:sites:list returned invalid JSON") from None
    result = payload.get("result") if isinstance(payload, dict) else None
    sites = result.get("sites") if isinstance(result, dict) else None
    if not isinstance(sites, list):
        return False
    suffix = f"/sites/{site_id}"
    return any(
        isinstance(entry, dict) and str(entry.get("name") or "").endswith(suffix)
        for entry in sites
    )


def _ensure_hosting_site(
    *,
    project: str,
    site_id: str,
    npx_cmd: list[str],
    recorded_ownership: str,
    adopt_existing_site: bool,
) -> str:
    """Create or explicitly adopt an isolated secondary Firebase Hosting site."""
    print(f"==> [2/7] Verifying / reserving isolated Firebase Hosting site '{site_id}'...")
    list_proc = _run_cmd(
        [*npx_cmd, "--yes", "firebase-tools", "hosting:sites:list", "--project", project, "--json"],
        capture=True,
        check=False,
    )
    if list_proc.returncode != 0:
        detail = redact_sensitive((list_proc.stderr or list_proc.stdout).strip())
        raise GcipCliError(
            f"Unable to list Firebase Hosting sites for '{project}' ({detail}). "
            "Sign in with 'npx --yes firebase-tools login' and link Firebase to the project "
            f"('npx --yes firebase-tools projects:addfirebase {project}') first."
        )

    if _firebase_site_exists(list_proc.stdout, site_id):
        if recorded_ownership in ("created", "reused"):
            return recorded_ownership
        if not adopt_existing_site:
            raise GcipCliError(
                f"Firebase Hosting site '{site_id}' already exists in '{project}'; refusing to "
                "overwrite an unowned site without --adopt-existing-site (or pick a new --site)"
            )
        return "reused"

    create_proc = _run_cmd(
        [
            *npx_cmd,
            "--yes",
            "firebase-tools",
            "hosting:sites:create",
            site_id,
            "--project",
            project,
            "--non-interactive",
        ],
        capture=True,
        check=False,
    )
    if create_proc.returncode != 0:
        detail = redact_sensitive((create_proc.stderr or create_proc.stdout).strip())
        raise GcipCliError(
            f"Failed to create Firebase Hosting site '{site_id}' ({detail}). "
            "If the API returned 404, initialize Firebase Hosting once in Firebase Console "
            "(Build -> Hosting -> Get started); if the site ID is already taken globally, "
            "choose a different --site value."
        )
    return "created"


def _provision_pending_identities(
    *,
    doc: dict[str, Any],
    state_dir: Path,
    desired_pw: set[str],
    desired_google: set[str],
    providers: Sequence[str],
) -> None:
    """Provision only pending accounts one by one, checkpointing each creation immediately."""
    has_google = "google.com" in providers
    if desired_pw & (desired_google if has_google else set()):
        raise GcipCliError(
            "Refusing overlapping Email/Password and Google Sign-In addresses "
            "(use distinct email addresses per provider when allowDuplicateEmails=false)"
        )

    project = doc["target"]["project"]
    tenant_id = doc["ownership"]["tenant_id"]
    prov_pw = set(doc["identities"]["provisioned_password_emails"])
    prov_google = set(doc["identities"]["provisioned_google_emails"])

    for email in sorted(desired_pw - prov_pw):
        _run_manage_gcip(
            ["provision-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
            stdin_text=f"{email}\n",
            sensitive_values=(email,),
        )
        prov_pw.add(email)
        doc["identities"]["provisioned_password_emails"] = sorted(prov_pw)
        save_state_doc(state_dir, doc)

    if has_google:
        for email in sorted(desired_google - prov_google):
            _run_manage_gcip(
                [
                    "provision-google-user",
                    "--project",
                    project,
                    "--tenant-id",
                    tenant_id,
                    "--email-stdin",
                ],
                stdin_text=f"{email}\n",
                sensitive_values=(email,),
            )
            prov_google.add(email)
            doc["identities"]["provisioned_google_emails"] = sorted(prov_google)
            save_state_doc(state_dir, doc)


def _write_staged_grant_files(
    *,
    state_dir: Path,
    desired_pw: set[str],
    desired_google: set[str],
    denied_emails: Sequence[str],
    providers: Sequence[str],
) -> tuple[Path | None, Path | None]:
    """Write staged ``0600`` allow/deny files without mutating committed files before cutover."""
    has_google = "google.com" in providers
    allowed = sorted(desired_pw | (desired_google if has_google else set()))
    staged_allowed: Path | None = None
    if allowed:
        staged_allowed = state_dir / ".staged-allowed-emails.txt"
        write_private_text(
            staged_allowed,
            "\n".join(allowed) + "\n",
            build_context_root=CLOUDBANK_DIR,
            label=".staged-allowed-emails.txt",
        )
    staged_denied: Path | None = None
    if denied_emails:
        staged_denied = state_dir / ".staged-denied-emails.txt"
        write_private_text(
            staged_denied,
            "\n".join(sorted(denied_emails)) + "\n",
            build_context_root=CLOUDBANK_DIR,
            label=".staged-denied-emails.txt",
        )
    return staged_allowed, staged_denied


def _promote_committed_grant_files(
    *,
    state_dir: Path,
    desired_pw: set[str],
    desired_google: set[str],
    denied_emails: Sequence[str],
    providers: Sequence[str],
    staged_allowed: Path | None,
    staged_denied: Path | None,
) -> Path | None:
    """Atomically promote staged allow/deny files to committed paths after Cloud Run succeeds."""
    has_google = "google.com" in providers
    if desired_pw:
        write_private_text(
            state_dir / "password-emails.txt",
            "\n".join(sorted(desired_pw)) + "\n",
            build_context_root=CLOUDBANK_DIR,
            label="password-emails.txt",
        )
    if has_google and desired_google:
        write_private_text(
            state_dir / "google-emails.txt",
            "\n".join(sorted(desired_google)) + "\n",
            build_context_root=CLOUDBANK_DIR,
            label="google-emails.txt",
        )

    final_allowed: Path | None = None
    if staged_allowed is not None and staged_allowed.exists():
        final_allowed = state_dir / "allowed-emails.txt"
        os.replace(staged_allowed, final_allowed)
        os.chmod(final_allowed, 0o600)
    if staged_denied is not None and staged_denied.exists():
        final_denied = state_dir / "denied-emails.txt"
        os.replace(staged_denied, final_denied)
        os.chmod(final_denied, 0o600)
    elif not denied_emails and (state_dir / "denied-emails.txt").exists():
        (state_dir / "denied-emails.txt").unlink()
    return final_allowed


def _cleanup_staged_files(state_dir: Path) -> None:
    for name in (".staged-allowed-emails.txt", ".staged-denied-emails.txt"):
        (state_dir / name).unlink(missing_ok=True)


def _reconcile_manifest_tenant(
    doc: dict[str, Any],
    *,
    state_dir: Path,
) -> tuple[str, str]:
    """Reconcile tenant_id/ownership from project-bound manifest only before tenant deletion."""
    project = doc["target"]["project"]
    manifest_path = state_dir / "gcip-manifest.gcip-state.json"
    tenant_id = str(doc["ownership"].get("tenant_id") or "")
    ownership = str(doc["ownership"].get("tenant_ownership") or "")

    if stage_reached(str(doc["checkpoint"].get("teardown_stage") or ""), "tenant_deleted"):
        return tenant_id, ownership

    if not tenant_id and manifest_path.exists():
        manifest = read_project_manifest(manifest_path, project=project)
        m_tid = str(manifest.get("tenant_id") or "")
        m_own = str(manifest.get("tenant_ownership") or "")
        if m_tid:
            tenant_id = validate_tenant_id(m_tid)
            ownership = m_own
            doc["ownership"]["tenant_id"] = tenant_id
            if m_own in ("created", "reused"):
                doc["ownership"]["tenant_ownership"] = m_own
            save_state_doc(state_dir, doc)
    return tenant_id, ownership


def _build_and_deploy_auth_ui(
    *,
    target: Mapping[str, str],
    policy: Mapping[str, Any],
    tenant_id: str,
    cloud_run_host: str,
    npm_cmd: list[str],
    npx_cmd: list[str],
) -> None:
    """Build ``cloudbank/auth_ui`` and deploy strictly to the isolated Hosting site."""
    site_id = target["site"]
    print(f"==> [6/7] Building and deploying cloudbank/auth_ui to https://{site_id}.web.app ...")
    auth_env = {
        "VITE_AUTH_API_KEY": str(policy["web_api_key"]),
        "VITE_AUTH_DOMAIN": f"{site_id}.web.app",
        "VITE_AUTH_PROJECT_ID": target["project"],
        "VITE_AUTH_TENANT_ID": tenant_id,
        "VITE_AUTH_APP_URL": f"https://{cloud_run_host}/",
        "VITE_AUTH_ALLOWED_PROVIDERS": str(policy["providers"]),
        "FIREBASE_HOSTING_SITE": site_id,
    }
    _run_cmd([*npm_cmd, "run", "build"], cwd=AUTH_UI_DIR, env_overrides=auth_env)
    _run_cmd([*npm_cmd, "run", "render:hosting-config"], cwd=AUTH_UI_DIR, env_overrides=auth_env)
    _run_cmd(
        [*npx_cmd, "--yes", "firebase-tools", "deploy", "--only", f"hosting:{site_id}"],
        cwd=AUTH_UI_DIR,
        env_overrides=auth_env,
    )


def _prepare_deploy_inputs(
    args: argparse.Namespace,
    *,
    existing_doc: dict[str, Any] | None,
    state_dir: Path,
    invocation_cwd: Path,
    stdin_stream: TextIO | None,
) -> tuple[dict[str, str], dict[str, Any], set[str], set[str], list[str], str]:
    """Validate every deterministic input, credential, and email set BEFORE any cloud write."""
    if os.environ.get("PROXY_AUTH_TOKEN"):
        raise GcipCliError(
            "PROXY_AUTH_TOKEN must not be set for Cloud Run Direct IAP deployments"
        )
    if existing_doc is not None and (
        existing_doc["checkpoint"]["teardown_stage"]
        or existing_doc["checkpoint"]["teardown_mode"]
    ):
        raise GcipCliError(
            f"State directory '{state_dir}' has an active or completed teardown "
            f"(mode='{existing_doc['checkpoint']['teardown_mode']}', "
            f"stage='{existing_doc['checkpoint']['teardown_stage']}'); "
            "finish teardown or use a fresh --state-dir"
        )

    for raw_val, flag_name in (
        (args.password_emails_file, "--password-emails-file"),
        (args.google_emails_file, "--google-emails-file"),
        (args.iap_allowed_domains, "--iap-allowed-domains"),
        (args.iap_denied_emails_file, "--iap-denied-emails-file"),
        (args.maps_static_api_key_secret, "--maps-static-api-key-secret"),
        (args.maps_static_signing_secret, "--maps-static-signing-secret"),
        (args.oauth_client_id, "--oauth-client-id"),
        (args.oauth_secret_name, "--oauth-secret-name"),
        (args.extra_hosts, "--extra-hosts"),
        (args.cxas_role, "--cxas-role"),
        (args.web_api_key, "--web-api-key"),
        (args.tenant_id, "--tenant-id"),
        (args.tenant_display_name, "--tenant-display-name"),
    ):
        reject_blank_explicit_arg(raw_val, flag_name)

    if args.tenant_id is not None:
        validate_tenant_id(args.tenant_id)

    cfg = _load_cxas_config(args.config, invocation_cwd=invocation_cwd)
    saved_target = existing_doc["target"] if existing_doc else {}
    saved_policy = (existing_doc.get("committed_policy") or {}) if existing_doc else {}
    saved_grants = (existing_doc.get("committed_grants") or {}) if existing_doc else {}
    saved_own = existing_doc["ownership"] if existing_doc else {}

    target = validate_target(
        {
            "project": args.project
            or os.environ.get("CLOUDBANK_GCP_PROJECT_ID")
            or saved_target.get("project")
            or cfg.get("project", ""),
            "project_number": saved_target.get("project_number", ""),
            "location": args.location
            or os.environ.get("CLOUDBANK_LOCATION")
            or saved_target.get("location")
            or cfg.get("location", ""),
            "app_id": args.app_id
            or os.environ.get("CLOUDBANK_APP_ID")
            or saved_target.get("app_id")
            or cfg.get("app_id", ""),
            "region": args.region
            or os.environ.get("CLOUDBANK_CLOUD_RUN_REGION")
            or saved_target.get("region")
            or "europe-west1",
            "service": args.service
            or os.environ.get("CLOUDBANK_CLOUD_RUN_SERVICE")
            or saved_target.get("service")
            or "cloudbank",
            "site": args.site
            or os.environ.get("FIREBASE_HOSTING_SITE")
            or saved_target.get("site")
            or "",
        }
    )
    if existing_doc is not None:
        assert_target_binding(existing_doc["target"], target)
        if args.tenant_id:
            req_tid = validate_tenant_id(args.tenant_id)
            rec_tid = str(saved_own.get("tenant_id") or "")
            if rec_tid and rec_tid != req_tid:
                raise GcipCliError(
                    f"--tenant-id '{req_tid}' conflicts with recorded tenant_id '{rec_tid}'"
                )

    if args.oauth_secret_stdin and args.oauth_secret_name:
        raise GcipCliError("Specify at most one of --oauth-secret-name or --oauth-secret-stdin")
    if args.oauth_secret_stdin and not args.yes:
        raise GcipCliError(
            "--oauth-secret-stdin consumes stdin and must be paired with --yes "
            "(pass emails via files and Web API key via --web-api-key)"
        )

    # Explicit --iap-denied-emails-file MUST exist and be valid 0600 (never silently empty).
    denied_emails: list[str] = []
    if args.iap_denied_emails_file is not None:
        denied_input_path = normalize_private_path(
            args.iap_denied_emails_file, label="--iap-denied-emails-file", base_dir=invocation_cwd
        )
        denied_emails = sorted(
            _read_required_email_set(denied_input_path, label="--iap-denied-emails-file")
        )
    elif saved_policy.get("has_denied_emails"):
        saved_denied = state_dir / "denied-emails.txt"
        denied_emails = sorted(_read_required_email_set(saved_denied, label="denied-emails.txt"))
        recorded_denied = sorted(saved_grants.get("denied_emails", []))
        if recorded_denied and denied_emails != recorded_denied:
            raise GcipCliError(
                "Committed deny-list snapshot 'denied-emails.txt' does not match state.json; "
                "pass an explicit --iap-denied-emails-file to update it intentionally"
            )

    stream = stdin_stream if stdin_stream is not None else sys.stdin
    web_api_key = (
        args.web_api_key
        or os.environ.get("VITE_AUTH_API_KEY")
        or str(saved_policy.get("web_api_key") or "")
    )
    if not web_api_key:
        if not args.yes and stream.isatty():
            print(
                "Enter Identity Platform public Web API key (from Application setup details): ",
                end="",
                file=sys.stderr,
                flush=True,
            )
            web_api_key = stream.readline().strip()
        else:
            raise GcipCliError(
                "Missing Identity Platform public Web API key; pass --web-api-key or set VITE_AUTH_API_KEY"
            )
    validate_login_page_uri(f"https://{target['site']}.web.app/?apiKey={web_api_key}")

    policy = validate_policy(
        {
            "service_account": args.service_account
            or os.environ.get("SA_EMAIL")
            or os.environ.get("CLOUDBANK_SERVICE_ACCOUNT")
            or saved_policy.get("service_account", ""),
            "providers": args.providers
            if args.providers is not None
            else saved_policy.get("providers"),
            "oauth_client_id": args.oauth_client_id
            if args.oauth_client_id is not None
            else saved_policy.get("oauth_client_id", ""),
            "oauth_secret_name": args.oauth_secret_name
            if args.oauth_secret_name is not None
            else saved_policy.get("oauth_secret_name", ""),
            "web_api_key": web_api_key,
            "maps_static_api_key_secret": args.maps_static_api_key_secret
            if args.maps_static_api_key_secret is not None
            else saved_policy.get("maps_static_api_key_secret", ""),
            "maps_static_signing_secret": args.maps_static_signing_secret
            if args.maps_static_signing_secret is not None
            else saved_policy.get("maps_static_signing_secret", ""),
            "allowed_domains": args.iap_allowed_domains
            if args.iap_allowed_domains is not None
            else saved_policy.get("allowed_domains", ""),
            "has_denied_emails": bool(denied_emails),
            "extra_hosts": args.extra_hosts
            if args.extra_hosts is not None
            else saved_policy.get("extra_hosts", ""),
            "cxas_role": args.cxas_role
            if args.cxas_role is not None
            else saved_policy.get("cxas_role", ""),
            "ar_repo": args.ar_repo or saved_policy.get("ar_repo", "cloudbank"),
            "image_tag": args.image_tag or "",
            "max_instances": args.max_instances
            if args.max_instances is not None
            else saved_policy.get("max_instances", 1),
            "concurrency": args.concurrency
            if args.concurrency is not None
            else saved_policy.get("concurrency", 80),
            "max_sessions": args.max_sessions
            if args.max_sessions is not None
            else saved_policy.get("max_sessions", 4),
            "max_sessions_per_user": args.max_sessions_per_user
            if args.max_sessions_per_user is not None
            else saved_policy.get("max_sessions_per_user", 2),
            "max_session_seconds": args.max_session_seconds
            if args.max_session_seconds is not None
            else saved_policy.get("max_session_seconds", 3300),
            "route_all_traffic": bool(
                args.route_all_traffic or saved_policy.get("route_all_traffic", False)
            ),
            "clear_revision_tags": bool(
                args.clear_revision_tags or saved_policy.get("clear_revision_tags", False)
            ),
        },
        site=target["site"],
    )

    providers = parse_provider_csv(str(policy["providers"]))
    has_google = "google.com" in providers
    if args.google_emails_file and not has_google:
        raise GcipCliError(
            "--google-emails-file cannot be used when 'google.com' is not in --providers"
        )

    need_google_idp = has_google and (
        not saved_own.get("google_idp_configured") or bool(args.reconfigure_google)
    )
    oauth_secret_val = ""
    if need_google_idp:
        if not policy["oauth_client_id"]:
            raise GcipCliError(
                "--oauth-client-id is required when 'google.com' is enabled in --providers"
            )
        if not (policy["oauth_secret_name"] and not args.oauth_secret_stdin):
            if args.oauth_secret_stdin:
                oauth_secret_val = stream.read().strip()
            elif not args.yes and stream.isatty():
                oauth_secret_val = getpass.getpass(
                    f"OAuth 2.0 client secret for '{policy['oauth_client_id']}' (hidden): "
                ).strip()
            else:
                raise GcipCliError(
                    "OAuth client secret required via --oauth-secret-name or --oauth-secret-stdin "
                    "in non-interactive mode"
                )
            if not oauth_secret_val:
                raise GcipCliError("OAuth client secret must not be empty")

    # Start from committed grants (never uncommitted failed attempts); explicit input files MUST exist.
    desired_pw = set(saved_grants.get("password_emails", []))
    desired_google = set(saved_grants.get("google_emails", []))
    if args.password_emails_file is not None:
        pw_in = normalize_private_path(
            args.password_emails_file, label="--password-emails-file", base_dir=invocation_cwd
        )
        desired_pw |= _read_required_email_set(pw_in, label="--password-emails-file")
    if args.google_emails_file is not None:
        goog_in = normalize_private_path(
            args.google_emails_file, label="--google-emails-file", base_dir=invocation_cwd
        )
        desired_google |= _read_required_email_set(goog_in, label="--google-emails-file")

    if not args.yes and args.password_emails_file is None and args.google_emails_file is None and stream.isatty():
        if not desired_pw:
            desired_pw |= _prompt_new_emails(
                "Email/Password reviewer email(s) (sends password-reset invite immediately)",
                stdin_stream=stream,
            )
        if has_google and not desired_google:
            desired_google |= _prompt_new_emails(
                "Google Sign-In reviewer email(s) (distinct from Email/Password; no email sent)",
                stdin_stream=stream,
            )

    if desired_pw & (desired_google if has_google else set()):
        raise GcipCliError(
            "Refusing overlapping Email/Password and Google Sign-In addresses "
            "(use distinct email addresses per provider when allowDuplicateEmails=false)"
        )
    if not (desired_pw or (desired_google if has_google else set()) or policy["allowed_domains"]):
        raise GcipCliError(
            "No allowed emails or domains configured; pass --password-emails-file, "
            "--google-emails-file, or --iap-allowed-domains"
        )

    return target, policy, desired_pw, desired_google, denied_emails, oauth_secret_val


def cmd_deploy(
    args: argparse.Namespace,
    *,
    invocation_cwd: Path,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Execute the end-to-end resumable GCIP Direct IAP deployment workflow."""
    _require_executables("gcloud", "uv", "jq")
    npm_cmd = _resolve_node_tool("npm")
    npx_cmd = _resolve_node_tool("npx")
    _require_auth_ui_installed()

    state_dir = ensure_state_dir(args.state_dir, base_dir=invocation_cwd)
    with state_dir_lock(state_dir):
        existing_doc = load_state_doc(state_dir)
        if existing_doc is None:
            assert_no_unbound_backups(state_dir)

        target, policy, desired_pw, desired_google, denied_emails, oauth_secret_val = (
            _prepare_deploy_inputs(
                args,
                existing_doc=existing_doc,
                state_dir=state_dir,
                invocation_cwd=invocation_cwd,
                stdin_stream=stdin_stream,
            )
        )

        project, region, service, site = (
            target["project"],
            target["region"],
            target["service"],
            target["site"],
        )
        providers = parse_provider_csv(str(policy["providers"]))
        project_number = _resolve_project_number(project)
        target["project_number"] = project_number
        cloud_run_host = f"{service}-{project_number}.{region}.run.app"

        preflight = _read_only_preflight(
            project=project,
            project_number=project_number,
            region=region,
            service=service,
            existing_doc=existing_doc,
        )

        _require_confirmation(
            f"deploying Cloudbank GCIP Direct IAP to {project}/{service} "
            f"(https://{cloud_run_host}/, sign-in https://{site}.web.app/, "
            f"providers={policy['providers']})",
            assume_yes=bool(args.yes),
            stdin_stream=stdin_stream,
        )

        # Persist bound state and backups ONLY after preflight and explicit confirmation succeed.
        if existing_doc is None:
            doc: dict[str, Any] = {
                "schema_version": STATE_SCHEMA_VERSION,
                "target": target,
                "ownership": {
                    "service_ownership": preflight["service_ownership"],
                    "service_uid": preflight["service_uid"],
                    "site_ownership": "",
                    "hosting_site_deleted": False,
                    "tenant_id": args.tenant_id or "",
                    "tenant_display_name": args.tenant_display_name or "cloudbank-external-reviewers",
                    "tenant_ownership": "",
                    "google_idp_configured": False,
                    "google_idp_ever_configured": False,
                },
                "checkpoint": {
                    "phase": "preflight_ok",
                    "teardown_stage": "",
                    "teardown_mode": "",
                    "teardown_restore_member": "",
                },
                "identities": {"provisioned_password_emails": [], "provisioned_google_emails": []},
                "committed_policy": None,
                "committed_grants": None,
            }
        else:
            doc = existing_doc
            doc["target"]["project_number"] = project_number
            if not doc["ownership"]["service_ownership"]:
                doc["ownership"]["service_ownership"] = preflight["service_ownership"]
            if not doc["ownership"]["service_uid"] and preflight["service_uid"]:
                doc["ownership"]["service_uid"] = preflight["service_uid"]
            if args.tenant_display_name:
                doc["ownership"]["tenant_display_name"] = args.tenant_display_name
            if args.tenant_id and not doc["ownership"]["tenant_id"]:
                doc["ownership"]["tenant_id"] = validate_tenant_id(args.tenant_id)
            _reconcile_manifest_tenant(doc, state_dir=state_dir)

        save_state_doc(state_dir, doc)
        _persist_or_validate_target_backups(state_dir, preflight["backups"])

        if not args.skip_api_enable:
            _run_cmd(
                ["gcloud", "services", "enable", *_REQUIRED_GCIP_APIS, f"--project={project}", "--quiet"]
            )

        site_ownership = _ensure_hosting_site(
            project=project,
            site_id=site,
            npx_cmd=npx_cmd,
            recorded_ownership=doc["ownership"]["site_ownership"],
            adopt_existing_site=bool(args.adopt_existing_site),
        )
        doc["ownership"]["site_ownership"] = site_ownership
        advance_phase(doc, "hosting_ready")
        save_state_doc(state_dir, doc)

        print(
            f"==> [3/7] Creating / hardening Identity Platform tenant "
            f"'{doc['ownership']['tenant_display_name']}'..."
        )
        ensure_args = [
            "ensure-tenant",
            "--project",
            project,
            "--display-name",
            str(doc["ownership"]["tenant_display_name"]),
            "--authorized-domains",
            f"{site}.web.app,{cloud_run_host},iap.googleapis.com",
            "--backup-file",
            str(state_dir / "gcip-config-backup.gcip-state.json"),
            "--manifest-file",
            str(state_dir / "gcip-manifest.gcip-state.json"),
        ]
        if doc["ownership"]["tenant_id"]:
            ensure_args.extend(["--tenant-id", str(doc["ownership"]["tenant_id"])])
        ensure_res = _run_manage_gcip(ensure_args)
        tenant_id = validate_tenant_id(str(ensure_res.get("tenant_id") or ""))
        doc["ownership"]["tenant_id"] = tenant_id
        doc["ownership"]["tenant_ownership"] = str(ensure_res.get("tenant_ownership") or "created")
        advance_phase(doc, "tenant_ready")
        save_state_doc(state_dir, doc)

        has_google = "google.com" in providers
        if has_google:
            redirect_uri = f"https://{site}.web.app/__/auth/handler"
            if not doc["ownership"]["google_idp_configured"] or args.reconfigure_google:
                print(f"==> [4/7] Configuring google.com IdP on tenant '{tenant_id}'...")
                idp_args = [
                    "configure-google-idp",
                    "--project",
                    project,
                    "--tenant-id",
                    tenant_id,
                    "--client-id",
                    str(policy["oauth_client_id"]),
                    "--auth-domain",
                    f"{site}.web.app",
                ]
                if policy["oauth_secret_name"] and not args.oauth_secret_stdin:
                    idp_args.extend(["--client-secret-name", str(policy["oauth_secret_name"])])
                    _run_manage_gcip(idp_args)
                else:
                    idp_args.append("--client-secret-stdin")
                    _run_manage_gcip(
                        idp_args,
                        stdin_text=oauth_secret_val,
                        sensitive_values=(oauth_secret_val,),
                    )
                doc["ownership"]["google_idp_configured"] = True
                doc["ownership"]["google_idp_ever_configured"] = True
                advance_phase(doc, "idp_ready")
                save_state_doc(state_dir, doc)
                print(
                    f"Ensure Authorized redirect URI '{redirect_uri}' is added to OAuth 2.0 Web "
                    f"client '{policy['oauth_client_id']}' in Google Cloud Console."
                )
                stream = stdin_stream if stdin_stream is not None else sys.stdin
                if not args.yes and stream.isatty():
                    print("Press Enter once the Authorized redirect URI is saved...", file=sys.stderr)
                    stream.readline()
            else:
                print(f"==> [4/7] Google Sign-In IdP already configured on tenant '{tenant_id}'.")

        print("==> [5/7] Provisioning pending accounts and staging candidate grant files...")
        _provision_pending_identities(
            doc=doc,
            state_dir=state_dir,
            desired_pw=desired_pw,
            desired_google=desired_google,
            providers=providers,
        )
        advance_phase(doc, "users_ready")
        save_state_doc(state_dir, doc)

        staged_allowed, staged_denied = _write_staged_grant_files(
            state_dir=state_dir,
            desired_pw=desired_pw,
            desired_google=desired_google,
            denied_emails=denied_emails,
            providers=providers,
        )
        try:
            _build_and_deploy_auth_ui(
                target=target,
                policy=policy,
                tenant_id=tenant_id,
                cloud_run_host=cloud_run_host,
                npm_cmd=npm_cmd,
                npx_cmd=npx_cmd,
            )

            # Re-verify live Cloud Run service absence / UID immediately before marking Run write attempted
            _assert_live_service_identity(
                project=project,
                region=region,
                service=service,
                ownership=doc["ownership"],
            )
            advance_phase(doc, "auth_ui_ready")
            save_state_doc(state_dir, doc)

            print(f"==> [7/7] Deploying Cloud Run service '{service}' in Direct IAP (gcip) mode...")
            deploy_cmd = build_deploy_cloud_run_args(
                target=target,
                policy=policy,
                auth_mode="gcip",
                tenant_id=tenant_id,
                allowed_emails_file=staged_allowed,
                denied_emails_file=staged_denied,
            )
            _run_cmd(deploy_cmd, cwd=CLOUDBANK_DIR, base_env=_clean_deploy_env())

            # Bind live service UID after verified creation/deploy.
            post_svc = _describe_cloud_run_service(project=project, region=region, service=service)
            if post_svc is None:
                raise GcipCliError(
                    f"Post-deploy verification failed: Cloud Run service '{service}' not found"
                )
            post_uid = _extract_service_uid(post_svc)
            if not post_uid:
                raise GcipCliError(
                    f"Post-deploy verification failed: Cloud Run service '{service}' missing metadata.uid"
                )
            if doc["ownership"]["service_uid"] and post_uid != doc["ownership"]["service_uid"]:
                raise GcipCliError(
                    f"Post-deploy verification failed: Cloud Run service '{service}' UID changed "
                    f"unexpectedly ('{doc['ownership']['service_uid']}' -> '{post_uid}')"
                )
            if doc["ownership"]["service_ownership"] == "absent_initially":
                doc["ownership"]["service_ownership"] = "created"
                doc["ownership"]["service_uid"] = post_uid
            elif not doc["ownership"]["service_uid"]:
                doc["ownership"]["service_uid"] = post_uid

            _promote_committed_grant_files(
                state_dir=state_dir,
                desired_pw=desired_pw,
                desired_google=desired_google,
                denied_emails=denied_emails,
                providers=providers,
                staged_allowed=staged_allowed,
                staged_denied=staged_denied,
            )
            doc["checkpoint"]["phase"] = "cutover_complete"
            doc["committed_policy"] = policy
            doc["committed_grants"] = {
                "password_emails": sorted(desired_pw),
                "google_emails": sorted(desired_google) if has_google else [],
                "denied_emails": sorted(denied_emails),
            }
            save_state_doc(state_dir, doc)
        finally:
            _cleanup_staged_files(state_dir)

        return {
            "command": "deploy",
            "project": project,
            "project_number": project_number,
            "service": service,
            "service_ownership": doc["ownership"]["service_ownership"],
            "site_ownership": doc["ownership"]["site_ownership"],
            "canonical_url": f"https://{cloud_run_host}/",
            "sign_in_url": f"https://{site}.web.app/",
            "tenant_id": tenant_id,
            "providers": providers,
            "state_dir": str(state_dir),
        }


def cmd_add_users(
    args: argparse.Namespace,
    *,
    invocation_cwd: Path,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Provision newly added reviewers into a completed deployment and redeploy Cloud Run."""
    _require_executables("gcloud", "uv", "jq")
    reject_blank_explicit_arg(args.password_emails_file, "--password-emails-file")
    reject_blank_explicit_arg(args.google_emails_file, "--google-emails-file")

    state_dir = ensure_state_dir(args.state_dir, base_dir=invocation_cwd)
    with state_dir_lock(state_dir):
        doc = load_state_doc(state_dir)
        if (
            doc is None
            or doc["checkpoint"]["phase"] != "cutover_complete"
            or not doc["committed_policy"]
            or doc["committed_grants"] is None
        ):
            raise GcipCliError(
                "add-users requires a completed GCIP deployment (checkpoint.phase == 'cutover_complete'); "
                "complete 'deploy' first"
            )
        if doc["checkpoint"]["teardown_stage"] or doc["checkpoint"]["teardown_mode"]:
            raise GcipCliError(
                f"Cannot run add-users while teardown is active or complete "
                f"(mode='{doc['checkpoint']['teardown_mode']}', "
                f"stage='{doc['checkpoint']['teardown_stage']}'); finish teardown first"
            )

        policy = doc["committed_policy"]
        grants = doc["committed_grants"]
        target = doc["target"]
        providers = parse_provider_csv(str(policy["providers"]))
        has_google = "google.com" in providers
        if args.google_emails_file and not has_google:
            raise GcipCliError(
                "--google-emails-file cannot be used when 'google.com' is not enabled on this deployment"
            )

        # Validate committed deny snapshot BEFORE prompting or sending any invitations!
        denied_emails: list[str] = []
        if policy.get("has_denied_emails"):
            denied_emails = sorted(
                _read_required_email_set(state_dir / "denied-emails.txt", label="denied-emails.txt")
            )
            recorded_denied = sorted(grants.get("denied_emails", []))
            if denied_emails != recorded_denied:
                raise GcipCliError(
                    "Committed deny-list snapshot 'denied-emails.txt' does not match state.json; "
                    "re-run 'deploy' with an explicit --iap-denied-emails-file to reconcile"
                )

        new_pw: set[str] = set()
        new_google: set[str] = set()
        if args.password_emails_file is not None:
            pw_in = normalize_private_path(
                args.password_emails_file, label="--password-emails-file", base_dir=invocation_cwd
            )
            new_pw = _read_required_email_set(pw_in, label="--password-emails-file")
        if args.google_emails_file is not None:
            goog_in = normalize_private_path(
                args.google_emails_file, label="--google-emails-file", base_dir=invocation_cwd
            )
            new_google = _read_required_email_set(goog_in, label="--google-emails-file")

        stream = stdin_stream if stdin_stream is not None else sys.stdin
        if args.password_emails_file is None and args.google_emails_file is None:
            if args.yes or not stream.isatty():
                raise GcipCliError(
                    "Provide --password-emails-file and/or --google-emails-file in non-interactive mode"
                )
            new_pw = _prompt_new_emails(
                "Additional Email/Password reviewer email(s) (sends password-reset invite)",
                stdin_stream=stream,
            )
            if has_google:
                new_google = _prompt_new_emails(
                    "Additional Google Sign-In reviewer email(s) (distinct address; no email sent)",
                    stdin_stream=stream,
                )

        if not new_pw and not new_google:
            raise GcipCliError("No new reviewer emails provided; aborting without redeploying")

        desired_pw = set(grants["password_emails"]) | new_pw
        desired_google = set(grants["google_emails"]) | new_google
        if desired_pw & (desired_google if has_google else set()):
            raise GcipCliError(
                "Refusing overlapping Email/Password and Google Sign-In addresses "
                "(use distinct email addresses per provider when allowDuplicateEmails=false)"
            )

        _require_confirmation(
            f"adding {len(new_pw)} password and {len(new_google)} Google account(s) to "
            f"{target['project']}/{target['service']}",
            assume_yes=bool(args.yes),
            stdin_stream=stream,
        )

        # Verify live Cloud Run service presence and UID BEFORE sending invitations or deploying.
        _assert_live_service_identity(
            project=target["project"],
            region=target["region"],
            service=target["service"],
            ownership=doc["ownership"],
        )

        _provision_pending_identities(
            doc=doc,
            state_dir=state_dir,
            desired_pw=desired_pw,
            desired_google=desired_google,
            providers=providers,
        )

        staged_allowed, staged_denied = _write_staged_grant_files(
            state_dir=state_dir,
            desired_pw=desired_pw,
            desired_google=desired_google,
            denied_emails=denied_emails,
            providers=providers,
        )
        try:
            _assert_live_service_identity(
                project=target["project"],
                region=target["region"],
                service=target["service"],
                ownership=doc["ownership"],
            )
            deploy_cmd = build_deploy_cloud_run_args(
                target=target,
                policy=policy,
                auth_mode="gcip",
                tenant_id=str(doc["ownership"]["tenant_id"]),
                allowed_emails_file=staged_allowed,
                denied_emails_file=staged_denied,
            )
            _run_cmd(deploy_cmd, cwd=CLOUDBANK_DIR, base_env=_clean_deploy_env())

            _assert_live_service_identity(
                project=target["project"],
                region=target["region"],
                service=target["service"],
                ownership=doc["ownership"],
            )

            final_allowed = _promote_committed_grant_files(
                state_dir=state_dir,
                desired_pw=desired_pw,
                desired_google=desired_google,
                denied_emails=denied_emails,
                providers=providers,
                staged_allowed=staged_allowed,
                staged_denied=staged_denied,
            )
            doc["committed_grants"] = {
                "password_emails": sorted(desired_pw),
                "google_emails": sorted(desired_google) if has_google else [],
                "denied_emails": sorted(denied_emails),
            }
            save_state_doc(state_dir, doc)
        finally:
            _cleanup_staged_files(state_dir)

        return {
            "command": "add-users",
            "project": target["project"],
            "service": target["service"],
            "tenant_id": doc["ownership"]["tenant_id"],
            "added_password_count": len(new_pw),
            "added_google_count": len(new_google),
            "allowed_emails_file": str(final_allowed) if final_allowed else "",
        }


def _reconcile_live_cloud_run_for_teardown(
    *,
    doc: dict[str, Any],
    args: argparse.Namespace,
    state_dir: Path,
    project_number: str,
    stdin_stream: TextIO | None,
) -> tuple[bool, bool]:
    """Reconcile Cloud Run + IAP safely; return ``(service_deleted, paused_for_iam_verification)``."""
    target = doc["target"]
    ownership = doc["ownership"]
    ckpt = doc["checkpoint"]
    phase = ckpt["phase"]
    stage = ckpt["teardown_stage"]
    project, region, service = target["project"], target["region"], target["service"]

    norm_restore_member = (
        validate_iam_principal(str(args.restore_iam_member)) if args.restore_iam_member else ""
    )
    if args.delete_service and norm_restore_member:
        raise GcipCliError("Cannot specify both --delete-service and --restore-iam-member")

    if ckpt["teardown_mode"] == "restore_iam":
        if args.delete_service:
            raise GcipCliError(
                "Teardown is in 'restore_iam' mode; refusing conflicting --delete-service"
            )
        if norm_restore_member and norm_restore_member != ckpt["teardown_restore_member"]:
            raise GcipCliError(
                f"--restore-iam-member '{norm_restore_member}' conflicts with recorded rollback "
                f"principal '{ckpt['teardown_restore_member']}'"
            )
    elif ckpt["teardown_mode"] == "delete_service":
        if norm_restore_member:
            raise GcipCliError(
                "Teardown is in 'delete_service' mode; refusing conflicting --restore-iam-member"
            )

    if stage_reached(stage, "service_reconciled"):
        return ckpt["teardown_mode"] == "delete_service", False

    # If resuming from explicit awaiting_iam_verification pause, require live verification!
    if stage == "awaiting_iam_verification":
        if args.confirm_iam_access_verified:
            ckpt["teardown_stage"] = "service_reconciled"
            save_state_doc(state_dir, doc)
            return False, False
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        if not args.yes and stream.isatty():
            print(
                f"Confirm an authorized IAM user can load Cloudbank on '{service}' before "
                "deleting the tenant/domains/Hosting site? [y/N]: ",
                end="",
                file=sys.stderr,
                flush=True,
            )
            if stream.readline().strip().lower() in ("y", "yes"):
                ckpt["teardown_stage"] = "service_reconciled"
                save_state_doc(state_dir, doc)
                return False, False
        return False, True

    # Failure before Cloud Run / IAP was ever touched skips Run/IAP rollback cleanly.
    if phase in _PRE_CUTOVER_NO_RUN_WRITE_PHASES and not stage:
        ckpt["teardown_mode"] = "pre_cutover"
        ckpt["teardown_stage"] = "service_reconciled"
        save_state_doc(state_dir, doc)
        return False, False

    # Ambiguous post-auth_ui failure (no committed_policy yet): inspect live Cloud Run & IAP first.
    if phase == "auth_ui_ready" and not doc.get("committed_policy"):
        live_svc = _describe_cloud_run_service(project=project, region=region, service=service)
        if ownership["service_ownership"] == "absent_initially":
            if live_svc is None:
                ckpt["teardown_mode"] = "pre_cutover"
                ckpt["teardown_stage"] = "service_reconciled"
                save_state_doc(state_dir, doc)
                return False, False
            raise GcipCliError(
                f"Ambiguous partial creation: Cloud Run service '{service}' exists after a failed "
                "initial deploy without a recorded ownership UID; inspect the service in Google "
                "Cloud Console to verify ownership before taking any manual action"
            )
        # Preexisting service with failed deploy_cloud_run.sh before committed_policy: inspect live IAP & rev
        live_iap = _run_gcloud_json(
            [
                "gcloud",
                "iap",
                "settings",
                "get",
                f"--project={project}",
                "--resource-type=cloud-run",
                f"--region={region}",
                f"--service={service}",
                "--format=json",
                "--quiet",
            ],
            label="live IAP settings",
        )
        access = live_iap.get("accessSettings")
        gcip_cfg = access.get("gcipSettings") if isinstance(access, Mapping) else {}
        gcip_active = bool(
            isinstance(gcip_cfg, Mapping)
            and (gcip_cfg.get("tenantIds") or gcip_cfg.get("loginPageUri"))
        )
        svc_backup_path = state_dir / "backups" / "run-service-backup.json"
        orig_rev = ""
        if svc_backup_path.exists():
            orig_doc = validate_bound_backup_file(
                svc_backup_path, label="run-service-backup.json", expected_service=service
            )
            orig_status = orig_doc.get("status")
            orig_rev = (
                str(orig_status.get("latestReadyRevisionName") or "")
                if isinstance(orig_status, Mapping)
                else ""
            )
        live_status = live_svc.get("status") if isinstance(live_svc, Mapping) else {}
        live_rev = (
            str(live_status.get("latestReadyRevisionName") or "")
            if isinstance(live_status, Mapping)
            else ""
        )
        if not gcip_active and orig_rev and live_rev == orig_rev:
            ckpt["teardown_mode"] = "pre_cutover"
            ckpt["teardown_stage"] = "service_reconciled"
            save_state_doc(state_dir, doc)
            return False, False
        raise GcipCliError(
            f"Ambiguous partial cutover on preexisting service '{service}' "
            f"(gcip_active={gcip_active}, orig_rev='{orig_rev}', live_rev='{live_rev}') without "
            "a committed policy; restore manually per docs/guides/developer_workflow_and_cicd_guide.md "
            "before tearing down GCIP resources"
        )

    # Active cutover teardown: validate mode, ownership/UID, and rollback prerequisites BEFORE clearing IAP.
    if bool(args.delete_service) == bool(args.restore_iam_member):
        raise GcipCliError(
            "Specify exactly one Cloud Run rollback mode: --delete-service (only for a "
            "service created by this orchestrator) or --restore-iam-member <principal>"
        )

    requested_mode = "delete_service" if args.delete_service else "restore_iam"
    if ckpt["teardown_mode"] and ckpt["teardown_mode"] != requested_mode:
        raise GcipCliError(
            f"Teardown already started in mode '{ckpt['teardown_mode']}'; "
            f"refusing conflicting mode '{requested_mode}'"
        )

    backup_iam_policy: dict[str, Any] | None = None
    restore_member = ""
    policy: dict[str, Any] | None = None

    if args.delete_service:
        if ownership["service_ownership"] != "created" or not ownership["service_uid"]:
            raise GcipCliError(
                f"Refusing --delete-service on Cloud Run service '{service}' "
                f"(service_ownership='{ownership['service_ownership']}', uid_bound={bool(ownership['service_uid'])}); "
                "use --restore-iam-member for preexisting services"
            )
    else:
        restore_member = validate_iam_principal(str(args.restore_iam_member))
        if ckpt["teardown_restore_member"] and ckpt["teardown_restore_member"] != restore_member:
            raise GcipCliError(
                f"--restore-iam-member '{restore_member}' conflicts with recorded "
                f"'{ckpt['teardown_restore_member']}'"
            )
        policy = doc.get("committed_policy")
        if not policy:
            raise GcipCliError(
                "Cannot run --restore-iam-member without a committed Cloud Run policy in state.json; "
                "restore manually per docs/guides/developer_workflow_and_cicd_guide.md"
            )
        backup_iam_policy = validate_iap_iam_restore_baseline(
            state_dir / "backups" / "iap-iam-backup.json",
            restore_member,
        )

    live_svc = _describe_cloud_run_service(project=project, region=region, service=service)
    if live_svc is None:
        if args.delete_service and stage_reached(stage, "iap_cleared"):
            ckpt["teardown_stage"] = "service_reconciled"
            save_state_doc(state_dir, doc)
            return True, False
        raise GcipCliError(
            f"Cloud Run service '{service}' no longer exists unexpectedly during teardown; "
            "verify project state before continuing"
        )

    live_uid = _extract_service_uid(live_svc)
    if not live_uid or (ownership["service_uid"] and live_uid != ownership["service_uid"]):
        raise GcipCliError(
            f"Refusing destructive action on '{service}': live UID '{live_uid}' does not match "
            f"owned UID '{ownership['service_uid']}' (possible same-name replacement)"
        )

    # Record teardown mode before first cloud write.
    ckpt["teardown_mode"] = requested_mode
    ckpt["teardown_restore_member"] = restore_member
    save_state_doc(state_dir, doc)

    if not stage_reached(stage, "iap_cleared"):
        print(f"==> [1/5] Clearing IAP gcipSettings on '{service}'...")
        _run_manage_gcip(
            [
                "clear-iap-gcip",
                "--project",
                project,
                "--project-number",
                project_number,
                "--region",
                region,
                "--service",
                service,
                "--yes",
            ]
        )
        ckpt["teardown_stage"] = "iap_cleared"
        save_state_doc(state_dir, doc)

    if args.delete_service:
        print(f"==> [2/5] Deleting owned dedicated Cloud Run service '{service}'...")
        _run_cmd(
            [
                "gcloud",
                "run",
                "services",
                "delete",
                service,
                f"--project={project}",
                f"--region={region}",
                "--quiet",
            ]
        )
        ckpt["teardown_stage"] = "service_reconciled"
        save_state_doc(state_dir, doc)
        return True, False

    assert backup_iam_policy is not None and policy is not None
    print(f"==> [2/5] Restoring backed-up Cloud IAM IAP policy and redeploying '{service}' in iam mode...")
    _run_cmd(
        [
            "gcloud",
            "iap",
            "web",
            "set-iam-policy",
            str(state_dir / "backups" / "iap-iam-backup.json"),
            f"--project={project}",
            "--resource-type=cloud-run",
            f"--region={region}",
            f"--service={service}",
            "--quiet",
        ]
    )
    iam_cmd = build_deploy_cloud_run_args(
        target=target,
        policy=policy,
        auth_mode="iam",
        restore_iam_member=restore_member,
        force_route_all_traffic=True,
    )
    _run_cmd(iam_cmd, cwd=CLOUDBANK_DIR, base_env=_clean_deploy_env())

    live_iam_after = _run_gcloud_json(
        [
            "gcloud",
            "iap",
            "web",
            "get-iam-policy",
            f"--project={project}",
            "--resource-type=cloud-run",
            f"--region={region}",
            f"--service={service}",
            "--format=json",
            "--quiet",
        ],
        label="post-rollback IAP IAM policy",
    )
    validate_restored_iap_iam_policy(live_iam_after, backup_iam_policy, restore_member)

    # Persist explicit awaiting_iam_verification stage BEFORE verification.
    # Non-interactive callers cannot have verified this brand-new IAM rollout yet, so
    # --confirm-iam-access-verified is honored ONLY on a subsequent invocation that starts
    # in awaiting_iam_verification (interactive TTY operators may test and confirm in-place).
    ckpt["teardown_stage"] = "awaiting_iam_verification"
    save_state_doc(state_dir, doc)

    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if not args.yes and stream.isatty():
        print(
            f"IAM policy restored on '{service}'. Confirm an authorized IAM user can load "
            "Cloudbank before deleting the tenant/domains/Hosting site? [y/N]: ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        if stream.readline().strip().lower() in ("y", "yes"):
            ckpt["teardown_stage"] = "service_reconciled"
            save_state_doc(state_dir, doc)
            return False, False
    return False, True


def cmd_teardown(
    args: argparse.Namespace,
    *,
    invocation_cwd: Path,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Safely roll back or delete Cloud Run, then clean up owned tenant, domains, and Hosting site."""
    _require_executables("gcloud", "uv", "jq")
    reject_blank_explicit_arg(args.restore_iam_member, "--restore-iam-member")
    state_dir = ensure_state_dir(args.state_dir, base_dir=invocation_cwd)
    with state_dir_lock(state_dir):
        doc = load_state_doc(state_dir)
        if doc is None:
            raise GcipCliError(f"Missing deployment state in '{state_dir / 'state.json'}'")

        target = doc["target"]
        ownership = doc["ownership"]
        ckpt = doc["checkpoint"]
        project, service, site = target["project"], target["service"], target["site"]

        # Terminal completed teardown is an idempotent no-op (never deletes a recreated Hosting site).
        if ckpt["teardown_stage"] == "complete":
            return {
                "command": "teardown",
                "status": "already_complete",
                "project": project,
                "service": service,
                "service_deleted": ckpt["teardown_mode"] == "delete_service",
                "tenant_deleted": False,
                "domains_removed": False,
                "hosting_site_deleted": False,
            }

        # Reconcile any tenant created right before an ensure-tenant read-back failure.
        tenant_id, _ = _reconcile_manifest_tenant(doc, state_dir=state_dir)
        project_number = target.get("project_number") or _resolve_project_number(project)

        manifest_path = state_dir / "gcip-manifest.gcip-state.json"
        verified_tenant_ownership = ""
        if tenant_id and not stage_reached(ckpt["teardown_stage"], "tenant_deleted"):
            verified_tenant_ownership = validate_owned_tenant_manifest(
                manifest_path, project=project, tenant_id=tenant_id
            )

        _require_confirmation(
            f"tearing down GCIP deployment for {project}/{service}",
            assume_yes=bool(args.yes),
            stdin_stream=stdin_stream,
        )

        service_deleted, paused_for_iam = _reconcile_live_cloud_run_for_teardown(
            doc=doc,
            args=args,
            state_dir=state_dir,
            project_number=project_number,
            stdin_stream=stdin_stream,
        )
        if paused_for_iam:
            return {
                "command": "teardown",
                "status": "paused_for_iam_verification",
                "project": project,
                "service": service,
                "service_deleted": False,
                "tenant_deleted": False,
                "domains_removed": False,
                "hosting_site_deleted": False,
                "next_step": "Verify live IAM access in browser, then re-run teardown with --confirm-iam-access-verified",
            }

        tenant_deleted = False
        if tenant_id and not stage_reached(ckpt["teardown_stage"], "tenant_deleted"):
            if verified_tenant_ownership == "created":
                print(f"==> [3/5] Deleting users and owned Identity Platform tenant '{tenant_id}'...")
                users_res = _run_manage_gcip(
                    ["list-users", "--project", project, "--tenant-id", tenant_id]
                )
                for user in users_res.get("users", []):
                    if isinstance(user, Mapping) and user.get("uid"):
                        _run_manage_gcip(
                            [
                                "delete-user",
                                "--project",
                                project,
                                "--tenant-id",
                                tenant_id,
                                "--uid",
                                str(user["uid"]),
                                "--yes",
                            ]
                        )
                _run_manage_gcip(
                    [
                        "delete-tenant",
                        "--project",
                        project,
                        "--tenant-id",
                        tenant_id,
                        "--manifest-file",
                        str(manifest_path),
                        "--yes",
                    ]
                )
                ownership["tenant_id"] = ""
                ownership["google_idp_configured"] = False
                doc["identities"]["provisioned_password_emails"] = []
                doc["identities"]["provisioned_google_emails"] = []
                tenant_deleted = True
            else:
                print(
                    f"==> [3/5] Retaining adopted tenant '{tenant_id}' and its users (ownership=reused)."
                )
            ckpt["teardown_stage"] = "tenant_deleted"
            save_state_doc(state_dir, doc)
        elif not stage_reached(ckpt["teardown_stage"], "tenant_deleted"):
            ckpt["teardown_stage"] = "tenant_deleted"
            save_state_doc(state_dir, doc)

        domains_removed = False
        if manifest_path.exists() and not stage_reached(ckpt["teardown_stage"], "domains_removed"):
            print("==> [4/5] Removing deployment-added authorizedDomains...")
            _run_manage_gcip(
                [
                    "remove-authorized-domains",
                    "--project",
                    project,
                    "--manifest-file",
                    str(manifest_path),
                    "--yes",
                ]
            )
            ckpt["teardown_stage"] = "domains_removed"
            save_state_doc(state_dir, doc)
            domains_removed = True
        elif stage_reached(ckpt["teardown_stage"], "domains_removed"):
            domains_removed = True
        else:
            ckpt["teardown_stage"] = "domains_removed"
            save_state_doc(state_dir, doc)

        hosting_deleted = False
        hosting_retained_pending = False
        site_host = f"{site}.web.app"

        if ownership["site_ownership"] == "created" and not ownership["hosting_site_deleted"]:
            live_dom_res = _run_manage_gcip(["list-authorized-domains", "--project", project])
            live_domains = {str(d).lower() for d in live_dom_res.get("authorized_domains", [])}
            site_absent = site_host.lower() not in live_domains

            needs_redirect_confirm = bool(ownership.get("google_idp_ever_configured")) or (
                doc.get("committed_policy") is not None
                and "google.com" in parse_provider_csv(str(doc["committed_policy"]["providers"]))
            )
            redirect_cleared = (not needs_redirect_confirm) or bool(
                args.confirm_oauth_redirect_removed
            )
            if not redirect_cleared and site_absent and not args.yes:
                stream = stdin_stream if stdin_stream is not None else sys.stdin
                if stream.isatty():
                    print(
                        f"Confirm 'https://{site_host}/__/auth/handler' was removed from your OAuth "
                        f"Web client and delete Hosting site '{site}'? [y/N]: ",
                        end="",
                        file=sys.stderr,
                        flush=True,
                    )
                    redirect_cleared = stream.readline().strip().lower() in ("y", "yes")

            if site_absent and redirect_cleared:
                print(f"==> [5/5] Deleting script-created Firebase Hosting site '{site}'...")
                npx_cmd = _resolve_node_tool("npx")
                _run_cmd(
                    [
                        *npx_cmd,
                        "--yes",
                        "firebase-tools",
                        "hosting:sites:delete",
                        site,
                        "--project",
                        project,
                        "--force",
                    ]
                )
                ownership["hosting_site_deleted"] = True
                hosting_deleted = True
            else:
                hosting_retained_pending = True
                print(
                    f"==> [5/5] Retained Firebase Hosting site '{site}' (subdomain-takeover guard: "
                    f"domain_absent={site_absent}, redirect_cleared={redirect_cleared})."
                )
        else:
            print(
                f"==> [5/5] Retained Firebase Hosting site '{site}' "
                f"(site_ownership={ownership['site_ownership'] or 'unknown'}, "
                f"already_deleted={ownership['hosting_site_deleted']})."
            )

        if not hosting_retained_pending:
            ckpt["teardown_stage"] = "complete"
        save_state_doc(state_dir, doc)

        return {
            "command": "teardown",
            "status": "hosting_retained_pending" if hosting_retained_pending else "complete",
            "project": project,
            "service": service,
            "service_deleted": service_deleted,
            "tenant_deleted": tenant_deleted,
            "domains_removed": domains_removed,
            "hosting_site_deleted": hosting_deleted,
        }


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI parser for ``deploy_gcip_iap.py``."""
    parser = argparse.ArgumentParser(
        prog="deploy_gcip_iap.py",
        description="Resumable orchestrator for Cloudbank Identity Platform (GCIP) Direct IAP.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_dep = sub.add_parser("deploy", help="Run preflight, Hosting, tenant, auth_ui, and Cloud Run deploy.")
    p_dep.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir outside cloudbank/.")
    p_dep.add_argument("--config", help="Path to gecx-config.json (default: cloudbank/gecx-config.json).")
    p_dep.add_argument("--project", help="GCP project ID (overrides gecx-config.json).")
    p_dep.add_argument("--location", help="CXAS app location (overrides gecx-config.json).")
    p_dep.add_argument("--app-id", help="CXAS deployed_app_id (overrides gecx-config.json).")
    p_dep.add_argument("--region", help="Cloud Run & Artifact Registry region (default: europe-west1).")
    p_dep.add_argument("--service", help="Cloud Run service name (default: cloudbank).")
    p_dep.add_argument("--service-account", help="Dedicated least-privilege Cloud Run runtime SA email.")
    p_dep.add_argument("--site", help="Isolated secondary Firebase Hosting site ID (distinct from --project).")
    p_dep.add_argument(
        "--adopt-existing-site",
        action="store_true",
        help="Explicitly adopt and deploy to a preexisting secondary Hosting site (retained on teardown).",
    )
    p_dep.add_argument("--providers", help="Comma-separated GCIP providers: password,google.com or password.")
    p_dep.add_argument("--tenant-display-name", help="Identity Platform tenant display name.")
    p_dep.add_argument("--tenant-id", help="Optional existing Identity Platform tenant ID to adopt.")
    p_dep.add_argument("--oauth-client-id", help="OAuth 2.0 Web client ID (when google.com is enabled).")
    p_dep.add_argument("--oauth-secret-name", help="Secret Manager secret holding OAuth client secret.")
    p_dep.add_argument("--oauth-secret-stdin", action="store_true", help="Read OAuth client secret from stdin.")
    p_dep.add_argument("--reconfigure-google", action="store_true", help="Re-run configure-google-idp.")
    p_dep.add_argument("--password-emails-file", help="0600 file outside cloudbank/ of Email/Password emails.")
    p_dep.add_argument("--google-emails-file", help="0600 file outside cloudbank/ of Google Sign-In emails.")
    p_dep.add_argument("--iap-allowed-domains", help="Optional comma-separated allowed email domains.")
    p_dep.add_argument("--iap-denied-emails-file", help="Optional 0600 denied emails file outside cloudbank/.")
    p_dep.add_argument("--web-api-key", help="Identity Platform browser-public Web API key (or VITE_AUTH_API_KEY).")
    p_dep.add_argument("--maps-static-api-key-secret", help="Optional Secret Manager Maps Static API key secret.")
    p_dep.add_argument("--maps-static-signing-secret", help="Optional Secret Manager Maps Static signing secret.")
    p_dep.add_argument("--cxas-role", help="Optional CXAS IAM role to bind on --service-account.")
    p_dep.add_argument("--extra-hosts", help="Optional comma-separated custom hostnames.")
    p_dep.add_argument("--ar-repo", help="Artifact Registry Docker repository (default: cloudbank).")
    p_dep.add_argument("--image-tag", help="Optional container image tag.")
    p_dep.add_argument("--max-instances", type=int, help="Cloud Run --max-instances (default: 1).")
    p_dep.add_argument("--concurrency", type=int, help="Cloud Run --concurrency (default: 80).")
    p_dep.add_argument("--max-sessions", type=int, help="Per-instance PROXY_MAX_SESSIONS (default: 4).")
    p_dep.add_argument("--max-sessions-per-user", type=int, help="Per-user session cap (default: 2).")
    p_dep.add_argument("--max-session-seconds", type=int, help="Session cap seconds (< 3600, default: 3300).")
    p_dep.add_argument("--route-all-traffic", action="store_true", help="Shift 100%% traffic to new revision.")
    p_dep.add_argument("--clear-revision-tags", action="store_true", help="Clear stale revision traffic tags.")
    p_dep.add_argument("--skip-api-enable", action="store_true", help="Skip gcloud services enable step.")
    p_dep.add_argument("-y", "--yes", action="store_true", help="Run non-interactively without pauses.")

    p_add = sub.add_parser("add-users", help="Provision newly added reviewers and redeploy Cloud Run.")
    p_add.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from 'deploy'.")
    p_add.add_argument("--password-emails-file", help="0600 file outside cloudbank/ of Email/Password emails.")
    p_add.add_argument("--google-emails-file", help="0600 file outside cloudbank/ of Google Sign-In emails.")
    p_add.add_argument("-y", "--yes", action="store_true", help="Confirm user invites and redeploy non-interactively.")

    p_td = sub.add_parser("teardown", help="Roll back or delete Cloud Run, then tear down owned GCIP resources.")
    p_td.add_argument("--state-dir", required=True, help="Owner-only (0700) state dir from 'deploy'.")
    p_td.add_argument(
        "--delete-service",
        action="store_true",
        help="Delete a Cloud Run service created by this orchestrator after clearing IAP.",
    )
    p_td.add_argument(
        "--restore-iam-member",
        help="Roll back to iam mode with an existing unconditional principal from backups/iap-iam-backup.json.",
    )
    p_td.add_argument(
        "--confirm-iam-access-verified",
        action="store_true",
        help="Confirm live IAM access was verified after rollback before deleting tenant/domains/Hosting.",
    )
    p_td.add_argument(
        "--confirm-oauth-redirect-removed",
        action="store_true",
        help="Confirm the Hosting redirect URI was removed from the OAuth Web client before deleting the Hosting site.",
    )
    p_td.add_argument("-y", "--yes", action="store_true", help="Confirm teardown without TTY prompt.")

    return parser


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    invocation_cwd: Path | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
) -> int:
    """Parse arguments, execute the requested subcommand, and emit redacted JSON summary."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    _reject_forbidden_argv_flags(raw_args)
    args = build_parser().parse_args(raw_args)
    cwd = invocation_cwd if invocation_cwd is not None else Path.cwd()

    if args.command == "deploy":
        result = cmd_deploy(args, invocation_cwd=cwd, stdin_stream=stdin_stream)
    elif args.command == "add-users":
        result = cmd_add_users(args, invocation_cwd=cwd, stdin_stream=stdin_stream)
    elif args.command == "teardown":
        result = cmd_teardown(args, invocation_cwd=cwd, stdin_stream=stdin_stream)
    else:
        raise GcipCliError(f"Unsupported command: {args.command}")

    out = stdout_stream if stdout_stream is not None else sys.stdout
    out.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return 0


def main() -> None:
    """CLI entrypoint printing redacted errors on failure."""
    try:
        raise SystemExit(run_cli())
    except GcipCliError as exc:
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
