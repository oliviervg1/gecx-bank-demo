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

"""Manage CX Agent Studio (GECX) application imports, versions, and deployments.

Project-specific values come from ``CLOUDBANK_*`` environment overrides or the
workspace's ``gecx-config.json`` (falling back to ``gecx-config.example.json``);
see ``gecx_workspace.py``. CXAS APIs are driven through the ``cxas_scrapi`` SDK.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gecx_workspace import (  # noqa: E402
    Workspace,
    add_config_argument,
    load_workspace,
)

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

# Root entries uploaded in a CXAS bundle archive; local scratch files stay local.
APP_BUNDLE_ROOTS = (
    "app.json",
    "app.yaml",
    "global_instruction.txt",
    "environment.json",
    "agents",
    "tools",
    "toolsets",
    "examples",
    "guardrails",
    "evaluations",
    "evaluationDatasets",
    "evaluationExpectations",
)
APP_BUNDLE_WRAPPER = "agent"
_SYSTEM_TOOL_NAMES = frozenset({"end_session", "transfer_to_agent"})
_MAPS_TOOLSET_RELPATH = Path("toolsets/google_maps/google_maps.json")
_RESERVED_VERSION_NAMES = frozenset({"", "prod", "production", "dev"})
_APP_RESOURCE_RE = re.compile(
    r"\Aprojects/(?P<project>[^/]+)/locations/(?P<location>[^/]+)/apps/(?P<app_id>[^/]+)\Z"
)
# User-managed GCP service account email, supporting both standard and domain-scoped projects
# (e.g. account-id@my-proj.iam.gserviceaccount.com or account-id@my-proj.example.com.iam.gserviceaccount.com).
_SERVICE_ACCOUNT_EMAIL_RE = re.compile(
    r"\A[a-z][a-z0-9-]{4,28}[a-z0-9]@"
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.iam\.gserviceaccount\.com\Z"
)


def apps_client(ws: Workspace) -> Any:
    """Return an SDK ``Apps`` client for the workspace's project and location."""
    from cxas_scrapi.core.apps import Apps

    return Apps(project_id=ws.project_id, location=ws.location)


def tools_client(app_resource: str) -> Any:
    """Return an SDK ``Tools`` client scoped to ``app_resource``."""
    from cxas_scrapi.core.tools import Tools

    return Tools(app_name=app_resource)


def evaluations_client(app_resource: str) -> Any:
    """Return an SDK ``Evaluations`` client scoped to ``app_resource``."""
    from cxas_scrapi.core.evaluations import Evaluations

    return Evaluations(app_name=app_resource)


def _lookup_authoritative_project_number(ws: Workspace) -> str | None:
    """Resolve the numeric project number authoritatively for ``ws.project_id``."""
    try:
        app = apps_client(ws).get_app(ws.prod_app_resource)
        raw_name = str(getattr(app, "name", "") or "")
        match = _APP_RESOURCE_RE.fullmatch(raw_name)
        if (
            match
            and match.group("project").isdigit()
            and match.group("location") == ws.location
            and match.group("app_id") == ws.prod_app_id
        ):
            return match.group("project")
    except Exception:
        pass

    try:
        import google.auth
        import requests
        from google.auth.transport.requests import Request

        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        creds.refresh(Request())
        resp = requests.get(
            f"https://cloudresourcemanager.googleapis.com/v1/projects/{ws.project_id}",
            headers={"Authorization": f"Bearer {creds.token}"},
            timeout=10,
        )
        if resp.ok:
            data = resp.json()
            if (
                isinstance(data, dict)
                and str(data.get("projectId") or "") == ws.project_id
                and str(data.get("projectNumber") or "").isdigit()
            ):
                return str(data["projectNumber"])
    except Exception:
        pass
    return None


def resolve_project_number(ws: Workspace) -> str | None:
    """Return the authoritatively verified numeric project number for ``ws.project_id``."""
    auth_num = _lookup_authoritative_project_number(ws)
    hints = [
        str(ws.raw.get("gcp_project_number") or "").strip(),
        os.environ.get("CLOUDBANK_GCP_PROJECT_NUMBER", "").strip(),
    ]
    for hint in hints:
        if not hint:
            continue
        if not hint.isdigit():
            raise ValueError(
                f"Configured project number hint {hint!r} must be numeric."
            )
        if auth_num is not None and hint != auth_num:
            raise ValueError(
                f"Configured project number hint {hint!r} disagrees with authoritative "
                f"project number {auth_num!r} for project '{ws.project_id}'."
            )
    return auth_num


