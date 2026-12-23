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

"""Manage Identity Platform tenants, reviewer accounts, and Cloud Run IAP GCIP settings.

Private inputs (reviewer emails, OAuth client secrets) are read exclusively from
owner-only (``0600``/``0400``) regular non-symlink files outside the Cloud Run
build context, stdin, interactive TTY prompts, or Secret Manager—never CLI
arguments. Backups and deployment manifests are written atomically with ``0600``
permissions, domain deltas are journaled before project-config mutation, and
sensitive values are redacted from stdout, stderr, logs, and exceptions.

Concurrency note: Identity Platform ``projects.updateConfig`` does not expose
an ``etag`` conditional-write mechanism on ``authorizedDomains``. Operators must
serialize project-level ``authorizedDomains`` mutations across deployments.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gcip_common import (  # noqa: E402
    GcipCliError,
    mask_email,
    parse_host_csv,
    read_emails,
    read_private_file,
    redact_sensitive,
    reject_forbidden_argv_flags,
    require_confirmation,
    validate_bare_host,
    validate_distinct_private_paths,
    validate_login_page_uri,
    validate_oauth_client_id,
    validate_project_id,
    validate_project_number,
    validate_region,
    validate_secret_name,
    validate_service_name,
    validate_tenant_id,
    validate_uid,
    write_private_json,
)
from gcip_rest import (  # noqa: E402
    IAP_V1_BASE,
    IDENTITY_TOOLKIT_V1_BASE,
    IDENTITY_TOOLKIT_V2_BASE,
    SECRET_MANAGER_V1_BASE,
    GcipApiError,
    GcpRestClient,
)

BUILD_CONTEXT_ROOT = Path(__file__).resolve().parents[1]

IAP_GCIP_UPDATE_MASK = (
    "iapSettings.accessSettings.gcipSettings.tenantIds,"
    "iapSettings.accessSettings.gcipSettings.loginPageUri"
)
HARDENED_TENANT_UPDATE_MASK = (
    "displayName,"
    "allowPasswordSignup,"
    "enableEmailLinkSignin,"
    "enableAnonymousUser,"
    "client.permissions.disabledUserSignup,"
    "client.permissions.disabledUserDeletion"
)
HARDENED_TENANT_POLICY: dict[str, Any] = {
    "allowPasswordSignup": True,
    "enableEmailLinkSignin": False,
    "enableAnonymousUser": False,
    "client": {
        "permissions": {
            "disabledUserSignup": True,
            "disabledUserDeletion": True,
        }
    },
}

_FORBIDDEN_PRIVATE_ARGV_FLAGS = frozenset(
    {
        "--email",
        "--emails",
        "--password",
        "--client-secret",
    }
)
_PROTECTED_DEFAULT_DOMAINS = frozenset({"localhost", "127.0.0.1"})
_NUMERIC_PROJECT_CONFIG_RE = re.compile(r"\Aprojects/[0-9]+/config\Z")


def _extract_tenant_id_from_name(resource_name: str) -> str:
    """Extract trailing tenant ID from ``projects/<p>/tenants/<id>``."""
    return validate_tenant_id(resource_name.rsplit("/", 1)[-1])


def _assert_hardened_tenant_config(tenant: Mapping[str, Any]) -> None:
    """Verify every required anti-self-registration flag on a read-back Tenant resource."""
    client_cfg = tenant.get("client")
    permissions = client_cfg.get("permissions") if isinstance(client_cfg, Mapping) else None
    if tenant.get("allowPasswordSignup") is not True:
        raise GcipCliError("Tenant read-back check failed: allowPasswordSignup is not true")
    if bool(tenant.get("enableEmailLinkSignin", False)) is not False:
        raise GcipCliError("Tenant read-back check failed: enableEmailLinkSignin must be false")
    if bool(tenant.get("enableAnonymousUser", False)) is not False:
        raise GcipCliError("Tenant read-back check failed: enableAnonymousUser must be false")
    if not isinstance(permissions, Mapping):
        raise GcipCliError("Tenant read-back check failed: client.permissions missing")
    if permissions.get("disabledUserSignup") is not True:
        raise GcipCliError("Tenant read-back check failed: disabledUserSignup is not true")
    if permissions.get("disabledUserDeletion") is not True:
        raise GcipCliError("Tenant read-back check failed: disabledUserDeletion is not true")


def _load_manifest(
    manifest_path: Path,
    project: str,
    *,
    require_existing: bool = False,
) -> dict[str, Any]:
    """Read and validate an existing ``0600`` project-bound deployment manifest."""
    if not manifest_path.exists():
        if require_existing:
            raise GcipCliError(f"Manifest file not found: '{manifest_path}'")
        return {}
    raw_text = read_private_file(
        manifest_path,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--manifest-file",
    )
    try:
        data = json.loads(raw_text)
    except ValueError:
        raise GcipCliError(f"Malformed JSON in manifest file: '{manifest_path}'") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Manifest file must contain a JSON object: '{manifest_path}'")
    manifest_project = data.get("project")
    if manifest_project != project:
        raise GcipCliError(
            f"Manifest '{manifest_path}' belongs to project '{manifest_project}', not '{project}'"
        )
    legacy_pending = data.get("pending_authorized_domains")
    if legacy_pending:
        raise GcipCliError(
            f"Manifest '{manifest_path}' contains non-empty legacy 'pending_authorized_domains'; "
            "inspect live domains via 'list-authorized-domains', reconcile any domains added by this "
            "deployment into 'added_authorized_domains', and remove 'pending_authorized_domains' before retrying"
        )
    val = data.get("added_authorized_domains")
    if val is not None:
        if not isinstance(val, list):
            raise GcipCliError("Manifest field 'added_authorized_domains' must be a list")
        data["added_authorized_domains"] = [validate_bare_host(str(d)) for d in val]
    ownership = data.get("tenant_ownership")
    if ownership is not None and ownership not in ("created", "reused"):
        raise GcipCliError(f"Invalid manifest tenant_ownership: '{ownership}'")
    if data.get("tenant_id"):
        data["tenant_id"] = validate_tenant_id(str(data["tenant_id"]))
        if ownership not in ("created", "reused"):
            raise GcipCliError(
                f"Manifest '{manifest_path}' records tenant_id without valid tenant_ownership ('created' or 'reused')"
            )
    return data


def _require_non_blank_path(raw: str, flag: str) -> Path:
    """Reject explicitly supplied empty or whitespace-only path arguments."""
    if not raw.strip():
        raise GcipCliError(f"{flag} path must not be blank")
    return Path(raw)


def _matches_expected_resource_name(
    actual_name: Any,
    expected_resource_name: str,
    *,
    allow_numeric_project_config: bool,
) -> bool:
    """Check whether a resource ``name`` matches the expected resource (allowing numeric project config)."""
    if actual_name == expected_resource_name:
        return True
    return (
        allow_numeric_project_config
        and isinstance(actual_name, str)
        and bool(_NUMERIC_PROJECT_CONFIG_RE.fullmatch(actual_name))
    )


def _validate_existing_backup(
    backup_path: Path,
    *,
    expected_resource_name: str,
    label: str = "--backup-file",
    allow_numeric_project_config: bool = False,
    live_resource_name: str | None = None,
) -> None:
    """Validate that an existing backup file is ``0600``, valid JSON, and bound to this resource."""
    raw_text = read_private_file(
        backup_path,
        build_context_root=BUILD_CONTEXT_ROOT,
        label=label,
    )
    try:
        data = json.loads(raw_text)
    except ValueError:
        raise GcipCliError(f"Existing {label} '{backup_path}' is empty or malformed JSON") from None
    if not isinstance(data, dict):
        raise GcipCliError(f"Existing {label} '{backup_path}' must contain a JSON object")
    if "_backup_resource_name" in data:
        bound_name = data.get("_backup_resource_name")
        if bound_name != expected_resource_name:
            raise GcipCliError(
                f"Existing {label} '{backup_path}' is bound to resource '{bound_name}', "
                f"not expected '{expected_resource_name}'"
            )
        if "name" in data and not _matches_expected_resource_name(
            data.get("name"),
            expected_resource_name,
            allow_numeric_project_config=allow_numeric_project_config,
        ):
            raise GcipCliError(
                f"Existing {label} '{backup_path}' has resource name '{data.get('name')}', "
                f"which does not match expected '{expected_resource_name}'"
            )
        if live_resource_name is not None and "name" in data and data.get("name") != live_resource_name:
            raise GcipCliError(
                f"Existing {label} '{backup_path}' records resource name '{data.get('name')}', "
                f"which does not match live project resource name '{live_resource_name}'"
            )
        return

    actual_name = data.get("name")
    if actual_name != expected_resource_name:
        raise GcipCliError(
            f"Existing {label} '{backup_path}' is bound to resource '{actual_name}', "
            f"not expected '{expected_resource_name}'"
        )
    if live_resource_name is not None and actual_name != live_resource_name:
        raise GcipCliError(
            f"Existing {label} '{backup_path}' records resource name '{actual_name}', "
            f"which does not match live project resource name '{live_resource_name}'"
        )


def _persist_backup_if_absent(
    backup_path: Path,
    payload: Mapping[str, Any],
    *,
    expected_resource_name: str,
    label: str = "--backup-file",
    allow_numeric_project_config: bool = False,
) -> None:
    """Validate an existing backup in place or write an initial resource-bound ``0600`` backup."""
    live_name = str(payload["name"]) if "name" in payload else None
    if backup_path.exists():
        _validate_existing_backup(
            backup_path,
            expected_resource_name=expected_resource_name,
            label=label,
            allow_numeric_project_config=allow_numeric_project_config,
            live_resource_name=live_name,
        )
        return
    if "name" in payload:
        actual_name = payload.get("name")
        if not _matches_expected_resource_name(
            actual_name,
            expected_resource_name,
            allow_numeric_project_config=allow_numeric_project_config,
        ):
            raise GcipCliError(
                f"API response resource name '{actual_name}' does not match expected "
                f"'{expected_resource_name}'; refusing to write {label}"
            )
        bound_payload: dict[str, Any] = dict(payload)
        if actual_name != expected_resource_name:
            bound_payload = {"_backup_resource_name": expected_resource_name, **bound_payload}
    else:
        bound_payload = {"_backup_resource_name": expected_resource_name, **payload}
    write_private_json(
        backup_path,
        bound_payload,
        build_context_root=BUILD_CONTEXT_ROOT,
        label=label,
    )


def _get_project_config(client: GcpRestClient, project: str) -> dict[str, Any]:
    """Fetch Identity Platform project configuration via canonical v2 route."""
    url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/config"
    config = client.request_json("GET", url)
    assert config is not None
    return config


def _assert_no_duplicate_emails(config: Mapping[str, Any]) -> None:
    """Fail closed if Identity Platform allows duplicate emails across providers."""
    sign_in = config.get("signIn")
    if isinstance(sign_in, Mapping) and bool(sign_in.get("allowDuplicateEmails", False)):
        raise GcipCliError(
            "Refusing operation: Identity Platform project config has "
            "signIn.allowDuplicateEmails=true (must be false for safe provider linking)"
        )


def _list_tenants_by_display_name(
    client: GcpRestClient,
    project: str,
    display_name: str,
) -> list[dict[str, Any]]:
    """List all tenants in ``project`` matching ``display_name``."""
    url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants"
    matches: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        params: dict[str, str] = {"pageSize": "100"}
        if page_token:
            params["pageToken"] = page_token
        page = client.request_json("GET", url, params=params)
        assert page is not None
        for tenant in page.get("tenants", []):
            if isinstance(tenant, dict) and tenant.get("displayName") == display_name:
                matches.append(tenant)
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    return matches


def _resolve_target_tenant_plan(
    client: GcpRestClient,
    *,
    project: str,
    requested_tenant_id: str | None,
    display_name: str,
    existing_manifest: Mapping[str, Any],
) -> tuple[str | None, str]:
    """Resolve explicit/manifest tenant ownership before tenant or domain mutations.

    Requires ``multiTenant.allowTenants`` to already be enabled on ``project``
    (Identity Toolkit v2 returns HTTP 400 ``INVALID_PROJECT_ID`` on
    ``GET /tenants`` while multi-tenancy is disabled; ``cmd_ensure_tenant``
    reads ``/config`` and enables ``allowTenants`` first when needed).

    Returns:
        Tuple of ``(existing_tenant_id_or_none, ownership)`` where ``ownership``
        is ``"created"`` or ``"reused"``.
    """
    manifest_tid = existing_manifest.get("tenant_id")
    manifest_ownership = existing_manifest.get("tenant_ownership")

    if requested_tenant_id:
        tenant_id = validate_tenant_id(requested_tenant_id)
        if manifest_tid and manifest_tid != tenant_id:
            raise GcipCliError(
                f"--tenant-id '{tenant_id}' conflicts with manifest tenant_id '{manifest_tid}'"
            )
        existing = client.request_json(
            "GET",
            f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants/{tenant_id}",
            allow_404=True,
        )
        if existing is None:
            raise GcipCliError(
                f"Explicit --tenant-id '{tenant_id}' not found in project '{project}'"
            )
        if manifest_tid == tenant_id:
            if manifest_ownership not in ("created", "reused"):
                raise GcipCliError(
                    "Manifest records tenant_id without valid tenant_ownership ('created' or 'reused')"
                )
            ownership = str(manifest_ownership)
        else:
            ownership = "reused"
        return tenant_id, ownership

    if manifest_tid:
        if manifest_ownership not in ("created", "reused"):
            raise GcipCliError(
                "Manifest records tenant_id without valid tenant_ownership ('created' or 'reused')"
            )
        existing = client.request_json(
            "GET",
            f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants/{manifest_tid}",
            allow_404=True,
        )
        if existing is None:
            raise GcipCliError(
                f"Manifest-recorded tenant_id '{manifest_tid}' no longer exists in project '{project}'"
            )
        return str(manifest_tid), str(manifest_ownership)

    collisions = _list_tenants_by_display_name(client, project, display_name)
    if collisions:
        raise GcipCliError(
            f"Preexisting unowned tenant(s) already use displayName '{display_name}' "
            "without a matching manifest; pass explicit --tenant-id to adopt an existing "
            "tenant or choose a unique --display-name"
        )
    return None, "created"


def _apply_authorized_domains_add(
    client: GcpRestClient,
    *,
    project: str,
    requested_domains: Sequence[str],
    manifest_path: Path,
    manifest_state: dict[str, Any],
) -> list[str]:
    """Reconcile prior additions against live config, record new additions before PATCH, and verify read-back."""
    fresh_config = _get_project_config(client, project)
    live_domains = [str(d) for d in fresh_config.get("authorizedDomains", [])]
    live_lower = {d.lower() for d in live_domains}

    # Drop any prior manifest entries absent from live config (e.g. an earlier failed PATCH) so they cannot linger.
    prior_added = [
        d
        for d in dict.fromkeys(manifest_state.get("added_authorized_domains", []))
        if d.lower() in live_lower
    ]
    newly_added = [d for d in requested_domains if d.lower() not in live_lower]
    if not newly_added:
        manifest_state["added_authorized_domains"] = prior_added
        write_private_json(
            manifest_path,
            manifest_state,
            build_context_root=BUILD_CONTEXT_ROOT,
            label="--manifest-file",
        )
        return []

    # Persist newly added domains to the 0600 manifest BEFORE patching Identity Platform so crashes keep the delta.
    manifest_state["added_authorized_domains"] = list(dict.fromkeys([*prior_added, *newly_added]))
    write_private_json(
        manifest_path,
        manifest_state,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--manifest-file",
    )

    config_url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/config"
    merged_domains = [*live_domains, *newly_added]
    try:
        client.request_json(
            "PATCH",
            config_url,
            params={"updateMask": "authorizedDomains"},
            json_body={"authorizedDomains": merged_domains},
        )
    except GcipApiError as exc:
        # Definite 4xx rejection from GCP (never applied): revert uncommitted intent so teardown cannot delete unrelated future domains.
        if 400 <= exc.status_code < 500:
            manifest_state["added_authorized_domains"] = prior_added
            write_private_json(
                manifest_path,
                manifest_state,
                build_context_root=BUILD_CONTEXT_ROOT,
                label="--manifest-file",
            )
        raise

    readback = _get_project_config(client, project)
    readback_domains = [str(d) for d in readback.get("authorizedDomains", [])]
    readback_lower = {d.lower() for d in readback_domains}
    missing_added = [d for d in newly_added if d.lower() not in readback_lower]
    dropped_existing = [d for d in live_domains if d.lower() not in readback_lower]
    if missing_added or dropped_existing:
        raise GcipCliError(
            "Authorized domains read-back verification failed "
            f"(missing_added={missing_added}, dropped_existing={dropped_existing})"
        )

    return newly_added


def cmd_ensure_tenant(client: GcpRestClient, args: argparse.Namespace) -> dict[str, Any]:
    """Backup config, journal/add missing domains, and create or harden an owned tenant."""
    project = validate_project_id(args.project)
    requested_domains = parse_host_csv(args.authorized_domains, "--authorized-domains")
    backup_path, manifest_path = validate_distinct_private_paths(
        _require_non_blank_path(args.backup_file, "--backup-file"),
        _require_non_blank_path(args.manifest_file, "--manifest-file"),
        build_context_root=BUILD_CONTEXT_ROOT,
    )

    # Validate existing backup & manifest & project config BEFORE any mutations
    expected_config_name = f"projects/{project}/config"
    if backup_path.exists():
        _validate_existing_backup(
            backup_path,
            expected_resource_name=expected_config_name,
            label="--backup-file",
            allow_numeric_project_config=True,
        )
    existing_manifest = _load_manifest(manifest_path, project)

    # Validate local tenant argument/manifest consistency before any API writes
    manifest_tid = existing_manifest.get("tenant_id")
    manifest_ownership = existing_manifest.get("tenant_ownership")
    if args.tenant_id:
        requested_tid = validate_tenant_id(args.tenant_id)
        if manifest_tid and manifest_tid != requested_tid:
            raise GcipCliError(
                f"--tenant-id '{requested_tid}' conflicts with manifest tenant_id '{manifest_tid}'"
            )
    if manifest_tid and manifest_ownership not in ("created", "reused"):
        raise GcipCliError(
            "Manifest records tenant_id without valid tenant_ownership ('created' or 'reused')"
        )

    initial_config = _get_project_config(client, project)
    _assert_no_duplicate_emails(initial_config)

    config_url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/config"
    multi_tenant = initial_config.get("multiTenant")
    multi_tenant_enabled = (
        isinstance(multi_tenant, Mapping) and multi_tenant.get("allowTenants") is True
    )

    # Identity Toolkit v2 returns HTTP 400 INVALID_PROJECT_ID on GET /tenants while
    # multiTenant.allowTenants is false. When multi-tenancy is already enabled, resolve
    # tenant ownership before any writes; otherwise back up and enable allowTenants first,
    # then resolve tenant ownership before modifying authorizedDomains or creating tenants.
    if multi_tenant_enabled:
        target_tenant_id, ownership = _resolve_target_tenant_plan(
            client,
            project=project,
            requested_tenant_id=args.tenant_id,
            display_name=args.display_name,
            existing_manifest=existing_manifest,
        )
        _persist_backup_if_absent(
            backup_path,
            initial_config,
            expected_resource_name=expected_config_name,
            label="--backup-file",
            allow_numeric_project_config=True,
        )
    else:
        _persist_backup_if_absent(
            backup_path,
            initial_config,
            expected_resource_name=expected_config_name,
            label="--backup-file",
            allow_numeric_project_config=True,
        )
        client.request_json(
            "PATCH",
            config_url,
            params={"updateMask": "multiTenant.allowTenants"},
            json_body={"multiTenant": {"allowTenants": True}},
        )
        target_tenant_id, ownership = _resolve_target_tenant_plan(
            client,
            project=project,
            requested_tenant_id=args.tenant_id,
            display_name=args.display_name,
            existing_manifest=existing_manifest,
        )

    manifest_state: dict[str, Any] = {
        "project": project,
        "tenant_id": target_tenant_id or "",
        "tenant_ownership": ownership,
        "display_name": args.display_name,
        "added_authorized_domains": list(existing_manifest.get("added_authorized_domains", [])),
    }
    newly_added = _apply_authorized_domains_add(
        client,
        project=project,
        requested_domains=requested_domains,
        manifest_path=manifest_path,
        manifest_state=manifest_state,
    )

    tenant_payload = {
        "displayName": args.display_name,
        **HARDENED_TENANT_POLICY,
    }
    if target_tenant_id is not None:
        tenant_id = target_tenant_id
        client.request_json(
            "PATCH",
            f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants/{tenant_id}",
            params={"updateMask": HARDENED_TENANT_UPDATE_MASK},
            json_body=tenant_payload,
        )
    else:
        created = client.request_json(
            "POST",
            f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants",
            json_body=tenant_payload,
        )
        assert created is not None
        tenant_id = _extract_tenant_id_from_name(str(created["name"]))
        # Record created tenant_id immediately before read-back so a verification failure still tracks ownership
        manifest_state["tenant_id"] = tenant_id
        write_private_json(
            manifest_path,
            manifest_state,
            build_context_root=BUILD_CONTEXT_ROOT,
            label="--manifest-file",
        )

    verified = client.request_json(
        "GET",
        f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants/{tenant_id}",
    )
    assert verified is not None
    _assert_hardened_tenant_config(verified)

    manifest_state["tenant_id"] = tenant_id
    manifest_state["display_name"] = str(verified.get("displayName") or args.display_name)
    write_private_json(
        manifest_path,
        manifest_state,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--manifest-file",
    )

    return {
        "project": project,
        "tenant_id": tenant_id,
        "tenant_ownership": ownership,
        "display_name": manifest_state["display_name"],
        "added_authorized_domains": newly_added,
        "recorded_authorized_domains": manifest_state["added_authorized_domains"],
        "backup_file": str(backup_path),
        "manifest_file": str(manifest_path),
    }


def cmd_list_authorized_domains(
    client: GcpRestClient,
    args: argparse.Namespace,
) -> dict[str, Any]:
    """Read and return current live Identity Platform ``authorizedDomains``."""
    project = validate_project_id(args.project)
    config = _get_project_config(client, project)
    domains = [str(d) for d in config.get("authorizedDomains", [])]
    return {"project": project, "authorized_domains": domains}


def cmd_remove_authorized_domains(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Remove only deployment-added domains while preserving preexisting/concurrent entries."""
    project = validate_project_id(args.project)
    if args.manifest_file is None and args.domains is None:
        raise GcipCliError("Specify at least one of --manifest-file or --domains")

    manifest_path: Path | None = None
    manifest_data: dict[str, Any] = {}
    to_remove: list[str] = []

    if args.manifest_file is not None:
        manifest_path = _require_non_blank_path(args.manifest_file, "--manifest-file")
        manifest_data = _load_manifest(manifest_path, project, require_existing=True)
        to_remove.extend(manifest_data.get("added_authorized_domains", []))
    if args.domains is not None:
        to_remove.extend(parse_host_csv(args.domains, "--domains"))

    unique_remove = list(dict.fromkeys(to_remove))
    if not unique_remove:
        return {
            "project": project,
            "removed_domains": [],
            "preserved_domain_count": None,
            "status": "noop_empty_delta",
        }

    for dom in unique_remove:
        if dom in _PROTECTED_DEFAULT_DOMAINS:
            raise GcipCliError(f"Refusing to remove default authorized domain '{dom}'")

    require_confirmation(
        f"removing {len(unique_remove)} authorized domain(s) from project '{project}'",
        assume_yes=args.yes,
        stdin_stream=stdin_stream,
    )

    # Fresh read immediately before PATCH to minimize window and preserve concurrent additions
    config = _get_project_config(client, project)
    current_domains = [str(d) for d in config.get("authorizedDomains", [])]
    remove_lower = {d.lower() for d in unique_remove}
    updated_domains = [d for d in current_domains if d.lower() not in remove_lower]
    removed_now = [d for d in current_domains if d.lower() in remove_lower]

    if removed_now:
        config_url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/config"
        client.request_json(
            "PATCH",
            config_url,
            params={"updateMask": "authorizedDomains"},
            json_body={"authorizedDomains": updated_domains},
        )
        readback = _get_project_config(client, project)
        readback_domains = [str(d) for d in readback.get("authorizedDomains", [])]
        readback_lower = {d.lower() for d in readback_domains}
        still_present = sorted(d for d in unique_remove if d.lower() in readback_lower)
        dropped_preserved = [d for d in updated_domains if d.lower() not in readback_lower]
        if still_present or dropped_preserved:
            raise GcipCliError(
                "Authorized domain removal read-back failed "
                f"(still_present={still_present}, dropped_preserved={dropped_preserved})"
            )

    if manifest_path is not None:
        manifest_data["added_authorized_domains"] = []
        write_private_json(
            manifest_path,
            manifest_data,
            build_context_root=BUILD_CONTEXT_ROOT,
            label="--manifest-file",
        )

    return {
        "project": project,
        "removed_domains": removed_now,
        "preserved_domain_count": len(updated_domains),
        "status": "removed" if removed_now else "already_absent",
    }


