"""Offline unit tests for run_golden_evals preflight, scoped sync, LRO runs, and honest scoring."""

from __future__ import annotations

import json
import shutil
import sys
import types as py_types
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest
import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CLOUDBANK_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import manage_app  # noqa: E402
import run_golden_evals  # noqa: E402

APP_DIR = CLOUDBANK_ROOT / "cxas_app" / "Cloudbank"
GOLDENS_DIR = CLOUDBANK_ROOT / "evals" / "goldens"
TEST_APP = "projects/demo-proj/locations/eu/apps/11111111-2222-3333-4444-555555555555"


def _write_valid_golden(path: Path, name: str = "demo_journey_one") -> None:
    path.write_text(
        f"""common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "{name}"
    turns:
      - user: "Show my spending."
        tool_calls:
          - action: route_banking_intent
            args:
              intent: "EVERYDAY_BANKING"
          - action: transfer_to_agent
            args:
              agent: "everyday_banking_agent"
          - action: assist_everyday_banking
            args:
              query_type: "overview"
        agent:
          - "# silent"
          - "Here is your spending summary."
""",
        encoding="utf-8",
    )


def _fake_eval(
    name: str,
    display_name: str,
    *,
    is_golden: bool = True,
    etag: str = "etag-1",
    evaluation_datasets: list[str] | None = None,
    invalid: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        name=f"{TEST_APP}/evaluations/{name}",
        display_name=display_name,
        golden={"turns": [{}]} if is_golden else None,
        scenario=None if is_golden else {"task": "scenario"},
        etag=etag,
        evaluation_datasets=list(evaluation_datasets or []),
        invalid=invalid,
    )


_DEFAULT_LIVE_TOOL_MAP = {
    "route_banking_intent": f"{TEST_APP}/tools/tool-id-route-999",
    "assist_everyday_banking": f"{TEST_APP}/tools/tool-id-everyday-888",
}
_DEFAULT_LIVE_AGENT_MAP = {
    "everyday_banking_agent": f"{TEST_APP}/agents/agent-id-everyday-777",
}


def _bound_offline_eval_utils(
    app_resource: str,
    tool_map: dict[str, str],
    agent_map: dict[str, str],
    *,
    eval_client: Any = None,
    personas: dict[str, dict[str, Any]] | None = None,
):
    from cxas_scrapi.utils.eval_utils import EvalUtils

    eu = EvalUtils.__new__(EvalUtils)
    eu.app_name = app_resource
    eu.tool_map = dict(tool_map)
    eu.agent_map = dict(agent_map)
    eu.eval_client = eval_client
    eu._process_dataset_turn = py_types.MethodType(
        run_golden_evals._make_turn_processor(personas), eu
    )
    run_golden_evals._install_noncreating_expectations_guard(eu)
    return eu


