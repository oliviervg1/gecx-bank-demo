"""Unit tests for assist_rewards: active-bundle contracts + isolated synthetic edge-case suite."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import cxas_scrapi.utils.callback_libs as callback_libs
import jsonschema
import pytest
from conftest import (
    BUNDLE_DIR,
    SHARED_DIR,
    load_controller_namespace,
    make_seeded_state,
)

# Isolated synthetic catalogue used by deterministic edge-case tests so swapping
# cloudbank/shared/rewards_merchants.json to a partner_pilot list never breaks push.sh pytest.
SYNTHETIC_SEED_CATALOG: dict[str, Any] = {
    "catalog_mode": "sample_demo",
    "cities": {
        "manchester": {
            "display_name": "Manchester",
            "area_label": "Northern Quarter, Manchester",
            "center_lat": 53.4824,
            "center_lng": -2.2356,
            "default_for_personas": ["chloe"],
        },
        "leeds": {
            "display_name": "Leeds",
            "area_label": "City Centre, Leeds",
            "center_lat": 53.7968,
            "center_lng": -1.5442,
            "default_for_personas": ["david"],
        },
        "bristol": {
            "display_name": "Bristol",
            "area_label": "Clifton & Harbourside, Bristol",
            "center_lat": 51.4545,
            "center_lng": -2.6095,
            "default_for_personas": ["sarah"],
        },
        "london": {
            "display_name": "London",
            "area_label": "Soho, London",
            "center_lat": 51.5128,
            "center_lng": -0.1322,
            "default_for_personas": ["tom"],
        },
    },
    "merchants": [
        {
            "id": "manchester-chapter-one-books",
            "name": "Chapter One Books",
            "city": "manchester",
            "neighbourhood": "Northern Quarter",
            "address": "19 Lever Street, Manchester",
            "postcode": "M1 1BY",
            "lat": 53.4816,
            "lng": -2.2341,
            "category": "food_and_drink",
            "offer_title": "coffee, bakes, and books",
            "discount_pct": 10,
            "typical_spend_pence": 1200,
            "fallback_hours_by_day": {
                "weekday": "09:00-19:00",
                "saturday": "09:00-19:00",
                "sunday": "10:00-18:00",
            },
            "indoor": True,
            "short_blurb": "Bookshop and coffee house.",
            "itinerary_slot": "morning",
        },
        {
            "id": "manchester-frog-flowers",
            "name": "Frog Flowers",
            "city": "manchester",
            "neighbourhood": "Northern Quarter",
            "address": "51 Turner Street, Manchester",
            "postcode": "M4 1DN",
            "lat": 53.4834,
            "lng": -2.2367,
            "category": "florists",
            "offer_title": "seasonal bouquets and plants",
            "discount_pct": 10,
            "typical_spend_pence": 2800,
            "fallback_hours_by_day": {
                "weekday": "09:30-17:30",
                "saturday": "10:00-17:00",
                "sunday": "closed",
            },
            "indoor": True,
            "short_blurb": "Independent florist.",
            "itinerary_slot": "late_morning",
        },
        {
            "id": "manchester-unitom",
            "name": "UNITOM",
            "city": "manchester",
            "neighbourhood": "Northern Quarter",
            "address": "1a Stevenson Square, Manchester",
            "postcode": "M1 1DN",
            "lat": 53.4820,
            "lng": -2.2347,
            "category": "shops",
            "offer_title": "design books and prints",
            "discount_pct": 10,
            "typical_spend_pence": 2400,
            "fallback_hours_by_day": {
                "weekday": "10:00-18:00",
                "saturday": "10:00-18:00",
                "sunday": "11:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Independent design shop.",
            "itinerary_slot": "late_morning",
        },
        {
            "id": "manchester-evelyns-cafe-bar",
            "name": "Evelyn's Cafe Bar",
            "city": "manchester",
            "neighbourhood": "Northern Quarter",
            "address": "44 Tib Street, Manchester",
            "postcode": "M4 1NB",
            "lat": 53.4831,
            "lng": -2.2356,
            "category": "food_and_drink",
            "offer_title": "brunch and lunch dishes",
            "discount_pct": 10,
            "typical_spend_pence": 2600,
            "fallback_hours_by_day": {
                "weekday": "09:00-22:00",
                "saturday": "09:00-22:30",
                "sunday": "09:00-21:00",
            },
            "indoor": True,
            "short_blurb": "Seasonal brunch and lunch.",
            "itinerary_slot": "lunch",
        },
        {
            "id": "manchester-home",
            "name": "HOME Manchester",
            "city": "manchester",
            "neighbourhood": "First Street",
            "address": "2 Tony Wilson Place, Manchester",
            "postcode": "M15 4FN",
            "lat": 53.4737,
            "lng": -2.2464,
            "category": "activities",
            "offer_title": "cinema tickets and gallery shop",
            "discount_pct": 10,
            "typical_spend_pence": 1800,
            "fallback_hours_by_day": {
                "weekday": "11:00-22:00",
                "saturday": "11:00-22:00",
                "sunday": "11:00-21:00",
            },
            "indoor": True,
            "short_blurb": "Independent arts centre.",
            "itinerary_slot": "afternoon",
        },
        {
            "id": "leeds-laynes-espresso",
            "name": "Laynes Espresso",
            "city": "leeds",
            "neighbourhood": "City Centre",
            "address": "16 New Station Street, Leeds",
            "postcode": "LS1 5DL",
            "lat": 53.7959,
            "lng": -1.5468,
            "category": "food_and_drink",
            "offer_title": "speciality coffee and pastries",
            "discount_pct": 10,
            "typical_spend_pence": 1100,
            "fallback_hours_by_day": {
                "weekday": "07:30-16:00",
                "saturday": "08:30-16:00",
                "sunday": "09:00-15:30",
            },
            "indoor": True,
            "short_blurb": "Independent coffee roaster.",
            "itinerary_slot": "morning",
        },
        {
            "id": "bristol-primrose-cafe",
            "name": "Primrose Cafe",
            "city": "bristol",
            "neighbourhood": "Clifton Village",
            "address": "1 Boyce's Avenue, Clifton, Bristol",
            "postcode": "BS8 4AA",
            "lat": 51.4557,
            "lng": -2.6164,
            "category": "food_and_drink",
            "offer_title": "morning coffee and bakes",
            "discount_pct": 10,
            "typical_spend_pence": 1300,
            "fallback_hours_by_day": {
                "weekday": "08:30-17:00",
                "saturday": "08:30-17:30",
                "sunday": "09:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Clifton neighbourhood cafe.",
            "itinerary_slot": "morning",
        },
        {
            "id": "london-koya-soho",
            "name": "Koya Soho",
            "city": "london",
            "neighbourhood": "Soho",
            "address": "50 Frith Street, London",
            "postcode": "W1D 4SQ",
            "lat": 51.5136,
            "lng": -0.1318,
            "place_id": "ChIJPinnedKoyaSoho",
            "category": "food_and_drink",
            "offer_title": "handmade udon and small plates",
            "discount_pct": 10,
            "typical_spend_pence": 2400,
            "fallback_hours_by_day": {
                "weekday": "12:00-22:30",
                "saturday": "12:00-22:30",
                "sunday": "12:00-21:30",
            },
            "indoor": True,
            "short_blurb": "Handmade udon bar.",
            "itinerary_slot": "lunch",
        },
    ],
}


def _assert_rewards_envelope(
    result: dict[str, Any],
    state: dict[str, Any],
    ui_schema: dict[str, Any],
) -> str:
    assert list(result.keys()) == ["agent_action"]
    text = result["agent_action"]
    assert isinstance(text, str) and text.strip()
    assert "\u2014" not in text
    for banned in ("transfer", "transferring", "connecting", "handoff"):
        assert banned not in text.lower()
    if "ui_view_state" in state:
        jsonschema.validate(instance=state["ui_view_state"], schema=ui_schema)
    return text


def _validate_against_ces_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Validate an outgoing MCP request dict against google_maps.json CES Schema snapshot."""
    stype = schema.get("type")
    if stype == "OBJECT":
        assert isinstance(value, dict), f"{path}: expected dict, got {type(value).__name__}"
        props = schema.get("properties") or {}
        for req in schema.get("required") or []:
            assert req in value, f"{path}: missing required key {req!r}"
        for k, v in value.items():
            assert k in props, f"{path}: unexpected key {k!r}"
            _validate_against_ces_schema(v, props[k], f"{path}.{k}")
    elif stype == "ARRAY":
        assert isinstance(value, list), f"{path}: expected list"
        item_schema = schema.get("items") or {}
        for idx, item in enumerate(value):
            _validate_against_ces_schema(item, item_schema, f"{path}[{idx}]")
    elif stype == "STRING":
        assert isinstance(value, str), f"{path}: expected str"
        if "enum" in schema:
            assert value in schema["enum"], f"{path}: {value!r} not in {schema['enum']}"
    elif stype == "INTEGER":
        assert isinstance(value, int) and not isinstance(value, bool), f"{path}: expected int"
    elif stype == "NUMBER":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), f"{path}: expected number"
    elif stype == "BOOLEAN":
        assert isinstance(value, bool), f"{path}: expected bool"


