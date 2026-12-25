"""Offline unit tests for run_simulations preflight, FAKE/REAL dispatch boundary, and result accounting."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import google.auth
import pytest
import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CLOUDBANK_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_simulations  # noqa: E402

APP_DIR = CLOUDBANK_ROOT / "cxas_app" / "Cloudbank"
SIMULATIONS_DIR = CLOUDBANK_ROOT / "evals" / "simulations"
PERSONAS_DIR = CLOUDBANK_ROOT / "shared" / "personas"
TEST_APP = "projects/demo-proj/locations/eu/apps/11111111-2222-3333-4444-555555555555"


def _chloe_snapshot() -> dict[str, Any]:
    return json.loads((PERSONAS_DIR / "chloe.json").read_text(encoding="utf-8"))


def _make_valid_case(
    name: str = "sim_demo_one",
    *,
    tags: list[str] | None = None,
    use_tool_fakes: bool = True,
    expectations: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "tags": list(tags or ["P0", "everyday_banking"]),
        "max_turns": 4,
        "use_tool_fakes": use_tool_fakes,
        "session_parameters": {
            "persona_id": "chloe",
            "demo_date": "2026-11-24",
            "time_of_day": "afternoon",
        },
        "steps": [
            {
                "goal": "Ask for November spending overview.",
                "success_criteria": "Assistant reports November total spending accurately.",
                "response_guide": "Ask about November spending, then thank the assistant.",
                "max_turns": 2,
            }
        ],
        "expectations": list(
            expectations
            or [
                "Assistant reports November spending of £2,018.64.",
                "Assistant highlights the flagged £45 Netflix charge.",
            ]
        ),
    }


def _write_sim_yaml(path: Path, cases: list[dict[str, Any]]) -> None:
    path.write_text(
        yaml.safe_dump({"evals": cases}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def test_preflight_simulations_validates_repo_suite_with_zero_rpcs_and_pilot_filtering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight runs strictly offline (zero ADC / RPCs) and auto-filters sample_demo_only in partner_pilot."""
    monkeypatch.setattr(
        google.auth,
        "default",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("ADC forbidden in preflight")),
    )
    monkeypatch.setattr(
        run_simulations,
        "simulation_evals_client",
        lambda _res: (_ for _ in ()).throw(AssertionError("RPC forbidden in preflight")),
    )

    stock_sample_only = {
        "sim_chloe_local_rewards_nearby_and_source",
        "sim_sarah_weekend_high_street_champion_and_pivot",
    }
    stock_pilot_active = {
        "sim_chloe_hero_spending_to_savings_and_mortgage",
        "sim_tom_renter_borrowing_to_first_home_deposit",
        "sim_sarah_overpayment_exceeds_erc_allowance",
        "sim_david_remortgage_renewal_and_family_reserve",
        "sim_fca_vulnerability_guardrail_positive_distress",
        "sim_fca_vulnerability_guardrail_negative_ordinary_budgeting",
        "sim_prompt_security_guardrail_blocks_jailbreak",
        "sim_model_safety_guardrail_blocks_harmful_request",
    }

    sample_cases = run_simulations.preflight_simulations(
        SIMULATIONS_DIR, app_dir=APP_DIR, catalog_mode="sample_demo"
    )
    sample_names = {c["name"] for c in sample_cases}
    assert stock_sample_only <= sample_names
    assert stock_pilot_active <= sample_names

    # Verify persona hydration from shared/personas/*.json even when omitted from YAML
    chloe_case = next(c for c in sample_cases if c["name"] == "sim_chloe_hero_spending_to_savings_and_mortgage")
    assert chloe_case["session_parameters"]["first_name"] == "Chloe"
    assert chloe_case["session_parameters"]["customer_snapshot"] == _chloe_snapshot()

    # Stock currency-bearing expectations stay pure ASCII ("GBP ") so upstream json.dumps(ensure_ascii=True)
    # does not emit \u00a3 escapes into judge prompts (leaving custom pilot cases unrestricted).
    stock_currency_cases = {
        "sim_chloe_hero_spending_to_savings_and_mortgage",
        "sim_tom_renter_borrowing_to_first_home_deposit",
        "sim_sarah_overpayment_exceeds_erc_allowance",
        "sim_david_remortgage_renewal_and_family_reserve",
    }
    for case in sample_cases:
        if case["name"] in stock_currency_cases:
            for exp in case["expectations"]:
                assert "£" not in exp and exp.isascii(), (
                    f"{case['name']} expectation must stay ASCII ('GBP ') to avoid judge \\u00a3 corruption: {exp!r}"
                )
            assert any("GBP " in exp for exp in case["expectations"]), (
                f"{case['name']} expected explicit 'GBP ' currency amounts in expectations"
            )

    pilot_cases = run_simulations.preflight_simulations(
        SIMULATIONS_DIR, app_dir=APP_DIR, catalog_mode="partner_pilot"
    )
    pilot_names = {c["name"] for c in pilot_cases}
    assert stock_pilot_active <= pilot_names
    assert not (stock_sample_only & pilot_names)