def _read_client_secret(
    client: GcpRestClient,
    *,
    secret_stdin: bool,
    secret_name: str | None,
    secret_project: str,
    stdin_stream: TextIO | None = None,
) -> str:
    """Load an OAuth 2.0 client secret from stdin or Google Cloud Secret Manager."""
    if secret_stdin and secret_name:
        raise GcipCliError("Specify exactly one of --client-secret-stdin or --client-secret-name")
    if not secret_stdin and not secret_name:
        raise GcipCliError(
            "OAuth client secret required via --client-secret-stdin or --client-secret-name"
        )

    if secret_stdin:
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        secret_val = stream.read().strip()
        if not secret_val:
            raise GcipCliError("Empty OAuth client secret received on stdin")
        return secret_val

    assert secret_name is not None
    validate_secret_name(secret_name)
    validate_project_id(secret_project)
    url = (
        f"{SECRET_MANAGER_V1_BASE}/projects/{secret_project}"
        f"/secrets/{secret_name}/versions/latest:access"
    )
    resp = client.request_json("GET", url)
    assert resp is not None
    payload = resp.get("payload")
    raw_b64 = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(raw_b64, str) or not raw_b64:
        raise GcipCliError(f"Secret Manager secret '{secret_name}' returned empty payload")
    decoded = base64.b64decode(raw_b64).decode("utf-8").strip()
    if not decoded:
        raise GcipCliError(f"Secret Manager secret '{secret_name}' decoded to empty value")
    return decoded


