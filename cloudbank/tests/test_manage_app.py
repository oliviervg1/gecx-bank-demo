"""Offline unit tests for manage_app overwrite import, config fallback, and tool verification."""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CLOUDBANK_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import manage_app  # noqa: E402
from gecx_workspace import load_workspace  # noqa: E402


def test_workspace_loads_example_fallback_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify gecx_workspace falls back to gecx-config.example.json and honors CLOUDBANK_* env vars."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv(
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
        "maps-mcp@demo-bank-proj.iam.gserviceaccount.com",
    )

    ws = load_workspace(CLOUDBANK_ROOT / "gecx-config.json")
    assert ws.project_id == "demo-bank-proj"
    assert ws.location == "eu"
    assert ws.prod_app_id == "11111111-2222-3333-4444-555555555555"
    assert (
        ws.maps_mcp_service_account
        == "maps-mcp@demo-bank-proj.iam.gserviceaccount.com"
    )
    assert (
        ws.prod_app_resource
        == "projects/demo-bank-proj/locations/eu/apps/11111111-2222-3333-4444-555555555555"
    )


def test_expected_bundle_tool_names_matches_cloudbank_manifest() -> None:
    ws = load_workspace(CLOUDBANK_ROOT)
    expected = manage_app.expected_bundle_tool_names(ws.app_dir)
    assert expected == {
        "assist_everyday_banking",
        "assist_mortgages",
        "assist_rewards",
        "assist_savings",
        "google_maps",
        "route_banking_intent",
        "search_help",
    }


def test_trimmed_cli_omits_destructive_branch_and_stale_cleanup_commands() -> None:
    """Ensure prefix-based cleanup-stale and branch deletion commands were removed."""
    parser = manage_app.build_parser()
    subparsers_actions = [
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    ]
    assert len(subparsers_actions) == 1
    commands = set(subparsers_actions[0].choices.keys())
    assert commands == {
        "push",
        "resolve-resource",
        "list-versions",
        "create-version",
        "list-deployments",
        "create-deployment",
        "promote",
    }


def test_zip_app_bundle_overrides_display_name_without_mutating_disk() -> None:
    ws = load_workspace(CLOUDBANK_ROOT)
    archive_bytes = manage_app.zip_app_bundle(
        ws.app_dir,
        "Cloudbank-staging",
        maps_mcp_service_account="cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com",
    )
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
        app_json = json.loads(zf.read("agent/app.json").decode("utf-8"))
        assert app_json["displayName"] == "Cloudbank-staging"
        assert "agent/tools/route_banking_intent/route_banking_intent.json" in zf.namelist()
        assert "agent/toolsets/google_maps/google_maps.json" in zf.namelist()
    disk_app_json = json.loads((ws.app_dir / "app.json").read_text(encoding="utf-8"))
    assert disk_app_json["displayName"] == "Cloudbank"


def test_push_app_fails_closed_on_import_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
        "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com",
    )
    ws = load_workspace(CLOUDBANK_ROOT)
    fake_op = MagicMock()
    fake_op.result.return_value = SimpleNamespace(
        warnings=["Skipped invalid tool python_code.py"]
    )
    fake_apps = MagicMock()
    fake_apps.import_app.return_value = fake_op
    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)

    with pytest.raises(RuntimeError, match="reported 1 warning"):
        manage_app.push_app(ws, ws.prod_app_resource, ws.app_name)


def test_push_app_verifies_tools_and_ignores_builtin_system_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
        "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com",
    )
    ws = load_workspace(CLOUDBANK_ROOT)
    fake_op = MagicMock()
    fake_op.result.return_value = SimpleNamespace(warnings=[])
    fake_apps = MagicMock()
    fake_apps.import_app.return_value = fake_op

    remote_tools = [
        SimpleNamespace(name="p/l/a/tools/1", display_name="route_banking_intent", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/2", display_name="assist_everyday_banking", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/3", display_name="assist_savings", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/4", display_name="assist_mortgages", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/5", display_name="search_help", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/6", display_name="assist_rewards", system_tool=None),
        SimpleNamespace(name="p/l/a/toolsets/1", display_name="google_maps"),
        SimpleNamespace(name="p/l/a/tools/sys1", display_name="end_session", system_tool=object()),
        SimpleNamespace(name="p/l/a/tools/sys2", display_name="transfer_to_agent", system_tool=object()),
    ]
    fake_tools_client = MagicMock()
    fake_tools_client.list_tools.return_value = remote_tools

    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)
    monkeypatch.setattr(manage_app, "tools_client", lambda _res: fake_tools_client)

    manage_app.push_app(ws, ws.prod_app_resource, ws.app_name)
    fake_apps.import_app.assert_called_once()
    _, kwargs = fake_apps.import_app.call_args
    assert kwargs["conflict_strategy"] == "OVERWRITE"
    fake_tools_client.list_tools.assert_called_once()