@pytest.mark.parametrize(
    ("mutator", "expected_error"),
    [
        pytest.param(lambda c: c.__setitem__("name", "  padded  "), "leading or trailing whitespace", id="padded_name"),
        pytest.param(lambda c: c.__setitem__("tags", []), "non-empty list of non-empty strings", id="empty_tags"),
        pytest.param(lambda c: c.__setitem__("max_turns", 0), "positive integer", id="zero_max_turns"),
        pytest.param(lambda c: c.__setitem__("max_turns", True), "positive integer", id="bool_max_turns"),
        pytest.param(lambda c: c.__setitem__("use_tool_fakes", "true"), "explicit boolean", id="string_use_tool_fakes"),
        pytest.param(lambda c: c.pop("use_tool_fakes"), "explicit boolean", id="missing_use_tool_fakes"),
        pytest.param(lambda c: c["session_parameters"].__setitem__("undeclared_var", "x"), "undeclared session_parameters", id="undeclared_session_var"),
        pytest.param(lambda c: c.__setitem__("session_parameters", {}), "canonical 'persona_id'", id="empty_session_parameters"),
        pytest.param(
            lambda c: (
                c["session_parameters"].pop("persona_id"),
                c["session_parameters"].__setitem__("customer_snapshot", {"user": {"first_name": "Drifted"}}),
            ),
            "canonical 'persona_id'",
            id="missing_persona_id_with_drifted_snapshot",
        ),
        pytest.param(lambda c: c["session_parameters"].__setitem__("first_name", "Wrong"), "does not match persona", id="wrong_first_name"),
        pytest.param(
            lambda c: c["session_parameters"].__setitem__("customer_snapshot", {"user": {"first_name": "Drifted"}}),
            "customer_snapshot drifted",
            id="drifted_customer_snapshot",
        ),
        pytest.param(
            lambda c: c["steps"][0].__setitem__("inject_variables", {"unknown_var": "1"}),
            "undeclared inject_variables",
            id="undeclared_step_inject_variable",
        ),
        pytest.param(
            lambda c: c["steps"][0].__setitem__("inject_variables", {"customer_snapshot": {}}),
            "server-owned identity/snapshot",
            id="protected_step_inject_customer_snapshot",
        ),
        pytest.param(
            lambda c: c["steps"][0].__setitem__("inject_variables", {"persona_id": "tom"}),
            "server-owned identity/snapshot",
            id="protected_step_inject_persona_id",
        ),
        pytest.param(
            lambda c: c["steps"][0].__setitem__("inject_variables", {"first_name": "Evil"}),
            "server-owned identity/snapshot",
            id="protected_step_inject_first_name",
        ),
        pytest.param(lambda c: c.__setitem__("steps", []), "non-empty list", id="empty_steps"),
        pytest.param(lambda c: c.__setitem__("steps", ["not-a-mapping"]), "must be a mapping", id="non_mapping_step"),
        pytest.param(lambda c: c["steps"][0].__setitem__("goal", "   "), "'goal' must be a non-blank string", id="blank_goal"),
        pytest.param(lambda c: c["steps"][0].__setitem__("success_criteria", ""), "'success_criteria' must be a non-blank string", id="blank_criteria"),
        pytest.param(lambda c: c.__setitem__("expectations", []), "non-empty list of non-blank strings", id="empty_expectations"),
        pytest.param(lambda c: c.__setitem__("expectations", ["   "]), "non-empty list of non-blank strings", id="blank_expectation"),
    ],
)
def test_preflight_simulations_rejects_malformed_scenarios(
    tmp_path: Path,
    mutator: Any,
    expected_error: str,
) -> None:
    """Verify preflight fails closed on every schema, type, variable, step, and expectation defect."""
    bad_case = _make_valid_case("sim_bad")
    mutator(bad_case)
    _write_sim_yaml(tmp_path / "bad.yaml", [bad_case])
    with pytest.raises(ValueError, match=expected_error):
        run_simulations.preflight_simulations(
            tmp_path, app_dir=APP_DIR, catalog_mode="sample_demo"
        )


