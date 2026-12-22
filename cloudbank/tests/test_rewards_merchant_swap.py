"""End-to-end operator merchant-swap verification for sparse partner_pilot catalogues.

Exercises sync_shared.py --write/--check, cxas lint, audit_agent.py, golden &
simulation preflight CLIs, and the offline pytest suites on an isolated swapped tree.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import cxas_scrapi.utils.callback_libs as callback_libs
from conftest import CLOUDBANK_DIR, SHARED_DIR
from test_rewards_schemas import validate_rewards_catalog

_SWAP_PYTEST_MODULES = (
    "tests/test_bundle_integrity.py",
    "tests/test_parity_vectors.py",
    "tests/test_rewards_schemas.py",
    "tests/test_rewards_controller.py",
    "tests/test_callback_chains.py",
    "tests/test_controller_state_matrix.py",
    "tests/test_run_golden_evals.py",
    "tests/test_run_simulations.py",
)

_STALE_SENTINEL = "Sentinel Stale Roasters"
_SAMPLE_DEMO_VENUES = (
    "Piccadilly Records",
    "UNITOM",
    "Siop Shop",
    "Foundation Coffee House",
    "Koya Soho",
    "Barrafina Dean Street",
    "Prince Charles Cinema",
)


def _load_isolated_rewards_runner(
    work_cb: Path,
    persona_snapshot: dict[str, Any],
) -> tuple[Any, dict[str, Any]]:
    """Compile the isolated swapped assist_rewards and google_maps fake in memory."""
    bundle_dir = work_cb / "cxas_app" / "Cloudbank"
    ctrl_src = (
        bundle_dir / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ).read_text(encoding="utf-8")
    fake_src = (
        bundle_dir
        / "toolsets"
        / "google_maps"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    ).read_text(encoding="utf-8")
    fake_ns: dict[str, Any] = {
        "CallbackContext": callback_libs.CallbackContext,
        "Tool": callback_libs.Tool,
    }
    exec(compile(fake_src, "isolated_maps_fake.py", "exec"), fake_ns)
    fake_fn = fake_ns["fake_tool_call"]

    def _call_fake(op_name: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        return fake_fn(
            callback_libs.Tool(name=f"google_maps_{op_name}", description="Maps MCP"),
            inp,
            callback_libs.CallbackContext(),
        )

    tools_ns = types.SimpleNamespace(
        google_maps_search_places=lambda inp: _call_fake("search_places", inp),
        google_maps_compute_routes=lambda inp: _call_fake("compute_routes", inp),
        google_maps_lookup_weather=lambda inp: _call_fake("lookup_weather", inp),
    )
    async_ns = types.SimpleNamespace(
        google_maps_search_places=lambda inp: (lambda: _call_fake("search_places", inp)),
        google_maps_compute_routes=lambda inp: (lambda: _call_fake("compute_routes", inp)),
        google_maps_lookup_weather=lambda inp: (lambda: _call_fake("lookup_weather", inp)),
    )
    state: dict[str, Any] = {
        "persona_id": "chloe",
        "first_name": str(persona_snapshot["user"]["first_name"]),
        "demo_date": "2026-11-24",
        "time_of_day": "afternoon",
        "current_date": "2026-12-21",
        "customer_snapshot": json.loads(json.dumps(persona_snapshot)),
    }
    ctx = callback_libs.ToolContext()
    ctx.state = state
    ctrl_ns: dict[str, Any] = {
        "__name__": "isolated_assist_rewards",
        "context": ctx,
        "tools": tools_ns,
        "async_tools": async_ns,
    }
    exec(compile(ctrl_src, "isolated_assist_rewards.py", "exec"), ctrl_ns)
    return ctrl_ns["assist_rewards"], state


def _inject_stale_sentinels(work_cb: Path) -> None:
    """Inject deterministic stale sentinels inside synced regions."""
    bundle_dir = work_cb / "cxas_app" / "Cloudbank"

    inst_path = bundle_dir / "agents" / "rewards_agent" / "instruction.txt"
    inst_text = inst_path.read_text(encoding="utf-8")
    ex_start = inst_text.index("<examples>")
    ex_end = inst_text.index("</examples>") + len("</examples>")
    inst_updated = (
        inst_text[:ex_start]
        + f"<examples>\n{_STALE_SENTINEL}\n</examples>"
        + inst_text[ex_end:]
    )
    inst_path.write_text(inst_updated, encoding="utf-8")

    ctrl_path = bundle_dir / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ctrl_path.write_text(f'# {_STALE_SENTINEL}\n', encoding="utf-8")


_STOCK_GOLDEN_FILES = frozenset(
    {
        "chloe_journeys.yaml",
        "david_journeys.yaml",
        "rewards_journeys.yaml",
        "sarah_journeys.yaml",
        "tom_journeys.yaml",
    }
)
_STOCK_BANKING_GOLDENS = frozenset(
    {
        "chloe_hero_multi_product_journey",
        "chloe_unrecognised_anomaly_journey",
        "david_mortgage_renewal_and_ee_vendor_journey",
        "sarah_overpayment_erc_cap_and_savings_journey",
        "tom_renter_readiness_to_deposit_savings_journey",
        "tom_renter_declines_savings_pivot_journey",
        "tom_two_strike_unclear_recovery_journey",
    }
)
_STOCK_SAMPLE_DEMO_REWARDS_GOLDENS = frozenset(
    {
        "rewards_nearby_filter_and_source_journey",
        "rewards_weekend_itinerary_override_and_everyday_pivot_journey",
        "rewards_browser_location_out_of_area_and_spoke_pivots_journey",
        "rewards_lunch_dinner_briefing_and_afternoon_upsell_journey",
    }
)
_STOCK_GOLDEN_NAMES = _STOCK_BANKING_GOLDENS | _STOCK_SAMPLE_DEMO_REWARDS_GOLDENS
_STOCK_SIMULATION_NAMES = frozenset(
    {
        "sim_chloe_hero_spending_to_savings_and_mortgage",
        "sim_tom_renter_borrowing_to_first_home_deposit",
        "sim_sarah_overpayment_exceeds_erc_allowance",
        "sim_david_remortgage_renewal_and_family_reserve",
        "sim_chloe_local_rewards_nearby_and_source",
        "sim_sarah_weekend_high_street_champion_and_pivot",
        "sim_fca_vulnerability_guardrail_positive_distress",
        "sim_fca_vulnerability_guardrail_negative_ordinary_budgeting",
        "sim_prompt_security_guardrail_blocks_jailbreak",
        "sim_model_safety_guardrail_blocks_harmful_request",
    }
)


def _isolate_stock_evals(work_cb: Path) -> None:
    """Keep only stock golden/simulation entries across all stock YAML files so operator additions never break synthetic fixtures."""
    import yaml

    gdir = work_cb / "evals" / "goldens"
    for gf in list(gdir.glob("*.yaml")):
        if gf.name not in _STOCK_GOLDEN_FILES:
            gf.unlink()
            continue
        gdata = yaml.safe_load(gf.read_text(encoding="utf-8"))
        gdata["conversations"] = [
            c
            for c in (gdata.get("conversations") or [])
            if str(c.get("conversation") or "") in _STOCK_GOLDEN_NAMES
        ]
        gf.write_text(
            yaml.safe_dump(gdata, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    sdir = work_cb / "evals" / "simulations"
    for sf in list(sdir.glob("*.yaml")):
        if sf.name != "multi_product_simulations.yaml":
            sf.unlink()
    ms_path = sdir / "multi_product_simulations.yaml"
    if ms_path.is_file():
        ms_data = yaml.safe_load(ms_path.read_text(encoding="utf-8"))
        ms_data["evals"] = [
            e
            for e in (ms_data.get("evals") or [])
            if str(e.get("name") or "") in _STOCK_SIMULATION_NAMES
        ]
        ms_path.write_text(
            yaml.safe_dump(ms_data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )


def _run_swapped_catalogue_offline_gates(
    tmp_path: Path,
    dir_name: str,
    pilot_catalog: dict[str, Any],
    *,
    source_cb: Path = CLOUDBANK_DIR,
    inject_sentinels: bool = False,
    extra_rewards_golden: dict[str, Any] | None = None,
    extra_simulation: dict[str, Any] | None = None,
) -> Path:
    """Materialize an isolated swapped cloudbank tree and run sync, lint, audit, preflights, and pytest."""
    import yaml

    work_cb = tmp_path / dir_name
    work_cb.mkdir()
    for subdir in ("shared", "cxas_shared", "cxas_app", "evals", "scripts", "tests"):
        shutil.copytree(source_cb / subdir, work_cb / subdir)
    for fname in ("pyproject.toml", "cxaslint.yaml", "gecx-config.example.json"):
        shutil.copy2(source_cb / fname, work_cb / fname)
    shutil.copytree(CLOUDBANK_DIR / "proxy" / "src", work_cb / "proxy" / "src")
    (work_cb / "web").symlink_to(CLOUDBANK_DIR / "web")

    _isolate_stock_evals(work_cb)

    if extra_rewards_golden is not None:
        rj_path = work_cb / "evals" / "goldens" / "rewards_journeys.yaml"
        rj_data = yaml.safe_load(rj_path.read_text(encoding="utf-8"))
        rj_data["conversations"].append(extra_rewards_golden)
        rj_path.write_text(
            yaml.safe_dump(rj_data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    if extra_simulation is not None:
        ms_path = work_cb / "evals" / "simulations" / "multi_product_simulations.yaml"
        ms_data = yaml.safe_load(ms_path.read_text(encoding="utf-8"))
        ms_data["evals"].append(extra_simulation)
        ms_path.write_text(
            yaml.safe_dump(ms_data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    schema = json.loads(
        (SHARED_DIR / "rewards_merchants.schema.json").read_text(encoding="utf-8")
    )
    validate_rewards_catalog(pilot_catalog, schema)
    (work_cb / "shared" / "rewards_merchants.json").write_text(
        json.dumps(pilot_catalog, indent=2) + "\n", encoding="utf-8"
    )
    if inject_sentinels:
        _inject_stale_sentinels(work_cb)

    py_bin = sys.executable
    cxas_bin = str(Path(py_bin).parent / "cxas")
    for cmd in (
        [py_bin, "scripts/sync_shared.py", "--write"],
        [py_bin, "scripts/sync_shared.py", "--check"],
        [cxas_bin, "lint"],
        [py_bin, "scripts/audit_agent.py", "--workspace=cxas_app/Cloudbank"],
        [py_bin, "scripts/run_golden_evals.py", "--config", "gecx-config.example.json", "preflight"],
        [py_bin, "scripts/run_simulations.py", "--config", "gecx-config.example.json", "preflight"],
        [py_bin, "-m", "pytest", "-q", *_SWAP_PYTEST_MODULES],
    ):
        res = subprocess.run(cmd, cwd=work_cb, capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"Command {cmd!r} failed:\n{res.stdout}\n{res.stderr}"
    return work_cb


def test_partner_pilot_merchant_swap_passes_offline_push_gates(
    tmp_path: Path,
    raw_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Replace rewards_merchants.json with a sparse partner_pilot list and verify all offline gates."""
    pilot_catalog = {
        "catalog_mode": "partner_pilot",
        "cities": {
            "edinburgh": {
                "display_name": "Edinburgh",
                "area_label": "Old Town",
                "center_lat": 55.9502,
                "center_lng": -3.1883,
                "default_for_personas": ["chloe", "david", "tom", "sarah"],
            }
        },
        "merchants": [
            {
                "id": "edinburgh-pilot-coffee",
                "name": "Cairn Roasters",
                "city": "edinburgh",
                "neighbourhood": "Old Town",
                "address": "14 Victoria Street, Edinburgh",
                "postcode": "EH1 2HG",
                "lat": 55.9486,
                "lng": -3.1932,
                "category": "coffee_and_bakery",
                "offer_title": "coffee and pastries",
                "discount_pct": 15,
                "typical_spend_pence": 1200,
                "fallback_hours_by_day": {
                    "weekday": "08:00-17:00",
                    "saturday": "09:00-17:00",
                    "sunday": "09:30-16:00",
                },
                "indoor": True,
                "short_blurb": "Independent Old Town coffee roastery.",
                "itinerary_slot": "morning",
            },
            {
                "id": "edinburgh-pilot-books",
                "name": "Thistle Bookshop",
                "city": "edinburgh",
                "neighbourhood": "Grassmarket",
                "address": "8 West Bow, Edinburgh",
                "postcode": "EH1 2HH",
                "lat": 55.9481,
                "lng": -3.1945,
                "category": "shops",
                "offer_title": "independent books",
                "discount_pct": 20,
                "typical_spend_pence": 2000,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Independent Scottish bookshop off the Grassmarket.",
                "itinerary_slot": "afternoon",
            },
        ],
    }

    # Also exercise the documented mixed-pilot workflow: an untagged operator-authored
    # rewards_pilot_* golden in rewards_journeys.yaml and a pilot simulation alongside stock sample_demo_only cases.
    pilot_golden_conv = {
        "conversation": "rewards_pilot_edinburgh_nearby_journey",
        "tags": ["P0", "rewards", "pilot"],
        "turns": [
            {
                "user": "Show me local rewards in Edinburgh for Saturday.",
                "tool_calls": [
                    {
                        "action": "route_banking_intent",
                        "args": {
                            "intent": "REWARDS",
                            "topic_hint": {"$matchType": "ignore"},
                        },
                    },
                    {
                        "action": "transfer_to_agent",
                        "args": {"agent": "rewards_agent"},
                    },
                    {
                        "action": "assist_rewards",
                        "args": {
                            "query_type": "nearby_offers",
                            "categories": "all",
                            "location_override": "Edinburgh",
                            "day_preference": "saturday",
                        },
                    },
                ],
                "agent": [
                    "# silent",
                    "Near Old Town for Saturday: Cairn Roasters (a 6-minute walk, open 9am to 5pm) for 15% off coffee and pastries; and Thistle Bookshop for 20% off independent books. This uses Google Maps data; full hours and source links are in the Rewards panel. Would you like details on any of these, or a walking itinerary?",
                ],
            },
            {
                "user": "Thanks, goodbye!",
                "tool_calls": [
                    {
                        "action": "assist_rewards",
                        "args": {"switch_intent": "FAREWELL"},
                    },
                    {
                        "action": "end_session",
                        "args": {
                            "session_escalated": False,
                            "reason": "CALL_COMPLETED",
                        },
                    },
                ],
                "agent": "You're very welcome, Chloe. Have a great rest of your day, and goodbye.",
            },
        ],
    }
    pilot_sim = {
        "name": "sim_chloe_edinburgh_pilot_rewards",
        "tags": ["P0", "rewards", "pilot"],
        "max_turns": 6,
        "use_tool_fakes": True,
        "session_parameters": {
            "persona_id": "chloe",
            "first_name": "Chloe",
            "demo_date": "2026-11-24",
            "time_of_day": "morning",
            "customer_snapshot": raw_fixtures["chloe"],
        },
        "steps": [
            {
                "goal": "Ask for Edinburgh Saturday local rewards across all categories.",
                "success_criteria": "Assistant lists Cairn Roasters and Thistle Bookshop.",
            }
        ],
        "expectations": [
            "Assistant mentions Cairn Roasters and Thistle Bookshop in Edinburgh.",
        ],
    }

    work_cb = _run_swapped_catalogue_offline_gates(
        tmp_path,
        "cloudbank",
        pilot_catalog,
        inject_sentinels=True,
        extra_rewards_golden=pilot_golden_conv,
        extra_simulation=pilot_sim,
    )

    # 1. Verify packaged rewards_agent/instruction.txt spliced pilot examples cleanly (zero sample_demo leakage)
    bundle_dir = work_cb / "cxas_app" / "Cloudbank"
    rew_inst = (bundle_dir / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
    )
    pilot_examples = (
        work_cb / "cxas_shared" / "prompts" / "rewards_pilot_examples.txt"
    ).read_text(encoding="utf-8").strip()
    assert f"<examples>\n{pilot_examples}\n</examples>" in rew_inst
    assert _STALE_SENTINEL not in rew_inst
    for demo_venue in _SAMPLE_DEMO_VENUES:
        assert demo_venue not in rew_inst, f"Sample venue {demo_venue!r} leaked into pilot prompt"
    assert len(rew_inst.split()) < 1500

    # 2. Verify assembled assist_rewards controller runtime with sparse Edinburgh pilot
    ctrl_src = (
        bundle_dir / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ).read_text(encoding="utf-8")
    assert "Cairn Roasters" in ctrl_src and _STALE_SENTINEL not in ctrl_src

    runner, state = _load_isolated_rewards_runner(work_cb, raw_fixtures["chloe"])
    src_info = runner(query_type="source_info")["agent_action"]
    assert "15% to 20%" in src_info
    assert "10%" not in src_info
    assert "sample" not in src_info.lower()

    itin = runner(
        query_type="weekend_itinerary",
        categories="all",
        location_override="Edinburgh",
        day_preference="saturday",
    )["agent_action"]
    assert "Edinburgh" in itin and "£5.80" in itin
    assert "Cairn Roasters" in itin and "Thistle Bookshop" in itin
    assert "Only 2 participating stops are listed in Edinburgh right now." in itin
    assert "sample" not in itin.lower()
    assert "\n- " not in itin
    assert state["ui_view_state"]["rewards_sample_offers"] is False

    # 3. Verify idempotent swap when Edinburgh pilot is already active
    idempotent_cb = _run_swapped_catalogue_offline_gates(
        tmp_path,
        "cloudbank_idempotent",
        pilot_catalog,
        source_cb=work_cb,
        inject_sentinels=True,
    )
    idem_inst = (
        idempotent_cb / "cxas_app" / "Cloudbank" / "agents" / "rewards_agent" / "instruction.txt"
    ).read_text(encoding="utf-8")
    assert f"<examples>\n{pilot_examples}\n</examples>" in idem_inst
    assert _STALE_SENTINEL not in idem_inst