def test_preflight_goldens_runs_real_suite_with_zero_rpcs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight must validate the entire repo golden suite with zero ADC or remote calls."""
    monkeypatch.setattr(
        run_golden_evals,
        "evaluations_client",
        lambda _res: (_ for _ in ()).throw(AssertionError("RPC forbidden in preflight")),
    )
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda _res, **_kw: (_ for _ in ()).throw(AssertionError("RPC forbidden in preflight")),
    )
    manifest = run_golden_evals.preflight_goldens(GOLDENS_DIR, app_dir=APP_DIR)
    all_names = [name for _, names in manifest for name in names]
    assert len(all_names) == len(set(all_names))

    disk_all: set[str] = set()
    disk_sample_only: set[str] = set()
    for gf in sorted(GOLDENS_DIR.glob("*.yaml")):
        raw = yaml.safe_load(gf.read_text(encoding="utf-8"))
        for conv in raw.get("conversations") or []:
            cname = str(conv["conversation"])
            disk_all.add(cname)
            if "sample_demo_only" in (conv.get("tags") or []):
                disk_sample_only.add(cname)

    stock_banking_goldens = {
        "chloe_hero_multi_product_journey",
        "chloe_unrecognised_anomaly_journey",
        "david_mortgage_renewal_and_ee_vendor_journey",
        "sarah_overpayment_erc_cap_and_savings_journey",
        "tom_renter_readiness_to_deposit_savings_journey",
        "tom_renter_declines_savings_pivot_journey",
        "tom_two_strike_unclear_recovery_journey",
    }
    stock_sample_demo = {
        "rewards_nearby_filter_and_source_journey",
        "rewards_weekend_itinerary_override_and_everyday_pivot_journey",
        "rewards_browser_location_out_of_area_and_spoke_pivots_journey",
        "rewards_lunch_dinner_briefing_and_afternoon_upsell_journey",
    }
    assert stock_banking_goldens <= disk_all
    assert stock_sample_demo <= disk_sample_only
    assert stock_banking_goldens <= set(all_names)
    if run_golden_evals.active_catalog_mode(GOLDENS_DIR, APP_DIR) == "sample_demo":
        assert len(manifest) >= 5
        assert set(all_names) == disk_all
    else:
        assert len(manifest) >= 4
        assert set(all_names) == (disk_all - disk_sample_only)
        assert not (stock_sample_demo & set(all_names))


def test_preflight_rejects_empty_malformed_duplicate_zero_assertion_and_remote_expectations(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="No golden YAML files"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)

    _write_valid_golden(tmp_path / "a_valid.yaml", "valid_one")
    (tmp_path / "b_bad.yaml").write_text("conversations: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_bad.yaml").unlink()

    _write_valid_golden(tmp_path / "b_dup.yaml", "valid_one")
    with pytest.raises(ValueError, match="duplicate golden display name"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_dup.yaml").unlink()

    (tmp_path / "b_empty_turn.yaml").write_text(
        """common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "zero_assert_eval"
    turns:
      - user: "Hello"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="zero expectation steps"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_empty_turn.yaml").unlink()

    for exp_val in (
        "Must be polite",
        f"{TEST_APP}/evaluationExpectations/exp-1",
    ):
        (tmp_path / "b_exp.yaml").write_text(
            f"""common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "remote_exp_eval"
    expectations:
      - "{exp_val}"
    turns:
      - user: "Hello"
        agent: "Hi there."
""",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Unsupported conversation-level expectations"):
            run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_exp.yaml").unlink()

    _write_valid_golden(tmp_path / "b_padded.yaml", " padded_name ")
    with pytest.raises(ValueError, match="leading or trailing whitespace"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_padded.yaml").unlink()

    (tmp_path / "b_targetless_transfer.yaml").write_text(
        """common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "targetless_transfer_eval"
    turns:
      - user: "Hello"
        tool_calls:
          - action: transfer_to_agent
        agent: "Hi."
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="transfer_to_agent tool_call must specify"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_targetless_transfer.yaml").unlink()

    (tmp_path / "b_string_output.yaml").write_text(
        """common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "string_output_eval"
    turns:
      - user: "Hello"
        tool_calls:
          - action: route_banking_intent
            args:
              intent: "GREETING"
            output: "not-a-json-object"
        agent: "Hi."
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="failed Evaluation proto validation"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_string_output.yaml").unlink()

    (tmp_path / "b_unknown_tool.yaml").write_text(
        """common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "unknown_tool_eval"
    turns:
      - user: "Hello"
        tool_calls:
          - action: nonexistent_custom_tool
        agent: "Hi."
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Unresolved tool reference"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)


def test_sync_cli_requires_explicit_target_and_rejects_retired_aliases() -> None:
    """Standalone `sync` requires an explicit target; retired aliases and abbreviations fail."""
    parser = run_golden_evals.build_parser()
    for bad_argv in (
        ["sync"],
        ["sync-evals", "dev"],
        ["run-evals", "dev"],
        ["sync", "dev", "--replace"],
        ["sync", "dev", "--force"],
    ):
        with pytest.raises(SystemExit):
            parser.parse_args(bad_argv)
    args = parser.parse_args(["sync", "dev"])
    assert args.target == "dev"


def test_sync_evals_scopes_deletions_blocks_collisions_and_binds_live_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Managed sync preserves unrelated goldens & scenarios, aborts on collision, and binds real remote IDs."""
    _write_valid_golden(tmp_path / "g1.yaml", "managed_one")

    remote_store = [
        _fake_eval("ev-old-managed", "managed_one", is_golden=True, etag="etag-old-1"),
        _fake_eval("ev-unrelated-golden", "external_golden", is_golden=True),
        _fake_eval("ev-unrelated-scenario", "custom_scenario", is_golden=False),
    ]
    deleted: list[Any] = []
    created_payloads: list[dict[str, Any]] = []

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.list_evaluations.side_effect = lambda _app=None: list(remote_store)

    def _delete_eval(*, request: Any) -> None:
        deleted.append(request)
        remote_store[:] = [ev for ev in remote_store if ev.name != request.name]

    def _create(evaluation: dict[str, Any], app_name: str = "") -> SimpleNamespace:
        del app_name
        created_payloads.append(evaluation)
        ev = _fake_eval(f"ev-new-{len(created_payloads)}", evaluation["displayName"], is_golden=True)
        remote_store.append(ev)
        return ev

    fake_client.client.delete_evaluation.side_effect = _delete_eval
    fake_client.create_evaluation.side_effect = _create

    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )

    run_golden_evals.sync_evals(
        TEST_APP,
        tmp_path,
        app_dir=APP_DIR,
        assume_yes=True,
        prod_app_resource=TEST_APP,
    )

    assert len(deleted) == 1
    assert deleted[0].name == f"{TEST_APP}/evaluations/ev-old-managed"
    assert deleted[0].force is False
    assert deleted[0].etag == "etag-old-1"
    assert {ev.display_name for ev in remote_store} == {
        "managed_one",
        "external_golden",
        "custom_scenario",
    }

    # Stale etag on delete aborts before creating any replacement
    fake_client.create_evaluation.reset_mock()
    fake_client.list_evaluations.side_effect = None
    fake_client.list_evaluations.return_value = [
        _fake_eval("ev-old-managed", "managed_one", is_golden=True, etag="etag-stale")
    ]
    fake_client.client.delete_evaluation.side_effect = RuntimeError("409 ABORTED etag mismatch")
    with pytest.raises(RuntimeError, match="etag mismatch"):
        run_golden_evals.sync_evals(
            TEST_APP,
            tmp_path,
            app_dir=APP_DIR,
            assume_yes=True,
            prod_app_resource=TEST_APP,
        )
    fake_client.create_evaluation.assert_not_called()

    fake_client.update_evaluation.assert_not_called()
    assert len(created_payloads) == 1
    steps = created_payloads[0]["golden"]["turns"][0]["steps"]
    chloe_snap = json.loads(
        (CLOUDBANK_ROOT / "shared" / "personas" / "chloe.json").read_text(encoding="utf-8")
    )
    assert steps[0]["userInput"]["variables"]["persona_id"] == "chloe"
    assert steps[0]["userInput"]["variables"]["first_name"] == "Chloe"
    assert steps[0]["userInput"]["variables"]["customer_snapshot"] == chloe_snap
    tool_refs = [
        s["expectation"]["toolCall"]["tool"]
        for s in steps
        if "expectation" in s and "toolCall" in s["expectation"]
    ]
    transfer_refs = [
        s["expectation"]["agentTransfer"]["targetAgent"]
        for s in steps
        if "expectation" in s and "agentTransfer" in s["expectation"]
    ]
    assert tool_refs == [
        f"{TEST_APP}/tools/tool-id-route-999",
        f"{TEST_APP}/tools/tool-id-everyday-888",
    ]
    assert transfer_refs == [f"{TEST_APP}/agents/agent-id-everyday-777"]


def test_sync_evals_aborts_on_same_name_scenario_collision_and_active_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_valid_golden(tmp_path / "g1.yaml", "colliding_name")
    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.list_evaluations.return_value = [
        _fake_eval("ev-scen", "colliding_name", is_golden=False)
    ]

    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )

    with pytest.raises(RuntimeError, match="non-golden evaluation\\(s\\) share managed golden display name"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()
    fake_client.create_evaluation.assert_not_called()

    fake_client.client.list_evaluation_runs.return_value = [
        SimpleNamespace(
            name=f"{TEST_APP}/evaluationRuns/run-99",
            state=SimpleNamespace(name="QUEUED"),
            operation="op-99",
        )
    ]
    with pytest.raises(RuntimeError, match="active RUNNING/QUEUED evaluation run"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)


def test_sync_evals_partial_upload_failure_logs_recovery_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write_valid_golden(tmp_path / "g1.yaml", "eval_alpha")
    _write_valid_golden(tmp_path / "g2.yaml", "eval_beta")

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.list_evaluations.return_value = []
    calls = {"n": 0}

    def _create_partial(evaluation: dict[str, Any], app_name: str = "") -> SimpleNamespace:
        del app_name
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("transient 503")
        return _fake_eval("ev-1", evaluation["displayName"], is_golden=True)

    fake_client.create_evaluation.side_effect = _create_partial
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )

    with pytest.raises(RuntimeError, match="transient 503"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    assert "Partial golden sync failure" in caplog.text
    assert "eval_alpha" in caplog.text
    assert "eval_beta" in caplog.text
    assert f"sync {TEST_APP} --yes" in caplog.text


def test_sync_evals_fails_closed_on_empty_maps_invalid_proto_and_replace_all_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify empty/incomplete live maps, Evaluation.invalid, TTY active-run race, and --replace-all --yes."""
    from google.cloud.ces_v1beta import types as ces_types

    _write_valid_golden(tmp_path / "g1.yaml", "eval_one")
    _write_valid_golden(tmp_path / "g2.yaml", "eval_two")

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    # [unlinked A, dataset-linked B] must fail closed before deleting A (no extra dataset-list RPC)
    fake_client.list_evaluations.return_value = [
        _fake_eval("ev-1", "eval_one", etag="etag-a"),
        _fake_eval(
            "ev-2",
            "eval_two",
            etag="etag-b",
            evaluation_datasets=[f"{TEST_APP}/evaluationDatasets/ds-release"],
        ),
    ]
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )
    with pytest.raises(RuntimeError, match="referenced by evaluation dataset"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()
    fake_client.create_evaluation.assert_not_called()
    fake_client.client.list_evaluation_datasets.assert_not_called()

    fake_client.list_evaluations.return_value = [_fake_eval("ev-1", "eval_one")]

    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(res, {}, {}, personas=personas),
    )
    with pytest.raises(RuntimeError, match="failed to load non-empty tool_map"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()

    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res,
            {"route_banking_intent": f"{TEST_APP}/tools/tool-id-route-999"},
            _DEFAULT_LIVE_AGENT_MAP,
            personas=personas,
        ),
    )
    with pytest.raises(ValueError, match="Unresolved tool reference"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()

    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )
    valid_proto_1 = ces_types.Evaluation(
        name=f"{TEST_APP}/evaluations/ev-new-1",
        display_name="eval_one",
        golden=ces_types.Evaluation.Golden(turns=[ces_types.Evaluation.GoldenTurn()]),
        invalid=False,
    )
    invalid_proto_2 = ces_types.Evaluation(
        name=f"{TEST_APP}/evaluations/ev-new-2",
        display_name="eval_two",
        golden=ces_types.Evaluation.Golden(turns=[ces_types.Evaluation.GoldenTurn()]),
        invalid=True,
    )
    list_calls = {"n": 0}

    def _list_for_invalid(_app: str = "") -> list[Any]:
        list_calls["n"] += 1
        return [] if list_calls["n"] == 1 else [valid_proto_1, invalid_proto_2]

    fake_client.list_evaluations.side_effect = _list_for_invalid
    fake_client.create_evaluation.side_effect = lambda evaluation, app_name="": (
        valid_proto_1
        if evaluation["displayName"] == "eval_one"
        else ces_types.Evaluation(
            name=f"{TEST_APP}/evaluations/ev-new-2",
            display_name="eval_two",
            golden=ces_types.Evaluation.Golden(turns=[ces_types.Evaluation.GoldenTurn()]),
            invalid=False,
        )
    )
    with pytest.raises(RuntimeError, match="server marked managed golden evaluation\\(s\\) invalid"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)

    # Active run appearing during interactive TTY prod confirmation blocks mutation
    fake_client.list_evaluations.side_effect = None
    fake_client.list_evaluations.return_value = [_fake_eval("ev-1", "eval_one")]
    fake_client.client.delete_evaluation.reset_mock()
    active_state = {"appeared": False}

    def _runs_during_tty(*, parent: str) -> list[Any]:
        del parent
        if active_state["appeared"]:
            return [
                SimpleNamespace(
                    name=f"{TEST_APP}/evaluationRuns/run-late",
                    state=SimpleNamespace(name="RUNNING"),
                    operation="op-late",
                )
            ]
        return []

    fake_client.client.list_evaluation_runs.side_effect = _runs_during_tty

    class _FakeTty:
        def isatty(self) -> bool:
            return True

        def readline(self) -> str:
            active_state["appeared"] = True
            return "y\n"

    monkeypatch.setattr(run_golden_evals.sys, "stdin", _FakeTty())
    with pytest.raises(RuntimeError, match="active RUNNING/QUEUED evaluation run"):
        run_golden_evals.sync_evals(
            TEST_APP,
            tmp_path,
            app_dir=APP_DIR,
            assume_yes=False,
            prod_app_resource=TEST_APP,
        )
    fake_client.client.delete_evaluation.assert_not_called()

    # --replace-all without --yes is refused even on an interactive TTY
    fake_client.client.list_evaluation_runs.side_effect = None
    fake_client.client.list_evaluation_runs.return_value = []
    with pytest.raises(RuntimeError, match="explicit --replace-all --yes is required"):
        run_golden_evals.sync_evals(
            TEST_APP,
            tmp_path,
            app_dir=APP_DIR,
            assume_yes=False,
            replace_all=True,
            prod_app_resource=TEST_APP,
        )


def test_resolve_evaluations_by_prefix_excludes_scenarios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_client = MagicMock()
    fake_client.list_evaluations.return_value = [
        _fake_eval("g1", "chloe_hero", is_golden=True),
        _fake_eval("s1", "chloe_scenario", is_golden=False),
    ]
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    assert run_golden_evals.resolve_evaluations_by_prefix(TEST_APP, "chloe") == [
        f"{TEST_APP}/evaluations/g1"
    ]


def test_partner_pilot_filters_mixed_yaml_leaves_excluded_remote_untouched_and_skips_in_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In partner_pilot mode, filter per conversation, never delete excluded remotes, and skip them on run."""
    mixed_yaml = tmp_path / "mixed_rewards.yaml"
    mixed_yaml.write_text(
        """common_session_parameters:
  persona_id: "chloe"
conversations:
  - conversation: "rewards_sample_demo_journey"
    tags:
      - "P0"
      - "rewards"
      - "sample_demo_only"
    turns:
      - user: "Show local rewards."
        tool_calls:
          - action: route_banking_intent
            args:
              intent: "REWARDS"
          - action: transfer_to_agent
            args:
              agent: "rewards_agent"
        agent:
          - "# silent"
          - "Sample Manchester rewards."
  - conversation: "rewards_pilot_custom_journey"
    tags:
      - "P0"
      - "rewards"
      - "pilot"
    turns:
      - user: "Show local rewards."
        tool_calls:
          - action: route_banking_intent
            args:
              intent: "REWARDS"
          - action: transfer_to_agent
            args:
              agent: "rewards_agent"
        agent:
          - "# silent"
          - "Pilot rewards."
""",
        encoding="utf-8",
    )

    pilot_manifest = run_golden_evals.preflight_goldens(
        tmp_path, app_dir=APP_DIR, catalog_mode="partner_pilot"
    )
    assert len(pilot_manifest) == 1
    assert pilot_manifest[0][1] == ["rewards_pilot_custom_journey"]

    full_manifest = run_golden_evals.preflight_goldens(
        tmp_path,
        app_dir=APP_DIR,
        catalog_mode="partner_pilot",
        include_sample_demo=True,
    )
    assert full_manifest[0][1] == [
        "rewards_sample_demo_journey",
        "rewards_pilot_custom_journey",
    ]

    remote_store = [
        _fake_eval("ev-old-pilot", "rewards_pilot_custom_journey", is_golden=True),
        _fake_eval("ev-stale-sample", "rewards_sample_demo_journey", is_golden=True),
        _fake_eval("ev-unrelated", "external_partner_eval", is_golden=True),
    ]
    deleted_names: list[str] = []
    created_names: list[str] = []

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.list_evaluations.side_effect = lambda _app=None, app_name=None: list(remote_store)

    def _del(*, request: Any) -> None:
        deleted_names.append(request.name)
        remote_store[:] = [ev for ev in remote_store if ev.name != request.name]

    def _create(evaluation: dict[str, Any], app_name: str = "") -> SimpleNamespace:
        del app_name
        created_names.append(evaluation["displayName"])
        ev = _fake_eval("ev-new-pilot", evaluation["displayName"], is_golden=True)
        remote_store.append(ev)
        return ev

    fake_client.client.delete_evaluation.side_effect = _del
    fake_client.create_evaluation.side_effect = _create

    tool_map = {"route_banking_intent": f"{TEST_APP}/tools/tool-id-route-999"}
    agent_map = {"rewards_agent": f"{TEST_APP}/agents/agent-id-rewards-777"}
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, tool_map, agent_map, personas=personas
        ),
    )

    run_golden_evals.sync_evals(
        TEST_APP,
        tmp_path,
        app_dir=APP_DIR,
        assume_yes=True,
        catalog_mode="partner_pilot",
    )

    assert deleted_names == [f"{TEST_APP}/evaluations/ev-old-pilot"]
    assert created_names == ["rewards_pilot_custom_journey"]
    assert {ev.display_name for ev in remote_store} == {
        "rewards_pilot_custom_journey",
        "rewards_sample_demo_journey",
        "external_partner_eval",
    }

    excluded = run_golden_evals.excluded_sample_demo_golden_names(
        tmp_path, app_dir=APP_DIR, catalog_mode="partner_pilot"
    )
    assert excluded == {"rewards_sample_demo_journey"}
    resolved = run_golden_evals.resolve_evaluations_by_prefix(
        TEST_APP, "rewards_", excluded_names=excluded
    )
    assert resolved == [f"{TEST_APP}/evaluations/ev-new-pilot"]


def test_attempt_golden_run_executes_lro_batches_and_fails_closed_on_missing_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """attempt_golden_run awaits the platform LRO, fetches ordered results, and fails closed on missing outcomes."""
    from google.cloud.ces_v1beta import types as ces_types

    ev_a = f"{TEST_APP}/evaluations/eval-a"
    ev_b = f"{TEST_APP}/evaluations/eval-b"
    res_a = ces_types.EvaluationResult(
        name=f"{ev_a}/results/r-a",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.FAIL,
    )
    res_b = ces_types.EvaluationResult(
        name=f"{ev_b}/results/r-b",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.PASS,
    )

    fake_client = MagicMock()
    captured_requests: list[Any] = []

    def _run_eval(*, request: Any) -> Any:
        captured_requests.append(request)
        op = MagicMock()
        op.result.return_value = SimpleNamespace(
            evaluation_run=f"{TEST_APP}/evaluationRuns/run-1"
        )
        op.metadata = None
        return op

    fake_client.client.run_evaluation.side_effect = _run_eval
    fake_client.client.get_evaluation_run.return_value = SimpleNamespace(
        name=f"{TEST_APP}/evaluationRuns/run-1",
        state=SimpleNamespace(name="COMPLETED"),
        evaluation_results=[res_b.name, res_a.name],
    )
    fake_client.get_evaluation_result.side_effect = lambda rn: (
        res_a if rn == res_a.name else res_b
    )

    fake_eu = MagicMock()
    captured_ordered: list[list[Any]] = []

    def _to_df(*, results: list[Any]) -> dict[str, Any]:
        captured_ordered.append(list(results))
        return {
            "failures": pd.DataFrame(
                [
                    {
                        "display_name": "eval_a",
                        "turn_index": 1,
                        "failure_type": "TOOL_CALL",
                        "expected": "foo",
                        "actual": "bar",
                    }
                ]
            )
        }

    fake_eu.evals_to_dataframe.side_effect = _to_df

    import cxas_scrapi.cli.main as scrapi_cli_main

    monkeypatch.setattr(scrapi_cli_main, "filter_metrics_and_assess", lambda _r, _v: False)
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(run_golden_evals, "eval_utils_client", lambda _res: fake_eu)

    run_res = run_golden_evals.attempt_golden_run(TEST_APP, [ev_a, ev_b], "FAKE")
    assert run_res.passed is False
    assert run_res.failed_count == 1
    assert len(run_res.failures) == 1
    assert captured_requests[0].golden_run_method == ces_types.GoldenRunMethod.NAIVE
    assert (
        captured_requests[0].config.tool_call_behaviour
        == ces_types.EvaluationToolCallBehaviour.FAKE
    )
    assert [r.name for r in captured_ordered[0]] == [res_a.name, res_b.name]

    # Missing result for ev_b raises RuntimeError rather than silently passing
    fake_client.client.get_evaluation_run.return_value = SimpleNamespace(
        name=f"{TEST_APP}/evaluationRuns/run-1",
        state=SimpleNamespace(name="ERROR"),
        evaluation_results=[res_a.name],
    )
    with pytest.raises(RuntimeError, match="unreconciled evaluation"):
        run_golden_evals.attempt_golden_run(TEST_APP, [ev_a, ev_b], "FAKE")

    # Missing evaluation_run on LRO response raises RuntimeError
    op_empty = MagicMock()
    op_empty.result.return_value = SimpleNamespace(evaluation_run="")
    op_empty.metadata = None
    fake_client.client.run_evaluation.side_effect = None
    fake_client.client.run_evaluation.return_value = op_empty
    with pytest.raises(RuntimeError, match="without returning an evaluation_run"):
        run_golden_evals.attempt_golden_run(TEST_APP, [ev_a], "FAKE")

    # 11-eval REAL run splits into two batches (10 + 1) and scores combined ordered results
    eleven_evals = [f"{TEST_APP}/evaluations/eval-{i:02d}" for i in range(1, 12)]
    results_by_res_name = {
        f"{ev}/results/r-{i:02d}": ces_types.EvaluationResult(
            name=f"{ev}/results/r-{i:02d}",
            execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
            evaluation_status=ces_types.EvaluationResult.Outcome.PASS,
        )
        for i, ev in enumerate(eleven_evals, start=1)
    }
    real_requests: list[Any] = []
    run_results_by_run: dict[str, list[str]] = {}

    def _run_batch(*, request: Any) -> Any:
        real_requests.append(request)
        batch_idx = len(real_requests)
        run_id = f"{TEST_APP}/evaluationRuns/run-batch-{batch_idx}"
        # Return result names in reverse order to prove combined ordering follows evaluation_names
        run_results_by_run[run_id] = [
            f"{ev}/results/r-{eleven_evals.index(ev) + 1:02d}"
            for ev in reversed(list(request.evaluations))
        ]
        op = MagicMock()
        op.result.return_value = SimpleNamespace(evaluation_run=run_id)
        op.metadata = None
        return op

    fake_client.client.run_evaluation.side_effect = _run_batch
    fake_client.client.get_evaluation_run.side_effect = lambda *, name: SimpleNamespace(
        name=name,
        state=SimpleNamespace(name="COMPLETED"),
        evaluation_results=run_results_by_run[name],
    )
    fake_client.get_evaluation_result.side_effect = lambda rn: results_by_res_name[rn]
    captured_ordered.clear()
    fake_eu.evals_to_dataframe.side_effect = lambda *, results: (
        captured_ordered.append(list(results)) or {"failures": pd.DataFrame()}
    )
    monkeypatch.setattr(scrapi_cli_main, "filter_metrics_and_assess", lambda _r, _v: True)

    real_res = run_golden_evals.attempt_golden_run(TEST_APP, eleven_evals, "REAL")
    assert real_res.passed is True
    assert real_res.failed_count == 0
    assert real_res.failures == []
    assert [len(req.evaluations) for req in real_requests] == [10, 1]
    assert all(
        req.config.tool_call_behaviour == ces_types.EvaluationToolCallBehaviour.REAL
        for req in real_requests
    )
    assert [r.name for r in captured_ordered[0]] == [
        f"{ev}/results/r-{i:02d}" for i, ev in enumerate(eleven_evals, start=1)
    ]


def test_evaluate_prefix_honest_reporting_counts_and_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """First-pass failures stay red, infra errors skip --retry-failed, and incomplete cleanup raises."""
    from google.cloud.ces_v1beta import types as ces_types

    ev_a = f"{TEST_APP}/evaluations/eval-a"
    ev_b = f"{TEST_APP}/evaluations/eval-b"

    monkeypatch.setattr(
        run_golden_evals,
        "resolve_evaluations_by_prefix",
        lambda _app, _p, **_kw: [ev_a],
    )
    attempts = {"count": 0}

    def _fail_first(*_a, **_kw):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return run_golden_evals.GoldenRunResult(passed=False, failures=[], failed_count=1)
        return run_golden_evals.GoldenRunResult(passed=True, failures=[], failed_count=0)

    monkeypatch.setattr(run_golden_evals, "attempt_golden_run", _fail_first)

    outcome = run_golden_evals.evaluate_prefix(TEST_APP, "chloe", "FAKE")
    assert outcome.passed is False
    assert outcome.failed == 1
    assert attempts["count"] == 1
    assert "no detailed failure records returned for this run" in caplog.text

    attempts["count"] = 0
    outcome_retry = run_golden_evals.evaluate_prefix(
        TEST_APP, "chloe", "FAKE", retry_failed=True
    )
    assert outcome_retry.passed is False
    assert outcome_retry.rerun_passed is True
    assert attempts["count"] == 2

    # Infra error keeps failed=0 and does not trigger --retry-failed
    infra_calls = {"n": 0}

    def _boom_infra(*_a, **_kw):
        infra_calls["n"] += 1
        raise RuntimeError("network down")

    monkeypatch.setattr(run_golden_evals, "attempt_golden_run", _boom_infra)
    infra_outcome = run_golden_evals.evaluate_prefix(
        TEST_APP, "chloe", "FAKE", retry_failed=True
    )
    assert infra_outcome.passed is False
    assert infra_outcome.infra_error is True
    assert infra_outcome.failed == 0
    assert infra_outcome.rerun_passed is None
    assert infra_calls["n"] == 1

    # Mixed PASS + OUTCOME_UNSPECIFIED counts 1 failure
    res_unspec = ces_types.EvaluationResult(
        name=f"{ev_a}/results/r-unspec",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.OUTCOME_UNSPECIFIED,
    )
    res_pass = ces_types.EvaluationResult(
        name=f"{ev_b}/results/r-pass",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.PASS,
    )
    assert run_golden_evals._count_failed_terminal_results([res_unspec, res_pass]) == 1

    caplog.clear()
    with caplog.at_level("INFO"):
        run_golden_evals._log_stability_summary(
            [
                [
                    run_golden_evals.PrefixOutcome("chloe", passed=False, total=2, failed=1),
                    run_golden_evals.PrefixOutcome("david", passed=False, total=1, failed=0, infra_error=True),
                ]
            ]
        )
    assert "1/3 evaluations passed on first attempt (33.3%)" in caplog.text
    assert "infra errors: 1" in caplog.text

    # Incomplete cleanup_active_runs raises RuntimeError
    fake_cleanup = MagicMock()
    fake_cleanup.client.list_evaluation_runs.return_value = [
        SimpleNamespace(
            name=f"{TEST_APP}/evaluationRuns/run-1",
            state=SimpleNamespace(name="RUNNING"),
            operation="op-1",
        )
    ]
    fake_cleanup.client.delete_evaluation_run.side_effect = RuntimeError("permission denied")
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_cleanup)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_cleanup)
    with pytest.raises(RuntimeError, match="Incomplete active evaluation run cleanup"):
        run_golden_evals.cleanup_active_runs(TEST_APP, assume_yes=True)