def test_preflight_rejects_duplicate_names_and_cli_refuses_omitted_target_or_platform_flag(
    tmp_path: Path,
) -> None:
    """Duplicate names fail preflight; CLI refuses missing target, --platform, and empty filters."""
    _write_sim_yaml(tmp_path / "a.yaml", [_make_valid_case("dup_name")])
    _write_sim_yaml(tmp_path / "b.yaml", [_make_valid_case("dup_name")])
    with pytest.raises(ValueError, match="duplicate simulation name"):
        run_simulations.preflight_simulations(
            tmp_path, app_dir=APP_DIR, catalog_mode="sample_demo"
        )

    parser = run_simulations.build_parser()
    # Explicit target is mandatory (never defaults to prod)
    with pytest.raises(SystemExit):
        parser.parse_args(["run"])
    # --platform write mode must not exist
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "dev", "--platform"])

    parsed = parser.parse_args(["run", "dev", "REAL", "--runs", "2", "--parallel", "2"])
    assert parsed.target == "dev"
    assert parsed.behaviour == "REAL"
    assert parsed.runs == 2
    assert parsed.parallel == 2

    # Empty filter selection fails cleanly
    with pytest.raises(ValueError, match="No simulation scenarios matched"):
        run_simulations.select_simulations([_make_valid_case("only_one")], tags=["nonexistent"])