def expected_bundle_tool_names(app_dir: Path) -> set[str]:
    """Return the set of custom tool and toolset display names in ``app_dir``."""
    names: set[str] = set()
    for subdir_name in ("tools", "toolsets"):
        root = app_dir / subdir_name
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            manifest = entry / f"{entry.name}.json"
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                names.add(
                    str(data.get("displayName") or data.get("name") or entry.name)
                )
    return names


def _tool_identifier(tool_obj: Any) -> str:
    """Extract display_name or trailing resource name from a ListTools item."""
    try:
        display = str(tool_obj.display_name or "")
    except AttributeError:
        display = ""
    if display:
        return display
    try:
        raw_name = str(tool_obj.name or "")
    except AttributeError:
        raw_name = ""
    return raw_name.rsplit("/", 1)[-1]


def _is_toolset_resource(tool_obj: Any) -> bool:
    """Return True when ``tool_obj`` is a CXAS Toolset rather than a Tool."""
    try:
        from google.cloud.ces_v1beta import types as ces_types
    except ImportError:
        ces_types = None
    if ces_types is not None and isinstance(tool_obj, ces_types.Toolset):
        return True
    try:
        raw_name = str(tool_obj.name or "")
    except AttributeError:
        raw_name = ""
    return "/toolsets/" in raw_name


def _is_system_tool(tool_obj: Any) -> bool:
    """Return True for platform built-in system tools returned by ListTools."""
    if _is_toolset_resource(tool_obj):
        return False
    try:
        if "system_tool" in tool_obj:
            return True
    except (TypeError, AttributeError):
        try:
            if tool_obj.system_tool is not None:
                return True
        except AttributeError:
            pass
    return _tool_identifier(tool_obj) in _SYSTEM_TOOL_NAMES


def is_golden_evaluation(ev: Any) -> bool:
    """Return True when ``ev`` is a golden evaluation (not a scenario)."""
    pb = getattr(ev, "_pb", None)
    if pb is not None and hasattr(pb, "WhichOneof"):
        try:
            return pb.WhichOneof("inputs") == "golden"
        except ValueError:
            pass
    scenario = getattr(ev, "scenario", None)
    golden = getattr(ev, "golden", None)
    if scenario is not None and bool(scenario):
        return False
    if golden is not None:
        return bool(golden)
    return False


def list_active_evaluation_runs(app_resource: str) -> list[Any]:
    """Return all RUNNING or QUEUED evaluation runs currently active on ``app_resource``."""
    ev_client = evaluations_client(app_resource)
    active: list[Any] = []
    for run in ev_client.client.list_evaluation_runs(parent=app_resource):
        state_obj = getattr(run, "state", None)
        state_name = getattr(state_obj, "name", str(state_obj or ""))
        if state_name in ("RUNNING", "QUEUED"):
            active.append(run)
    return active


def ensure_no_active_runs(
    app_resource: str,
    *,
    force_active_runs: bool = False,
    operation_label: str = "destructive operation",
) -> None:
    """Abort when RUNNING/QUEUED evaluation runs exist unless ``force_active_runs`` is set."""
    active = list_active_evaluation_runs(app_resource)
    if not active:
        return
    run_ids = [str(getattr(r, "name", "")).rsplit("/", 1)[-1] for r in active]
    if force_active_runs:
        logger.warning(
            "Proceeding with %s on %s despite %d active evaluation run(s): %s",
            operation_label,
            app_resource,
            len(active),
            ", ".join(run_ids),
        )
        return
    raise RuntimeError(
        f"Refusing {operation_label} on '{app_resource}': {len(active)} active "
        f"RUNNING/QUEUED evaluation run(s) detected ({', '.join(run_ids)}). "
        "Wait for them to finish or pass --force-active-runs to override."
    )