def test_verify_expected_tools_rejects_missing_or_orphan_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = load_workspace(CLOUDBANK_ROOT)
    remote_tools = [
        SimpleNamespace(name="p/l/a/tools/1", display_name="route_banking_intent", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/2", display_name="assist_everyday_banking", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/3", display_name="assist_savings", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/5", display_name="search_help", system_tool=None),
        SimpleNamespace(name="p/l/a/tools/6", display_name="assist_rewards", system_tool=None),
        SimpleNamespace(name="p/l/a/toolsets/1", display_name="google_maps"),
        SimpleNamespace(name="p/l/a/tools/old", display_name="get_overview", system_tool=None),
    ]
    fake_tools_client = MagicMock()
    fake_tools_client.list_tools.return_value = remote_tools
    monkeypatch.setattr(manage_app, "tools_client", lambda _res: fake_tools_client)

    with pytest.raises(
        RuntimeError,
        match=r"missing=\['assist_mortgages'\], orphans=\['get_overview'\]",
    ):
        manage_app.verify_expected_tools(ws, ws.prod_app_resource)


def test_confirm_prod_overwrite_blocks_all_unconfirmed_prod_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify M-2: non-interactive push to prod via any alias/UUID/resource requires --yes."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    ws = load_workspace(CLOUDBANK_ROOT)

    fake_apps = MagicMock()
    fake_apps.get_app_by_display_name.side_effect = lambda name: (
        SimpleNamespace(
            name="projects/999999/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )
        if name == "Cloudbank"
        else SimpleNamespace(
            name="projects/999999/locations/eu/apps/22222222-2222-3333-4444-555555555555"
        )
    )
    pushed: list[tuple[str, str]] = []
    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)
    monkeypatch.setattr(
        manage_app,
        "push_app",
        lambda _ws, res, disp: pushed.append((res, disp)),
    )
    monkeypatch.setattr(manage_app.sys, "stdin", SimpleNamespace(isatty=lambda: False))

    for prod_alias in (
        None,
        "prod",
        "production",
        "Cloudbank",
        "11111111-2222-3333-4444-555555555555",
        "projects/999999/locations/eu/apps/11111111-2222-3333-4444-555555555555",
    ):
        args_no = manage_app.build_parser().parse_args(
            ["push"] + ([prod_alias] if prod_alias is not None else [])
        )
        with pytest.raises(RuntimeError, match="pass --yes"):
            args_no.func(ws, args_no)
    assert pushed == []

    # Passing --yes on Cloudbank / prod succeeds; dev without --yes also succeeds.
    args_yes = manage_app.build_parser().parse_args(["push", "Cloudbank", "--yes"])
    args_yes.func(ws, args_yes)
    assert len(pushed) == 1

    args_dev = manage_app.build_parser().parse_args(["push", "dev"])
    args_dev.func(ws, args_dev)
    assert len(pushed) == 2


def test_verify_expected_tools_handles_real_proto_tools_and_toolsets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression test: real CES types.Toolset must not raise AttributeError in _is_system_tool."""
    from google.cloud.ces_v1beta import types as ces_types

    app_dir = tmp_path / "Cloudbank"
    (app_dir / "tools" / "route_banking_intent").mkdir(parents=True)
    (app_dir / "tools" / "route_banking_intent" / "route_banking_intent.json").write_text(
        json.dumps({"name": "route_banking_intent", "displayName": "route_banking_intent"}),
        encoding="utf-8",
    )
    (app_dir / "toolsets" / "google_maps").mkdir(parents=True)
    (app_dir / "toolsets" / "google_maps" / "google_maps.json").write_text(
        json.dumps({"name": "google_maps", "displayName": "google_maps"}),
        encoding="utf-8",
    )

    ws = load_workspace(CLOUDBANK_ROOT)
    tmp_ws = dataclasses.replace(ws, app_dir=app_dir)

    remote_items = [
        ces_types.Tool(
            name="projects/p/locations/eu/apps/a/tools/t1",
            display_name="route_banking_intent",
        ),
        ces_types.Toolset(
            name="projects/p/locations/eu/apps/a/toolsets/ts1",
            display_name="google_maps",
            mcp_toolset=ces_types.McpToolset(
                server_address="https://mapstools.googleapis.com/mcp"
            ),
        ),
        ces_types.Tool(
            name="projects/p/locations/eu/apps/a/tools/sys1",
            display_name="end_session",
            system_tool=ces_types.SystemTool(name="end_session"),
        ),
    ]
    fake_tools_client = MagicMock()
    fake_tools_client.list_tools.return_value = remote_items
    monkeypatch.setattr(manage_app, "tools_client", lambda _res: fake_tools_client)

    manage_app.verify_expected_tools(tmp_ws, ws.prod_app_resource)

    # Confirm missing toolset is still caught cleanly
    fake_tools_client.list_tools.return_value = [remote_items[0], remote_items[2]]
    with pytest.raises(RuntimeError, match=r"missing=\['google_maps'\]"):
        manage_app.verify_expected_tools(tmp_ws, ws.prod_app_resource)


def test_zip_app_bundle_injects_maps_mcp_sa_in_memory_and_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inject maps_mcp_service_account in-memory without mutating disk; reject malformed SA before import."""
    app_dir = tmp_path / "Cloudbank"
    app_dir.mkdir()
    (app_dir / "app.json").write_text(
        json.dumps({"name": "cloudbank", "displayName": "Cloudbank"}),
        encoding="utf-8",
    )
    ts_dir = app_dir / "toolsets" / "google_maps"
    ts_dir.mkdir(parents=True)
    ts_path = ts_dir / "google_maps.json"
    ts_path.write_text(
        json.dumps(
            {
                "name": "google_maps",
                "displayName": "google_maps",
                "mcpToolset": {
                    "serverAddress": "https://mapstools.googleapis.com/mcp",
                    "apiAuthentication": {
                        "serviceAccountAuthConfig": {
                            "serviceAccount": "<your-maps-mcp-service-account>",
                            "scopes": [
                                "https://www.googleapis.com/auth/cloud-platform",
                                "https://www.googleapis.com/auth/maps-platform.mapstools",
                            ],
                        }
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    ws = load_workspace(CLOUDBANK_ROOT)
    fake_apps = MagicMock()
    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)

    for bad_sa in (
        "",
        "<your-maps-mcp-service-account>",
        "alice@example.com",
        "bad sa@demo-proj.iam.gserviceaccount.com",
        "short@demo-proj.iam.gserviceaccount.com",
        "123456@demo-proj.iam.gserviceaccount.com",
        "bad-trailing-@demo-proj.iam.gserviceaccount.com",
        "valid-sa@demo..proj.iam.gserviceaccount.com",
        "valid-sa@demo-proj.gserviceaccount.com",
        "123456-compute@developer.gserviceaccount.com",
        "demo-proj@appspot.gserviceaccount.com",
        "UpperCase@demo-proj.iam.gserviceaccount.com",
        "valid-sa@demo-proj.iam.gserviceaccount.com\n",
    ):
        with pytest.raises(RuntimeError, match="maps_mcp_service_account"):
            manage_app.zip_app_bundle(
                app_dir,
                "Cloudbank",
                maps_mcp_service_account=bad_sa,
            )
        bad_ws = dataclasses.replace(ws, app_dir=app_dir, maps_mcp_service_account=bad_sa)
        with pytest.raises(RuntimeError, match="maps_mcp_service_account"):
            manage_app.push_app(bad_ws, bad_ws.prod_app_resource, bad_ws.app_name)
    fake_apps.import_app.assert_not_called()

    sa = "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com"
    archive_bytes = manage_app.zip_app_bundle(
        app_dir,
        "Cloudbank",
        maps_mcp_service_account=sa,
    )
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
        bundled = json.loads(
            zf.read("agent/toolsets/google_maps/google_maps.json").decode("utf-8")
        )
        assert (
            bundled["mcpToolset"]["apiAuthentication"]["serviceAccountAuthConfig"][
                "serviceAccount"
            ]
            == sa
        )
    on_disk = json.loads(ts_path.read_text(encoding="utf-8"))
    assert (
        on_disk["mcpToolset"]["apiAuthentication"]["serviceAccountAuthConfig"][
            "serviceAccount"
        ]
        == "<your-maps-mcp-service-account>"
    )


def test_load_workspace_preserves_control_chars_on_maps_sa_so_push_rejects_them(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify load_workspace does not strip trailing newlines before manage_app validates maps SA."""
    cfg_path = tmp_path / "gecx-config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "gcp_project_id": "demo-proj",
                "location": "eu",
                "app_name": "Cloudbank",
                "deployed_app_id": "11111111-2222-3333-4444-555555555555",
                "app_dir": ".",
                "maps_mcp_service_account": "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com\n",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT", raising=False)
    ws_cfg = load_workspace(cfg_path)
    assert ws_cfg.maps_mcp_service_account.endswith("\n")
    with pytest.raises(RuntimeError, match="maps_mcp_service_account"):
        manage_app.zip_app_bundle(
            CLOUDBANK_ROOT / "cxas_app" / "Cloudbank",
            "Cloudbank",
            maps_mcp_service_account=ws_cfg.maps_mcp_service_account,
        )

    monkeypatch.setenv(
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
        "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com\n",
    )
    ws_env = load_workspace(cfg_path)
    assert ws_env.maps_mcp_service_account.endswith("\n")
    with pytest.raises(RuntimeError, match="maps_mcp_service_account"):
        manage_app.zip_app_bundle(
            CLOUDBANK_ROOT / "cxas_app" / "Cloudbank",
            "Cloudbank",
            maps_mcp_service_account=ws_env.maps_mcp_service_account,
        )