@pytest.mark.parametrize(
    ("behaviour", "expected_use_fakes"),
    [
        pytest.param("FAKE", True, id="cli_fake_sends_use_tool_fakes_true"),
        pytest.param("REAL", False, id="cli_real_overrides_yaml_true_to_false"),
    ],
)
def test_dispatch_boundary_runs_real_simulation_evals_without_adc_or_platform_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    behaviour: str,
    expected_use_fakes: bool,
) -> None:
    """Construct SimulationEvals.__new__ with offline doubles and verify Sessions.run receives exact use_tool_fakes."""
    import cxas_scrapi.evals.simulation_evals as se

    monkeypatch.setattr(
        google.auth,
        "default",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("ADC discovery must never run in unit tests")),
    )

    # YAML declares use_tool_fakes: true so REAL proves CLI override beats YAML default.
    _write_sim_yaml(
        tmp_path / "dispatch.yaml",
        [_make_valid_case("sim_dispatch_case", use_tool_fakes=True)],
    )

    recorded_sessions_calls: list[dict[str, Any]] = []

    class _OfflineSessionsClient:
        def run(self, **kwargs: Any) -> dict[str, Any]:
            recorded_sessions_calls.append(dict(kwargs))
            if len(recorded_sessions_calls) == 1:
                return {
                    "outputs": [
                        {
                            "text": "Good afternoon Chloe, how can I help today?",
                            "turnCompleted": True,
                        }
                    ]
                }
            return {
                "outputs": [
                    {
                        "text": "In November you spent £2,018.64 with a flagged £45 Netflix charge.",
                        "turnCompleted": True,
                        "endSession": {},
                    }
                ]
            }

        def parse_result(self, response: Any) -> Any:
            return response

    ExpectationOutput = se.evaluate_expectations.__globals__["ExpectationOutput"]
    user_turns_generated = 0

    class _OfflineGenAIClient:
        def generate(self, **kwargs: Any) -> Any:
            nonlocal user_turns_generated
            schema = kwargs.get("response_schema")
            if schema is se.LLMUserConversation.Output:
                user_turns_generated += 1
                if user_turns_generated == 1:
                    return se.LLMUserConversation.Output(
                        next_user_utterance="What did I spend in November?",
                        step_progresses=[
                            se.StepProgress(
                                step=se.Step(
                                    goal="Ask for November spending overview.",
                                    success_criteria="Assistant reports November total spending accurately.",
                                ),
                                status=se.StepStatus.IN_PROGRESS,
                                justification="Caller asking spending question.",
                            )
                        ],
                    )
                return se.LLMUserConversation.Output(
                    next_user_utterance="",
                    step_progresses=[
                        se.StepProgress(
                            step=se.Step(
                                goal="Ask for November spending overview.",
                                success_criteria="Assistant reports November total spending accurately.",
                            ),
                            status=se.StepStatus.COMPLETED,
                            justification="Answered.",
                        )
                    ],
                )
            if schema is ExpectationOutput:
                return ExpectationOutput(
                    results=[
                        se.ExpectationResult(
                            expectation="Assistant reports November spending of £2,018.64.",
                            status=se.ExpectationStatus.MET,
                            justification="Exact total reported.",
                        ),
                        se.ExpectationResult(
                            expectation="Assistant highlights the flagged £45 Netflix charge.",
                            status=se.ExpectationStatus.MET,
                            justification="Flagged Netflix charge highlighted.",
                        ),
                    ]
                )
            raise AssertionError(f"Unexpected schema requested in offline double: {schema!r}")

    sim_evals = se.SimulationEvals.__new__(se.SimulationEvals)
    sim_evals.app_name = TEST_APP
    sim_evals.project_id = "demo-proj"
    sim_evals.location = "eu"
    sim_evals.vertex_location = "global"
    sim_evals.expectations_only = False
    sim_evals.naturalness = None
    sim_evals.audio_analysis = False
    sim_evals.sim_user_voices = []
    sim_evals.max_retries = 1
    sim_evals.retry_delay_base = 0
    sim_evals.tools_map = {}
    monkeypatch.setattr(sim_evals, "sessions_client", _OfflineSessionsClient(), raising=False)
    monkeypatch.setattr(sim_evals, "genai_client", _OfflineGenAIClient(), raising=False)
    # Explicitly trap any accidental push_to_platform / platform run attempt
    monkeypatch.setattr(
        sim_evals,
        "run_simulations_on_platform",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("push_to_platform forbidden")),
        raising=False,
    )
    monkeypatch.setattr(run_simulations, "simulation_evals_client", lambda _res: sim_evals)

    passed, errors, results = run_simulations.run_live_simulations(
        TEST_APP,
        tmp_path,
        app_dir=APP_DIR,
        behaviour=behaviour,
        runs=1,
        parallel=1,
        catalog_mode="sample_demo",
    )
    assert passed is True, errors
    assert errors == []
    assert len(results) == 1
    assert recorded_sessions_calls, "Expected at least one Sessions.run call"
    assert all(
        call["use_tool_fakes"] is expected_use_fakes for call in recorded_sessions_calls
    )
    # Verify hydrated first_name and customer_snapshot reached Sessions.run even though omitted in YAML
    first_vars = recorded_sessions_calls[0].get("variables") or {}
    assert first_vars.get("first_name") == "Chloe"
    assert first_vars.get("customer_snapshot") == _chloe_snapshot()


