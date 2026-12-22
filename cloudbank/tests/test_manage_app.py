"""Offline unit tests for manage_app overwrite import, target binding, active-run gate, and tool checks."""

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


def _empty_eval_client() -> MagicMock:
    client = MagicMock()
    client.list_evaluations.return_value = []
    client.client.list_evaluation_runs.return_value = []
    return client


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
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: _empty_eval_client())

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
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: _empty_eval_client())

    manage_app.push_app(ws, ws.prod_app_resource, ws.app_name)
    fake_apps.import_app.assert_called_once()
    _, kwargs = fake_apps.import_app.call_args
    assert kwargs["conflict_strategy"] == "OVERWRITE"
    fake_tools_client.list_tools.assert_called_once()


def test_push_app_blocks_on_active_evaluation_runs_even_with_yes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Active RUNNING/QUEUED runs must block OVERWRITE import even when --yes is passed."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv(
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
        "cloudbank-maps-mcp@demo-bank-proj.iam.gserviceaccount.com",
    )
    ws = load_workspace(CLOUDBANK_ROOT)

    fake_evals = _empty_eval_client()
    fake_evals.client.list_evaluation_runs.return_value = [
        SimpleNamespace(
            name=f"{ws.prod_app_resource}/evaluationRuns/run-active-1",
            state=SimpleNamespace(name="RUNNING"),
            operation="projects/demo-bank-proj/locations/eu/operations/op-1",
        )
    ]
    fake_apps = MagicMock()
    fake_op = MagicMock()
    fake_op.result.return_value = SimpleNamespace(warnings=[])
    fake_apps.import_app.return_value = fake_op

    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_evals)
    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)

    args_yes = manage_app.build_parser().parse_args(["push", "prod", "--yes"])
    with pytest.raises(RuntimeError, match="active RUNNING/QUEUED evaluation run"):
        args_yes.func(ws, args_yes)
    fake_apps.import_app.assert_not_called()

    # Explicit --force-active-runs overrides the active-run block.
    monkeypatch.setattr(manage_app, "verify_expected_tools", lambda _ws, _res: None)
    args_force = manage_app.build_parser().parse_args(
        ["push", "prod", "--yes", "--force-active-runs"]
    )
    args_force.func(ws, args_force)
    fake_apps.import_app.assert_called_once()


def test_push_cli_create_version_does_not_hijack_pilot_uuid_to_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`push --yes --create-version <pilot-uuid>` must target the pilot UUID, not prod."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    ws = load_workspace(CLOUDBANK_ROOT)
    pilot_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    pilot_resource = ws.app_resource(pilot_uuid)

    fake_apps = MagicMock()
    fake_apps.get_app.return_value = SimpleNamespace(
        name=pilot_resource, display_name="Cloudbank-Pilot-A"
    )
    pushed: list[tuple[str, str]] = []
    versioned: list[tuple[str, str]] = []

    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: _empty_eval_client())
    monkeypatch.setattr(
        manage_app,
        "push_app",
        lambda _ws, res, disp, **_kw: pushed.append((res, disp)),
    )
    monkeypatch.setattr(
        manage_app,
        "create_version",
        lambda _ws, vname, app_resource=None, **_kw: versioned.append(
            (vname, str(app_resource))
        ),
    )

    args = manage_app.build_parser().parse_args(
        manage_app.normalize_cli_argv(["push", "--yes", "--create-version", pilot_uuid])
    )
    args.func(ws, args)

    assert pushed == [(pilot_resource, "Cloudbank-Pilot-A")]
    assert len(versioned) == 1
    assert versioned[0][1] == pilot_resource
    assert versioned[0][0].startswith("v-")

    # Explicit --create-version=NAME and --version-name NAME bind cleanly too.
    pushed.clear()
    versioned.clear()
    args_eq = manage_app.build_parser().parse_args(
        manage_app.normalize_cli_argv(["push", pilot_uuid, "--create-version=v-pilot-1"])
    )
    args_eq.func(ws, args_eq)
    assert pushed == [(pilot_resource, "Cloudbank-Pilot-A")]
    assert versioned == [("v-pilot-1", pilot_resource)]

    # Reserved and option-like version names rejected.
    for bad_name in ("prod", "  PROD ", "dev", "", "--help", "-v"):
        with pytest.raises(ValueError, match="Invalid version name"):
            manage_app.validate_version_name(bad_name)
    with pytest.raises(ValueError, match="Invalid version name"):
        manage_app.normalize_cli_argv(["push", pilot_uuid, "--create-version=prod"])
    with pytest.raises(ValueError, match="Invalid version name"):
        manage_app.normalize_cli_argv(["push", pilot_uuid, "--create-version=--help"])

    # Option-like --help passed as create-version name must exit non-zero (never silently succeed as help)
    with pytest.raises(SystemExit) as exc_help:
        manage_app.main(["create-version", "--help", "", pilot_resource])
    assert exc_help.value.code != 0

    # Abbreviated dangerous flags are rejected (allow_abbrev=False)
    with pytest.raises(SystemExit):
        manage_app.build_parser().parse_args(["push", "dev", "--force"])
    with pytest.raises(SystemExit):
        manage_app.build_parser().parse_args(["push", "dev", "--create"])