def test_preflight_goldens_rejects_persona_drift_undeclared_and_protected_vars(
    tmp_path: Path,
) -> None:
    """Golden preflight hydrates canonical personas and fails closed on drift, unknown persona, or protected turn vars."""
    bad_cases = [
        (
            "missing_session_blocks",
            "",
            "",
            "canonical 'persona_id'",
        ),
        (
            "misspelled_common_block",
            "common_session_param:\n  persona_id: chloe\n",
            "",
            "canonical 'persona_id'",
        ),
        (
            "unknown_persona",
            "common_session_parameters:\n  persona_id: unknown_user\n",
            "",
            "unknown persona_id",
        ),
        (
            "missing_persona_id",
            "common_session_parameters:\n  demo_date: '2026-11-24'\n",
            "",
            "canonical 'persona_id'",
        ),
        (
            "drifted_first_name",
            "common_session_parameters:\n  persona_id: chloe\n  first_name: Wrong\n",
            "",
            "does not match persona",
        ),
        (
            "drifted_snapshot",
            "common_session_parameters:\n  persona_id: chloe\n  customer_snapshot:\n    user:\n      first_name: Drifted\n",
            "",
            "customer_snapshot drifted",
        ),
        (
            "undeclared_session_var",
            "common_session_parameters:\n  persona_id: chloe\n  bogus_var: 1\n",
            "",
            "undeclared session parameter",
        ),
        (
            "undeclared_turn_var",
            "common_session_parameters:\n  persona_id: chloe\n",
            "        variables:\n          bogus_turn_var: 1\n",
            "undeclared turn variable",
        ),
        (
            "protected_turn_var",
            "common_session_parameters:\n  persona_id: chloe\n",
            "        variables:\n          customer_snapshot: {}\n",
            "server-owned identity/snapshot",
        ),
    ]
    for case_id, header_yaml, turn_vars_yaml, expected_err in bad_cases:
        case_dir = tmp_path / case_id
        case_dir.mkdir()
        (case_dir / "bad.yaml").write_text(
            f"{header_yaml}"
            "conversations:\n"
            f'  - conversation: "{case_id}_conv"\n'
            "    turns:\n"
            '      - user: "Hello"\n'
            f"{turn_vars_yaml}"
            '        agent: "Hi."\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=expected_err):
            run_golden_evals.preflight_goldens(case_dir, app_dir=APP_DIR)


def test_active_catalog_mode_follows_configured_app_workspace_and_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configured app_dir governs catalog_mode and persona hydration, and missing/blank metadata fails closed."""
    pilot_ws = tmp_path / "pilot_ws"
    pilot_app = pilot_ws / "cxas_app" / "Cloudbank"
    (pilot_ws / "shared" / "personas").mkdir(parents=True)
    shutil.copytree(APP_DIR, pilot_app)
    for pf in (CLOUDBANK_ROOT / "shared" / "personas").glob("*.json"):
        data = json.loads(pf.read_text(encoding="utf-8"))
        if pf.stem == "chloe":
            data["user"]["first_name"] = "ChloePilot"
        (pilot_ws / "shared" / "personas" / pf.name).write_text(
            json.dumps(data), encoding="utf-8"
        )
    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "partner_pilot", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )

    # Verify sync_evals passes workspace-specific personas into eval_utils_client (never falling back to repo personas)
    pilot_goldens = tmp_path / "pilot_goldens"
    pilot_goldens.mkdir()
    _write_valid_golden(pilot_goldens / "chloe_pilot.yaml", "chloe_pilot_check")
    uploaded_payloads: list[dict[str, Any]] = []
    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    remote_store: list[Any] = []
    fake_client.list_evaluations.side_effect = lambda _app=None: list(remote_store)

    def _create_pilot(evaluation: dict[str, Any], app_name: str = "") -> SimpleNamespace:
        del app_name
        uploaded_payloads.append(evaluation)
        ev = _fake_eval("ev-pilot-1", evaluation["displayName"], is_golden=True)
        remote_store.append(ev)
        return ev

    fake_client.create_evaluation.side_effect = _create_pilot
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res, personas=None: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, personas=personas
        ),
    )
    run_golden_evals.sync_evals(
        TEST_APP, pilot_goldens, app_dir=pilot_app, assume_yes=True
    )
    assert len(uploaded_payloads) == 1
    pilot_vars = uploaded_payloads[0]["golden"]["turns"][0]["steps"][0]["userInput"]["variables"]
    assert pilot_vars["first_name"] == "ChloePilot"
    assert pilot_vars["customer_snapshot"]["user"]["first_name"] == "ChloePilot"

    assert (
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)
        == "partner_pilot"
    )
    manifest = run_golden_evals.preflight_goldens(GOLDENS_DIR, app_dir=pilot_app)
    active_names = {name for _, names in manifest for name in names}
    assert "rewards_nearby_filter_and_source_journey" not in active_names
    assert "chloe_hero_multi_product_journey" in active_names

    demo_cfg_dir = tmp_path / "demo_cfg_ws"
    (demo_cfg_dir / "shared").mkdir(parents=True)
    (demo_cfg_dir / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "sample_demo", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )
    cfg_path = demo_cfg_dir / "gecx-config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "gcp_project_id": "demo-proj",
                "location": "eu",
                "app_name": "Cloudbank",
                "deployed_app_id": "11111111-2222-3333-4444-555555555555",
                "app_dir": str(pilot_ws / "cxas_app"),
                "goldens_dir": str(GOLDENS_DIR),
                "simulations_dir": str(CLOUDBANK_ROOT / "evals" / "simulations"),
            }
        ),
        encoding="utf-8",
    )
    ws = run_golden_evals.load_workspace(cfg_path)
    assert ws.root == demo_cfg_dir.resolve()
    assert ws.app_dir == pilot_app.resolve()
    assert (
        run_golden_evals.active_catalog_mode(
            goldens_dir=ws.goldens_dir, app_dir=ws.app_dir, workspace_root=ws.root
        )
        == "partner_pilot"
    )
    run_golden_evals.main(["--config", str(cfg_path), "preflight"])

    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid or missing catalog_mode"):
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)

    (pilot_ws / "shared" / "rewards_merchants.json").unlink()
    with pytest.raises(ValueError, match="missing rewards catalogue"):
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)


def test_run_target_selection_scan_counts_and_pilot_fail_closed_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 0 YAML reads when unfiltered, 1 scan in pilot mode without preflight, and fail-closed empty/malformed/duplicate guards."""
    ws_root = tmp_path / "ws"
    goldens_dir = ws_root / "evals" / "goldens"
    shared_dir = ws_root / "shared"
    app_dir = ws_root / "cxas_app" / "Cloudbank"
    goldens_dir.mkdir(parents=True)
    shared_dir.mkdir(parents=True)
    app_dir.mkdir(parents=True)

    merchants_path = shared_dir / "rewards_merchants.json"
    merchants_path.write_text(json.dumps({"catalog_mode": "partner_pilot"}), encoding="utf-8")

    journeys_yaml = goldens_dir / "journeys.yaml"
    journeys_yaml.write_text(
        "conversations:\n"
        "  - conversation: core_balance\n"
        "    tags: [core]\n"
        "    turns: [{user: hi, agent: hello}]\n"
        "  - conversation: rewards_manchester_demo\n"
        "    tags: [rewards, sample_demo_only]\n"
        "    turns: [{user: rewards, agent: ok}]\n",
        encoding="utf-8",
    )
    cfg_path = ws_root / "gecx-config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "gcp_project_id": "demo-proj",
                "location": "eu",
                "app_name": "Cloudbank",
                "deployed_app_id": "app-1",
                "app_dir": "cxas_app/",
                "goldens_dir": "evals/goldens",
                "golden_prefixes": ["core_", "rewards_"],
            }
        ),
        encoding="utf-8",
    )

    yaml_reads = 0
    orig_read_text = Path.read_text

    def _counting_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        nonlocal yaml_reads
        if self.suffix == ".yaml":
            yaml_reads += 1
        return orig_read_text(self, *args, **kwargs)

    live_calls: list[tuple[list[str], set[str] | None]] = []

    def _fake_live_run(
        _app_res: str,
        prefixes: list[str],
        **_kw: Any,
    ) -> None:
        live_calls.append((list(prefixes), _kw.get("excluded_names")))

    def _boom_preflight(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("live run target selection must not invoke preflight_goldens")

    monkeypatch.setattr(Path, "read_text", _counting_read_text)
    monkeypatch.setattr(run_golden_evals, "run_live_evaluations", _fake_live_run)
    monkeypatch.setattr(run_golden_evals, "preflight_goldens", _boom_preflight)

    # 1. Pilot mode scans fixture YAML exactly once and filters sample_demo_only prefixes.
    run_golden_evals.main(["--config", str(cfg_path), "run", "prod"])
    assert yaml_reads == 1
    assert live_calls == [(["core_"], {"rewards_manchester_demo"})]

    # 2. --include-sample-demo and sample_demo mode read zero YAMLs even with an unfinished/broken YAML present.
    live_calls.clear()
    yaml_reads = 0
    broken_yaml = goldens_dir / "wip.yaml"
    broken_yaml.write_text("::: not valid yaml :::\n", encoding="utf-8")

    run_golden_evals.main(["--config", str(cfg_path), "run", "prod", "--include-sample-demo"])
    assert yaml_reads == 0
    assert live_calls == [(["core_", "rewards_"], None)]

    live_calls.clear()
    merchants_path.write_text(json.dumps({"catalog_mode": "sample_demo"}), encoding="utf-8")
    run_golden_evals.main(["--config", str(cfg_path), "run", "prod"])
    assert yaml_reads == 0
    assert live_calls == [(["core_", "rewards_"], None)]

    # 3. Pilot mode fails closed on malformed YAML, duplicate names, and all-excluded suites (zero live calls).
    live_calls.clear()
    merchants_path.write_text(json.dumps({"catalog_mode": "partner_pilot"}), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML syntax"):
        run_golden_evals.main(["--config", str(cfg_path), "run", "prod"])
    assert live_calls == []
    broken_yaml.unlink()

    journeys_yaml.write_text(
        "conversations:\n"
        "  - conversation: dup_conv\n"
        "    tags: [core]\n"
        "  - conversation: dup_conv\n"
        "    tags: [sample_demo_only]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate golden display name"):
        run_golden_evals.main(["--config", str(cfg_path), "run", "prod"])
    assert live_calls == []

    # All local goldens excluded -> refuse to fall back to [""] or call live runner.
    cfg_path.write_text(
        json.dumps(
            {
                "gcp_project_id": "demo-proj",
                "location": "eu",
                "app_name": "Cloudbank",
                "deployed_app_id": "app-1",
                "app_dir": "cxas_app/",
                "goldens_dir": "evals/goldens",
            }
        ),
        encoding="utf-8",
    )
    journeys_yaml.write_text(
        "conversations:\n"
        "  - conversation: rewards_only_demo\n"
        "    tags: [rewards, sample_demo_only]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="No active golden evaluations remained"):
        run_golden_evals.main(["--config", str(cfg_path), "run", "prod"])
    assert live_calls == []