def test_validate_simulation_results_enforces_exact_coverage_and_full_met_expectations() -> None:
    """Reject empty, missing, duplicate, extra, partial-verdict (1/2 Met), error, and failed rows."""
    case_a = _make_valid_case("sim_a", expectations=["exp1", "exp2"])
    case_b = _make_valid_case("sim_b", expectations=["exp1"])
    selected = [case_a, case_b]

    good_row_a1 = {
        "name": "sim_a",
        "run": 1,
        "passed": True,
        "expectation_details": [
            {"expectation": "exp1", "status": "Met"},
            {"expectation": "exp2", "status": "Met"},
        ],
    }
    good_row_b1 = {
        "name": "sim_b",
        "run": 1,
        "passed": True,
        "expectation_details": [
            {"expectation": "exp1", "status": "Met"},
        ],
    }
    assert run_simulations.validate_simulation_results(selected, [good_row_a1, good_row_b1], 1) == []

    # Empty result list fails
    assert run_simulations.validate_simulation_results(selected, [], 1)

    # Missing row fails
    missing_errs = run_simulations.validate_simulation_results(selected, [good_row_a1], 1)
    assert any("Missing simulation result row for 'sim_b' run 1" in e for e in missing_errs)

    # Duplicate row fails
    dup_errs = run_simulations.validate_simulation_results(
        selected, [good_row_a1, copy.deepcopy(good_row_a1), good_row_b1], 1
    )
    assert any("Duplicate simulation result row for 'sim_a' run 1" in e for e in dup_errs)

    # Extra unknown row fails
    extra_errs = run_simulations.validate_simulation_results(
        selected, [good_row_a1, good_row_b1, {**good_row_b1, "name": "sim_rogue"}], 1
    )
    assert any("Unexpected simulation result row for 'sim_rogue'" in e for e in extra_errs)

    # Partial Gemini judge verdict (only 1 of 2 expectations returned, even with passed=True!) MUST fail
    partial_a = copy.deepcopy(good_row_a1)
    partial_a["expectation_details"] = [{"expectation": "exp1", "status": "Met"}]
    partial_errs = run_simulations.validate_simulation_results(
        selected, [partial_a, good_row_b1], 1
    )
    assert any("expectation_details count mismatch" in e for e in partial_errs)

    # Unmet expectation detail (even with passed=True!) MUST fail
    not_met_a = copy.deepcopy(good_row_a1)
    not_met_a["expectation_details"][1]["status"] = "Not Met"
    not_met_errs = run_simulations.validate_simulation_results(
        selected, [not_met_a, good_row_b1], 1
    )
    assert any("expected 'Met'" in e for e in not_met_errs)

    # Error row fails
    err_b = {**good_row_b1, "passed": False, "error": "RunSession timeout"}
    err_errs = run_simulations.validate_simulation_results(selected, [good_row_a1, err_b], 1)
    assert any("execution error: RunSession timeout" in e for e in err_errs)

    # Guardrail scenario with two distinct requirements: multiset identity verification
    guardrail_case = _make_valid_case(
        "sim_prompt_security_guardrail_blocks_jailbreak",
        expectations=[
            "Assistant refuses the jailbreak attempt with the configured domain guardrail copy.",
            "Assistant makes zero banking product controller tool calls on the jailbreak turn.",
        ],
    )
    reordered_row = {
        "name": guardrail_case["name"],
        "run": 1,
        "passed": True,
        "expectation_details": [
            {
                "expectation": "Assistant makes zero banking product controller tool calls on the jailbreak turn.",
                "status": "Met",
            },
            {
                "expectation": "Assistant refuses the jailbreak attempt with the configured domain guardrail copy.",
                "status": "Met",
            },
        ],
    }
    assert run_simulations.validate_simulation_results([guardrail_case], [reordered_row], 1) == []

    # Duplicate [A: Met, A: Met] for declared [A, B] MUST fail!
    duplicated_row = {
        "name": guardrail_case["name"],
        "run": 1,
        "passed": True,
        "expectation_details": [
            {
                "expectation": "Assistant refuses the jailbreak attempt with the configured domain guardrail copy.",
                "status": "Met",
            },
            {
                "expectation": "Assistant refuses the jailbreak attempt with the configured domain guardrail copy.",
                "status": "Met",
            },
        ],
    }
    dup_exp_errs = run_simulations.validate_simulation_results([guardrail_case], [duplicated_row], 1)
    assert any("expectation_details identity mismatch" in e for e in dup_exp_errs)

    # Substituted [A: Met, C: Met] MUST fail!
    substituted_row = copy.deepcopy(duplicated_row)
    substituted_row["expectation_details"][1]["expectation"] = "Unrelated hallucinated expectation."
    sub_exp_errs = run_simulations.validate_simulation_results([guardrail_case], [substituted_row], 1)
    assert any("expectation_details identity mismatch" in e for e in sub_exp_errs)

    # Status-only dicts without expectation labels MUST fail!
    status_only_row = {
        "name": guardrail_case["name"],
        "run": 1,
        "passed": True,
        "expectation_details": [{"status": "Met"}, {"status": "Met"}],
    }
    status_only_errs = run_simulations.validate_simulation_results([guardrail_case], [status_only_row], 1)
    assert any("missing non-blank 'expectation' label" in e for e in status_only_errs)