def test_resolve_app_resource_validates_project_location_and_numeric_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject cross-project, cross-location, empty, and unverified numeric targets."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    ws = load_workspace(CLOUDBANK_ROOT)

    with pytest.raises(ValueError, match="must not be empty"):
        manage_app.resolve_app_resource(ws, "   ")

    with pytest.raises(ValueError, match="does not match workspace project"):
        manage_app.resolve_app_resource(
            ws, "projects/other-proj/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )

    with pytest.raises(ValueError, match="does not match workspace location"):
        manage_app.resolve_app_resource(
            ws, "projects/demo-bank-proj/locations/us/apps/11111111-2222-3333-4444-555555555555"
        )

    monkeypatch.setattr(manage_app, "resolve_project_number", lambda _ws: "999999")
    assert (
        manage_app.resolve_app_resource(
            ws, "projects/999999/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )
        == ws.prod_app_resource
    )
    with pytest.raises(ValueError, match="does not match verified project number"):
        manage_app.resolve_app_resource(
            ws, "projects/888888/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )


def test_resolve_project_number_uses_authoritative_lookup_and_rejects_stale_hints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F7: resolve_project_number derives the number authoritatively and rejects conflicting/unverifiable hints."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.delenv("CLOUDBANK_GCP_PROJECT_NUMBER", raising=False)
    ws = load_workspace(CLOUDBANK_ROOT)

    # 1. Authoritative lookup from apps.get_app bound to ws.prod_app_resource succeeds
    fake_apps = MagicMock()
    fake_apps.get_app.return_value = SimpleNamespace(
        name="projects/777777/locations/eu/apps/11111111-2222-3333-4444-555555555555"
    )
    monkeypatch.setattr(manage_app, "apps_client", lambda _ws: fake_apps)
    assert manage_app.resolve_project_number(ws) == "777777"

    # 2. Stale/conflicting env hint is rejected instead of silently rewriting parent
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_NUMBER", "666666")
    with pytest.raises(ValueError, match="disagrees with authoritative project number"):
        manage_app.resolve_project_number(ws)
    with pytest.raises(ValueError, match="disagrees with authoritative project number"):
        manage_app.resolve_app_resource(
            ws, "projects/666666/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )

    # 3. Unverifiable hint (lookup fails) must NOT be trusted to accept numeric resources
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_NUMBER", "777777")
    monkeypatch.setattr(manage_app, "_lookup_authoritative_project_number", lambda _ws: None)
    assert manage_app.resolve_project_number(ws) is None
    with pytest.raises(ValueError, match="unresolved"):
        manage_app.resolve_app_resource(
            ws, "projects/777777/locations/eu/apps/11111111-2222-3333-4444-555555555555"
        )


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
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: _empty_eval_client())
    monkeypatch.setattr(manage_app, "resolve_project_number", lambda _ws: "999999")
    monkeypatch.setattr(
        manage_app,
        "push_app",
        lambda _ws, res, disp, **_kw: pushed.append((res, disp)),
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


def test_push_cli_logs_full_overwrite_inventory_before_interactive_confirm(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """F8: All remote evaluation names (including unmanaged goldens) are logged BEFORE interactive confirm."""
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "demo-bank-proj")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-3333-4444-555555555555")
    ws = load_workspace(CLOUDBANK_ROOT)

    events: list[str] = []
    fake_evals = _empty_eval_client()

    def _list_evals(_app: str) -> list[SimpleNamespace]:
        events.append("inventory")
        return [
            SimpleNamespace(
                name=f"{ws.prod_app_resource}/evaluations/g1",
                display_name="unmanaged_golden_x",
                golden={"turns": [{}]},
                scenario=None,
            ),
            SimpleNamespace(
                name=f"{ws.prod_app_resource}/evaluations/s1",
                display_name="custom_scenario_y",
                golden=None,
                scenario={"task": "t"},
            ),
        ]

    fake_evals.list_evaluations.side_effect = _list_evals
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_evals)

    def _fake_confirm(_ws, _res, _yes):
        events.append("confirm")
        raise RuntimeError("Aborted prod OVERWRITE deployment.")

    monkeypatch.setattr(manage_app, "confirm_prod_overwrite", _fake_confirm)
    args = manage_app.build_parser().parse_args(["push", "prod"])
    with caplog.at_level("INFO"), pytest.raises(RuntimeError, match="Aborted"):
        args.func(ws, args)

    assert events == ["inventory", "confirm"]
    assert "unmanaged_golden_x" in caplog.text
    assert "custom_scenario_y" in caplog.text


def test_create_deployment_requires_explicit_channel_type() -> None:
    """create-deployment must not silently default to GOOGLE_TELEPHONY_PLATFORM."""
    parser = manage_app.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["create-deployment", "dep-1", "v1"])
    args = parser.parse_args(["create-deployment", "dep-1", "v1", "WEB_WIDGET", "dev"])
    assert args.channel_type == "WEB_WIDGET"
    assert args.target == "dev"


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
    """Inject maps_mcp_service_account in-memory (incl. domain-scoped projects) without mutating disk."""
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
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: _empty_eval_client())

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

    for valid_sa in (
        "cloudbank-maps-mcp@demo-proj.iam.gserviceaccount.com",
        "cloudbank-maps-mcp@my-proj.example.com.iam.gserviceaccount.com",
    ):
        archive_bytes = manage_app.zip_app_bundle(
            app_dir,
            "Cloudbank",
            maps_mcp_service_account=valid_sa,
        )
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            bundled = json.loads(
                zf.read("agent/toolsets/google_maps/google_maps.json").decode("utf-8")
            )
            assert (
                bundled["mcpToolset"]["apiAuthentication"]["serviceAccountAuthConfig"][
                    "serviceAccount"
                ]
                == valid_sa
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
