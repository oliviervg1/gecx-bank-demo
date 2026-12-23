"""Python itinerary-planner regression suite backed by fixtures/rewards_itinerary_cases.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import load_controller_namespace, make_seeded_state

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "rewards_itinerary_cases.json"
_ITINERARY_FIXTURE: dict[str, Any] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "case",
    _ITINERARY_FIXTURE["itinerary_selection_cases"],
    ids=lambda c: str(c["id"]),
)
def test_rewards_itinerary_selection_case(
    case: dict[str, Any],
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify _select_itinerary_plan against every stored itinerary selection vector."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = load_controller_namespace("assist_rewards", state)
    planned = ns["_select_itinerary_plan"](
        case["city_slug"],
        case["selected_categories"],
        case["day_key"],
        prioritized_ids=case["prioritized_ids"],
        merchants=_ITINERARY_FIXTURE["itinerary_pool"],
        origin_lat=case.get("origin_lat"),
        origin_lng=case.get("origin_lng"),
        day_parts=case.get("day_parts"),
        target_stops=int(case.get("target_stops") or 0),
        locked_ids=case.get("locked_ids"),
        explicit_include_ids=case.get("explicit_include_ids"),
    )
    assert [m["id"] for m, _ in planned] == case["expected_ids"], case["id"]
    assert [role for _, role in planned] == case["expected_roles"], case["id"]