def verify_expected_tools(ws: Workspace, app_resource: str) -> None:
    """Verify remote tool declarations match ``ws.app_dir`` with zero orphans."""
    expected = expected_bundle_tool_names(ws.app_dir)
    remote_items = tools_client(app_resource).list_tools()
    remote_names = {
        _tool_identifier(item)
        for item in remote_items
        if not _is_system_tool(item)
    }
    missing = sorted(expected - remote_names)
    orphans = sorted(remote_names - expected)
    if missing or orphans:
        parts = []
        if missing:
            parts.append(f"missing={missing}")
        if orphans:
            parts.append(f"orphans={orphans}")
        raise RuntimeError(
            f"Tool declaration mismatch on '{app_resource}': " + ", ".join(parts)
        )
    logger.info(
        "Verified %d expected tool declarations on %s: %s",
        len(expected),
        app_resource,
        ", ".join(sorted(expected)),
    )


def _canonicalize_workspace_resource(ws: Workspace, resource: str) -> str:
    """Validate that ``resource`` belongs to ``ws.project_id`` and ``ws.location``."""
    match = _APP_RESOURCE_RE.fullmatch(resource)
    if not match:
        raise ValueError(
            f"Malformed CXAS app resource '{resource}'; expected "
            f"'projects/{ws.project_id}/locations/{ws.location}/apps/<app-id>'."
        )
    proj = match.group("project")
    loc = match.group("location")
    app_id = match.group("app_id")
    if loc != ws.location:
        raise ValueError(
            f"Target location '{loc}' in '{resource}' does not match workspace location '{ws.location}'."
        )
    if proj == ws.project_id:
        return ws.app_resource(app_id)
    if proj.isdigit():
        expected_num = resolve_project_number(ws)
        if expected_num and proj == expected_num:
            return ws.app_resource(app_id)
        raise ValueError(
            f"Numeric project '{proj}' in '{resource}' does not match verified project "
            f"number for '{ws.project_id}' ({expected_num or 'unresolved'})."
        )
    raise ValueError(
        f"Target project '{proj}' in '{resource}' does not match workspace project '{ws.project_id}'."
    )


def find_app_resource(ws: Workspace, display_name: str) -> str | None:
    """Look up full CXAS app resource name from its display name."""
    app = apps_client(ws).get_app_by_display_name(display_name)
    if not app:
        return None
    raw_name = str(app.name)
    match = _APP_RESOURCE_RE.fullmatch(raw_name)
    if not match:
        raise ValueError(f"Unexpected app resource returned by API: '{raw_name}'")
    if match.group("location") != ws.location:
        raise ValueError(
            f"App '{display_name}' is in location '{match.group('location')}', "
            f"expected '{ws.location}'."
        )
    return ws.app_resource(match.group("app_id"))


def _bundle_files(app_dir: Path) -> list[Path]:
    """Return every file uploaded from ``app_dir`` in deterministic order."""
    files: list[Path] = []
    for root in APP_BUNDLE_ROOTS:
        path = app_dir / root
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(
                sorted(
                    p
                    for p in path.rglob("*")
                    if p.is_file() and "__pycache__" not in p.parts
                )
            )
    return files


def _validate_maps_mcp_service_account(sa_email: str) -> str:
    """Validate a user-managed GCP service account email before injecting into the zip."""
    raw = sa_email or ""
    if any(ch in raw for ch in ("\r", "\n", "\t")):
        raise RuntimeError(
            "Valid dedicated user-managed maps_mcp_service_account "
            "(<account-id>@<project-id>.iam.gserviceaccount.com) must not contain control characters."
        )
    cleaned = raw.strip()
    if (
        not cleaned
        or cleaned.startswith("<")
        or cleaned.endswith(">")
        or not _SERVICE_ACCOUNT_EMAIL_RE.fullmatch(cleaned)
    ):
        raise RuntimeError(
            "Valid dedicated user-managed maps_mcp_service_account "
            "(<account-id>@<project-id>.iam.gserviceaccount.com) is required via "
            "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT or cloudbank/gecx-config.json when "
            "packaging toolsets/google_maps/google_maps.json."
        )
    return cleaned


