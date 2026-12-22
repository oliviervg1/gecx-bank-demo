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

"""Workspace configuration shared by Cloudbank CX Agent Studio lifecycle scripts.

Project-specific values come from environment overrides
(``CLOUDBANK_GCP_PROJECT_ID``, ``CLOUDBANK_LOCATION``, ``CLOUDBANK_APP_ID``,
and ``CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT`` for in-memory bundle packaging when
``toolsets/google_maps/google_maps.json`` is present) or the workspace's
``gecx-config.json`` (falling back to ``gecx-config.example.json`` when local
config has not been created yet).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG_FILENAME = "gecx-config.json"
EXAMPLE_CONFIG_FILENAME = "gecx-config.example.json"
CONFIG_ENV_VAR = "GECX_CONFIG"
PROJECT_ID_ENV_VAR = "CLOUDBANK_GCP_PROJECT_ID"
LOCATION_ENV_VAR = "CLOUDBANK_LOCATION"
APP_ID_ENV_VAR = "CLOUDBANK_APP_ID"
MAPS_MCP_SA_ENV_VAR = "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT"
DEFAULT_CATALOG_MODE = "sample_demo"
VALID_CATALOG_MODES = frozenset({"sample_demo", "partner_pilot"})


def resolve_workspace_root(
    *,
    app_dir: Path | None = None,
    workspace_root: Path | None = None,
    evals_dir: Path | None = None,
) -> Path:
    """Resolve the active Cloudbank workspace root, prioritizing the configured app bundle's tree."""
    if app_dir is not None:
        return Path(app_dir).resolve().parent.parent
    if workspace_root is not None:
        return Path(workspace_root).resolve()
    if evals_dir is not None:
        return Path(evals_dir).resolve().parent.parent
    return Path(__file__).resolve().parent.parent