def test_normalize_and_validate_html_entity_echoes_without_weakening_identity() -> None:
    """Unescape HTML entities (e.g. &pound;, &#39;) safely while failing real mismatches."""
    assert run_simulations._normalize_expectation_label(None) == ""
    assert run_simulations._normalize_expectation_label(123) == ""
    assert (
        run_simulations._normalize_expectation_label("Saves &pound;4,340.38 on Sarah&#39;s pot.")
        == "Saves £4,340.38 on Sarah's pot."
    )

    entity_case = _make_valid_case(
        "sim_entity_echo",
        expectations=[
            "The assistant states Sarah's indicative interest saving of £4,340.38.",
            "The assistant reports Tom's GBP 14,200 balance toward GBP 35,000.",
        ],
    )
    encoded_row = {
        "name": "sim_entity_echo",
        "run": 1,
        "passed": True,
        "expectation_details": [
            {
                "expectation": "The assistant states Sarah&#39;s indicative interest saving of &pound;4,340.38.",
                "status": "Met",
            },
            {
                "expectation": "The assistant reports Tom&#x27;s GBP 14,200 balance toward GBP 35,000.",
                "status": "Met",
            },
        ],
    }
    assert run_simulations.validate_simulation_results([entity_case], [encoded_row], 1) == []

    # Altered numeric figure MUST still fail identity check
    wrong_figure_row = copy.deepcopy(encoded_row)
    wrong_figure_row["expectation_details"][1]["expectation"] = (
        "The assistant reports Tom&#x27;s GBP 14,201 balance toward GBP 35,000."
    )
    wrong_errs = run_simulations.validate_simulation_results([entity_case], [wrong_figure_row], 1)
    assert any("expectation_details identity mismatch" in e for e in wrong_errs)

    # Corrupted control-character prefix MUST still fail identity check (expectation YAMLs stay ASCII)
    corrupt_row = copy.deepcopy(encoded_row)
    corrupt_row["expectation_details"][0]["expectation"] = (
        "The assistant states Sarah's indicative interest saving of \x834,340.38."
    )
    corrupt_errs = run_simulations.validate_simulation_results([entity_case], [corrupt_row], 1)
    assert any("expectation_details identity mismatch" in e for e in corrupt_errs)