def zip_app_bundle(
    app_dir: Path,
    display_name: str,
    *,
    maps_mcp_service_account: str = "",
) -> bytes:
    """Zip the app bundle with displayName and Maps MCP SA overridden in-memory only."""
    app_json_path = app_dir / "app.json"
    maps_toolset_path = app_dir / _MAPS_TOOLSET_RELPATH
    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
    ) as archive:
        for path in _bundle_files(app_dir):
            arcname = f"{APP_BUNDLE_WRAPPER}/{path.relative_to(app_dir).as_posix()}"
            if path == app_json_path:
                app_data = json.loads(path.read_text(encoding="utf-8"))
                app_data["displayName"] = display_name
                archive.writestr(
                    arcname,
                    json.dumps(app_data, indent=2, ensure_ascii=False) + "\n",
                )
            elif path == maps_toolset_path:
                sa_email = _validate_maps_mcp_service_account(maps_mcp_service_account)
                ts_data = json.loads(path.read_text(encoding="utf-8"))
                mcp_cfg = ts_data.get("mcpToolset")
                if not isinstance(mcp_cfg, dict):
                    raise RuntimeError(
                        f"Missing mcpToolset object in {maps_toolset_path}"
                    )
                auth_cfg = mcp_cfg.get("apiAuthentication")
                if not isinstance(auth_cfg, dict) or not isinstance(
                    auth_cfg.get("serviceAccountAuthConfig"), dict
                ):
                    raise RuntimeError(
                        f"Missing mcpToolset.apiAuthentication.serviceAccountAuthConfig in {maps_toolset_path}"
                    )
                auth_cfg["serviceAccountAuthConfig"]["serviceAccount"] = sa_email
                archive.writestr(
                    arcname,
                    json.dumps(ts_data, indent=2, ensure_ascii=False) + "\n",
                )
            else:
                archive.write(path, arcname)
    return buffer.getvalue()


def _log_overwrite_evaluation_inventory(app_resource: str) -> None:
    """Log the full remote evaluation inventory that OVERWRITE import will clear."""
    existing = list(evaluations_client(app_resource).list_evaluations(app_resource))
    if not existing:
        logger.info("   Remote evaluation inventory on %s: 0 evaluation(s).", app_resource)
        return
    goldens = [ev for ev in existing if is_golden_evaluation(ev)]
    non_goldens = [ev for ev in existing if not is_golden_evaluation(ev)]
    all_names = ", ".join(sorted(str(ev.display_name) for ev in existing))
    logger.info(
        "   Remote evaluation inventory on %s to be cleared by OVERWRITE: "
        "%d total (%d golden, %d non-golden/scenario): %s",
        app_resource,
        len(existing),
        len(goldens),
        len(non_goldens),
        all_names,
    )
    if non_goldens:
        names = ", ".join(sorted(str(ev.display_name) for ev in non_goldens))
        logger.warning(
            "   OVERWRITE will also clear %d non-golden evaluation(s): %s",
            len(non_goldens),
            names,
        )


def push_app(
    ws: Workspace,
    app_resource: str,
    display_name: str,
    *,
    force_active_runs: bool = False,
    _inventory_logged: bool = False,
) -> None:
    """Import the workspace's app bundle over ``app_resource`` using OVERWRITE.

    Validates bundle packaging first, logs the remote evaluation inventory
    impacted by OVERWRITE, runs a final active-run gate immediately before
    ``import_app`` (unless ``force_active_runs`` is True), and raises
    ``RuntimeError`` on any import warnings or remote tool declaration mismatch.
    """
    canonical_resource = _canonicalize_workspace_resource(ws, app_resource)
    logger.info("==> Deploying %s to %s (displayName='%s')...", ws.app_dir, canonical_resource, display_name)
    content = zip_app_bundle(
        ws.app_dir,
        display_name,
        maps_mcp_service_account=ws.maps_mcp_service_account,
    )
    if not _inventory_logged:
        _log_overwrite_evaluation_inventory(canonical_resource)
    ensure_no_active_runs(
        canonical_resource,
        force_active_runs=force_active_runs,
        operation_label="OVERWRITE import",
    )
    resp = (
        apps_client(ws)
        .import_app(
            canonical_resource, app_content=content, conflict_strategy="OVERWRITE"
        )
        .result()
    )
    warnings = list(resp.warnings) if resp is not None and resp.warnings else []
    if warnings:
        for warning in warnings:
            logger.error("Import warning on '%s': %s", display_name, warning)
        raise RuntimeError(
            f"Import of '{display_name}' reported {len(warnings)} warning(s): "
            + "; ".join(str(w) for w in warnings)
        )
    logger.info("Pushed app bundle as '%s'.", display_name)
    verify_expected_tools(ws, canonical_resource)


