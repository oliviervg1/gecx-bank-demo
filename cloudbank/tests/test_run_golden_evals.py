"""Offline unit tests for run_golden_evals preflight, scoped sync, stall recovery, and honest scoring."""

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
):
    from cxas_scrapi.utils.eval_utils import EvalUtils

    eu = EvalUtils.__new__(EvalUtils)
    eu.app_name = app_resource
    eu.tool_map = dict(tool_map)
    eu.agent_map = dict(agent_map)
    eu.eval_client = eval_client
    eu._process_dataset_turn = py_types.MethodType(
        run_golden_evals.build_ordered_turn_steps, eu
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
        lambda _res: (_ for _ in ()).throw(AssertionError("RPC forbidden in preflight")),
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
    # 1. Empty directory
    with pytest.raises(ValueError, match="No golden YAML files"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)

    # 2. Valid file alongside malformed YAML -> fails closed
    _write_valid_golden(tmp_path / "a_valid.yaml", "valid_one")
    (tmp_path / "b_bad.yaml").write_text("conversations: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_bad.yaml").unlink()

    # 3. Duplicate display name across files
    _write_valid_golden(tmp_path / "b_dup.yaml", "valid_one")
    with pytest.raises(ValueError, match="duplicate golden display name"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_dup.yaml").unlink()

    # 4. Turn with zero assertions (empty agent and no tool_calls)
    (tmp_path / "b_empty_turn.yaml").write_text(
        """conversations:
  - conversation: "zero_assert_eval"
    turns:
      - user: "Hello"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="at least one tool_calls entry or non-silent agent"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_empty_turn.yaml").unlink()

    # 5. Any conversation expectations (even resource-like strings) fail offline preflight cleanly (F5)
    for exp_val in (
        "Must be polite",
        f"{TEST_APP}/evaluationExpectations/exp-1",
    ):
        (tmp_path / "b_exp.yaml").write_text(
            f"""conversations:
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

    # 6. Padded conversation display names are rejected (F4)
    _write_valid_golden(tmp_path / "b_padded.yaml", " padded_name ")
    with pytest.raises(ValueError, match="leading or trailing whitespace"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_padded.yaml").unlink()

    # 7. Targetless transfer_to_agent fails preflight instead of compiling as a system call (R2 F3)
    (tmp_path / "b_targetless_transfer.yaml").write_text(
        """conversations:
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

    # 8. String tool_call.output fails Evaluation proto wire validation in preflight (R2 F3)
    (tmp_path / "b_string_output.yaml").write_text(
        """conversations:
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
    with pytest.raises(ValueError, match="toolResponse\\.response must be a JSON object"):
        run_golden_evals.preflight_goldens(tmp_path, app_dir=APP_DIR)
    (tmp_path / "b_string_output.yaml").unlink()

    # 9. Unknown custom tool action fails offline preflight instead of fabricating a tool resource (F4)
    (tmp_path / "b_unknown_tool.yaml").write_text(
        """conversations:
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


def test_sync_cli_requires_explicit_target() -> None:
    """Standalone `sync` must never silently default to prod."""
    parser = run_golden_evals.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["sync"])
    args = parser.parse_args(["sync", "dev"])
    assert args.target == "dev"


def test_sync_evals_scopes_deletions_blocks_collisions_and_binds_live_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Managed sync preserves unrelated goldens & scenarios, aborts on collision, and binds real remote IDs."""
    _write_valid_golden(tmp_path / "g1.yaml", "managed_one")

    # Remote display names intentionally differ from resource IDs to prove live binding before create.
    tool_map = {
        "route_banking_intent": f"{TEST_APP}/tools/tool-id-route-999",
        "assist_everyday_banking": f"{TEST_APP}/tools/tool-id-everyday-888",
    }
    agent_map = {
        "everyday_banking_agent": f"{TEST_APP}/agents/agent-id-everyday-777",
    }

    remote_store = [
        _fake_eval("ev-old-managed", "managed_one", is_golden=True, etag="etag-old-1"),
        _fake_eval("ev-unrelated-golden", "external_golden", is_golden=True),
        _fake_eval("ev-unrelated-scenario", "custom_scenario", is_golden=False),
    ]
    deleted: list[Any] = []
    created_payloads: list[dict] = []

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.client.list_evaluation_datasets.return_value = []
    fake_client.list_evaluations.side_effect = lambda _app=None: list(remote_store)

    def _delete_req(*, request: Any) -> None:
        deleted.append(request)
        remote_store[:] = [ev for ev in remote_store if ev.name != request.name]

    def _create(evaluation: dict, app_name: str = "") -> SimpleNamespace:
        del app_name
        created_payloads.append(evaluation)
        ev = _fake_eval(f"ev-new-{len(created_payloads)}", evaluation["displayName"], is_golden=True)
        remote_store.append(ev)
        return ev

    fake_client.client.delete_evaluation.side_effect = _delete_req
    fake_client.create_evaluation.side_effect = _create

    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(manage_app, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res: _bound_offline_eval_utils(res, tool_map, agent_map),
    )

    run_golden_evals.sync_evals(
        TEST_APP,
        tmp_path,
        app_dir=APP_DIR,
        assume_yes=True,
        prod_app_resource=TEST_APP,
    )

    # Only the managed golden was deleted via raw DeleteEvaluationRequest(force=False, etag=...)
    assert len(deleted) == 1
    assert deleted[0].name == f"{TEST_APP}/evaluations/ev-old-managed"
    assert deleted[0].force is False
    assert deleted[0].etag == "etag-old-1"
    remaining_names = {ev.display_name for ev in remote_store}
    assert remaining_names == {"managed_one", "external_golden", "custom_scenario"}

    # Verify create_evaluation (not update_evaluation) received live bound resource IDs.
    fake_client.update_evaluation.assert_not_called()
    assert len(created_payloads) == 1
    steps = created_payloads[0]["golden"]["turns"][0]["steps"]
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
        lambda res: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP
        ),
    )

    with pytest.raises(RuntimeError, match="non-golden evaluation\\(s\\) share managed golden display name"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()
    fake_client.delete_evaluation.assert_not_called()
    fake_client.create_evaluation.assert_not_called()

    # Active run also blocks sync even with --yes.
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
    fake_client.client.list_evaluation_datasets.return_value = []
    fake_client.list_evaluations.return_value = []
    calls = {"n": 0}

    def _create_partial(evaluation: dict, app_name: str = "") -> SimpleNamespace:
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
        lambda res: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP
        ),
    )

    with pytest.raises(RuntimeError, match="transient 503"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    assert "Partial golden sync failure" in caplog.text
    assert "eval_alpha" in caplog.text
    assert "eval_beta" in caplog.text
    assert f"sync {TEST_APP} --yes" in caplog.text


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

    # 1. Preflight excludes only sample_demo_only conversation in partner_pilot mode
    pilot_manifest = run_golden_evals.preflight_goldens(
        tmp_path, app_dir=APP_DIR, catalog_mode="partner_pilot"
    )
    assert len(pilot_manifest) == 1
    assert pilot_manifest[0][1] == ["rewards_pilot_custom_journey"]

    # Explicit include_sample_demo=True keeps both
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

    # 2. Sync uploads only pilot conversation and NEVER deletes stale remote sample_demo_only or unrelated evals
    remote_store = [
        _fake_eval("ev-old-pilot", "rewards_pilot_custom_journey", is_golden=True, etag="etag-p1"),
        _fake_eval("ev-stale-sample", "rewards_sample_demo_journey", is_golden=True, etag="etag-s1"),
        _fake_eval("ev-unrelated", "external_partner_eval", is_golden=True, etag="etag-u1"),
    ]
    deleted_names: list[str] = []
    created_names: list[str] = []

    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.client.list_evaluation_datasets.return_value = []
    fake_client.list_evaluations.side_effect = lambda _app=None, app_name=None: list(remote_store)

    def _del(*, request: Any) -> None:
        deleted_names.append(request.name)
        remote_store[:] = [ev for ev in remote_store if ev.name != request.name]

    def _create(evaluation: dict, app_name: str = "") -> SimpleNamespace:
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
        lambda res: _bound_offline_eval_utils(res, tool_map, agent_map),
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
    remaining_display_names = {ev.display_name for ev in remote_store}
    assert remaining_display_names == {
        "rewards_pilot_custom_journey",
        "rewards_sample_demo_journey",
        "external_partner_eval",
    }

    # 3. resolve_evaluations_by_prefix with excluded_sample_demo_golden_names skips the stale sample remote
    excluded = run_golden_evals.excluded_sample_demo_golden_names(
        tmp_path, app_dir=APP_DIR, catalog_mode="partner_pilot"
    )
    assert excluded == {"rewards_sample_demo_journey"}
    resolved = run_golden_evals.resolve_evaluations_by_prefix(
        TEST_APP, "rewards_", excluded_names=excluded
    )
    assert resolved == [f"{TEST_APP}/evaluations/ev-new-pilot"]


def test_run_live_evaluations_never_cancels_other_users_active_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normal `run` must leave unrelated active runs untouched."""
    fake_client = MagicMock()
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(
        run_golden_evals,
        "evaluate_prefix",
        lambda *_a, **_kw: run_golden_evals.PrefixOutcome("chloe", passed=True, total=1),
    )

    run_golden_evals.run_live_evaluations(TEST_APP, ["chloe"], tool_call_behaviour="FAKE")
    fake_client.client.delete_evaluation_run.assert_not_called()
    fake_client.client._transport.operations_client.cancel_operation.assert_not_called()


def test_attempt_golden_run_mixed_stall_preserves_scored_red_without_retrying_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When eval A completes (red) while eval B stalls without emitting a result ID, retry ONLY B."""
    ev_a = f"{TEST_APP}/evaluations/eval-a"
    ev_b = f"{TEST_APP}/evaluations/eval-b"
    launched_batches: list[list[str]] = []

    fake_client = MagicMock()

    def _run_eval(request) -> SimpleNamespace:
        batch = list(request.evaluations)
        launched_batches.append(batch)
        op_id = f"op-{len(launched_batches)}"
        return SimpleNamespace(operation=SimpleNamespace(name=op_id))

    fake_client.client.run_evaluation.side_effect = _run_eval
    fake_client.client.list_evaluation_runs.side_effect = lambda parent: [
        SimpleNamespace(
            name=f"{TEST_APP}/evaluationRuns/run-{len(launched_batches)}",
            operation=f"op-{len(launched_batches)}",
        )
    ]

    res_a = SimpleNamespace(
        name=f"{ev_a}/results/r-a",
        execution_state=SimpleNamespace(name="COMPLETED"),
        evaluation_status=SimpleNamespace(name="FAIL"),
    )
    res_b = SimpleNamespace(
        name=f"{ev_b}/results/r-b",
        execution_state=SimpleNamespace(name="COMPLETED"),
        evaluation_status=SimpleNamespace(name="PASS"),
    )
    cancelled_ops: set[str] = set()
    fake_client.client._transport.operations_client.cancel_operation.side_effect = (
        lambda name: cancelled_ops.add(name)
    )

    def _get_run(name: str) -> SimpleNamespace:
        if name.endswith("run-1"):
            if "op-1" in cancelled_ops:
                return SimpleNamespace(
                    name=name,
                    state=SimpleNamespace(name="CANCELLED"),
                    progress=SimpleNamespace(completed_count=1),
                    evaluation_results=[res_a.name],
                )
            # Only A emitted a result ID; B never did and run-1 stays RUNNING until stall threshold.
            return SimpleNamespace(
                name=name,
                state=SimpleNamespace(name="RUNNING"),
                progress=SimpleNamespace(completed_count=1),
                evaluation_results=[res_a.name],
            )
        return SimpleNamespace(
            name=name,
            state=SimpleNamespace(name="COMPLETED"),
            progress=SimpleNamespace(completed_count=1),
            evaluation_results=[res_b.name],
        )

    fake_client.client.get_evaluation_run.side_effect = _get_run
    fake_client.get_evaluation_result.side_effect = lambda res_name: (
        res_a if res_name == res_a.name else res_b
    )

    fake_eu = MagicMock()
    captured_results: list[list[SimpleNamespace]] = []

    def _to_df(results):
        captured_results.append(list(results))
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

    run_res = run_golden_evals.attempt_golden_run(
        TEST_APP,
        [ev_a, ev_b],
        "FAKE",
        poll_interval_seconds=0.0,
        timeout_seconds=5.0,
        stall_poll_threshold=2,
        hard_stall_poll_threshold=2,
    )

    assert run_res.passed is False
    assert run_res.failed_count == 1
    assert len(run_res.failures) == 1
    assert run_res.failures[0]["display_name"] == "eval_a"
    # Batch 1 launched [A, B]; Batch 2 retried ONLY [B] — A was harvested and never retried!
    assert launched_batches == [[ev_a, ev_b], [ev_b]]
    assert [r.name for r in captured_results[0]] == [res_a.name, res_b.name]
    # Only our stalled run-1 operation was cancelled.
    fake_client.client._transport.operations_client.cancel_operation.assert_called_once_with(
        name="op-1"
    )
    fake_client.client.delete_evaluation_run.assert_called_once_with(
        name=f"{TEST_APP}/evaluationRuns/run-1"
    )


def test_evaluate_prefix_reports_first_pass_failure_honestly_without_historic_fallback(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """First-pass scored failure must stay red and never substitute historic app-wide failures."""
    monkeypatch.setattr(
        run_golden_evals,
        "resolve_evaluations_by_prefix",
        lambda _app, _p: [f"{TEST_APP}/evaluations/ev-1"],
    )
    attempts = {"count": 0}

    def _fail_first(*_a, **_kw):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return run_golden_evals.GoldenRunResult(
                passed=False, failures=[], failed_count=1
            )
        return run_golden_evals.GoldenRunResult(
            passed=True, failures=[], failed_count=0
        )

    monkeypatch.setattr(run_golden_evals, "attempt_golden_run", _fail_first)

    outcome = run_golden_evals.evaluate_prefix(TEST_APP, "chloe", "FAKE")
    assert outcome.passed is False
    assert outcome.failed == 1
    assert attempts["count"] == 1
    assert "no detailed failure records returned for this run" in caplog.text

    # With explicit --retry-failed, rerun is reported separately while outcome.passed remains False!
    attempts["count"] = 0
    outcome_retry = run_golden_evals.evaluate_prefix(
        TEST_APP, "chloe", "FAKE", retry_failed=True
    )
    assert outcome_retry.passed is False
    assert outcome_retry.rerun_passed is True
    assert attempts["count"] == 2


def test_sync_evals_refuses_dataset_references_incomplete_maps_invalid_proto_and_replace_all_tty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover F3 (dataset refs & etag), F4 (empty/incomplete maps & Evaluation.invalid), F5 (non-creating expectations), F8 (active run during TTY confirm), and F9 (--replace-all --yes & allow_abbrev=False)."""
    from google.cloud.ces_v1beta import types as ces_types

    _write_valid_golden(tmp_path / "g1.yaml", "eval_one")
    _write_valid_golden(tmp_path / "g2.yaml", "eval_two")

    # F3: Referenced later item aborts with ZERO deletions (no partial writes)
    fake_client = MagicMock()
    fake_client.client.list_evaluation_runs.return_value = []
    fake_client.client.list_evaluation_datasets.return_value = []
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
        lambda res: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP
        ),
    )

    with pytest.raises(RuntimeError, match="referenced by evaluation dataset"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()
    fake_client.create_evaluation.assert_not_called()

    # F4: Empty live maps (simulating SDK RPC fallback to {}) abort before any delete
    fake_client.list_evaluations.return_value = [_fake_eval("ev-1", "eval_one")]
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res: _bound_offline_eval_utils(res, {}, {}),
    )
    with pytest.raises(RuntimeError, match="failed to load non-empty tool_map"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()

    # F4: Incomplete live maps (missing assist_everyday_banking) abort before any delete
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res: _bound_offline_eval_utils(
            res,
            {"route_banking_intent": f"{TEST_APP}/tools/tool-id-route-999"},
            _DEFAULT_LIVE_AGENT_MAP,
        ),
    )
    with pytest.raises(ValueError, match="Unresolved tool reference"):
        run_golden_evals.sync_evals(TEST_APP, tmp_path, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()

    # F4: Real proto Evaluation.invalid=True returned on post-sync list fails closed
    monkeypatch.setattr(
        run_golden_evals,
        "eval_utils_client",
        lambda res: _bound_offline_eval_utils(
            res, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP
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

    # F5/F9: Uniform non-creating expectations guard rejects both prompts and resource strings with zero writes
    eu_live = _bound_offline_eval_utils(
        TEST_APP, _DEFAULT_LIVE_TOOL_MAP, _DEFAULT_LIVE_AGENT_MAP, eval_client=fake_client
    )
    for bad_exp in (
        f"{TEST_APP}/evaluationExpectations/exp-real",
        "Must be polite",
    ):
        with pytest.raises(ValueError, match="Unsupported conversation-level expectations"):
            eu_live._process_conversation_expectations([bad_exp])
    fake_client.client.create_evaluation_expectation.assert_not_called()

    # R2 F3: Malformed second payload (string tool_call.output) fails wire proto validation with ZERO deletes
    bad_dir = tmp_path / "malformed_second"
    bad_dir.mkdir()
    _write_valid_golden(bad_dir / "a_good.yaml", "eval_one")
    (bad_dir / "b_bad_output.yaml").write_text(
        """conversations:
  - conversation: "eval_two"
    turns:
      - user: "Hello"
        tool_calls:
          - action: route_banking_intent
            args:
              intent: "GREETING"
            output: "string-not-object"
        agent: "Hi."
""",
        encoding="utf-8",
    )
    fake_client.client.delete_evaluation.reset_mock()
    fake_client.list_evaluations.side_effect = None
    fake_client.list_evaluations.return_value = [_fake_eval("ev-1", "eval_one")]
    with pytest.raises(ValueError, match="toolResponse\\.response must be a JSON object"):
        run_golden_evals.sync_evals(TEST_APP, bad_dir, app_dir=APP_DIR, assume_yes=True)
    fake_client.client.delete_evaluation.assert_not_called()

    # F8: Active run appearing DURING interactive TTY prod confirmation blocks first mutation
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

    # F9: --replace-all without --yes is rejected EVEN on an interactive TTY, and abbreviated flags fail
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
    with pytest.raises(SystemExit):
        run_golden_evals.build_parser().parse_args(["sync", "dev", "--replace"])
    with pytest.raises(SystemExit):
        run_golden_evals.build_parser().parse_args(["sync", "dev", "--force"])


def test_partial_final_harvest_exception_missing_run_id_failed_cancel_and_accurate_counts(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Cover R1 F6/F17 + R2 F4/F5/F6 (async cancel reconciliation, late completion, non-stopping cancel, gated --retry-failed, mixed OUTCOME_UNSPECIFIED counts)."""
    from google.cloud.ces_v1beta import types as ces_types

    ev_a = f"{TEST_APP}/evaluations/eval-a"
    ev_b = f"{TEST_APP}/evaluations/eval-b"

    # F6a: Final harvest reads red A then fetching B raises -> fails closed without re-launching A!
    launched: list[list[str]] = []
    fake_client = MagicMock()

    def _run_eval(request) -> SimpleNamespace:
        launched.append(list(request.evaluations))
        return SimpleNamespace(operation=SimpleNamespace(name="op-1"))

    fake_client.client.run_evaluation.side_effect = _run_eval
    fake_client.client.list_evaluation_runs.return_value = [
        SimpleNamespace(name=f"{TEST_APP}/evaluationRuns/run-1", operation="op-1")
    ]
    fake_client.client.get_evaluation_run.return_value = SimpleNamespace(
        name=f"{TEST_APP}/evaluationRuns/run-1",
        state=ces_types.EvaluationRun.EvaluationRunState.ERROR,
        progress=SimpleNamespace(completed_count=1),
        evaluation_results=[f"{ev_a}/results/r-a", f"{ev_b}/results/r-b"],
    )
    res_a_red = ces_types.EvaluationResult(
        name=f"{ev_a}/results/r-a",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.FAIL,
    )

    def _get_result_partial_err(res_name: str) -> Any:
        if res_name.endswith("r-a"):
            return res_a_red
        raise RuntimeError("transient read error on B")

    fake_client.get_evaluation_result.side_effect = _get_result_partial_err
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_client)
    monkeypatch.setattr(run_golden_evals, "eval_utils_client", lambda _res: MagicMock())

    with pytest.raises(RuntimeError, match="refusing to replay unknown outcomes"):
        run_golden_evals.attempt_golden_run(
            TEST_APP, [ev_a, ev_b], "FAKE", poll_interval_seconds=0.0, timeout_seconds=1.0
        )
    assert launched == [[ev_a, ev_b]]

    # F6b: Missing run ID fails closed (no blind replay)
    launched.clear()
    fake_client.client.list_evaluation_runs.return_value = []
    with pytest.raises(RuntimeError, match="never surfaced an evaluation run ID"):
        run_golden_evals.attempt_golden_run(
            TEST_APP, [ev_a], "FAKE", poll_interval_seconds=0.0, timeout_seconds=0.0
        )
    assert launched == [[ev_a]]

    # F4a: Failed cancel_operation fails closed immediately and NEVER falls through to delete_evaluation_run!
    fake_client.client.delete_evaluation_run.reset_mock()
    fake_client.client._transport.operations_client.cancel_operation.side_effect = RuntimeError(
        "cancel denied"
    )
    with pytest.raises(RuntimeError, match="Failed to cancel owned stalled evaluation operation"):
        run_golden_evals._cancel_and_reconcile_owned_run(
            fake_client, "op-1", f"{TEST_APP}/evaluationRuns/run-1", [ev_a], {}
        )
    fake_client.client.delete_evaluation_run.assert_not_called()

    # F4b: cancel_operation returns normally while run stays RUNNING -> fails closed with zero delete/replay!
    fake_stuck = MagicMock()
    stuck_launched: list[list[str]] = []
    fake_stuck.client.run_evaluation.side_effect = lambda request: (
        stuck_launched.append(list(request.evaluations))
        or SimpleNamespace(operation=SimpleNamespace(name="op-stuck"))
    )
    fake_stuck.client.list_evaluation_runs.return_value = [
        SimpleNamespace(name=f"{TEST_APP}/evaluationRuns/run-stuck", operation="op-stuck")
    ]
    fake_stuck.client.get_evaluation_run.return_value = SimpleNamespace(
        name=f"{TEST_APP}/evaluationRuns/run-stuck",
        state=SimpleNamespace(name="RUNNING"),
        progress=SimpleNamespace(completed_count=0),
        evaluation_results=[],
    )
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_stuck)
    with pytest.raises(RuntimeError, match="did not reach a terminal state"):
        run_golden_evals.attempt_golden_run(
            TEST_APP,
            [ev_a],
            "FAKE",
            poll_interval_seconds=0.0,
            timeout_seconds=1.0,
            stall_poll_threshold=1,
            hard_stall_poll_threshold=1,
            cancel_wait_polls=2,
        )
    assert stuck_launched == [[ev_a]]
    fake_stuck.client.delete_evaluation_run.assert_not_called()

    # R3 F2: Unknown/future raw-int run state after cancel_operation MUST fail closed (never treated as terminal)
    fake_unknown = MagicMock()
    fake_unknown.client.get_evaluation_run.return_value = SimpleNamespace(
        name=f"{TEST_APP}/evaluationRuns/run-unk",
        state=99,
        progress=SimpleNamespace(completed_count=0),
        evaluation_results=[],
    )
    with pytest.raises(RuntimeError, match="did not reach a terminal state"):
        run_golden_evals._cancel_and_reconcile_owned_run(
            fake_unknown,
            "op-unk",
            f"{TEST_APP}/evaluationRuns/run-unk",
            [ev_a],
            {},
            cancel_wait_polls=2,
            poll_interval_seconds=0.0,
        )
    fake_unknown.client.delete_evaluation_run.assert_not_called()

    # F4c: Late red completion during async cancellation is harvested and NEVER replayed!
    fake_late = MagicMock()
    late_launched: list[list[str]] = []
    late_cancelled = {"done": False}
    fake_late.client.run_evaluation.side_effect = lambda request: (
        late_launched.append(list(request.evaluations))
        or SimpleNamespace(operation=SimpleNamespace(name=f"op-late-{len(late_launched)}"))
    )
    fake_late.client.list_evaluation_runs.side_effect = lambda parent: [
        SimpleNamespace(
            name=f"{TEST_APP}/evaluationRuns/run-late-{len(late_launched)}",
            operation=f"op-late-{len(late_launched)}",
        )
    ]
    fake_late.client._transport.operations_client.cancel_operation.side_effect = (
        lambda name: late_cancelled.__setitem__("done", True)
    )
    res_b_pass = ces_types.EvaluationResult(
        name=f"{ev_b}/results/r-b",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.PASS,
    )

    def _get_late_run(name: str) -> SimpleNamespace:
        if name.endswith("run-late-1"):
            if late_cancelled["done"]:
                # Both A (red) and B (green) finished while cancellation was in flight!
                return SimpleNamespace(
                    name=name,
                    state=SimpleNamespace(name="CANCELLED"),
                    progress=SimpleNamespace(completed_count=2),
                    evaluation_results=[res_a_red.name, res_b_pass.name],
                )
            return SimpleNamespace(
                name=name,
                state=SimpleNamespace(name="RUNNING"),
                progress=SimpleNamespace(completed_count=0),
                evaluation_results=[],
            )
        raise AssertionError("Unexpected second batch replay after late completion during cancel!")

    fake_late.client.get_evaluation_run.side_effect = _get_late_run
    fake_late.get_evaluation_result.side_effect = lambda res_name: (
        res_a_red if res_name == res_a_red.name else res_b_pass
    )
    fake_eu_late = MagicMock()
    fake_eu_late.evals_to_dataframe.return_value = {"failures": pd.DataFrame()}

    import cxas_scrapi.cli.main as scrapi_cli_main

    monkeypatch.setattr(scrapi_cli_main, "filter_metrics_and_assess", lambda _r, _v: False)
    monkeypatch.setattr(run_golden_evals, "evaluations_client", lambda _res: fake_late)
    monkeypatch.setattr(run_golden_evals, "eval_utils_client", lambda _res: fake_eu_late)

    late_res = run_golden_evals.attempt_golden_run(
        TEST_APP,
        [ev_a, ev_b],
        "FAKE",
        poll_interval_seconds=0.0,
        timeout_seconds=1.0,
        stall_poll_threshold=1,
        hard_stall_poll_threshold=1,
        cancel_wait_polls=2,
    )
    assert late_res.passed is False
    assert late_res.failed_count == 1
    assert late_launched == [[ev_a, ev_b]]

    # F6 (R2): Mixed PASS + COMPLETED/OUTCOME_UNSPECIFIED counts 1 failure (never 0!) + stability summary
    res_a_unspec = ces_types.EvaluationResult(
        name=f"{ev_a}/results/r-unspec",
        execution_state=ces_types.EvaluationResult.ExecutionState.COMPLETED,
        evaluation_status=ces_types.EvaluationResult.Outcome.OUTCOME_UNSPECIFIED,
    )
    assert run_golden_evals._count_failed_terminal_results([res_a_red, res_b_pass]) == 1
    assert run_golden_evals._count_failed_terminal_results([res_a_unspec, res_b_pass]) == 1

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

    # F4d/F17b: Infrastructure error keeps failed=0 and NEVER triggers --retry-failed diagnostic rerun
    monkeypatch.setattr(
        run_golden_evals, "resolve_evaluations_by_prefix", lambda _app, _p: [ev_a, ev_b]
    )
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

    # F17c: Incomplete cleanup_active_runs raises non-zero RuntimeError instead of swallowing failures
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


def test_active_catalog_mode_follows_configured_app_workspace_and_fails_closed(
    tmp_path: Path,
) -> None:
    """Configured app_dir governs catalog_mode even when goldens_dir lives in another tree, and missing/blank modes fail closed."""
    pilot_ws = tmp_path / "pilot_ws"
    pilot_app = pilot_ws / "cxas_app" / "Cloudbank"
    (pilot_ws / "shared").mkdir(parents=True)
    shutil.copytree(APP_DIR, pilot_app)
    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "partner_pilot", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )

    # Separate sample_demo goldens tree vs partner_pilot app workspace -> app_dir MUST win!
    assert (
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)
        == "partner_pilot"
    )
    manifest = run_golden_evals.preflight_goldens(GOLDENS_DIR, app_dir=pilot_app)
    active_names = {name for _, names in manifest for name in names}
    assert "rewards_nearby_filter_and_source_journey" not in active_names
    assert "chloe_hero_multi_product_journey" in active_names

    # Actual CLI combination: config file in a sample_demo dir pointing app_dir to the pilot tree -> app_dir MUST win over ws.root!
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
    cli_manifest = run_golden_evals.preflight_goldens(
        ws.goldens_dir, app_dir=ws.app_dir, workspace_root=ws.root
    )
    cli_names = {name for _, names in cli_manifest for name in names}
    assert "rewards_nearby_filter_and_source_journey" not in cli_names
    assert "chloe_hero_multi_product_journey" in cli_names
    # End-to-end CLI main() preflight succeeds using the pilot app_dir
    run_golden_evals.main(["--config", str(cfg_path), "preflight"])

    # Missing, blank, or unknown catalog_mode MUST fail closed instead of defaulting to sample_demo
    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid or missing catalog_mode"):
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)

    (pilot_ws / "shared" / "rewards_merchants.json").unlink()
    with pytest.raises(ValueError, match="missing rewards catalogue"):
        run_golden_evals.active_catalog_mode(goldens_dir=GOLDENS_DIR, app_dir=pilot_app)