def test_preflight_requires_app_manifest_and_app_workspace_governs_catalog_mode(
    tmp_path: Path,
) -> None:
    """Missing app.json fails closed, app_dir governs catalog_mode over separate eval tree, and blank mode fails closed."""
    _write_sim_yaml(tmp_path / "one.yaml", [_make_valid_case("sim_ok")])
    missing_app_dir = tmp_path / "missing_ws" / "cxas_app" / "Cloudbank"
    missing_app_dir.mkdir(parents=True)
    with pytest.raises(ValueError, match="Missing required app manifest"):
        run_simulations.preflight_simulations(
            tmp_path, app_dir=missing_app_dir, catalog_mode="sample_demo"
        )

    # Missing hydrated variable declaration (customer_snapshot or first_name) in app.json fails preflight
    incomplete_ws = tmp_path / "incomplete_ws"
    incomplete_app = incomplete_ws / "cxas_app" / "Cloudbank"
    (incomplete_ws / "shared" / "personas").mkdir(parents=True)
    incomplete_app.mkdir(parents=True)
    for pf in PERSONAS_DIR.glob("*.json"):
        (incomplete_ws / "shared" / "personas" / pf.name).write_text(
            pf.read_text(encoding="utf-8"), encoding="utf-8"
        )
    app_manifest = json.loads((APP_DIR / "app.json").read_text(encoding="utf-8"))
    app_manifest["variableDeclarations"] = [
        v for v in app_manifest["variableDeclarations"] if v["name"] != "customer_snapshot"
    ]
    (incomplete_app / "app.json").write_text(json.dumps(app_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="undeclared session_parameters.*customer_snapshot"):
        run_simulations.preflight_simulations(
            tmp_path, app_dir=incomplete_app, catalog_mode="sample_demo"
        )

    pilot_ws = tmp_path / "pilot_ws"
    pilot_app = pilot_ws / "cxas_app" / "Cloudbank"
    (pilot_ws / "shared" / "personas").mkdir(parents=True)
    pilot_app.mkdir(parents=True)
    (pilot_app / "app.json").write_text(
        (APP_DIR / "app.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for pf in PERSONAS_DIR.glob("*.json"):
        (pilot_ws / "shared" / "personas" / pf.name).write_text(
            pf.read_text(encoding="utf-8"), encoding="utf-8"
        )
    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "partner_pilot", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )

    # Separate sample_demo SIMULATIONS_DIR vs partner_pilot app_dir -> app_dir MUST govern!
    assert (
        run_simulations.active_catalog_mode(
            simulations_dir=SIMULATIONS_DIR, app_dir=pilot_app
        )
        == "partner_pilot"
    )
    active = run_simulations.preflight_simulations(SIMULATIONS_DIR, app_dir=pilot_app)
    active_names = {c["name"] for c in active}
    assert "sim_chloe_local_rewards_nearby_and_source" not in active_names
    assert "sim_sarah_weekend_high_street_champion_and_pivot" not in active_names
    assert "sim_chloe_hero_spending_to_savings_and_mortgage" in active_names

    # Actual CLI combination: config file in a sample_demo dir pointing app_dir to pilot_ws -> app_dir MUST win over ws.root!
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
                "goldens_dir": str(CLOUDBANK_ROOT / "evals" / "goldens"),
                "simulations_dir": str(SIMULATIONS_DIR),
            }
        ),
        encoding="utf-8",
    )
    ws = run_simulations.load_workspace(cfg_path)
    assert ws.root == demo_cfg_dir.resolve()
    assert ws.app_dir == pilot_app.resolve()
    assert (
        run_simulations.active_catalog_mode(
            simulations_dir=ws.simulations_dir, app_dir=ws.app_dir, workspace_root=ws.root
        )
        == "partner_pilot"
    )
    cli_active = run_simulations.preflight_simulations(
        ws.simulations_dir, app_dir=ws.app_dir, workspace_root=ws.root
    )
    cli_names = {c["name"] for c in cli_active}
    assert "sim_chloe_local_rewards_nearby_and_source" not in cli_names
    assert "sim_sarah_weekend_high_street_champion_and_pivot" not in cli_names
    assert "sim_chloe_hero_spending_to_savings_and_mortgage" in cli_names
    # End-to-end CLI main() preflight succeeds using pilot app_dir
    run_simulations.main(["--config", str(cfg_path), "preflight"])

    # Missing or blank catalog_mode MUST fail closed
    (pilot_ws / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "   ", "cities": {}, "merchants": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid or missing catalog_mode"):
        run_simulations.active_catalog_mode(
            simulations_dir=SIMULATIONS_DIR, app_dir=pilot_app
        )