def resolve_app_resource(ws: Workspace, target: str | None = None) -> str:
    """Resolve ``target`` into a workspace-bound canonical CXAS app resource name."""
    if target is None:
        return ws.prod_app_resource
    cleaned = target.strip()
    if not cleaned:
        raise ValueError("Target app resource or alias must not be empty.")
    if cleaned in ("prod", "production"):
        return ws.prod_app_resource
    if cleaned == "dev":
        if ws.dev_app_id:
            return ws.app_resource(ws.dev_app_id)
        found = find_app_resource(ws, ws.dev_display_name)
        if found:
            return found
        raise RuntimeError("Could not find dev app resource.")
    if cleaned.startswith("projects/"):
        return _canonicalize_workspace_resource(ws, cleaned)
    if re.match(r"^[0-9a-fA-F-]{36}$", cleaned):
        return ws.app_resource(cleaned)
    app_res = find_app_resource(ws, cleaned)
    if not app_res:
        raise RuntimeError(f"Could not find app resource for: {cleaned}")
    return app_res


def list_versions(ws: Workspace, app_resource: str | None = None) -> None:
    """List immutable versions for the specified CXAS application."""
    app_res = resolve_app_resource(ws, app_resource)
    logger.info("Listing versions for app: %s", app_res)
    from cxas_scrapi.core.versions import Versions

    v_client = Versions(app_name=app_res)
    versions = v_client.list_versions()
    if not versions:
        logger.info("No versions found for %s.", app_res)
        return
    logger.info("%-40s | %-30s | %s", "VERSION ID", "DISPLAY NAME", "CREATED AT")
    logger.info("-" * 95)
    for v in versions:
        v_id = v.name.split("/")[-1]
        logger.info(
            "%-40s | %-30s | %s", v_id, v.display_name or "(none)", v.create_time
        )


def create_version(
    ws: Workspace,
    version_name: str,
    description: str = "",
    app_resource: str | None = None,
) -> str:
    """Create an immutable version snapshot from the current CXAS draft."""
    app_res = resolve_app_resource(ws, app_resource)
    logger.info("Creating immutable version '%s' on %s...", version_name, app_res)
    from cxas_scrapi.core.versions import Versions

    v_client = Versions(app_name=app_res)
    created = v_client.create_version(
        display_name=version_name, description=description
    )
    logger.info("Version created successfully: %s", created.name)
    returned_name = created.display_name
    if returned_name and returned_name != version_name:
        logger.warning(
            "The app is unchanged since the latest snapshot, so CXAS returned "
            "existing version '%s' (%s) instead of creating '%s'.",
            returned_name,
            created.name,
            version_name,
        )
    out_file = os.environ.get("VERSION_RESOURCE_FILE")
    if out_file:
        Path(out_file).write_text(created.name, encoding="utf-8")
    return str(created.name)


def list_deployments(ws: Workspace, app_resource: str | None = None) -> None:
    """List active deployments and traffic routing for the CXAS app."""
    app_res = resolve_app_resource(ws, app_resource)
    logger.info("Listing deployments for app: %s", app_res)
    from cxas_scrapi.core.deployments import Deployments

    d_client = Deployments(app_name=app_res)
    deployments = d_client.list_deployments()
    if not deployments:
        logger.info("No active deployments found for %s.", app_res)
        return
    for d in deployments:
        dep_id = d.name.split("/")[-1]
        channel_type = d.channel_profile.channel_type or "UNKNOWN"
        logger.info(
            "Deployment: %s (%s)", dep_id, d.display_name or "(no display name)"
        )
        logger.info("  Resource    : %s", d.name)
        logger.info("  Channel Type: %s", channel_type)
        logger.info("  Target Ver  : %s", d.app_version)
        if d.experiment_config and d.experiment_config.version_release:
            logger.info("  Traffic Split:")
            for alloc in d.experiment_config.version_release.traffic_allocations:
                logger.info(
                    "    - %s: %s%%",
                    alloc.app_version.split("/")[-1],
                    alloc.traffic_percentage,
                )
        logger.info("  -------------------------------------------------------------")