def cmd_configure_google_idp(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Enable and configure ``google.com`` on an Identity Platform tenant."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    validate_oauth_client_id(args.client_id)
    auth_domain = validate_bare_host(args.auth_domain)
    secret_project = args.client_secret_project or project
    client_secret = _read_client_secret(
        client,
        secret_stdin=args.client_secret_stdin,
        secret_name=args.client_secret_name,
        secret_project=secret_project,
        stdin_stream=stdin_stream,
    )

    idp_base = (
        f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}"
        f"/tenants/{tenant_id}/defaultSupportedIdpConfigs"
    )
    idp_url = f"{idp_base}/google.com"
    body = {
        "enabled": True,
        "clientId": args.client_id,
        "clientSecret": client_secret,
    }
    existing = client.request_json("GET", idp_url, allow_404=True)
    if existing is None:
        client.request_json(
            "POST",
            idp_base,
            params={"idpId": "google.com"},
            json_body=body,
            sensitive_values=(client_secret,),
        )
        action = "created"
    else:
        client.request_json(
            "PATCH",
            idp_url,
            params={"updateMask": "enabled,clientId,clientSecret"},
            json_body=body,
            sensitive_values=(client_secret,),
        )
        action = "updated"

    return {
        "project": project,
        "tenant_id": tenant_id,
        "provider": "google.com",
        "action": action,
        "authorized_redirect_uri": f"https://{auth_domain}/__/auth/handler",
    }


