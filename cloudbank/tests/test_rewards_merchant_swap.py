"""End-to-end operator merchant-swap verification for sparse partner_pilot catalogues.

Exercises sync_shared.py --write/--check, cxas lint, audit_agent.py, and the five
offline bundle/rewards/callback/state-matrix pytest modules on an isolated swapped tree.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from conftest import CLOUDBANK_DIR, SHARED_DIR
from test_rewards_schemas import validate_rewards_catalog

sys.path.insert(0, str(CLOUDBANK_DIR / "scripts"))
import sync_shared  # noqa: E402

_SWAP_PYTEST_MODULES = (
    "tests/test_bundle_integrity.py",
    "tests/test_parity_vectors.py",
    "tests/test_rewards_schemas.py",
    "tests/test_rewards_controller.py",
    "tests/test_callback_chains.py",
    "tests/test_controller_state_matrix.py",
)


_STALE_SENTINEL = "Sentinel Stale Roasters"


def _inject_stale_sentinels(work_cb: Path) -> None:
    """Inject deterministic stale sentinels inside synced regions so assertions never depend on active catalogue names."""
    bundle_dir = work_cb / "cxas_app" / "Cloudbank"

    # 1. Synced instruction examples in rewards_agent/instruction.txt (inject into Turn 1 AND a middle turn!)
    inst_path = bundle_dir / "agents" / "rewards_agent" / "instruction.txt"
    inst_text = inst_path.read_text(encoding="utf-8")
    hit_idx = 0

    def _corrupt_turn(m: Any) -> str:
        nonlocal hit_idx
        hit_idx += 1
        if hit_idx in (1, 3):
            return (
                f'{m.group(1)}{{"agent_action": "{_STALE_SENTINEL}"}}'
                f"{m.group(4)}<warm> {_STALE_SENTINEL}"
            )
        return str(m.group(0))

    inst_updated = sync_shared._REWARDS_EXAMPLE_TURN_RE.sub(_corrupt_turn, inst_text)
    assert inst_updated.count(_STALE_SENTINEL) == 4
    inst_path.write_text(inst_updated, encoding="utf-8")

    # 2. First synced assist_rewards agent reply in evals/goldens/rewards_journeys.yaml
    golden_path = work_cb / "evals" / "goldens" / "rewards_journeys.yaml"
    golden_text = golden_path.read_text(encoding="utf-8")
    root_node = sync_shared.yaml.compose(golden_text)
    assert isinstance(root_node, sync_shared.yaml.MappingNode)
    convs_node = sync_shared._find_yaml_mapping_value(root_node, "conversations")
    assert isinstance(convs_node, sync_shared.yaml.SequenceNode)
    first_conv_node = convs_node.value[0]
    assert isinstance(first_conv_node, sync_shared.yaml.MappingNode)
    first_turns_node = sync_shared._find_yaml_mapping_value(first_conv_node, "turns")
    assert isinstance(first_turns_node, sync_shared.yaml.SequenceNode)
    target_node, _ = sync_shared._select_turn_agent_scalar_node(
        first_turns_node.value[0], 0, 0, golden_text
    )
    golden_updated = (
        golden_text[: target_node.start_mark.index]
        + json.dumps(_STALE_SENTINEL)
        + golden_text[target_node.end_mark.index :]
    )
    assert _STALE_SENTINEL in golden_updated
    golden_path.write_text(golden_updated, encoding="utf-8")

    # 3. Synced merchant table inside assist_rewards/python_function/python_code.py
    ctrl_path = bundle_dir / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ctrl_text = ctrl_path.read_text(encoding="utf-8")
    begin_marker = "# BEGIN SYNCED_REWARDS_MERCHANTS"
    end_marker = "# END SYNCED_REWARDS_MERCHANTS"
    b_idx = ctrl_text.index(begin_marker)
    e_idx = ctrl_text.index(end_marker)
    ctrl_updated = (
        ctrl_text[: b_idx + len(begin_marker)]
        + f'\n_STALE_MARKER = "{_STALE_SENTINEL}"\n'
        + ctrl_text[e_idx:]
    )
    assert _STALE_SENTINEL in ctrl_updated
    ctrl_path.write_text(ctrl_updated, encoding="utf-8")

    # 4. Synced polyline codec block inside proxy/src/proxy/maps_static_url.py (isolated copy, never checkout)
    static_url_path = work_cb / "proxy" / "src" / "proxy" / "maps_static_url.py"
    static_text = static_url_path.read_text(encoding="utf-8")
    p_begin = "# BEGIN SYNCED_POLYLINE_UTILS"
    p_end = "# END SYNCED_POLYLINE_UTILS"
    pb_idx = static_text.index(p_begin)
    pe_idx = static_text.index(p_end)
    static_updated = (
        static_text[: pb_idx + len(p_begin)]
        + f'\n_STALE_POLYLINE_MARKER = "{_STALE_SENTINEL}"\n'
        + static_text[pe_idx:]
    )
    assert _STALE_SENTINEL in static_updated
    static_url_path.write_text(static_updated, encoding="utf-8")


def _run_swapped_catalogue_offline_gates(
    tmp_path: Path,
    dir_name: str,
    pilot_catalog: dict[str, Any],
    *,
    source_cb: Path = CLOUDBANK_DIR,
    inject_sentinels: bool = False,
) -> Path:
    """Materialize an isolated swapped cloudbank tree and run sync, lint, audit, and the 5 pytest modules."""
    work_cb = tmp_path / dir_name
    work_cb.mkdir()
    for subdir in ("shared", "cxas_shared", "cxas_app", "evals", "scripts", "tests"):
        shutil.copytree(source_cb / subdir, work_cb / subdir)
    for fname in ("pyproject.toml", "cxaslint.yaml", "gecx-config.example.json"):
        shutil.copy2(source_cb / fname, work_cb / fname)
    # Copy proxy/src into the isolated temp tree so sync_shared.py --write never mutates the real checkout.
    shutil.copytree(CLOUDBANK_DIR / "proxy" / "src", work_cb / "proxy" / "src")
    (work_cb / "web").symlink_to(CLOUDBANK_DIR / "web")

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
        [py_bin, "-m", "pytest", "-q", *_SWAP_PYTEST_MODULES],
    ):
        res = subprocess.run(cmd, cwd=work_cb, capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"Command {cmd!r} failed:\n{res.stdout}\n{res.stderr}"
    return work_cb


def test_partner_pilot_merchant_swap_passes_offline_push_gates(
    tmp_path: Path,
    raw_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Replace rewards_merchants.json with a sparse partner_pilot list and prove sync, lint, audit, and the five selected offline pytest suites pass."""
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

    work_cb = _run_swapped_catalogue_offline_gates(
        tmp_path, "cloudbank", pilot_catalog, inject_sentinels=True
    )

    # Verify dynamic 15%/20% partner_pilot spoken copy (zero hardcoded 10% or sample wording).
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
    runner, state = sync_shared._build_in_memory_rewards_runner(
        ctrl_src, fake_src, raw_fixtures["chloe"]
    )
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
    assert "Only 2 participating stops are listed in Edinburgh right now." in itin
    assert "sample" not in itin.lower()
    assert state["ui_view_state"]["rewards_sample_offers"] is False

    assert "Cairn Roasters" in ctrl_src
    assert _STALE_SENTINEL not in ctrl_src
    static_url_src = (
        work_cb / "proxy" / "src" / "proxy" / "maps_static_url.py"
    ).read_text(encoding="utf-8")
    assert _STALE_SENTINEL not in static_url_src
    assert "def _simplify_encoded_polyline(" in static_url_src

    rew_inst = (bundle_dir / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
    )
    assert "Cairn Roasters" in rew_inst
    assert _STALE_SENTINEL not in rew_inst

    rew_golden = (work_cb / "evals" / "goldens" / "rewards_journeys.yaml").read_text(
        encoding="utf-8"
    )
    assert "Cairn Roasters" in rew_golden
    assert _STALE_SENTINEL not in rew_golden
    assert "15% to 20%" in rew_golden

    # Verify idempotent swap when the Edinburgh pilot is already active in source_cb.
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
    assert "Cairn Roasters" in idem_inst and _STALE_SENTINEL not in idem_inst


def test_two_city_sparse_non_default_merchant_pilot_passes_offline_push_gates(
    tmp_path: Path,
) -> None:
    """Verify a valid sparse pilot with all personas in Cardiff (0 merchants) and sole merchant in non-default Bristol passes offline push gates."""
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

    _run_swapped_catalogue_offline_gates(tmp_path, "cloudbank_sparse", sparse_pilot_catalog)