def create_deployment(
    ws: Workspace,
    deployment_id: str,
    version: str,
    channel_type: str,
    display_name: str | None = None,
    app_resource: str | None = None,
) -> str:
    """Create a channel deployment pointing to a specific CXAS app version."""
    clean_channel = (channel_type or "").strip()
    if not clean_channel:
        raise ValueError("channel_type is required when creating a deployment.")
    app_res = resolve_app_resource(ws, app_resource)
    logger.info(
        "Creating deployment '%s' on %s (Channel: %s, Version: %s)...",
        deployment_id,
        app_res,
        clean_channel,
        version,
    )
    from cxas_scrapi.core.deployments import Deployments

    d_client = Deployments(app_name=app_res)
    v_target = (
        version
        if version.startswith("projects/")
        else f"{app_res}/versions/{version}"
    )
    d = d_client.create_deployment(
        deployment_id=deployment_id,
        display_name=display_name or deployment_id,
        app_version=v_target,
        channel_type=clean_channel,
        disable_barge_in_control=False,
        disable_dtmf=False,
    )
    logger.info("Deployment created: %s", d.name)
    return str(d.name)


def resolve_deployment_id(
    ws: Workspace,
    deployment_id: str | None = None,
    app_resource: str | None = None,
) -> str:
    """Resolve deployment ID from arguments, gecx-config.json, or live deployments."""
    if deployment_id and deployment_id not in ("", "default", "auto"):
        return deployment_id
    if ws.deployed_channel_id:
        return ws.deployed_channel_id
    app_res = resolve_app_resource(ws, app_resource)
    from cxas_scrapi.core.deployments import Deployments

    d_client = Deployments(app_name=app_res)
    deps = d_client.list_deployments()
    if len(deps) == 1:
        return str(deps[0].name.split("/")[-1])
    raise ValueError(
        "No deployment_id specified and could not resolve deployed_channel_id from gecx-config.json."
    )


def resolve_version_resource(version: str, app_resource: str) -> str:
    """Resolve a version string (full resource, UUID, or display name) to a resource name."""
    if version.startswith("projects/"):
        return version
    from cxas_scrapi.core.versions import Versions

    v_client = Versions(app_name=app_resource)
    try:
        versions = v_client.list_versions()
        for v in versions:
            v_id = v.name.split("/")[-1]
            if version in (v_id, v.display_name):
                return str(v.name)
    except Exception as e:
        logger.warning("Could not list versions to resolve '%s': %s", version, e)
    return f"{app_resource}/versions/{version}"


def promote_deployment(
    ws: Workspace,
    deployment_id: str | None = None,
    version: str | None = None,
    traffic_split_str: str | None = None,
    app_resource: str | None = None,
) -> None:
    """Promote live traffic on a deployment to a new version or canary split."""
    app_res = resolve_app_resource(ws, app_resource)
    dep_id = resolve_deployment_id(ws, deployment_id, app_resource)
    logger.info("Promoting deployment '%s' on %s...", dep_id, app_res)
    from cxas_scrapi.core.deployments import Deployments

    d_client = Deployments(app_name=app_res)

    if traffic_split_str:
        traffic_split = {}
        for pair in traffic_split_str.split(","):
            ver, pct = pair.strip().split(":")
            traffic_split[ver] = int(pct)
        logger.info("   Applying canary traffic split: %s", traffic_split)
        d_client.update_deployment(deployment_id=dep_id, traffic_split=traffic_split)
    elif version:
        v_target = resolve_version_resource(version, app_res)
        current = next(
            (
                d.app_version
                for d in (d_client.list_deployments() or [])
                if d.name.endswith(f"/deployments/{dep_id}")
            ),
            "",
        )
        if current == v_target:
            logger.info(
                "Deployment '%s' already serves %s; nothing to promote.",
                dep_id,
                v_target,
            )
            return
        logger.info("   Switching 100%% traffic to version: %s", v_target)
        d_client.update_deployment(deployment_id=dep_id, app_version=v_target)
    else:
        raise ValueError(
            "Either version or traffic_split_str must be specified for promotion."
        )

    logger.info("Deployment '%s' promoted successfully.", dep_id)