def _lookup_account_by_email(
    client: GcpRestClient,
    project: str,
    tenant_id: str,
    email: str,
) -> dict[str, Any] | None:
    """Look up a single user account inside a tenant by email address."""
    url = f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{project}/tenants/{tenant_id}/accounts:lookup"
    resp = client.request_json(
        "POST",
        url,
        json_body={"email": [email]},
        sensitive_values=(email,),
    )
    assert resp is not None
    users = resp.get("users", [])
    if isinstance(users, list) and users and isinstance(users[0], dict):
        return users[0]
    return None


def provision_password_accounts(
    client: GcpRestClient,
    *,
    project: str,
    tenant_id: str,
    emails: Sequence[str],
    display_name: str = "",
) -> dict[str, Any]:
    """Provision Email/Password tenant account(s) and trigger ``PASSWORD_RESET`` email."""
    validated_project = validate_project_id(project)
    validated_tenant = validate_tenant_id(tenant_id)
    accounts_url = (
        f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{validated_project}"
        f"/tenants/{validated_tenant}/accounts"
    )
    oob_url = f"{accounts_url}:sendOobCode"
    results: list[dict[str, Any]] = []

    for email in emails:
        masked = mask_email(email)
        throwaway_password = secrets.token_urlsafe(32)
        payload: dict[str, Any] = {
            "email": email,
            "password": throwaway_password,
            "emailVerified": False,
        }
        if display_name:
            payload["displayName"] = display_name

        try:
            created = client.request_json(
                "POST",
                accounts_url,
                json_body=payload,
                sensitive_values=(email, throwaway_password),
            )
            assert created is not None
        except GcipApiError as exc:
            if exc.error_code == "EMAIL_EXISTS":
                existing = _lookup_account_by_email(client, validated_project, validated_tenant, email)
                if existing is None:
                    raise GcipCliError(
                        f"Account for {masked} reported EMAIL_EXISTS but lookup returned no user"
                    ) from None
                results.append(
                    {
                        "masked_email": masked,
                        "uid": str(existing.get("localId") or ""),
                        "status": "already_exists",
                        "reset_email_sent": False,
                    }
                )
                continue
            raise

        uid = str(created.get("localId") or "")
        try:
            client.request_json(
                "POST",
                oob_url,
                json_body={
                    "requestType": "PASSWORD_RESET",
                    "email": email,
                    "returnOobLink": False,
                },
                sensitive_values=(email, throwaway_password),
            )
        except GcipCliError as exc:
            raise GcipCliError(
                f"Account created (uid={uid}, email={masked}) but PASSWORD_RESET email delivery failed "
                f"({exc}). Retry activation safely with: "
                f"manage_gcip_users.py send-reset --project {validated_project} "
                f"--tenant-id {validated_tenant} --email-stdin"
            ) from None

        results.append(
            {
                "masked_email": masked,
                "uid": uid,
                "status": "created",
                "reset_email_sent": True,
            }
        )

    return {"project": validated_project, "tenant_id": validated_tenant, "users": results}