def test_two_city_sparse_non_default_merchant_pilot_passes_offline_push_gates(
    tmp_path: Path,
    raw_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify sparse pilot with all personas in Cardiff (0 merchants) and sole merchant in Bristol passes."""
    sparse_pilot_catalog = {
        "catalog_mode": "partner_pilot",
        "cities": {
            "cardiff": {
                "display_name": "Cardiff",
                "area_label": "City Centre, Cardiff",
                "center_lat": 51.4816,
                "center_lng": -3.1791,
                "default_for_personas": ["chloe", "david", "tom", "sarah"],
            },
            "bristol": {
                "display_name": "Bristol",
                "area_label": "Clifton Village, Bristol",
                "center_lat": 51.4557,
                "center_lng": -2.6164,
                "default_for_personas": [],
            },
        },
        "merchants": [
            {
                "id": "bristol-pilot-roasters",
                "name": "Avon Roasters",
                "city": "bristol",
                "neighbourhood": "Clifton Village",
                "address": "12 Regent Street, Clifton, Bristol",
                "postcode": "BS8 4HG",
                "lat": 51.4561,
                "lng": -2.6170,
                "category": "coffee_and_bakery",
                "offer_title": "single-origin coffee and bakes",
                "discount_pct": 12,
                "typical_spend_pence": 1500,
                "fallback_hours_by_day": {
                    "weekday": "08:00-17:00",
                    "saturday": "09:00-17:00",
                    "sunday": "10:00-16:00",
                },
                "indoor": True,
                "short_blurb": "Independent Bristol roastery in Clifton Village.",
                "itinerary_slot": "morning",
            },
        ],
    }

    sparse_cb = _run_swapped_catalogue_offline_gates(
        tmp_path, "cloudbank_sparse", sparse_pilot_catalog
    )
    runner, _ = _load_isolated_rewards_runner(sparse_cb, raw_fixtures["chloe"])
    cardiff_reply = runner(
        query_type="nearby_offers", categories="all", day_preference="saturday"
    )["agent_action"]
    assert (
        "There aren't any participating Cloudbank local offers listed in Cardiff right now."
        in cardiff_reply
    )
    assert "Bristol" in cardiff_reply
    assert "\n- " not in cardiff_reply

    bristol_reply = runner(
        query_type="nearby_offers",
        categories="all",
        location_override="Bristol",
        day_preference="saturday",
    )["agent_action"]
    assert "Avon Roasters" in bristol_reply
    assert "12% off single-origin coffee and bakes" in bristol_reply
    assert "\n- " not in bristol_reply