USAGE_LINE = (
    "Usage: python manage_app.py [--config <gecx-config.json>] "
    "[push [target] [--yes] [--create-version] [--version-name NAME] [--force-active-runs]|"
    "resolve-resource|list-versions|create-version|list-deployments|"
    "create-deployment|promote] [args...]"
)


def _display_name_for_target(
    ws: Workspace, target: str | None, app_resource: str
) -> str:
    """Resolve the displayName written into the imported app archive without clobbering pilot names."""
    if app_resource == ws.prod_app_resource:
        return ws.app_name
    if target == "dev" or (ws.dev_app_id and app_resource == ws.app_resource(ws.dev_app_id)):
        return ws.dev_display_name
    if target and not target.startswith("projects/") and not re.match(
        r"^[0-9a-fA-F-]{36}$", target
    ):
        return target
    remote_app = apps_client(ws).get_app(app_resource)
    existing_name = str(getattr(remote_app, "display_name", "") or "").strip()
    if not existing_name:
        raise RuntimeError(
            f"Could not read existing display_name for explicit target '{app_resource}'; "
            "refusing to overwrite displayName with default app_name."
        )
    return existing_name


def validate_version_name(version_name: str) -> str:
    """Reject empty, option-like, or reserved target aliases passed as an explicit version name."""
    cleaned = (version_name or "").strip()
    if cleaned.lower() in _RESERVED_VERSION_NAMES or cleaned.startswith("-"):
        raise ValueError(
            f"Invalid version name '{version_name}': must be non-empty, must not start "
            "with '-', and must not be prod, production, or dev."
        )
    return cleaned


def confirm_prod_overwrite(
    ws: Workspace,
    app_resource: str,
    assume_yes: bool,
) -> None:
    """Require --yes or interactive TTY confirmation before overwriting prod_app_resource."""
    if app_resource != ws.prod_app_resource or assume_yes:
        return
    if not sys.stdin.isatty():
        raise RuntimeError(
            f"Refusing non-interactive full OVERWRITE of prod app '{app_resource}' "
            "(replaces entire app and clears remote evaluations): pass --yes to confirm."
        )
    sys.stderr.write(
        f"Confirm full OVERWRITE import to prod app '{ws.prod_app_id}' in project '{ws.project_id}' "
        "(replaces entire app and clears all remote evaluations)? [y/N]: "
    )
    sys.stderr.flush()
    reply = sys.stdin.readline().strip().lower()
    if reply not in ("y", "yes"):
        raise RuntimeError("Aborted prod OVERWRITE deployment.")


def _push_cli(ws: Workspace, args: argparse.Namespace) -> None:
    """Execute ``push [target] [--yes] [--create-version] [--version-name NAME] [--force-active-runs]``."""
    app_resource = resolve_app_resource(ws, args.target)
    logger.info("Resolved push target: %s", app_resource)
    explicit_version = (
        validate_version_name(args.version_name)
        if args.version_name is not None
        else None
    )
    _log_overwrite_evaluation_inventory(app_resource)
    confirm_prod_overwrite(ws, app_resource, bool(args.assume_yes))
    display_name = _display_name_for_target(ws, args.target, app_resource)
    push_app(
        ws,
        app_resource,
        display_name,
        force_active_runs=bool(args.force_active_runs),
        _inventory_logged=True,
    )
    if args.create_version or explicit_version is not None:
        version_name = explicit_version or datetime.now(UTC).strftime(
            "v-%Y%m%d-%H%M%S"
        )
        create_version(ws, version_name, app_resource=app_resource)


def _promote_cli(ws: Workspace, args: argparse.Namespace) -> None:
    """Execute ``promote <deployment-id> <version | v1:90,v2:10> [target]``."""
    if ":" in args.version_or_split:
        promote_deployment(
            ws,
            deployment_id=args.deployment_id,
            traffic_split_str=args.version_or_split,
            app_resource=args.target,
        )
    else:
        promote_deployment(
            ws,
            deployment_id=args.deployment_id,
            version=args.version_or_split,
            app_resource=args.target,
        )