def resolve_catalog_mode(
    *,
    app_dir: Path | None = None,
    workspace_root: Path | None = None,
    evals_dir: Path | None = None,
) -> str:
    """Resolve rewards catalog_mode from the active app workspace; fail closed on missing or invalid metadata."""
    root = resolve_workspace_root(
        app_dir=app_dir,
        workspace_root=workspace_root,
        evals_dir=evals_dir,
    )
    merchants_path = root / "shared" / "rewards_merchants.json"
    if not merchants_path.is_file():
        raise ValueError(
            f"Cannot resolve catalog_mode: missing rewards catalogue at {merchants_path}."
        )
    try:
        payload = json.loads(merchants_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Cannot resolve catalog_mode from {merchants_path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError(
            f"Cannot resolve catalog_mode: {merchants_path} must be a JSON object."
        )
    raw_mode = payload.get("catalog_mode")
    if not isinstance(raw_mode, str) or raw_mode.strip() not in VALID_CATALOG_MODES:
        raise ValueError(
            f"Invalid or missing catalog_mode {raw_mode!r} in {merchants_path} "
            f"(expected one of {sorted(VALID_CATALOG_MODES)})."
        )
    return raw_mode.strip()


@dataclass(frozen=True)
class Workspace:
    """A loaded ``gecx-config.json`` plus resolved workspace directory paths."""

    root: Path
    project_id: str
    location: str
    app_name: str
    prod_app_id: str
    app_dir: Path
    dev_app_id: str = ""
    dev_app_name: str = ""
    deployed_channel_id: str = ""
    maps_mcp_service_account: str = ""
    goldens_dir: Path = Path("evals/goldens")
    simulations_dir: Path = Path("evals/simulations")
    golden_prefixes: tuple[str, ...] = ()
    default_language_code: str = "en-GB"
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def parent(self) -> str:
        return f"projects/{self.project_id}/locations/{self.location}"

    def app_resource(self, app_id: str) -> str:
        return f"{self.parent}/apps/{app_id}"

    @property
    def prod_app_resource(self) -> str:
        return self.app_resource(self.prod_app_id)

    @property
    def dev_display_name(self) -> str:
        return self.dev_app_name or f"{self.app_name}-dev"


def find_config(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Locate ``gecx-config.json`` (or ``gecx-config.example.json`` fallback)."""
    candidate = explicit or os.environ.get(CONFIG_ENV_VAR)
    if candidate:
        source = "--config" if explicit else CONFIG_ENV_VAR
        path = Path(candidate).expanduser().resolve()
        if path.is_dir():
            primary = path / CONFIG_FILENAME
            fallback = path / EXAMPLE_CONFIG_FILENAME
            if primary.is_file():
                return primary
            if fallback.is_file():
                return fallback
            path = primary
        elif path.name == CONFIG_FILENAME and not path.is_file():
            fallback = path.parent / EXAMPLE_CONFIG_FILENAME
            if fallback.is_file():
                return fallback
        if not path.is_file():
            raise FileNotFoundError(f"No {CONFIG_FILENAME} at {path} (from {source})")
        return path

    script_workspace = Path(__file__).resolve().parent.parent
    search_dirs = (*Path.cwd().resolve().parents,)
    for directory in (Path.cwd().resolve(), *search_dirs, script_workspace):
        for filename in (CONFIG_FILENAME, EXAMPLE_CONFIG_FILENAME):
            path = directory / filename
            if path.is_file():
                return path
    raise FileNotFoundError(
        f"No {CONFIG_FILENAME} or {EXAMPLE_CONFIG_FILENAME} found from {Path.cwd()} upwards; "
        f"pass --config or set {CONFIG_ENV_VAR}."
    )


def load_workspace(config_path: str | os.PathLike[str] | None = None) -> Workspace:
    """Read workspace configuration with ``CLOUDBANK_*`` environment overrides."""
    path = find_config(config_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    root = path.parent

    def resolved_required(key: str, default: str) -> Path:
        value = str(data.get(key) or default)
        return (root / value).resolve()

    project_id = (
        os.environ.get(PROJECT_ID_ENV_VAR, "").strip()
        or str(data["gcp_project_id"]).strip()
    )
    location = (
        os.environ.get(LOCATION_ENV_VAR, "").strip()
        or str(data["location"]).strip()
    )
    prod_app_id = (
        os.environ.get(APP_ID_ENV_VAR, "").strip()
        or str(data["deployed_app_id"]).strip()
    )
    raw_env_maps_sa = os.environ.get(MAPS_MCP_SA_ENV_VAR)
    if raw_env_maps_sa is not None and raw_env_maps_sa != "":
        maps_mcp_service_account = raw_env_maps_sa
    else:
        raw_cfg_maps_sa = data.get("maps_mcp_service_account")
        maps_mcp_service_account = (
            "" if raw_cfg_maps_sa is None else str(raw_cfg_maps_sa)
        )
    app_name = str(data["app_name"]).strip()

    return Workspace(
        root=root,
        project_id=project_id,
        location=location,
        app_name=app_name,
        prod_app_id=prod_app_id,
        app_dir=(root / str(data.get("app_dir") or ".") / app_name).resolve(),
        dev_app_id=str(data.get("dev_deployed_app_id") or ""),
        dev_app_name=str(data.get("dev_app_name") or ""),
        deployed_channel_id=str(data.get("deployed_channel_id") or ""),
        maps_mcp_service_account=maps_mcp_service_account,
        goldens_dir=resolved_required("goldens_dir", "evals/goldens"),
        simulations_dir=resolved_required("simulations_dir", "evals/simulations"),
        golden_prefixes=tuple(data.get("golden_prefixes", ())),
        default_language_code=str(data.get("default_language_code") or "en-GB"),
        raw=data,
    )


def add_config_argument(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--config`` option to a script's parser."""
    parser.add_argument(
        "--config",
        default=None,
        help=(
            f"Path to {CONFIG_FILENAME} (default: ${CONFIG_ENV_VAR}, else the "
            f"nearest {CONFIG_FILENAME} or {EXAMPLE_CONFIG_FILENAME})."
        ),
    )