def cmd_provision_user(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Provision Email/Password tenant account(s) and trigger ``PASSWORD_RESET`` email.

    Existing accounts (``EMAIL_EXISTS``) are left untouched; to convert an existing
    pre-provisioned Google account to Email/Password fallback, run ``send-reset``
    explicitly for that account.
    """
    emails = read_emails(
        email_file=args.email_file,
        email_stdin=args.email_stdin,
        allow_multiple=not bool(args.display_name),
        stdin_stream=stdin_stream,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--email-file",
    )
    return provision_password_accounts(
        client,
        project=args.project,
        tenant_id=args.tenant_id,
        emails=emails,
        display_name=args.display_name or "",
    )


def _is_safe_google_placeholder_or_linked(account: Mapping[str, Any]) -> bool:
    """Return True only for an active unverified providerless placeholder or Google-only linked account."""
    if bool(account.get("disabled", False)) or account.get("passwordHash"):
        return False
    raw_providers = account.get("providerUserInfo")
    if raw_providers is None:
        raw_providers = []
    if not isinstance(raw_providers, list):
        return False
    providers: list[str] = []
    for info in raw_providers:
        if not isinstance(info, Mapping):
            return False
        pid = info.get("providerId")
        if not isinstance(pid, str) or not pid.strip():
            return False
        providers.append(pid)
    if not providers:
        return account.get("emailVerified") is False
    return set(providers) == {"google.com"}


def provision_google_accounts(
    client: GcpRestClient,
    *,
    project: str,
    tenant_id: str,
    emails: Sequence[str],
    display_name: str = "",
    allow_existing_google_placeholder: bool = False,
) -> dict[str, Any]:
    """Pre-provision unverified tenant records for Google Sign-In linking.

    When ``allow_existing_google_placeholder`` is True (used for idempotent retries
    in the sequential deployment driver), an already-preprovisioned unverified
    placeholder or Google-only account is reused safely, while any password or
    other-provider collision still fails closed.
    """
    validated_project = validate_project_id(project)
    validated_tenant = validate_tenant_id(tenant_id)
    config = _get_project_config(client, validated_project)
    _assert_no_duplicate_emails(config)

    accounts_url = (
        f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{validated_project}"
        f"/tenants/{validated_tenant}/accounts"
    )
    results: list[dict[str, Any]] = []

    for email in emails:
        masked = mask_email(email)
        existing = _lookup_account_by_email(client, validated_project, validated_tenant, email)
        if existing is not None:
            if allow_existing_google_placeholder and _is_safe_google_placeholder_or_linked(existing):
                results.append(
                    {
                        "masked_email": masked,
                        "uid": str(existing.get("localId") or ""),
                        "status": "already_preprovisioned",
                    }
                )
                continue
            raise GcipCliError(
                f"Refusing collision for {masked}: tenant account already exists "
                f"(uid={existing.get('localId', '')})"
            )
        payload: dict[str, Any] = {
            "email": email,
            "emailVerified": False,
        }
        if display_name:
            payload["displayName"] = display_name
        try:
            created = client.request_json(
                "POST",
                accounts_url,
                json_body=payload,
                sensitive_values=(email,),
            )
            assert created is not None
        except GcipApiError as exc:
            if exc.error_code == "EMAIL_EXISTS":
                raise GcipCliError(
                    f"Refusing collision for {masked}: tenant account already exists"
                ) from None
            raise

        results.append(
            {
                "masked_email": masked,
                "uid": str(created.get("localId") or ""),
                "status": "preprovisioned_unverified",
            }
        )

    return {"project": validated_project, "tenant_id": validated_tenant, "users": results}


def cmd_provision_google_user(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Pre-provision an unverified tenant record for Google Sign-In linking."""
    emails = read_emails(
        email_file=args.email_file,
        email_stdin=args.email_stdin,
        allow_multiple=not bool(args.display_name),
        stdin_stream=stdin_stream,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--email-file",
    )
    return provision_google_accounts(
        client,
        project=args.project,
        tenant_id=args.tenant_id,
        emails=emails,
        display_name=args.display_name or "",
        allow_existing_google_placeholder=False,
    )


def cmd_send_reset(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Send an Identity Platform ``PASSWORD_RESET`` email (``returnOobLink: false``)."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    emails = read_emails(
        email_file=args.email_file,
        email_stdin=args.email_stdin,
        allow_multiple=True,
        stdin_stream=stdin_stream,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--email-file",
    )
    oob_url = f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{project}/tenants/{tenant_id}/accounts:sendOobCode"
    sent: list[dict[str, Any]] = []
    for email in emails:
        client.request_json(
            "POST",
            oob_url,
            json_body={
                "requestType": "PASSWORD_RESET",
                "email": email,
                "returnOobLink": False,
            },
            sensitive_values=(email,),
        )
        sent.append({"masked_email": mask_email(email), "reset_email_sent": True})
    return {"project": project, "tenant_id": tenant_id, "users": sent}


def cmd_list_users(client: GcpRestClient, args: argparse.Namespace) -> dict[str, Any]:
    """List tenant users with strictly masked emails (no raw PII emitted)."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    url = f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{project}/tenants/{tenant_id}/accounts:batchGet"
    users_out: list[dict[str, Any]] = []
    next_page_token: str | None = None
    while True:
        params: dict[str, str] = {"maxResults": "100"}
        if next_page_token:
            params["nextPageToken"] = next_page_token
        page = client.request_json("GET", url, params=params)
        assert page is not None
        for user in page.get("users", []):
            if not isinstance(user, dict):
                continue
            provider_ids = [
                str(info.get("providerId"))
                for info in user.get("providerUserInfo", [])
                if isinstance(info, dict) and info.get("providerId")
            ]
            users_out.append(
                {
                    "uid": str(user.get("localId") or ""),
                    "masked_email": mask_email(str(user.get("email") or "")),
                    "email_verified": bool(user.get("emailVerified", False)),
                    "disabled": bool(user.get("disabled", False)),
                    "providers": provider_ids,
                }
            )
        next_page_token = page.get("nextPageToken")
        if not next_page_token:
            break
    return {"project": project, "tenant_id": tenant_id, "users": users_out}


def _resolve_target_uid(
    client: GcpRestClient,
    *,
    project: str,
    tenant_id: str,
    uid: str | None,
    email_file: str | None,
    email_stdin: bool,
    stdin_stream: TextIO | None = None,
) -> str:
    """Resolve a target tenant user UID from ``--uid`` or email lookup."""
    if uid and (email_file is not None or email_stdin):
        raise GcipCliError("Specify either --uid or email input, not both")
    if uid:
        return validate_uid(uid)
    emails = read_emails(
        email_file=email_file,
        email_stdin=email_stdin,
        allow_multiple=False,
        stdin_stream=stdin_stream,
        build_context_root=BUILD_CONTEXT_ROOT,
        label="--email-file",
    )
    existing = _lookup_account_by_email(client, project, tenant_id, emails[0])
    if existing is None or not existing.get("localId"):
        raise GcipCliError(f"No tenant account found for {mask_email(emails[0])}")
    return str(existing["localId"])


def cmd_disable_user(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Disable a tenant user account immediately (blocking new sign-ins and token refresh)."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    target_uid = _resolve_target_uid(
        client,
        project=project,
        tenant_id=tenant_id,
        uid=args.uid,
        email_file=args.email_file,
        email_stdin=args.email_stdin,
        stdin_stream=stdin_stream,
    )
    require_confirmation(
        f"disabling tenant user uid '{target_uid}' in tenant '{tenant_id}'",
        assume_yes=args.yes,
        stdin_stream=stdin_stream,
    )
    url = f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{project}/tenants/{tenant_id}/accounts:update"
    client.request_json(
        "POST",
        url,
        json_body={"localId": target_uid, "disableUser": True},
    )
    return {"project": project, "tenant_id": tenant_id, "uid": target_uid, "disabled": True}


def cmd_delete_user(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Delete a tenant user account."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    target_uid = _resolve_target_uid(
        client,
        project=project,
        tenant_id=tenant_id,
        uid=args.uid,
        email_file=args.email_file,
        email_stdin=args.email_stdin,
        stdin_stream=stdin_stream,
    )
    require_confirmation(
        f"deleting tenant user uid '{target_uid}' from tenant '{tenant_id}'",
        assume_yes=args.yes,
        stdin_stream=stdin_stream,
    )
    url = f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{project}/tenants/{tenant_id}/accounts:delete"
    client.request_json("POST", url, json_body={"localId": target_uid})
    return {"project": project, "tenant_id": tenant_id, "uid": target_uid, "deleted": True}


def cmd_delete_tenant(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Delete an Identity Platform tenant with strict manifest-ownership verification."""
    project = validate_project_id(args.project)
    tenant_id = validate_tenant_id(args.tenant_id)
    if args.force_reused and args.manifest_file is None:
        raise GcipCliError("--force-reused requires --manifest-file")
    if args.manifest_file is not None:
        manifest_path = _require_non_blank_path(args.manifest_file, "--manifest-file")
        manifest = _load_manifest(manifest_path, project, require_existing=True)
        manifest_tid = manifest.get("tenant_id")
        ownership = manifest.get("tenant_ownership")
        if manifest_tid != tenant_id:
            raise GcipCliError(
                f"Manifest tenant_id '{manifest_tid}' does not match requested --tenant-id '{tenant_id}'"
            )
        if ownership not in ("created", "reused"):
            raise GcipCliError(
                f"Manifest does not declare valid tenant_ownership for tenant '{tenant_id}'"
            )
        if ownership == "reused" and not args.force_reused:
            raise GcipCliError(
                f"Refusing to delete reused tenant '{tenant_id}' recorded in manifest; "
                "pass --force-reused if you explicitly intend to delete a preexisting tenant"
            )
    require_confirmation(
        f"deleting Identity Platform tenant '{tenant_id}' in project '{project}'",
        assume_yes=args.yes,
        stdin_stream=stdin_stream,
    )
    url = f"{IDENTITY_TOOLKIT_V2_BASE}/projects/{project}/tenants/{tenant_id}"
    client.request_json("DELETE", url)
    return {"project": project, "tenant_id": tenant_id, "deleted": True}


def _iap_cloud_run_resource_name(project_number: str, region: str, service: str) -> str:
    """Build the canonical IAP v1 settings resource name for a Cloud Run service."""
    return f"projects/{project_number}/iap_web/cloud_run-{region}/services/{service}"


def _assert_iap_compatible_for_gcip(settings: Mapping[str, Any]) -> None:
    """Abort if incompatible IAP identity settings (e.g. Workforce Identity) are configured."""
    access = settings.get("accessSettings")
    if not isinstance(access, Mapping):
        return
    if access.get("workforceIdentitySettings"):
        raise GcipCliError(
            "Incompatible IAP settings detected: accessSettings.workforceIdentitySettings is configured"
        )
    if access.get("policyDelegationSettings"):
        raise GcipCliError(
            "Incompatible IAP settings detected: accessSettings.policyDelegationSettings is configured"
        )
    identity_sources = access.get("identitySources")
    if isinstance(identity_sources, list):
        incompatible = [
            str(src) for src in identity_sources if str(src) != "IDENTITY_SOURCE_UNSPECIFIED"
        ]
        if incompatible:
            raise GcipCliError(
                f"Incompatible IAP identitySources configured: {', '.join(incompatible)}"
            )


def _snapshot_unrelated_iap_fields(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Capture unrelated IAP fields that a scoped GCIP PATCH must preserve verbatim."""
    access = settings.get("accessSettings")
    access_map = access if isinstance(access, Mapping) else {}
    oauth = access_map.get("oauthSettings")
    oauth_map = oauth if isinstance(oauth, Mapping) else {}
    return {
        "oauth_client_id": oauth_map.get("clientId"),
        "oauth_client_secret_sha256": oauth_map.get("clientSecretSha256"),
        "oauth_login_hint": oauth_map.get("loginHint"),
        "oauth_programmatic_clients": oauth_map.get("programmaticClients"),
        "cors_settings": access_map.get("corsSettings"),
        "reauth_settings": access_map.get("reauthSettings"),
        "allowed_domains_settings": access_map.get("allowedDomainsSettings"),
        "application_settings": settings.get("applicationSettings"),
    }


def _assert_unrelated_iap_fields_preserved(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> None:
    """Verify scoped GCIP mutation preserved all unrelated IAP settings."""
    snap_before = _snapshot_unrelated_iap_fields(before)
    snap_after = _snapshot_unrelated_iap_fields(after)
    changed = [key for key in snap_before if snap_before[key] != snap_after[key]]
    if changed:
        raise GcipCliError(
            f"IAP settings read-back detected unexpected mutation in unrelated fields: {', '.join(changed)}"
        )


def get_iap_settings(
    client: GcpRestClient,
    *,
    project: str,
    project_number: str,
    region: str,
    service: str,
) -> dict[str, Any]:
    """Read live Cloud Run Direct IAP settings via IAP v1 REST."""
    validate_project_id(project)
    validated_num = validate_project_number(project_number)
    validated_region = validate_region(region)
    validated_service = validate_service_name(service)
    resource_name = _iap_cloud_run_resource_name(validated_num, validated_region, validated_service)
    url = f"{IAP_V1_BASE}/{resource_name}:iapSettings"
    settings = client.request_json("GET", url)
    assert settings is not None
    return settings


def disable_account_by_email(
    client: GcpRestClient,
    *,
    project: str,
    tenant_id: str,
    email: str,
) -> dict[str, Any]:
    """Disable a tenant user account looked up by email (returns ``not_found`` if absent)."""
    validated_project = validate_project_id(project)
    validated_tenant = validate_tenant_id(tenant_id)
    existing = _lookup_account_by_email(client, validated_project, validated_tenant, email)
    if existing is None or not existing.get("localId"):
        return {"masked_email": mask_email(email), "status": "not_found", "disabled": False}
    target_uid = str(existing["localId"])
    url = (
        f"{IDENTITY_TOOLKIT_V1_BASE}/projects/{validated_project}"
        f"/tenants/{validated_tenant}/accounts:update"
    )
    client.request_json("POST", url, json_body={"localId": target_uid, "disableUser": True})
    return {
        "masked_email": mask_email(email),
        "uid": target_uid,
        "status": "disabled",
        "disabled": True,
    }


def load_validated_manifest(
    manifest_path: Path, project: str, *, require_existing: bool = False
) -> dict[str, Any]:
    """Read and validate an existing ``0600`` project-bound deployment manifest."""
    return _load_manifest(manifest_path, project, require_existing=require_existing)


def set_iap_gcip(client: GcpRestClient, **kwargs: Any) -> dict[str, Any]:
    """Direct Python entrypoint for ``set-iap-gcip``."""
    kwargs.setdefault("backup_file", None)
    return cmd_set_iap_gcip(client, argparse.Namespace(**kwargs))


def clear_iap_gcip(
    client: GcpRestClient, *, stdin_stream: TextIO | None = None, **kwargs: Any
) -> dict[str, Any]:
    """Direct Python entrypoint for ``clear-iap-gcip``."""
    kwargs.setdefault("backup_file", None)
    kwargs["yes"] = bool(kwargs.pop("assume_yes", False))
    return cmd_clear_iap_gcip(client, argparse.Namespace(**kwargs), stdin_stream=stdin_stream)


def ensure_tenant(client: GcpRestClient, **kwargs: Any) -> dict[str, Any]:
    """Direct Python entrypoint for ``ensure-tenant``."""
    ns = argparse.Namespace(
        project=kwargs["project"],
        display_name=kwargs["display_name"],
        authorized_domains=",".join(kwargs["authorized_domains"]),
        backup_file=str(kwargs["backup_file"]),
        manifest_file=str(kwargs["manifest_file"]),
        tenant_id=kwargs.get("tenant_id"),
    )
    return cmd_ensure_tenant(client, ns)


def configure_google_idp(client: GcpRestClient, **kwargs: Any) -> dict[str, Any]:
    """Direct Python entrypoint for ``configure-google-idp``."""
    import io as _io  # noqa: PLC0415

    secret_val = kwargs.get("client_secret_value")
    ns = argparse.Namespace(
        project=kwargs["project"],
        tenant_id=kwargs["tenant_id"],
        client_id=kwargs["client_id"],
        auth_domain=kwargs["auth_domain"],
        client_secret_name=kwargs.get("client_secret_name"),
        client_secret_project=kwargs.get("client_secret_project"),
        client_secret_stdin=secret_val is not None,
    )
    return cmd_configure_google_idp(
        client, ns, stdin_stream=_io.StringIO(secret_val) if secret_val is not None else None
    )


def list_authorized_domains(client: GcpRestClient, *, project: str) -> list[str]:
    """Direct Python entrypoint returning current live ``authorizedDomains``."""
    return [str(d) for d in cmd_list_authorized_domains(client, argparse.Namespace(project=project)).get("authorized_domains", [])]


def remove_authorized_domains(
    client: GcpRestClient, *, project: str, manifest_file: Path, assume_yes: bool = False
) -> dict[str, Any]:
    """Direct Python entrypoint for ``remove-authorized-domains``."""
    return cmd_remove_authorized_domains(
        client, argparse.Namespace(project=project, manifest_file=str(manifest_file), domains=None, yes=assume_yes)
    )


def list_users(client: GcpRestClient, *, project: str, tenant_id: str) -> list[dict[str, Any]]:
    """Direct Python entrypoint returning masked tenant users."""
    return list(cmd_list_users(client, argparse.Namespace(project=project, tenant_id=tenant_id)).get("users", []))


def delete_user(
    client: GcpRestClient, *, project: str, tenant_id: str, uid: str, assume_yes: bool = False
) -> dict[str, Any]:
    """Direct Python entrypoint deleting a tenant user by UID."""
    return cmd_delete_user(
        client,
        argparse.Namespace(project=project, tenant_id=tenant_id, uid=uid, email_file=None, email_stdin=False, yes=assume_yes),
    )


def delete_tenant(
    client: GcpRestClient, *, project: str, tenant_id: str, manifest_file: Path, assume_yes: bool = False
) -> dict[str, Any]:
    """Direct Python entrypoint deleting a manifest-owned tenant."""
    return cmd_delete_tenant(
        client,
        argparse.Namespace(project=project, tenant_id=tenant_id, manifest_file=str(manifest_file), force_reused=False, yes=assume_yes),
    )


def cmd_set_iap_gcip(client: GcpRestClient, args: argparse.Namespace) -> dict[str, Any]:
    """Configure Cloud Run Direct IAP ``gcipSettings`` via scoped ``updateMask``."""
    project = validate_project_id(args.project)
    project_number = validate_project_number(args.project_number)
    region = validate_region(args.region)
    service = validate_service_name(args.service)
    tenant_id = validate_tenant_id(args.tenant_id)
    login_page_uri = validate_login_page_uri(args.login_page_uri)

    resource_name = _iap_cloud_run_resource_name(project_number, region, service)
    url = f"{IAP_V1_BASE}/{resource_name}:iapSettings"

    backup_path: Path | None = None
    if args.backup_file is not None:
        backup_path = _require_non_blank_path(args.backup_file, "--backup-file")
        if backup_path.exists():
            _validate_existing_backup(
                backup_path,
                expected_resource_name=resource_name,
                label="--backup-file",
            )

    before = client.request_json("GET", url)
    assert before is not None
    if backup_path is not None:
        _persist_backup_if_absent(
            backup_path,
            before,
            expected_resource_name=resource_name,
            label="--backup-file",
        )
    _assert_iap_compatible_for_gcip(before)

    client.request_json(
        "PATCH",
        url,
        params={"updateMask": IAP_GCIP_UPDATE_MASK},
        json_body={
            "name": resource_name,
            "accessSettings": {
                "gcipSettings": {
                    "tenantIds": [tenant_id],
                    "loginPageUri": login_page_uri,
                }
            },
        },
    )

    after = client.request_json("GET", url)
    assert after is not None
    after_access = after.get("accessSettings")
    after_gcip = (
        after_access.get("gcipSettings") if isinstance(after_access, Mapping) else None
    )
    if not isinstance(after_gcip, Mapping):
        raise GcipCliError("IAP read-back verification failed: gcipSettings missing")
    if after_gcip.get("tenantIds") != [tenant_id]:
        raise GcipCliError("IAP read-back verification failed: tenantIds mismatch")
    if after_gcip.get("loginPageUri") != login_page_uri:
        raise GcipCliError("IAP read-back verification failed: loginPageUri mismatch")
    _assert_unrelated_iap_fields_preserved(before, after)

    return {
        "project": project,
        "project_number": project_number,
        "resource": resource_name,
        "gcip_enabled": True,
        "tenant_id": tenant_id,
    }


def cmd_clear_iap_gcip(
    client: GcpRestClient,
    args: argparse.Namespace,
    *,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Clear Cloud Run Direct IAP ``gcipSettings`` via scoped ``updateMask`` for IAM rollback."""
    project = validate_project_id(args.project)
    project_number = validate_project_number(args.project_number)
    region = validate_region(args.region)
    service = validate_service_name(args.service)

    backup_path: Path | None = None
    if args.backup_file is not None:
        backup_path = _require_non_blank_path(args.backup_file, "--backup-file")

    require_confirmation(
        f"clearing IAP gcipSettings on Cloud Run service '{service}' "
        f"(region '{region}', project '{project}', project_number '{project_number}')",
        assume_yes=args.yes,
        stdin_stream=stdin_stream,
    )

    resource_name = _iap_cloud_run_resource_name(project_number, region, service)
    url = f"{IAP_V1_BASE}/{resource_name}:iapSettings"

    if backup_path is not None and backup_path.exists():
        _validate_existing_backup(
            backup_path,
            expected_resource_name=resource_name,
            label="--backup-file",
        )

    before = client.request_json("GET", url)
    assert before is not None
    if backup_path is not None:
        _persist_backup_if_absent(
            backup_path,
            before,
            expected_resource_name=resource_name,
            label="--backup-file",
        )
    _assert_iap_compatible_for_gcip(before)

    client.request_json(
        "PATCH",
        url,
        params={"updateMask": IAP_GCIP_UPDATE_MASK},
        json_body={
            "name": resource_name,
            "accessSettings": {
                "gcipSettings": {
                    "tenantIds": [],
                }
            },
        },
    )

    after = client.request_json("GET", url)
    assert after is not None
    after_access = after.get("accessSettings")
    after_gcip = (
        after_access.get("gcipSettings") if isinstance(after_access, Mapping) else {}
    )
    if isinstance(after_gcip, Mapping):
        if after_gcip.get("tenantIds") or after_gcip.get("loginPageUri"):
            raise GcipCliError("IAP read-back verification failed: gcipSettings still populated")
    _assert_unrelated_iap_fields_preserved(before, after)

    return {
        "project": project,
        "project_number": project_number,
        "resource": resource_name,
        "gcip_enabled": False,
    }


def _add_email_input_args(parser: argparse.ArgumentParser) -> None:
    """Attach private email-input flags (file or stdin, never raw CLI argv)."""
    parser.add_argument(
        "--email-file",
        help="Path to a 0600 file outside cloudbank/ containing reviewer email(s), or '-' for stdin.",
    )
    parser.add_argument(
        "--email-stdin",
        action="store_true",
        help="Read reviewer email address(es) from stdin.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for Identity Platform and IAP GCIP management."""
    parser = argparse.ArgumentParser(
        prog="manage_gcip_users.py",
        description="Manage Identity Platform tenants, reviewer accounts, and Cloud Run IAP GCIP settings.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ensure = sub.add_parser("ensure-tenant", help="Enable multi-tenancy, add domains, and harden a tenant.")
    p_ensure.add_argument("--project", required=True, help="GCP project ID.")
    p_ensure.add_argument("--display-name", default="cloudbank-external-reviewers", help="Tenant display name.")
    p_ensure.add_argument("--tenant-id", help="Optional existing tenant ID to adopt and patch.")
    p_ensure.add_argument("--authorized-domains", required=True, help="Comma-separated deployment hostnames to add.")
    p_ensure.add_argument("--backup-file", required=True, help="Path for 0600 initial project config backup.")
    p_ensure.add_argument("--manifest-file", required=True, help="Path for 0600 deployment delta manifest.")

    p_list_dom = sub.add_parser(
        "list-authorized-domains", help="List current Identity Platform authorizedDomains."
    )
    p_list_dom.add_argument("--project", required=True, help="GCP project ID.")

    p_rem_dom = sub.add_parser("remove-authorized-domains", help="Remove only deployment-added authorized domains.")
    p_rem_dom.add_argument("--project", required=True, help="GCP project ID.")
    p_rem_dom.add_argument("--manifest-file", help="Path to 0600 deployment delta manifest.")
    p_rem_dom.add_argument("--domains", help="Optional comma-separated explicit hostnames to remove.")
    p_rem_dom.add_argument("-y", "--yes", action="store_true", help="Confirm without TTY prompt.")

    p_idp = sub.add_parser("configure-google-idp", help="Enable google.com IdP on a tenant.")
    p_idp.add_argument("--project", required=True, help="GCP project ID.")
    p_idp.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_idp.add_argument("--client-id", required=True, help="OAuth 2.0 Web client ID.")
    p_idp.add_argument("--auth-domain", required=True, help="Hosting auth domain for redirect URI output.")
    p_idp.add_argument("--client-secret-stdin", action="store_true", help="Read OAuth client secret from stdin.")
    p_idp.add_argument("--client-secret-name", help="Secret Manager secret name holding the OAuth client secret.")
    p_idp.add_argument("--client-secret-project", help="Optional GCP project holding the Secret Manager secret.")

    p_prov = sub.add_parser("provision-user", help="Create Email/Password reviewer(s) and send PASSWORD_RESET email.")
    p_prov.add_argument("--project", required=True, help="GCP project ID.")
    p_prov.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_prov.add_argument("--display-name", default="", help="Optional display name (single-user invocations only).")
    _add_email_input_args(p_prov)

    p_prov_g = sub.add_parser("provision-google-user", help="Pre-provision unverified tenant record for Google Sign-In.")
    p_prov_g.add_argument("--project", required=True, help="GCP project ID.")
    p_prov_g.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_prov_g.add_argument("--display-name", default="", help="Optional display name (single-user invocations only).")
    _add_email_input_args(p_prov_g)

    p_reset = sub.add_parser("send-reset", help="Send PASSWORD_RESET email with returnOobLink=false.")
    p_reset.add_argument("--project", required=True, help="GCP project ID.")
    p_reset.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    _add_email_input_args(p_reset)

    p_list = sub.add_parser("list-users", help="List tenant users with masked email addresses.")
    p_list.add_argument("--project", required=True, help="GCP project ID.")
    p_list.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")

    p_dis = sub.add_parser("disable-user", help="Disable a tenant user account.")
    p_dis.add_argument("--project", required=True, help="GCP project ID.")
    p_dis.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_dis.add_argument("--uid", help="Target user localId.")
    _add_email_input_args(p_dis)
    p_dis.add_argument("-y", "--yes", action="store_true", help="Confirm without TTY prompt.")

    p_del_u = sub.add_parser("delete-user", help="Delete a tenant user account.")
    p_del_u.add_argument("--project", required=True, help="GCP project ID.")
    p_del_u.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_del_u.add_argument("--uid", help="Target user localId.")
    _add_email_input_args(p_del_u)
    p_del_u.add_argument("-y", "--yes", action="store_true", help="Confirm without TTY prompt.")

    p_del_t = sub.add_parser("delete-tenant", help="Delete an Identity Platform tenant.")
    p_del_t.add_argument("--project", required=True, help="GCP project ID.")
    p_del_t.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_del_t.add_argument("--manifest-file", help="Optional manifest path to verify tenant ownership.")
    p_del_t.add_argument("--force-reused", action="store_true", help="Allow deleting a manifest-marked reused tenant.")
    p_del_t.add_argument("-y", "--yes", action="store_true", help="Confirm without TTY prompt.")

    p_set_iap = sub.add_parser("set-iap-gcip", help="Enable gcipSettings on Cloud Run Direct IAP via updateMask.")
    p_set_iap.add_argument("--project", required=True, help="GCP quota project ID.")
    p_set_iap.add_argument("--project-number", required=True, help="Numeric GCP project number.")
    p_set_iap.add_argument("--region", required=True, help="Cloud Run region.")
    p_set_iap.add_argument("--service", required=True, help="Cloud Run service name.")
    p_set_iap.add_argument("--tenant-id", required=True, help="Identity Platform tenant ID.")
    p_set_iap.add_argument("--login-page-uri", required=True, help="HTTPS Hosting login page URI with apiKey.")
    p_set_iap.add_argument("--backup-file", help="Optional path for 0600 pre-change IAP settings backup.")

    p_clr_iap = sub.add_parser("clear-iap-gcip", help="Clear gcipSettings on Cloud Run Direct IAP via updateMask.")
    p_clr_iap.add_argument("--project", required=True, help="GCP quota project ID.")
    p_clr_iap.add_argument("--project-number", required=True, help="Numeric GCP project number.")
    p_clr_iap.add_argument("--region", required=True, help="Cloud Run region.")
    p_clr_iap.add_argument("--service", required=True, help="Cloud Run service name.")
    p_clr_iap.add_argument("--backup-file", help="Optional path for 0600 pre-change IAP settings backup.")
    p_clr_iap.add_argument("-y", "--yes", action="store_true", help="Confirm without TTY prompt.")

    return parser


def _reject_private_argv_flags(argv: Sequence[str]) -> None:
    """Fail fast with a value-free error if private secrets or emails appear in argv."""
    reject_forbidden_argv_flags(
        argv,
        _FORBIDDEN_PRIVATE_ARGV_FLAGS,
        "pass private emails via --email-file / --email-stdin and OAuth secrets via "
        "--client-secret-stdin / --client-secret-name",
    )


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    client: GcpRestClient | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
) -> int:
    """Parse arguments, dispatch the selected subcommand, and print redacted JSON."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    _reject_private_argv_flags(raw_args)
    args = build_parser().parse_args(raw_args)
    project = validate_project_id(args.project)
    rest_client = client if client is not None else GcpRestClient(quota_project=project)

    handlers: dict[str, Callable[[], dict[str, Any]]] = {
        "ensure-tenant": lambda: cmd_ensure_tenant(rest_client, args),
        "list-authorized-domains": lambda: cmd_list_authorized_domains(rest_client, args),
        "remove-authorized-domains": lambda: cmd_remove_authorized_domains(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "configure-google-idp": lambda: cmd_configure_google_idp(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "provision-user": lambda: cmd_provision_user(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "provision-google-user": lambda: cmd_provision_google_user(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "send-reset": lambda: cmd_send_reset(rest_client, args, stdin_stream=stdin_stream),
        "list-users": lambda: cmd_list_users(rest_client, args),
        "disable-user": lambda: cmd_disable_user(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "delete-user": lambda: cmd_delete_user(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "delete-tenant": lambda: cmd_delete_tenant(
            rest_client, args, stdin_stream=stdin_stream
        ),
        "set-iap-gcip": lambda: cmd_set_iap_gcip(rest_client, args),
        "clear-iap-gcip": lambda: cmd_clear_iap_gcip(
            rest_client, args, stdin_stream=stdin_stream
        ),
    }
    result = handlers[args.command]()
    out = stdout_stream if stdout_stream is not None else sys.stdout
    out.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return 0


def main() -> None:
    """CLI entrypoint printing only redacted error messages on failure."""
    try:
        raise SystemExit(run_cli())
    except GcipCliError as exc:
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