def normalize_cli_argv(raw_args: list[str]) -> list[str]:
    """Translate ``--create-version=NAME`` into ``--create-version --version-name NAME``."""
    normalized: list[str] = []
    for arg in raw_args:
        if arg.startswith("--create-version="):
            value = arg.split("=", 1)[1]
            validate_version_name(value)
            normalized.extend(["--create-version", "--version-name", value])
        else:
            normalized.append(arg)
    return normalized


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI subcommand parser for manage_app.py."""
    parser = argparse.ArgumentParser(
        add_help=False, prog="manage_app.py", allow_abbrev=False
    )
    add_config_argument(parser)
    sub = parser.add_subparsers(dest="action")

    p_push = sub.add_parser("push", add_help=False, allow_abbrev=False)
    p_push.add_argument("target", nargs="?", default=None)
    p_push.add_argument(
        "-y",
        "--yes",
        dest="assume_yes",
        action="store_true",
        default=False,
    )
    p_push.add_argument(
        "--create-version",
        dest="create_version",
        action="store_true",
        default=False,
    )
    p_push.add_argument(
        "--version-name",
        dest="version_name",
        default=None,
    )
    p_push.add_argument(
        "--force-active-runs",
        dest="force_active_runs",
        action="store_true",
        default=False,
    )
    p_push.set_defaults(func=_push_cli)

    p_resolve = sub.add_parser("resolve-resource", add_help=False, allow_abbrev=False)
    p_resolve.add_argument("target", nargs="?", default=None)
    p_resolve.add_argument(
        "--show-overwrite-inventory",
        dest="show_overwrite_inventory",
        action="store_true",
        default=False,
    )

    def _resolve_cli(ws: Workspace, a: argparse.Namespace) -> None:
        res = resolve_app_resource(ws, a.target)
        if a.show_overwrite_inventory:
            _log_overwrite_evaluation_inventory(res)
        print(res)

    p_resolve.set_defaults(func=_resolve_cli)

    p_list_v = sub.add_parser("list-versions", add_help=False, allow_abbrev=False)
    p_list_v.add_argument("target", nargs="?", default=None)
    p_list_v.set_defaults(func=lambda ws, a: list_versions(ws, a.target))

    p_create_v = sub.add_parser("create-version", add_help=False, allow_abbrev=False)
    p_create_v.add_argument("version_name")
    p_create_v.add_argument("description", nargs="?", default="")
    p_create_v.add_argument("target", nargs="?", default=None)
    p_create_v.set_defaults(
        func=lambda ws, a: create_version(
            ws,
            validate_version_name(a.version_name),
            description=a.description,
            app_resource=a.target,
        )
    )

    p_list_d = sub.add_parser("list-deployments", add_help=False, allow_abbrev=False)
    p_list_d.add_argument("target", nargs="?", default=None)
    p_list_d.set_defaults(func=lambda ws, a: list_deployments(ws, a.target))

    p_create_d = sub.add_parser("create-deployment", add_help=False, allow_abbrev=False)
    p_create_d.add_argument("deployment_id")
    p_create_d.add_argument("version")
    p_create_d.add_argument("channel_type")
    p_create_d.add_argument("target", nargs="?", default=None)
    p_create_d.set_defaults(
        func=lambda ws, a: create_deployment(
            ws,
            a.deployment_id,
            a.version,
            channel_type=a.channel_type,
            app_resource=a.target,
        )
    )

    p_promote = sub.add_parser("promote", add_help=False, allow_abbrev=False)
    p_promote.add_argument("deployment_id")
    p_promote.add_argument("version_or_split")
    p_promote.add_argument("target", nargs="?", default=None)
    p_promote.set_defaults(func=_promote_cli)

    return parser


def _is_help_request(raw_args: list[str]) -> bool:
    """Return True only for intentional top-level or subcommand help flags, not option-like values."""
    if not raw_args:
        return False
    if raw_args[0] in ("help", "-h", "--help"):
        return True
    return (
        len(raw_args) == 2
        and raw_args[1] in ("-h", "--help")
        and raw_args[0] != "create-version"
    )


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and run the requested CXAS management subcommand."""
    raw_args = sys.argv[1:] if argv is None else argv
    if not raw_args or _is_help_request(raw_args):
        logger.info(USAGE_LINE)
        sys.exit(0 if raw_args else 1)

    normalized = normalize_cli_argv(raw_args)
    args = build_parser().parse_args(normalized)
    if not args.action:
        logger.info(USAGE_LINE)
        sys.exit(1)
    args.func(load_workspace(args.config), args)


if __name__ == "__main__":
    main()