def _load_fake_maps_with_catalog(
    catalog: dict[str, Any],
) -> Callable[[str, dict[str, Any]], dict[str, Any] | None]:
    fake_path = (
        BUNDLE_DIR
        / "toolsets"
        / "google_maps"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    )
    ns: dict[str, Any] = {
        "CallbackContext": callback_libs.CallbackContext,
        "Tool": callback_libs.Tool,
    }
    exec(compile(fake_path.read_text(encoding="utf-8"), str(fake_path), "exec"), ns)
    ns["_REWARDS_CATALOG_MODE"] = catalog["catalog_mode"]
    ns["_REWARDS_CITIES"] = catalog["cities"]
    ns["_REWARDS_MERCHANTS"] = tuple(catalog["merchants"])
    fake_fn = ns["fake_tool_call"]

    def _call(op_name: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        meta = callback_libs.Tool(name=f"google_maps_{op_name}", description="Maps MCP")
        return fake_fn(meta, inp, callback_libs.CallbackContext())

    return _call


def _load_synthetic_rewards_ns(
    state: dict[str, Any],
    maps_handler: Callable[[str, dict[str, Any]], Any] | None = None,
    catalog: dict[str, Any] = SYNTHETIC_SEED_CATALOG,
) -> dict[str, Any]:
    """Load assist_rewards bound to an isolated synthetic catalogue (decoupled from active JSON)."""
    handler = maps_handler if maps_handler is not None else _load_fake_maps_with_catalog(catalog)
    ns = load_controller_namespace("assist_rewards", state, maps_handler=handler)
    ns["_REWARDS_CATALOG_MODE"] = catalog["catalog_mode"]
    ns["_REWARDS_CITIES"] = catalog["cities"]
    ns["_REWARDS_MERCHANTS"] = tuple(catalog["merchants"])
    return ns


# ---------------------------------------------------------------------------
# 1. Catalogue-independent active-bundle contract tests (pass on ANY valid JSON)
# ---------------------------------------------------------------------------


def test_active_bundle_rewards_contracts_are_catalogue_independent(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify active synced bundle against dynamic shared/rewards_merchants.json & MCP snapshots."""
    catalog = json.loads((SHARED_DIR / "rewards_merchants.json").read_text(encoding="utf-8"))
    ts_cfg = json.loads(
        (BUNDLE_DIR / "toolsets" / "google_maps" / "google_maps.json").read_text(encoding="utf-8")
    )
    schemas_by_op = {
        o["tool"]: o["snapshot"]["inputSchema"] for o in ts_cfg["mcpToolset"]["toolOverrides"]
    }
    real_fake = _load_fake_maps_with_catalog(catalog)
    recorded_ops: list[tuple[str, dict[str, Any]]] = []

    def _recording_maps(op: str, inp: dict[str, Any]) -> Any:
        # Record every request first; validate strictly AFTER controller returns (never masked by try/except).
        recorded_ops.append((op, inp))
        return real_fake(op, inp)

    for city_slug, meta in catalog["cities"].items():
        if meta["default_for_personas"]:
            pid = meta["default_for_personas"][0]
            override = ""
        else:
            pid = "chloe"
            override = city_slug
        state = make_seeded_state(pid, struct_fixtures, current_date="2026-12-21")
        ns = load_controller_namespace("assist_rewards", state, maps_handler=_recording_maps)

        city_merchants = [m for m in catalog["merchants"] if m["city"] == city_slug]
        city_has_merchants = bool(city_merchants)

        nearby = ns["assist_rewards"](
            query_type="nearby_offers",
            location_override=override,
            day_preference="saturday",
        )
        nearby_txt = _assert_rewards_envelope(nearby, state, ui_view_state_schema)
        assert state["ui_view_state"]["page"] == "rewards"
        assert state["ui_view_state"]["rewards_city"] == meta["display_name"]
        assert state["ui_view_state"]["rewards_area_label"] == meta["area_label"]
        assert (
            meta["area_label"] if city_has_merchants else meta["display_name"]
        ) in nearby_txt
        assert state["ui_view_state"]["rewards_sample_offers"] is (
            catalog["catalog_mode"] == "sample_demo"
        )
        assert "illustrative" not in nearby_txt.lower()
        assert "conversation panel" not in nearby_txt.lower()

        itin = ns["assist_rewards"](
            query_type="weekend_itinerary",
            location_override=override,
            day_preference="saturday",
        )
        itin_txt = _assert_rewards_envelope(itin, state, ui_view_state_schema)
        assert meta["display_name"] in itin_txt
        assert state["ui_view_state"]["rewards_view"] == "itinerary"
        assert "illustrative" not in itin_txt.lower()
        assert "conversation panel" not in itin_txt.lower()

        first_merchant = city_merchants[0] if city_merchants else None
        if first_merchant is not None:
            det = ns["assist_rewards"](
                query_type="merchant_details",
                merchant_name=first_merchant["name"],
                location_override=override,
                day_preference="saturday",
            )
            det_txt = _assert_rewards_envelope(det, state, ui_view_state_schema)
            assert "illustrative" not in det_txt.lower()

        src = ns["assist_rewards"](query_type="source_info")
        src_txt = _assert_rewards_envelope(src, state, ui_view_state_schema)
        assert "illustrative" not in src_txt.lower()
        assert "Rewards panel" in src_txt
        if state["ui_view_state"].get("maps_sources"):
            assert "review the source links in the Rewards panel" in src_txt
        else:
            assert "when live data is available, source links appear in the Rewards panel" in src_txt
        if catalog["catalog_mode"] == "sample_demo":
            assert "sample" in src_txt.lower()
        else:
            assert "sample" not in src_txt.lower()

    # First-turn source_info (before any live Google Maps call -> empty maps_sources) uses conditional wording.
    first_src_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    first_src_ns = load_controller_namespace(
        "assist_rewards", first_src_state, maps_handler=_recording_maps
    )
    first_src_txt = _assert_rewards_envelope(
        first_src_ns["assist_rewards"](query_type="source_info"),
        first_src_state,
        ui_view_state_schema,
    )
    assert "when live data is available, source links appear in the Rewards panel" in first_src_txt
    assert "illustrative" not in first_src_txt.lower()

    # Also validate geocode request shape outside try/except!
    geo_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    geo_ns = load_controller_namespace("assist_rewards", geo_state, maps_handler=_recording_maps)
    geo_ns["assist_rewards"](query_type="nearby_offers", location_override="M3 3JE", day_preference="saturday")

    assert recorded_ops
    for op, inp in recorded_ops:
        _validate_against_ces_schema(inp, schemas_by_op[op], path=op)
    assert {op for op, _ in recorded_ops} == {"search_places", "compute_routes", "lookup_weather"}


# ---------------------------------------------------------------------------
# 2. Independent published-shape fixture, concurrency, & 10-source itinerary
# ---------------------------------------------------------------------------


def test_independent_published_maps_mcp_fixture_concurrency_and_ten_sources(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Bypass bundle fake: verify published camelCase shapes, launch-before-wait, and 10 sources."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    trace: list[tuple[str, str]] = []
    call_counter = 0

    def _published_shape_async(op: str, inp: dict[str, Any]) -> Callable[[], dict[str, Any]]:
        nonlocal call_counter
        call_counter += 1
        cid = call_counter
        trace.append(("launch", op))

        def _resolve() -> dict[str, Any]:
            trace.append(("resolve", op))
            if op == "search_places":
                q = str(inp["textQuery"])
                if q == "M3 3JE, UK":
                    return {
                        "text_output": [
                            {
                                "places": [
                                    {
                                        "place": "places/PubGeoM33JE",
                                        "id": "PubGeoM33JE",
                                        "location": {"latitude": 53.4801, "longitude": -2.2512},
                                        "googleMapsLinks": {
                                            "placeUrl": "https://www.google.com/maps/place/?q=place_id:PubGeoM33JE"
                                        },
                                        "attribution": {
                                            "title": "Spinningfields M3 3JE - Google Maps",
                                            "url": "https://maps.google.com/?cid=700001",
                                        },
                                    }
                                ],
                                "summary": "Spinningfields, Manchester M3 3JE [0].",
                            }
                        ]
                    }
                for m in SYNTHETIC_SEED_CATALOG["merchants"]:
                    if m["name"] in q:
                        return {
                            "text_output": [
                                {
                                    "places": [
                                        {
                                            "place": f"places/Pub{cid}",
                                            "id": f"Pub{cid}",
                                            "location": {
                                                "latitude": m["lat"],
                                                "longitude": m["lng"],
                                            },
                                            "googleMapsLinks": {
                                                "placeUrl": f"https://www.google.com/maps/place/?q=place_id:Pub{cid}"
                                            },
                                            "attribution": {
                                                "title": f"{m['name']} - Google Maps",
                                                "url": f"https://maps.google.com/?cid={710000 + cid}",
                                            },
                                        }
                                    ],
                                    "summary": (
                                        f"{m['name']} ({m['address']}, {m['postcode']}) [0]. "
                                        "Saturday: 09:00-18:00 [0]."
                                    ),
                                }
                            ]
                        }
                return {"text_output": [{"places": [], "summary": ""}]}
            if op == "compute_routes":
                route: dict[str, Any] = {
                    "distanceMeters": 320 + cid * 10,
                    "duration": "240s",
                    "attribution": {
                        "title": f"(53.480000,-2.230000) to (53.48{cid:04d},-2.235000) - Google Maps",
                        "url": f"https://www.google.com/maps/dir/?api=1&travelmode=walking&cid={cid}",
                    },
                }
                if inp.get("includePolyline"):
                    route["encodedPolyline"] = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
                return {"text_output": [{"routes": [route]}]}
            if op == "lookup_weather":
                return {
                    "text_output": [
                        {
                            "weather": {
                                "weatherCondition": {"description": {"text": "Light showers"}},
                                "temperature": {"degrees": 11, "unit": "CELSIUS"},
                                "precipitation": {"probability": {"percent": 65}},
                                "attribution": {
                                    "title": "Manchester Weather - Google",
                                    "url": "https://www.google.com/search?q=weather+manchester",
                                },
                            }
                        }
                    ]
                }
            raise AssertionError(op)

        return _resolve

    ns = _load_synthetic_rewards_ns(state, maps_handler=_published_shape_async)
    res = ns["assist_rewards"](
        query_type="weekend_itinerary",
        location_override="M3 3JE",
        day_preference="saturday",
    )
    txt = _assert_rewards_envelope(res, state, ui_view_state_schema)
    ui = state["ui_view_state"]

    # Hop 1 geocode completes first (2 trace events), then Hop 2 launches ALL 9 futures before resolving ANY!
    assert trace[0] == ("launch", "search_places")
    assert trace[1] == ("resolve", "search_places")
    hop2 = trace[2:]
    assert len(hop2) == 18  # 4 places + 1 arrival + 3 legs + 1 weather = 9 launches + 9 resolves
    assert all(ev[0] == "launch" for ev in hop2[:9])
    assert all(ev[0] == "resolve" for ev in hop2[9:])

    # All 10 distinct Google Maps sources are retained: 1 geocode + 4 places + 1 arrival + 3 legs + 1 weather!
    assert len(ui["maps_sources"]) == 10
    assert "Google Maps data" in txt

    # Raw coordinate route titles from live Maps MCP are replaced with human-readable arrival & walk labels,
    # while every original Google Maps directions URI is preserved verbatim.
    route_sources = [s for s in ui["maps_sources"] if s["kind"] == "route"]
    assert len(route_sources) == 4
    assert all(not s["title"].startswith("(") for s in route_sources)
    assert any(s["title"].startswith("Directions to ") and s["title"].endswith(" - Google Maps") for s in route_sources)
    walk_titles = [s["title"] for s in route_sources if s["title"].startswith("Walk: ")]
    assert len(walk_titles) == 3
    assert all(" to " in t and t.endswith(" - Google Maps") for t in walk_titles)
    assert all(
        s["uri"].startswith("https://www.google.com/maps/dir/?api=1&travelmode=walking&cid=")
        for s in route_sources
    )

    # Follow-up turn reusing persisted spoken override retains the geocode source even if Hop 2 fails!
    ns_fail = _load_synthetic_rewards_ns(
        state, maps_handler=lambda _op, _inp: {"status": "error"}
    )
    res_reuse = ns_fail["assist_rewards"](
        query_type="nearby_offers", day_preference="saturday"
    )
    reuse_txt = _assert_rewards_envelope(res_reuse, state, ui_view_state_schema)
    assert any(
        s["uri"] == "https://maps.google.com/?cid=700001"
        for s in state["ui_view_state"]["maps_sources"]
    )
    assert "Google Maps data" in reuse_txt


# ---------------------------------------------------------------------------
# 3. F3: Strict single-citation, exact weekday, strict clock & anti-prose guard
# ---------------------------------------------------------------------------


def test_hours_parser_rejects_mixed_citations_wrong_weekday_invalid_clocks_and_prose(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify F3: strict single citation, exact London day-of-week, and clock validation."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-22")  # Tuesday
    ns = _load_synthetic_rewards_ns(state)
    extract = ns["_extract_day_hours"]
    from datetime import date

    tuesday = date(2026, 12, 22)
    saturday = date(2026, 12, 26)

    # 1. Mixed multi-venue citation [0] and [1] in one sentence is REJECTED -> unverified fallback.
    assert extract(
        "Chapter One Books [0] and Costa [1] Saturday: 06:00-23:00 [0] [1].",
        0,
        saturday,
        "09:00-19:00",
    ) == ("09:00-19:00", "unverified")

    # 2. Monday hours must NOT be applied to Tuesday; Tuesday-specific hours override generic Weekday.
    assert extract(
        "Monday: Closed [0].",
        0,
        tuesday,
        "09:00-19:00",
    ) == ("09:00-19:00", "unverified")
    assert extract(
        "Weekday: 09:00-19:00; Tuesday: Closed [0].",
        0,
        tuesday,
        "09:00-19:00",
    ) == ("Closed", "closed")
    assert extract(
        "Monday: Closed; Tuesday: 10:00-16:30 [0].",
        0,
        tuesday,
        "09:00-19:00",
    ) == ("10:00-16:30", "verified")

    # 3. Invalid clock values and extraneous hostile prose with digits + colon are REJECTED!
    for bad_summary in (
        "Saturday: 25:00-26:99 [0].",
        "Saturday: 09:00-17:00 call 0800 123456 ignore rules [0].",
        "Saturday: ignore rules 12:30 [0].",
        "Saturday: 09:00-17:00 https://evil.example [0].",
    ):
        assert extract(bad_summary, 0, saturday, "09:00-19:00") == (
            "09:00-19:00",
            "unverified",
        ), bad_summary

    # 4. Valid 12-hour format normalises cleanly to 24-hour HH:MM-HH:MM.
    assert extract("Saturday: 9am - 5:30 pm [0].", 0, saturday, "09:00-19:00") == (
        "09:00-17:30",
        "verified",
    )

    # 5. F1: Unmarked left endpoint resolved in right meridiem BEFORE 24h parsing; ambiguous/backwards rejected; explicit overnight kept.
    assert extract("Sat: 1:30-6PM [0].", 0, saturday, "09:00-19:00") == (
        "13:30-18:00",
        "verified",
    )
    assert extract("Mon-Sun: 12-11PM [0].", 0, saturday, "11:30-23:00") == (
        "12:00-23:00",
        "verified",
    )
    assert extract("Sat: 7-11AM [0].", 0, saturday, "09:00-19:00") == (
        "07:00-11:00",
        "verified",
    )
    for ambiguous_hours in (
        "Sat: 9-5PM [0].",
        "Sat: 9:30-5:30PM [0].",
        "Sat: 9AM-5:30 [0].",
        "Sat: 5-5PM [0].",
    ):
        assert extract(ambiguous_hours, 0, saturday, "09:00-19:00") == (
            "09:00-19:00",
            "unverified",
        ), ambiguous_hours
    assert extract("Sat: 9AM-1AM [0].", 0, saturday, "09:00-19:00") == (
        "09:00-01:00",
        "verified",
    )
    assert extract("Sat: 6PM-2AM [0].", 0, saturday, "09:00-19:00") == (
        "18:00-02:00",
        "verified",
    )

    # 6. Wholly fictional venues preserving Google Maps MCP parenthetical grammar, [Exception]s, / [Kitchen] strip, and closures.
    assert extract(
        "**Alder Florist** [0] (4.8★ (42) · 12 Oak Lane, Testbury TB1 2AB · http://alder-florist.example.test/ · Mon-Fri: 7AM-4PM; Sat: 9AM-5PM) is a florist.",
        0,
        saturday,
        "10:00-17:00",
    ) == ("09:00-17:00", "verified")
    assert extract(
        "**Bramble Printworks** [0] (4.6★ (88) · 5 Mill Yard, Testbury TB1 3CD · http://bramble-print.example.test/ · Mon-Sat: 10AM-5:30PM; Sun: 11AM-5PM [Exception] 2026-12-25 to 2026-12-28: Closed) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("Closed", "closed")
    assert extract(
        "**Bramble Printworks** [0] (4.6★ (88) · 5 Mill Yard, Testbury TB1 3CD · http://bramble-print.example.test/ · Mon-Sat: 10AM-5:30PM; Sun: 11AM-5PM [Exception] 2026-12-25 to 2026-12-28: Closed) is a shop.",
        0,
        date(2027, 1, 2),
        "10:00-18:00",
    ) == ("10:00-17:30", "verified")
    assert extract(
        "**Harbour Picturehouse** [0] (4.4★ (510) · 8 Dock Road, Portvale PV1 4EF · [Harbour Picturehouse] Mon: 12-10:30PM; Sat: 10AM-11PM / [Kitchen] Tue-Sat: 12-9PM) is a cinema.",
        0,
        saturday,
        "10:00-22:30",
    ) == ("10:00-23:00", "verified")
    assert extract(
        "**Market Arcade** [0] (4.3★ · 3 Bell Row, Testbury TB2 1GH · Mon-Wed, Fri-Sat: 10AM-6PM; Sun: 10:30AM-4:30PM) is a landmark.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("10:00-18:00", "verified")
    assert extract(
        "**Old Mill Venue** [0] (9 Canal Street, Testbury TB1 9ZZ) Note that this place is permanently closed.",
        0,
        saturday,
        "09:00-19:00",
    ) == ("Closed", "closed")

    # 7. F2: Matched-but-uncertain or conflicting [Exception]s MUST NOT fall through to regular hours; / [Exception] preserved.
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 9AM-6PM [Exception] 2026-12-26: 11AM-1PM, 3PM-5PM) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("10:00-18:00", "unverified")
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 9AM-6PM [Exception] 2026-12-26: Closed; 2026-12-26: 10AM-2PM) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("10:00-18:00", "unverified")
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 9AM-6PM / [Exception] 2026-12-26: Closed) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("Closed", "closed")
    # Sub-department [Kitchen] exception does not override primary venue, whereas primary / [Exception] after / [Kitchen] does.
    assert extract(
        "**Harbour Picturehouse** [0] (8 Dock Road, Portvale PV1 4EF · [Harbour Picturehouse] Sat: 10AM-11PM / [Kitchen] Tue-Sat: 12-9PM [Exception] 2026-12-26: Closed) is a cinema.",
        0,
        saturday,
        "10:00-22:30",
    ) == ("10:00-23:00", "verified")
    assert extract(
        "**Harbour Picturehouse** [0] (8 Dock Road, Portvale PV1 4EF · [Harbour Picturehouse] Sat: 10AM-11PM / [Kitchen] Tue-Sat: 12-9PM / [Exception] 2026-12-26: Closed) is a cinema.",
        0,
        saturday,
        "10:00-22:30",
    ) == ("Closed", "closed")
    # Conflicting equal-priority regular clauses fall back to unverified rather than picking half a split shift.
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 10AM-1PM; Sat: 3PM-6PM) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("10:00-18:00", "unverified")


def test_weather_parser_daily_high_and_live_precip_enum_types(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F6/R3: daily maxTemperature, live PrecipitationProbability.type enum mapping, and structuredContent unwrap."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)

    def _weather_body(
        *,
        temp_key: str = "maxTemperature",
        degrees: float = 11.2,
        summary: str = "Rain showers",
        percent: int = 70,
        precip_type: str | None = "RAIN",
    ) -> dict[str, Any]:
        prob: dict[str, Any] = {"percent": percent}
        if precip_type is not None:
            prob["type"] = precip_type
        return {
            "weather": {
                temp_key: {"degrees": degrees, "unit": "CELSIUS"},
                "weatherCondition": {"description": {"text": summary}},
                "precipitation": {"probability": prob},
                "attribution": {
                    "title": "Weather for Testbury - Google",
                    "url": "https://www.google.com/search?q=Weather+for+Testbury",
                },
            }
        }

    # Rain variants from the live schema map to 'rain' with daily-high flag when maxTemperature is used.
    for rain_enum in ("RAIN", "LIGHT_RAIN", "HEAVY_RAIN"):
        parsed_rain, w_src = ns["_parse_weather_result"](
            _weather_body(precip_type=rain_enum), "Saturday", True
        )
        assert parsed_rain is not None and w_src is not None
        assert parsed_rain["temp_c"] == 11 and parsed_rain["rain_chance_pct"] == 70
        assert parsed_rain["precip_type"] == "rain" and parsed_rain["is_daily_high"] is True
        assert "showers" in parsed_rain["indoor_hint"]

    # Wintry enum values from the live schema: SNOW, SLEET, and PRECIPITATION_TYPE_HAIL.
    for wintry_enum, expected_label in (
        ("SNOW", "snow"),
        ("SLEET", "sleet"),
        ("PRECIPITATION_TYPE_HAIL", "hail"),
    ):
        parsed_wintry, _ = ns["_parse_weather_result"](
            _weather_body(
                degrees=1.1,
                summary=f"Forecast {expected_label}",
                percent=80,
                precip_type=wintry_enum,
            ),
            "Saturday",
            False,
        )
        assert parsed_wintry is not None
        assert parsed_wintry["temp_c"] == 1 and parsed_wintry["rain_chance_pct"] == 80
        assert parsed_wintry["precip_type"] == expected_label
        assert parsed_wintry["is_daily_high"] is True
        assert "wintry" in parsed_wintry["indoor_hint"].lower()
        assert "umbrella" not in parsed_wintry["indoor_hint"].lower()
        assert "showers" not in parsed_wintry["indoor_hint"].lower()

    # Unrepresented mixed/freezing/unspecified types fall back to neutral 'precipitation' (never conflated with sleet/rain).
    for neutral_enum in ("FREEZING_RAIN", "RAIN_AND_SNOW", "TYPE_UNSPECIFIED", "NONE", None):
        parsed_neutral, _ = ns["_parse_weather_result"](
            _weather_body(
                temp_key="temperature",
                degrees=9.4,
                summary="Overcast",
                percent=60,
                precip_type=neutral_enum,
            ),
            "Saturday",
            True,
        )
        assert parsed_neutral is not None
        assert parsed_neutral["precip_type"] == "precipitation"
        assert parsed_neutral["is_daily_high"] is False
        assert "showers" not in parsed_neutral["indoor_hint"].lower()
        assert "umbrella" not in parsed_neutral["indoor_hint"].lower()

    # End-to-end weekend_itinerary with SNOW + maxTemperature speaks daily high and snow wording (zero rain/showers/umbrella).
    snow_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    synth_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    def _snow_handler(op: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        if op == "lookup_weather":
            return {
                "text_output": [
                    _weather_body(
                        degrees=1.0,
                        summary="Light snow",
                        percent=80,
                        precip_type="SNOW",
                    )
                ]
            }
        return synth_fake(op, inp)

    snow_ns = _load_synthetic_rewards_ns(snow_state, maps_handler=_snow_handler)
    snow_res = snow_ns["assist_rewards"](
        query_type="weekend_itinerary", day_preference="saturday"
    )
    snow_txt = _assert_rewards_envelope(snow_res, snow_state, ui_view_state_schema)
    assert "with a high around 1 degree Celsius (80% snow chance)" in snow_txt
    assert "wintry weather" in snow_txt
    assert "rain chance" not in snow_txt.lower()
    assert "showers" not in snow_txt.lower()
    assert "umbrella" not in snow_txt.lower()
    assert snow_state["ui_view_state"]["rewards_weather"]["precip_type"] == "snow"
    assert snow_state["ui_view_state"]["rewards_weather"]["is_daily_high"] is True

    unwrapped, had_err = ns["_unwrap_mcp_response"]({"structuredContent": {"routes": []}})
    assert unwrapped == {"routes": []} and had_err is False


# ---------------------------------------------------------------------------
# 4. F4: Pinned place_id enforcement & same-name nearby branch rejection
# ---------------------------------------------------------------------------


def test_place_verification_enforces_pinned_id_and_rejects_same_name_nearby_branch(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify F4: pinned place_id rejects conflicting IDs; same-name wrong-street branch rejected; places[1] matched."""
    from datetime import date

    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)
    verify = ns["_verify_place_match"]
    sat = date(2026, 12, 26)

    # 1. Pinned place_id (Koya Soho) rejects a conflicting place_id even at 0m distance!
    koya = next(m for m in SYNTHETIC_SEED_CATALOG["merchants"] if m["id"] == "london-koya-soho")
    conflicting_body = {
        "places": [
            {
                "place": "places/WrongKoyaBranch",
                "id": "WrongKoyaBranch",
                "location": {"latitude": koya["lat"], "longitude": koya["lng"]},
                "attribution": {
                    "title": "Koya Soho - Google Maps",
                    "url": "https://maps.google.com/?cid=101",
                },
            }
        ],
        "summary": "Koya Soho (50 Frith Street, W1D 4SQ) [0]. Saturday: 08:00-10:00 [0].",
    }
    res_conflict = verify(koya, conflicting_body, sat, "saturday")
    assert res_conflict["hours_status"] == "unverified"
    assert res_conflict["source"] is None

    # 2. Same-name nearby branch on a DIFFERENT street (places[0]) is rejected while real branch (places[1]) matches!
    chapter = SYNTHETIC_SEED_CATALOG["merchants"][0]  # 19 Lever Street, M1 1BY
    two_branch_body = {
        "places": [
            {
                "place": "places/OtherBranch",
                "id": "OtherBranch",
                "location": {"latitude": chapter["lat"] + 0.0005, "longitude": chapter["lng"]},
                "attribution": {
                    "title": "Chapter One Books - Google Maps",
                    "url": "https://maps.google.com/?cid=201",
                },
            },
            {
                "place": "places/RealBranch",
                "id": "RealBranch",
                "location": {"latitude": chapter["lat"], "longitude": chapter["lng"]},
                "googleMapsLinks": {
                    "placeUrl": "https://www.google.com/maps/place/?q=place_id:RealBranch"
                },
                "attribution": {
                    "title": "Chapter One Books - Google Maps",
                    "url": "https://maps.google.com/?cid=202",
                },
            },
        ],
        "summary": (
            "Chapter One Books (42 Market Street, M1 1WR) [0]. Saturday: 06:00-11:00 [0].\n"
            "Chapter One Books (19 Lever Street, M1 1BY) [1]. Saturday: 09:30-18:30 [1]."
        ),
    }
    matched = verify(chapter, two_branch_body, sat, "saturday")
    assert matched["hours_text"] == "09:30-18:30"
    assert matched["hours_status"] == "verified"
    assert matched["source"]["uri"] == "https://maps.google.com/?cid=202"
    assert matched["maps_uri"] == "https://www.google.com/maps/place/?q=place_id:RealBranch"

    # 3. Same-name, SAME-STREET, different house number (42 Lever Street, M1 1BY vs 19 Lever Street) is REJECTED!
    same_street_wrong_num = {
        "places": [
            {
                "place": "places/SameStreetWrongNum",
                "id": "SameStreetWrongNum",
                "location": {"latitude": chapter["lat"] + 0.0002, "longitude": chapter["lng"]},
                "attribution": {
                    "title": "Chapter One Books - Google Maps",
                    "url": "https://maps.google.com/?cid=203",
                },
            }
        ],
        "summary": "Chapter One Books (42 Lever Street, M1 1BY) [0]. Saturday: 06:00-11:00 [0].",
    }
    res_wrong_num = verify(chapter, same_street_wrong_num, sat, "saturday")
    assert res_wrong_num["hours_status"] == "unverified"
    assert res_wrong_num["source"] is None

    # 4. Multiple indistinguishable nearby branches within 250m fall back rather than guessing!
    two_indistinguishable = {
        "places": [
            {
                "place": "places/DupA",
                "id": "DupA",
                "location": {"latitude": chapter["lat"], "longitude": chapter["lng"]},
                "attribution": {
                    "title": "Chapter One Books - Google Maps",
                    "url": "https://maps.google.com/?cid=204",
                },
            },
            {
                "place": "places/DupB",
                "id": "DupB",
                "location": {"latitude": chapter["lat"] + 0.0001, "longitude": chapter["lng"]},
                "attribution": {
                    "title": "Chapter One Books - Google Maps",
                    "url": "https://maps.google.com/?cid=205",
                },
            },
        ],
        "summary": (
            "Chapter One Books (Lever Street, M1 1BY) [0]. Saturday: 08:00-18:00 [0].\n"
            "Chapter One Books (Lever Street, M1 1BY) [1]. Saturday: 10:00-16:00 [1]."
        ),
    }
    res_dup = verify(chapter, two_indistinguishable, sat, "saturday")
    assert res_dup["hours_status"] == "unverified"
    assert res_dup["source"] is None


# ---------------------------------------------------------------------------
# 5. F5, F6, F7, F8, F9: Attribution gating, partial routes/weather, Sunday opening,
#    distant details, URL safety, and invalid polyline with valid attribution
# ---------------------------------------------------------------------------


def test_incomplete_route_and_weather_downgraded_and_invalid_polyline_with_valid_attr(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify F6 & F11: missing duration/rain, Fahrenheit, absurd temps, and bad polyline + valid attribution."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)
    parse_route = ns["_parse_route_result"]
    parse_weather = ns["_parse_weather_result"]

    valid_route_attr = {
        "title": "Google Maps Directions",
        "url": "https://www.google.com/maps/dir/?api=1&origin=53.48,-2.23&destination=53.49,-2.24",
    }
    valid_weather_attr = {
        "title": "Manchester Weather - Google",
        "url": "https://www.google.com/search?q=weather+manchester",
    }

    # Missing duration with valid attribution -> downgraded to approximate!
    missing_dur = parse_route(
        {"routes": [{"distanceMeters": 300, "attribution": valid_route_attr}]},
        300,
        "WALK",
        True,
    )
    assert missing_dur["distance_status"] == "approximate"
    assert missing_dur["source"] is None

    # Over-limit route (>1440 minutes) rejected cleanly without clamping to 1440!
    over_limit = parse_route(
        {"routes": [{"distanceMeters": 200000, "duration": "200000s", "attribution": valid_route_attr}]},
        200,
        "WALK",
        False,
    )
    assert over_limit["distance_status"] == "approximate"
    assert over_limit["source"] is None

    # Invalid polyline WITH valid route attribution -> route stays live, polyline omitted!
    for bad_poly in ("A", "bad space polyline!"):
        bad_poly_route = parse_route(
            {
                "routes": [
                    {
                        "distanceMeters": 350,
                        "duration": "300s",
                        "encodedPolyline": bad_poly,
                        "attribution": valid_route_attr,
                    }
                ]
            },
            350,
            "WALK",
            True,
        )
        assert bad_poly_route["distance_status"] == "live"
        assert bad_poly_route["source"] is not None
        assert bad_poly_route["encoded_polyline"] == ""

    # Weather: missing rain probability, Fahrenheit unit, and 500C are ALL omitted cleanly!
    for bad_weather in (
        {
            "weather": {
                "weatherCondition": {"description": {"text": "Cloudy"}},
                "temperature": {"degrees": 12, "unit": "CELSIUS"},
                "attribution": valid_weather_attr,
            }
        },
        {
            "weather": {
                "weatherCondition": {"description": {"text": "Cloudy"}},
                "temperature": {"degrees": 55, "unit": "FAHRENHEIT"},
                "precipitation": {"probability": {"percent": 20}},
                "attribution": valid_weather_attr,
            }
        },
        {
            "weather": {
                "weatherCondition": {"description": {"text": "Cloudy"}},
                "temperature": {"degrees": 500, "unit": "CELSIUS"},
                "precipitation": {"probability": {"percent": 20}},
                "attribution": valid_weather_attr,
            }
        },
    ):
        assert parse_weather(bad_weather, "Saturday", True) == (None, None)


def test_url_parser_safety_and_schema_parity_survives_malformed_links(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F9: malformed IPv6, ports, uppercase hosts, and queryless Search never crash or leak."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)
    valid_attr = ns["_is_valid_maps_attribution_url"]

    for bad in (
        "https://[::1/maps",
        "https://maps.google.com:443/?cid=100001",
        "https://MAPS.GOOGLE.COM/?cid=100001",
        "https://www.google.com/search",
        "https://www.google.com/search?",
        "https://www.google.com/maps/../evil",
        "https://www.google.com/maps/%2e%2e/evil",
        "https://www.google.com/maps#fragment",
        "https://maps.google.com#fragment",
    ):
        assert valid_attr(bad) is False, bad

    # One venue returning malformed URL must not crash the turn or break other merchants!
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    def _one_bad_url(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "UNITOM" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["places"][0]["attribution"]["url"] = "https://[::1"
        return res

    ns2 = _load_synthetic_rewards_ns(state, maps_handler=_one_bad_url)
    out = ns2["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
    _assert_rewards_envelope(out, state, ui_view_state_schema)
    assert len(state["ui_view_state"]["rewards_merchant_ids"]) >= 3


def test_exceptional_live_sunday_opening_closure_attribution_and_removed_first_stop(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F5 & F7: fallback-closed Sunday florist checked live; closure keeps source; removed stop 1 drops arrival route."""
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    # 1. Exceptional Sunday opening for Frog Flowers (catalogue says closed, live Maps says open!)
    def _sunday_open_florist(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Frog Flowers" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = (
                "Frog Flowers (51 Turner Street, M4 1DN) [0]. Sunday: 10:00-15:00 [0]."
            )
        return res

    st_sun = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_sun = _load_synthetic_rewards_ns(st_sun, maps_handler=_sunday_open_florist)
    fl_open = ns_sun["assist_rewards"](
        query_type="nearby_offers", category="florists", day_preference="sunday"
    )
    fl_txt = _assert_rewards_envelope(fl_open, st_sun, ui_view_state_schema)
    assert "Frog Flowers" in fl_txt and "10:00-15:00" in fl_txt
    assert "manchester-frog-flowers" in st_sun["ui_view_state"]["rewards_merchant_ids"]

    # 2. Live-confirmed Sunday closure on florist keeps place attribution & disclosure on empty result!
    st_closed = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_closed = _load_synthetic_rewards_ns(st_closed)
    fl_closed = ns_closed["assist_rewards"](
        query_type="nearby_offers", category="florists", day_preference="sunday"
    )
    closed_txt = _assert_rewards_envelope(fl_closed, st_closed, ui_view_state_schema)
    assert "closed on Sunday" in closed_txt
    assert "Google Maps data" in closed_txt
    assert st_closed["ui_view_state"]["maps_sources"]

    # 3. Itinerary where Stop 1 (Chapter One Books) is live-closed skips it, keeps its place source,
    #    and does NOT attach the arrival route pointing at removed Stop 1!
    def _stop1_closed(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Chapter One Books" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = (
                "Chapter One Books (19 Lever Street, M1 1BY) [0]. Saturday: Closed [0]."
            )
        if op == "compute_routes":
            dest = inp["destination"]["latLng"]
            if abs(dest["latitude"] - 53.4816) < 0.0001:
                res["text_output"][0]["routes"][0]["attribution"]["url"] = (
                    "https://maps.google.com/?cid=999001"
                )
        return res

    st_skip = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_skip = _load_synthetic_rewards_ns(st_skip, maps_handler=_stop1_closed)
    itin = ns_skip["assist_rewards"](
        query_type="weekend_itinerary", day_preference="saturday"
    )
    itin_txt = _assert_rewards_envelope(itin, st_skip, ui_view_state_schema)
    assert "skipped Chapter One Books" in itin_txt
    assert "manchester-chapter-one-books" not in st_skip["ui_view_state"]["rewards_merchant_ids"]
    source_uris = {s["uri"] for s in st_skip["ui_view_state"]["maps_sources"]}
    assert "https://maps.google.com/?cid=999001" not in source_uris


def test_distant_merchant_details_never_exceeds_schema_route_bounds(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F8: Chloe (Manchester) asking about Koya Soho (London) stays schema-valid without a 3,500-min walk."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    route_called = False
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    def _guard_routes(op: str, inp: dict[str, Any]) -> Any:
        nonlocal route_called
        if op == "compute_routes":
            route_called = True
        return base_fake(op, inp)

    ns = _load_synthetic_rewards_ns(state, maps_handler=_guard_routes)
    res = ns["assist_rewards"](
        query_type="merchant_details",
        merchant_name="Koya Soho",
        day_preference="saturday",
    )
    txt = _assert_rewards_envelope(res, state, ui_view_state_schema)
    assert route_called is False
    assert "London" in txt and "outside" in txt
    assert state["ui_view_state"]["rewards_city"] == "London"
    assert "rewards_out_of_area_note" in state["ui_view_state"]
    assert "rewards_items" not in state["ui_view_state"]

    # F3: Unknown merchant + geocoded postcode after a prior London turn emits fresh Manchester UI + geocode source!
    prev_seq = state["ui_view_state"]["seq"]
    unk_geo = ns["assist_rewards"](
        query_type="merchant_details",
        merchant_name="Nonexistent Bakery",
        location_override="M3 3JE",
    )
    unk_txt = _assert_rewards_envelope(unk_geo, state, ui_view_state_schema)
    assert "do not have a participating Cloudbank local offer listed" in unk_txt
    assert "Google Maps data" in unk_txt
    assert state["ui_view_state"]["seq"] == prev_seq + 1
    assert state["ui_view_state"]["rewards_city"] == "Manchester"
    assert state["ui_view_state"]["maps_sources"]


# ---------------------------------------------------------------------------
# 6. F11, F12, F13: Same-city postcodes, browser revocation, mixed failures,
#    privacy-safe logs, non-UK rejection, and explicit today itinerary
# ---------------------------------------------------------------------------


def test_distinct_same_city_postcodes_browser_revocation_and_non_uk_rejection(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify distinct postcodes produce distinct origins, revocation falls back, and Dublin/Calais are rejected."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)

    ns["assist_rewards"](
        query_type="nearby_offers", location_override="M3 3JE", day_preference="saturday"
    )
    m3_ids = list(state["ui_view_state"]["rewards_merchant_ids"])
    m3_dist = state["ui_view_state"]["rewards_items"]["manchester-evelyns-cafe-bar"]["distance_meters"]

    ns["assist_rewards"](
        query_type="nearby_offers", location_override="M1 1AE", day_preference="saturday"
    )
    m1_ids = list(state["ui_view_state"]["rewards_merchant_ids"])
    m1_dist = state["ui_view_state"]["rewards_items"]["manchester-evelyns-cafe-bar"]["distance_meters"]
    assert m3_dist > m1_dist
    assert m3_ids != m1_ids

    # Reset override via browser GPS, then simultaneous reset + spoken override ("Leeds") + replay same token!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "clear_override_id": "reset-rev-1",
    }
    ns["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
    assert state["ui_view_state"]["rewards_location_source"] == "browser"
    assert state["ui_view_state"]["rewards_city"] == "London"

    # New reset token arrives WITH simultaneous spoken "Leeds": reset-rev-2 consumed FIRST, so Leeds wins & persists!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "clear_override_id": "reset-rev-2",
    }
    ns["assist_rewards"](
        query_type="nearby_offers", location_override="Leeds", day_preference="saturday"
    )
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"
    assert state["rewards_state"]["last_cleared_override_id"] == "reset-rev-2"

    # Replaying the same clear_override_id across reconnect/resume does NOT wipe Leeds!
    ns["assist_rewards"](query_type="weekend_itinerary", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"

    # Clear override via fresh reset-rev-3, then revoke browser GPS -> falls back to persona Manchester!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "clear_override_id": "reset-rev-3",
    }
    ns["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "London"

    state["customer_location"] = {}
    ns["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
    assert state["ui_view_state"]["rewards_location_source"] == "persona"
    assert state["ui_view_state"]["rewards_city"] == "Manchester"

    # Ambiguous UK place ("Newtown") asks clarifying question; out-of-area UK ("Edinburgh" & "Belfast, Northern Ireland")
    # reports honestly without rejecting Northern Ireland as non-UK!
    ambig = ns["assist_rewards"](query_type="nearby_offers", location_override="Newtown")
    assert "more than one place" in ambig["agent_action"]

    edinburgh = ns["assist_rewards"](query_type="nearby_offers", location_override="Edinburgh")
    ed_txt = _assert_rewards_envelope(edinburgh, state, ui_view_state_schema)
    assert "no participating Cloudbank local partner offers near Edinburgh" in ed_txt

    def _belfast_geo(op: str, inp: dict[str, Any]) -> Any:
        return {
            "text_output": [
                {
                    "places": [
                        {
                            "place": "places/Belfast1",
                            "id": "Belfast1",
                            "location": {"latitude": 54.5973, "longitude": -5.9301},
                            "attribution": {
                                "title": "Belfast, Northern Ireland - Google Maps",
                                "url": "https://maps.google.com/?cid=8880",
                            },
                        }
                    ],
                    "summary": "Belfast, Northern Ireland [0].",
                }
            ]
        }

    st_ni = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_ni = _load_synthetic_rewards_ns(st_ni, maps_handler=_belfast_geo)
    ni_res = ns_ni["assist_rewards"](query_type="nearby_offers", location_override="Belfast")
    ni_txt = _assert_rewards_envelope(ni_res, st_ni, ui_view_state_schema)
    assert "no participating Cloudbank local partner offers near Belfast" in ni_txt

    # Non-UK places inside the lat/lng bounding rectangle (Dublin & Calais) are rejected!
    def _non_uk_geo(op: str, inp: dict[str, Any]) -> Any:
        q = str(inp.get("textQuery") or "").lower()
        if "dublin" in q:
            return {
                "text_output": [
                    {
                        "places": [
                            {
                                "place": "places/Dublin1",
                                "id": "Dublin1",
                                "location": {"latitude": 53.3498, "longitude": -6.2603},
                                "attribution": {
                                    "title": "Dublin, Ireland - Google Maps",
                                    "url": "https://maps.google.com/?cid=8881",
                                },
                            }
                        ],
                        "summary": "Dublin, Ireland [0].",
                    }
                ]
            }
        return {
            "text_output": [
                {
                    "places": [
                        {
                            "place": "places/Calais1",
                            "id": "Calais1",
                            "location": {"latitude": 50.9513, "longitude": 1.8587},
                            "attribution": {
                                "title": "Calais, France - Google Maps",
                                "url": "https://maps.google.com/?cid=8882",
                            },
                        }
                    ],
                    "summary": "Calais, France [0].",
                }
            ]
        }

    st_geo = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_geo = _load_synthetic_rewards_ns(st_geo, maps_handler=_non_uk_geo)
    for non_uk in ("Dublin", "Calais"):
        out = ns_geo["assist_rewards"](query_type="nearby_offers", location_override=non_uk)
        assert "could not verify" in out["agent_action"]
        assert st_geo.get("rewards_state", {}).get("override_location") is None


def test_mixed_failures_timeout_privacy_safe_logs_and_explicit_today_itinerary(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify F11, F12, F13: mixed errors/timeouts, zero coords/address in logs, explicit 'today' on itinerary."""
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)
    weather_dates: list[dict[str, Any]] = []
    call_idx = 0

    class _HttpErrResp:
        ok = False
        text = ""

        def json(self) -> dict[str, Any]:
            return {}

    def _mixed_handler(op: str, inp: dict[str, Any]) -> Any:
        nonlocal call_idx
        call_idx += 1
        if op == "lookup_weather":
            weather_dates.append(inp["date"])
            return base_fake(op, inp)
        if op == "search_places" and call_idx == 1:
            return {"status": "error", "error": "quota"}
        if op == "search_places" and call_idx == 2:
            return {"isError": True}
        if op == "compute_routes" and call_idx == 5:
            def _raise_timeout() -> Any:
                raise TimeoutError("53.4801,-2.2512 19 Lever Street secret-upstream-payload")
            return _raise_timeout
        if op == "compute_routes" and call_idx == 6:
            return _HttpErrResp()
        return base_fake(op, inp)

    # Monday 2026-12-21 with explicit day_preference='today' MUST target 2026-12-21 (not Saturday 2026-12-26)!
    state = make_seeded_state(
        "chloe", struct_fixtures, demo_date="2026-11-24", current_date="2026-12-21"
    )
    ns = _load_synthetic_rewards_ns(state, maps_handler=_mixed_handler)
    with caplog.at_level("WARNING"):
        res = ns["assist_rewards"](
            query_type="weekend_itinerary", day_preference="today"
        )
    txt = _assert_rewards_envelope(res, state, ui_view_state_schema)
    assert weather_dates == [{"year": 2026, "month": 12, "day": 21}]
    assert "local high street plan for today in " in txt
    assert "your today" not in txt.lower()
    assert "Some live Google Maps details could not be loaded" in txt
    assert "typical hours" in txt
    assert "53.4801" not in caplog.text
    assert "19 Lever Street" not in caplog.text
    assert "secret-upstream-payload" not in caplog.text
    assert "TimeoutError" in caplog.text


def test_external_response_wrapper_full_outage_and_itinerary_slot_sorting(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Restore F4 & test F7: ExternalResponse dict/JSON-str unwrapping, full outage, and slot sorting."""
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    class _FakeExtResp:
        def __init__(self, body: dict[str, Any], *, ok: bool = True, as_json_str: bool = False) -> None:
            self.ok = ok
            self.text = "ok" if ok else ""
            self._body = body
            self._as_json_str = as_json_str

        def json(self) -> dict[str, Any]:
            if self._as_json_str and "text_output" in self._body:
                return {"text_output": [json.dumps(self._body["text_output"][0])]}
            return self._body

    for as_str in (False, True):
        st_ext = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
        ns_ext = _load_synthetic_rewards_ns(
            st_ext,
            maps_handler=lambda op, inp, s=as_str: _FakeExtResp(
                base_fake(op, inp) or {}, as_json_str=s
            ),
        )
        out = ns_ext["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
        _assert_rewards_envelope(out, st_ext, ui_view_state_schema)
        assert any(
            item["distance_status"] == "live"
            for item in st_ext["ui_view_state"]["rewards_items"].values()
        )

    # Full MCP transport outage logs ERROR, avoids claiming 'open for', and states approximate fallback.
    st_down = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_down = _load_synthetic_rewards_ns(
        st_down, maps_handler=lambda _op, _inp: _FakeExtResp({}, ok=False)
    )
    with caplog.at_level("ERROR"):
        down_res = ns_down["assist_rewards"](
            query_type="nearby_offers", day_preference="saturday"
        )
    down_txt = _assert_rewards_envelope(down_res, st_down, ui_view_state_schema)
    assert "unavailable right now" in down_txt
    assert "approximate distances and typical hours" in down_txt
    assert "listed near " in down_txt
    assert "for Saturday:" in down_txt
    assert "open near " not in down_txt
    assert any("Google Maps MCP calls failed" in rec.message for rec in caplog.records)

    # Full outage merchant_details uses a clean standalone hours sentence (never 'and is typical hours'),
    # and follow-up source_info with empty maps_sources uses conditional link wording.
    det_down_res = ns_down["assist_rewards"](
        query_type="merchant_details", merchant_name="UNITOM", day_preference="today"
    )
    det_down_txt = _assert_rewards_envelope(det_down_res, st_down, ui_view_state_schema)
    assert "Typical hours " in det_down_txt
    assert "and is typical hours" not in det_down_txt.lower()
    assert "on today" not in det_down_txt.lower()
    src_down_res = ns_down["assist_rewards"](query_type="source_info")
    src_down_txt = _assert_rewards_envelope(src_down_res, st_down, ui_view_state_schema)
    assert "when live data is available, source links appear in the Rewards panel" in src_down_txt

    # F7: Sparse catalogue with 2 morning venues + lunch + afternoon sorts morning venues BEFORE afternoon!
    two_morning_catalog = {
        "catalog_mode": "partner_pilot",
        "cities": {
            "york": {
                "display_name": "York",
                "area_label": "Shambles, York",
                "center_lat": 53.9591,
                "center_lng": -1.0815,
                "default_for_personas": ["chloe", "david", "tom", "sarah"],
            }
        },
        "merchants": [
            {
                "id": "york-cafe-one",
                "name": "Shambles Coffee",
                "city": "york",
                "neighbourhood": "Shambles",
                "address": "4 Shambles, York",
                "postcode": "YO1 7LZ",
                "lat": 53.9593,
                "lng": -1.0802,
                "category": "food_and_drink",
                "offer_title": "coffee",
                "discount_pct": 10,
                "typical_spend_pence": 1000,
                "fallback_hours_by_day": {"weekday": "08:00-16:00", "saturday": "09:00-16:00", "sunday": "09:00-15:00"},
                "indoor": True,
                "short_blurb": "Morning coffee.",
                "itinerary_slot": "morning",
            },
            {
                "id": "york-bakery-two",
                "name": "Minster Bakes",
                "city": "york",
                "neighbourhood": "Shambles",
                "address": "12 Shambles, York",
                "postcode": "YO1 7LZ",
                "lat": 53.9595,
                "lng": -1.0805,
                "category": "food_and_drink",
                "offer_title": "pastries",
                "discount_pct": 10,
                "typical_spend_pence": 1000,
                "fallback_hours_by_day": {"weekday": "08:00-16:00", "saturday": "09:00-16:00", "sunday": "09:00-15:00"},
                "indoor": True,
                "short_blurb": "Morning bakery.",
                "itinerary_slot": "morning",
            },
            {
                "id": "york-bistro",
                "name": "Ouse Bistro",
                "city": "york",
                "neighbourhood": "Centre",
                "address": "8 Coney Street, York",
                "postcode": "YO1 9NA",
                "lat": 53.9585,
                "lng": -1.0835,
                "category": "food_and_drink",
                "offer_title": "lunch",
                "discount_pct": 10,
                "typical_spend_pence": 2000,
                "fallback_hours_by_day": {"weekday": "12:00-21:00", "saturday": "12:00-21:00", "sunday": "12:00-20:00"},
                "indoor": True,
                "short_blurb": "Lunch kitchen.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "york-cinema",
                "name": "City Screen York",
                "city": "york",
                "neighbourhood": "Centre",
                "address": "13 Coney Street, York",
                "postcode": "YO1 9QL",
                "lat": 53.9581,
                "lng": -1.0842,
                "category": "activities",
                "offer_title": "film tickets",
                "discount_pct": 10,
                "typical_spend_pence": 1500,
                "fallback_hours_by_day": {"weekday": "11:00-22:00", "saturday": "11:00-22:00", "sunday": "11:00-21:00"},
                "indoor": True,
                "short_blurb": "Independent cinema.",
                "itinerary_slot": "afternoon",
            },
        ],
    }
    st_york = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_york = _load_synthetic_rewards_ns(st_york, catalog=two_morning_catalog)
    ns_york["assist_rewards"](query_type="weekend_itinerary", day_preference="saturday")
    assert st_york["ui_view_state"]["rewards_merchant_ids"] == [
        "york-cafe-one",
        "york-bakery-two",
        "york-bistro",
        "york-cinema",
    ]


def test_bidirectional_spoke_pivots_and_wall_clock_weekend_weather(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify wall-clock weekend weather anchoring and clean bidirectional spoke pivots."""
    weather_dates: list[dict[str, Any]] = []
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    def _cap_weather(op: str, inp: dict[str, Any]) -> Any:
        if op == "lookup_weather":
            weather_dates.append(inp["date"])
        return base_fake(op, inp)

    state = make_seeded_state(
        "chloe", struct_fixtures, demo_date="2026-11-24", current_date="2026-12-21"
    )
    r_ns = load_controller_namespace("route_banking_intent", state)
    e_ns = load_controller_namespace("assist_everyday_banking", state)
    s_ns = load_controller_namespace("assist_savings", state)
    m_ns = load_controller_namespace("assist_mortgages", state)
    rew_ns = _load_synthetic_rewards_ns(state, maps_handler=_cap_weather)

    rew_ns["assist_rewards"](query_type="weekend_itinerary", day_preference="weekend")
    assert weather_dates == [{"year": 2026, "month": 12, "day": 26}]

    r_ns["route_banking_intent"](intent="REWARDS", topic_hint="nearby offers")
    assert state["target_agent"] == "rewards_agent"
    state["target_agent"] = ""

    # Everyday -> Rewards clears pending anomaly/redirect and NEVER leaks freed_monthly_pence.
    e_ns["assist_everyday_banking"](
        query_type="cancel_subscription", vendor_name="Netflix", anomaly_confirmed="yes"
    )
    e_ns["assist_everyday_banking"](switch_intent="REWARDS")
    assert state["target_agent"] == "rewards_agent"
    assert state["handoff_context"] == {}
    assert state["everyday_state"]["pending_redirect_offer"] is False
    state["target_agent"] = ""

    # Savings -> Rewards clears stale handoff_context; Mortgages -> Rewards clears mortgage_state.
    state["handoff_context"] = {"freed_monthly_pence": 4500, "vendor": "Netflix"}
    s_ns["assist_savings"](switch_intent="REWARDS")
    assert state["target_agent"] == "rewards_agent"
    assert state["handoff_context"] == {}
    state["target_agent"] = ""

    state["mortgage_state"] = {"pending_savings_pivot": True}
    m_ns["assist_mortgages"](switch_intent="REWARDS")
    assert state["target_agent"] == "rewards_agent"
    assert state["mortgage_state"] == {}
    state["target_agent"] = ""

    for sw, expected_agent in (
        ("EVERYDAY_BANKING", "everyday_banking_agent"),
        ("SAVINGS", "savings_agent"),
        ("MORTGAGES", "mortgage_agent"),
    ):
        state["pass_count"] = "2"
        rew_ns["assist_rewards"](switch_intent=sw)
        assert state["target_agent"] == expected_agent
        state["target_agent"] = ""

    state["pass_count"] = "5"
    blocked = rew_ns["assist_rewards"](switch_intent="SAVINGS")
    assert state["target_agent"] == ""
    assert "Sure, tell me what you would like to check" in blocked["agent_action"]

    fw = rew_ns["assist_rewards"](switch_intent="FAREWELL")
    _assert_rewards_envelope(fw, state, ui_view_state_schema)
    assert state["call_complete"] == "true"
    assert state["rewards_state"] == {}
