"""Unit tests for assist_rewards: active-bundle contracts + isolated synthetic edge-case suite."""

from __future__ import annotations

import json
import re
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
            "category": "coffee_and_bakery",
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
            "category": "dining",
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
            "category": "coffee_and_bakery",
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
            "category": "coffee_and_bakery",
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
            "category": "dining",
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


_TEST_ONLY_UK_ANCHORS: tuple[dict[str, Any], ...] = (
    {
        "keys": ("m3 3je", "spinningfields", "spinningfields, manchester"),
        "title": "Spinningfields, Manchester M3 3JE",
        "lat": 53.4801,
        "lng": -2.2512,
        "place_id": "ChIJSynAnchorM33JE",
    },
    {
        "keys": ("northern quarter", "m1 1by", "m4 1dn"),
        "title": "Northern Quarter, Manchester",
        "lat": 53.4824,
        "lng": -2.2356,
        "place_id": "ChIJSynAnchorNQ",
    },
    {
        "keys": ("shoreditch", "e2 6dg"),
        "title": "Shoreditch, London E2 6DG",
        "lat": 51.5245,
        "lng": -0.0725,
        "place_id": "ChIJSynAnchorE2",
    },
    {
        "keys": ("harbourside", "bs1 5uh"),
        "title": "Harbourside, Bristol BS1 5UH",
        "lat": 51.4513,
        "lng": -2.5988,
        "place_id": "ChIJSynAnchorBS1",
    },
    {
        "keys": ("edinburgh", "old town, edinburgh"),
        "title": "Old Town, Edinburgh EH1 1RE",
        "lat": 55.9502,
        "lng": -3.1883,
        "place_id": "ChIJSynAnchorEH1",
    },
    {
        "keys": ("cardiff",),
        "title": "Cardiff City Centre CF10 1DD",
        "lat": 51.4816,
        "lng": -3.1791,
        "place_id": "ChIJSynAnchorCF10",
    },
)


def _newtown_ambiguous_fixture() -> dict[str, Any]:
    """Test-only ambiguous UK place fixture (>50 km apart) for clarifying-question tests."""
    return {
        "places": [
            {
                "place": "places/ChIJSynAmbig1",
                "id": "ChIJSynAmbig1",
                "location": {"latitude": 52.5132, "longitude": -3.3141},
                "googleMapsLinks": {
                    "placeUrl": "https://www.google.com/maps/place/?q=place_id:ChIJSynAmbig1",
                },
                "attribution": {
                    "title": "Newtown, Powys, UK - Google Maps",
                    "url": "https://maps.google.com/?cid=900001",
                },
            },
            {
                "place": "places/ChIJSynAmbig2",
                "id": "ChIJSynAmbig2",
                "location": {"latitude": 51.3736, "longitude": -1.3292},
                "googleMapsLinks": {
                    "placeUrl": "https://www.google.com/maps/place/?q=place_id:ChIJSynAmbig2",
                },
                "attribution": {
                    "title": "Newtown, Hampshire, UK - Google Maps",
                    "url": "https://maps.google.com/?cid=900002",
                },
            },
        ],
        "summary": "Newtown, Powys, UK [0] and Newtown, Hampshire, UK [1].",
    }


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
    ns["_SYNTHETIC_UK_ANCHORS"] = tuple(ns["_SYNTHETIC_UK_ANCHORS"]) + _TEST_ONLY_UK_ANCHORS
    fake_fn = ns["fake_tool_call"]

    def _call(op_name: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        if op_name == "search_places":
            q = str(inp.get("textQuery") or "").lower()
            if "newtown" in q and "powys" not in q and "berkshire" not in q:
                return {"text_output": [_newtown_ambiguous_fixture()]}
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
            categories="all",
            location_override=override or meta["display_name"],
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
            categories="all",
            location_override=override or meta["display_name"],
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
    geo_ns["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="M3 3JE",
        day_preference="saturday",
    )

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
        categories="all",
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
    assert any(s["title"].startswith("Walk to ") and s["title"].endswith(" - Google Maps") for s in route_sources)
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
        query_type="nearby_offers", categories="all", day_preference="saturday"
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

    # 7. F2: Matched-but-uncertain or conflicting [Exception]s MUST NOT fall through to regular hours; split shifts parse cleanly.
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 9AM-6PM [Exception] 2026-12-26: Hours might differ) is a shop.",
        0,
        saturday,
        "10:00-18:00",
    ) == ("10:00-18:00", "unverified")
    assert extract(
        "**Bramble Printworks** [0] (5 Mill Yard, Testbury TB1 3CD · Sat: 12PM-3PM, 5PM-10:30PM) is a restaurant.",
        0,
        saturday,
        "12:00-22:30",
    ) == ("12:00-15:00, 17:00-22:30", "verified")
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
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        day_preference="saturday",
    )
    snow_txt = _assert_rewards_envelope(snow_res, snow_state, ui_view_state_schema)
    assert "with a high around 1 degree Celsius, with an 80% chance of snow" in snow_txt
    assert "wintry weather" in snow_txt
    assert "rain chance" not in snow_txt.lower()
    assert "showers" not in snow_txt.lower()
    assert "umbrella" not in snow_txt.lower()
    assert snow_state["ui_view_state"]["rewards_weather"]["precip_type"] == "snow"
    assert snow_state["ui_view_state"]["rewards_weather"]["is_daily_high"] is True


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
        "https://maps.app.goo.gl/",
        "https://maps.app.goo.gl/?q=1234567890",
        "https://www.google.com/maps/%5cevil",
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
    out = ns2["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="Manchester",
        day_preference="saturday",
    )
    _assert_rewards_envelope(out, state, ui_view_state_schema)
    assert len(state["ui_view_state"]["rewards_merchant_ids"]) >= 3


def test_exceptional_live_sunday_opening_closure_attribution_and_removed_first_stop(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F5 & F7: fallback-closed Sunday florist checked live; closure keeps source; removed stop 1 bridges via Hop 2b."""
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
        query_type="nearby_offers",
        categories="florists",
        location_override="Manchester",
        day_preference="sunday",
    )
    fl_txt = _assert_rewards_envelope(fl_open, st_sun, ui_view_state_schema)
    assert "Frog Flowers" in fl_txt and "10am to 3pm" in fl_txt
    assert "manchester-frog-flowers" in st_sun["ui_view_state"]["rewards_merchant_ids"]

    # 2. Live-confirmed Sunday closure on florist keeps place attribution & disclosure on empty result!
    st_closed = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_closed = _load_synthetic_rewards_ns(st_closed)
    fl_closed = ns_closed["assist_rewards"](
        query_type="nearby_offers",
        categories="florists",
        location_override="Manchester",
        day_preference="sunday",
    )
    closed_txt = _assert_rewards_envelope(fl_closed, st_closed, ui_view_state_schema)
    assert "closed on Sunday" in closed_txt
    assert "Google Maps data" in closed_txt
    assert st_closed["ui_view_state"]["maps_sources"]

    # 3. Itinerary where Stop 1 (Chapter One Books) is live-closed skips it, keeps its place source,
    #    drops removed Stop 1's arrival route (cid=999001), and bridges via Hop 2b to the new Stop 1!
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
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        day_preference="saturday",
    )
    itin_txt = _assert_rewards_envelope(itin, st_skip, ui_view_state_schema)
    assert "skipped Chapter One Books" in itin_txt
    assert "manchester-chapter-one-books" not in st_skip["ui_view_state"]["rewards_merchant_ids"]
    source_uris = {s["uri"] for s in st_skip["ui_view_state"]["maps_sources"]}
    assert "https://maps.google.com/?cid=999001" not in source_uris
    assert st_skip["ui_view_state"]["rewards_arrival_leg"]["to_id"] == "manchester-unitom"
    assert st_skip["ui_view_state"]["rewards_arrival_leg"]["distance_status"] == "live"
    assert st_skip["ui_view_state"]["rewards_arrival_leg"].get("encoded_polyline")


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
    assert "don't have a participating Cloudbank local offer listed" in unk_txt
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
        query_type="nearby_offers",
        categories="all",
        location_override="M3 3JE",
        day_preference="saturday",
    )
    m3_ids = list(state["ui_view_state"]["rewards_merchant_ids"])
    m3_dist = state["ui_view_state"]["rewards_items"]["manchester-evelyns-cafe-bar"]["distance_meters"]

    ns["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="M1 1AE",
        day_preference="saturday",
    )
    m1_ids = list(state["ui_view_state"]["rewards_merchant_ids"])
    m1_dist = state["ui_view_state"]["rewards_items"]["manchester-evelyns-cafe-bar"]["distance_meters"]
    assert m3_dist > m1_dist
    assert m3_ids != m1_ids

    # Reset override via browser GPS (integral Struct float grant_id=1.0), then simultaneous new grant + spoken override ("Leeds") + replay same grant_id!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "grant_id": 1.0,
    }
    ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_location_source"] == "browser"
    assert state["ui_view_state"]["rewards_location_grant_id"] == 1
    assert state["ui_view_state"]["rewards_city"] == "London"

    # New monotonic grant_id arrives WITH simultaneous spoken "Leeds": grant_id=2 consumed FIRST, so Leeds wins & persists!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "grant_id": 2,
    }
    ns["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="Leeds",
        day_preference="saturday",
    )
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"
    assert "rewards_location_grant_id" not in state["ui_view_state"]
    assert state["rewards_state"]["last_browser_grant_id"] == 2

    # Replaying the same grant_id OR an older grant_id does NOT wipe Leeds or regress last_browser_grant_id!
    ns["assist_rewards"](query_type="weekend_itinerary", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"

    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "grant_id": 1,
    }
    ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"
    assert state["rewards_state"]["last_browser_grant_id"] == 2

    # Revoking browser GPS preserves spoken Leeds and keeps last_browser_grant_id=2 intact
    state["customer_location"] = {}
    ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "Leeds"
    assert state["ui_view_state"]["rewards_location_source"] == "spoken"
    assert state["rewards_state"]["last_browser_grant_id"] == 2

    # Clear override via fresh grant_id=3, then verify stale older grant_id=2 with no saved override
    # is ignored in Step 4 and falls back to persona Manchester instead of using older coordinates!
    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "grant_id": 3,
    }
    ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "London"
    assert state["ui_view_state"]["rewards_location_grant_id"] == 3

    state["customer_location"] = {
        "lat": 51.5128,
        "lng": -0.1322,
        "source": "browser",
        "grant_id": 2,
    }
    ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
    assert state["ui_view_state"]["rewards_city"] == "Manchester"
    assert state["ui_view_state"]["rewards_location_source"] == "persona"
    assert "rewards_location_grant_id" not in state["ui_view_state"]
    assert state["rewards_state"]["last_browser_grant_id"] == 3

    # Non-integral or boolean grant_id fails closed to persona instead of emitting schema-invalid browser ui_state
    for bad_grant_id in (True, 2.5, 0):
        state["customer_location"] = {
            "lat": 51.5128,
            "lng": -0.1322,
            "source": "browser",
            "grant_id": bad_grant_id,
        }
        ns["assist_rewards"](query_type="nearby_offers", categories="all", day_preference="saturday")
        assert state["ui_view_state"]["rewards_location_source"] == "persona"
        assert "rewards_location_grant_id" not in state["ui_view_state"]

    state["customer_location"] = {}
    revoked_out = ns["assist_rewards"](query_type="nearby_offers", day_preference="saturday")
    assert state["ui_view_state"]["rewards_location_source"] == "persona"
    assert state["ui_view_state"]["rewards_city"] == "Manchester"
    assert "Are you around Northern Quarter, Manchester today" in revoked_out["agent_action"]

    # Ambiguous UK place ("Newtown") asks clarifying question; out-of-area UK ("Edinburgh" & "Belfast, Northern Ireland")
    # reports honestly without rejecting Northern Ireland as non-UK!
    ambig = ns["assist_rewards"](query_type="nearby_offers", location_override="Newtown")
    assert "more than one place" in ambig["agent_action"]

    edinburgh = ns["assist_rewards"](query_type="nearby_offers", location_override="Edinburgh")
    ed_txt = _assert_rewards_envelope(edinburgh, state, ui_view_state_schema)
    assert "aren't any participating Cloudbank local partner offers near Edinburgh" in ed_txt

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
    assert "aren't any participating Cloudbank local partner offers near Belfast" in ni_txt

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
            query_type="weekend_itinerary",
            categories="all",
            location_override="Manchester",
            day_preference="today",
        )
    txt = _assert_rewards_envelope(res, state, ui_view_state_schema)
    assert weather_dates == [{"year": 2026, "month": 12, "day": 21}]
    assert "Manchester walk for today:" in txt
    assert "your today" not in txt.lower()
    assert (
        "Some live Google Maps details couldn't be loaded" in txt
        or "Part of the street walking path couldn't be loaded" in txt
    )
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
        out = ns_ext["assist_rewards"](
            query_type="nearby_offers",
            categories="all",
            location_override="Manchester",
            day_preference="saturday",
        )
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
            query_type="nearby_offers",
            categories="all",
            location_override="Manchester",
            day_preference="saturday",
        )
    down_txt = _assert_rewards_envelope(down_res, st_down, ui_view_state_schema)
    assert "unavailable right now" in down_txt
    assert "approximate distances and typical hours" in down_txt
    assert "Near Northern Quarter, Manchester for Saturday:" in down_txt
    assert "typical hours" in down_txt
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
                "category": "coffee_and_bakery",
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
                "category": "coffee_and_bakery",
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
                "category": "dining",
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
    ns_york["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="York",
        day_preference="saturday",
    )
    assert st_york["ui_view_state"]["rewards_merchant_ids"] == [
        "york-bakery-two",
        "york-cinema",
        "york-bistro",
    ]
    assert [
        st_york["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_york["ui_view_state"]["rewards_merchant_ids"]
    ] == ["morning", "late_morning", "lunch"]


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

    rew_ns["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        day_preference="weekend",
    )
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
    assert state["everyday_state"]["pending_redirect_offer"] == {}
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
        state["rewards_state"]["stage"] = "awaiting_categories"
        state["rewards_state"]["pending_intent"] = "nearby_offers"
        state["pass_count"] = "2"
        rew_ns["assist_rewards"](switch_intent=sw)
        assert state["target_agent"] == expected_agent
        assert state["rewards_state"]["stage"] == ""
        assert state["rewards_state"]["pending_intent"] == ""
        state["target_agent"] = ""

    state["pass_count"] = "5"
    blocked = rew_ns["assist_rewards"](switch_intent="SAVINGS")
    assert state["target_agent"] == ""
    assert "Sure, tell me what you'd like to check" in blocked["agent_action"]

    fw = rew_ns["assist_rewards"](switch_intent="FAREWELL")
    _assert_rewards_envelope(fw, state, ui_view_state_schema)
    assert state["call_complete"] == "true"
    assert state["rewards_state"] == {}


# ---------------------------------------------------------------------------
# 7. Conversational-first v2: 4-stage journey, 3dp privacy, Hop 2b bridging,
#    natural 12-hour spoken hours, and separated cashback/discount summaries
# ---------------------------------------------------------------------------


def test_conversational_four_stage_journey_state_carryover_and_day_inheritance(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify full 4-turn no-browser journey: location -> categories -> overview -> walking itinerary."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")  # Monday
    ns = _load_synthetic_rewards_ns(state)

    # Turn 1: open rewards discovery triggers Stage 1 location confirmation (no browser grant)
    t1 = ns["assist_rewards"](query_type="nearby_offers")
    t1_txt = _assert_rewards_envelope(t1, state, ui_view_state_schema)
    assert "Are you around Northern Quarter, Manchester today" in t1_txt
    assert state["rewards_state"]["stage"] == "awaiting_location"
    assert state["rewards_state"].get("confirmed_origin_key", "") == ""
    assert state["ui_view_state"]["rewards_origin_coords"] == {"lat": 53.482, "lng": -2.236}

    # Turn 2: bare 'yes' confirms Stage 1, persists confirmed_origin_key IMMEDIATELY, prompts Stage 2 categories
    t2 = ns["assist_rewards"](location_confirmed="yes")
    t2_txt = _assert_rewards_envelope(t2, state, ui_view_state_schema)
    assert "Great, I've set your area to Northern Quarter, Manchester." in t2_txt
    assert "Cafes & Bakeries" in t2_txt and "Independent Shops" in t2_txt
    assert state["rewards_state"]["stage"] == "awaiting_categories"
    assert state["rewards_state"]["confirmed_origin_key"].startswith("persona|Northern Quarter, Manchester|")

    # Turn 3: category selection does NOT loop back to Stage 1; updates UI & gives dual Stage 4 offer
    t3 = ns["assist_rewards"](categories="shops,coffee_and_bakery")
    t3_txt = _assert_rewards_envelope(t3, state, ui_view_state_schema)
    assert state["rewards_state"]["stage"] == "offers_shown"
    assert state["ui_view_state"]["rewards_categories"] == ["coffee_and_bakery", "shops"]
    assert "Would you like details on any of these, or a walking itinerary?" in t3_txt
    assert "10am to 6pm" in t3_txt and "10:00" not in t3_txt
    overview_ids = list(state["rewards_state"]["last_overview_ids"])
    assert set(overview_ids) == {"manchester-chapter-one-books", "manchester-unitom"}

    # Turn 4: converting overview to walking itinerary inherits shown IDs AND weekday 'today' (never flips to Saturday)
    t4 = ns["assist_rewards"](query_type="weekend_itinerary")
    t4_txt = _assert_rewards_envelope(t4, state, ui_view_state_schema)
    assert state["rewards_state"]["stage"] == "itinerary_shown"
    assert "Manchester walk for today:" in t4_txt
    assert "Today's weather is " in t4_txt
    assert "separate from getting to the first stop)." in t4_txt
    itin_ids = state["ui_view_state"]["rewards_merchant_ids"]
    assert itin_ids == ["manchester-chapter-one-books", "manchester-unitom"]
    assert state["ui_view_state"]["rewards_arrival_leg"]["to_id"] == itin_ids[0]
    assert state["ui_view_state"]["rewards_arrival_leg"].get("encoded_polyline")
    assert len(state["ui_view_state"]["rewards_itinerary_legs"]) == 1
    assert all(leg.get("encoded_polyline") for leg in state["ui_view_state"]["rewards_itinerary_legs"])

    # Also verify full 4-stop carryover across 'all' categories (1 arrival + 3 inter-stop walking polylines)
    st4 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns4 = _load_synthetic_rewards_ns(st4)
    ns4["assist_rewards"](query_type="nearby_offers")
    ns4["assist_rewards"](location_confirmed="yes")
    ns4["assist_rewards"](categories="all")
    ov4 = list(st4["rewards_state"]["last_overview_ids"])
    assert len(ov4) == 5
    ns4["assist_rewards"](query_type="weekend_itinerary")
    it4_ids = st4["ui_view_state"]["rewards_merchant_ids"]
    assert len(it4_ids) == 4 and set(it4_ids).issubset(set(ov4))
    assert st4["ui_view_state"]["rewards_arrival_leg"]["to_id"] == it4_ids[0]
    assert st4["ui_view_state"]["rewards_arrival_leg"].get("encoded_polyline")
    assert len(st4["ui_view_state"]["rewards_itinerary_legs"]) == 3
    assert all(leg.get("encoded_polyline") for leg in st4["ui_view_state"]["rewards_itinerary_legs"])

    # Stage 1 'no' asks for a UK area, while stray yes/no outside awaiting_location hits unclear ladder
    st_no = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_no = _load_synthetic_rewards_ns(st_no)
    ns_no["assist_rewards"](query_type="nearby_offers")
    declined = ns_no["assist_rewards"](location_confirmed="no")
    assert "Which UK city, neighbourhood, or postcode are you near?" in declined["agent_action"]
    assert st_no["rewards_state"]["stage"] == "awaiting_location"

    st_stray = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_stray = _load_synthetic_rewards_ns(st_stray)
    s1 = ns_stray["assist_rewards"](location_confirmed="yes")
    assert st_stray["unclear_count"] == "1"
    assert "didn't quite catch that" in s1["agent_action"]
    s2 = ns_stray["assist_rewards"](location_confirmed="no")
    assert st_stray["unclear_count"] == "0"
    assert st_stray["ui_view_state"]["page"] == "home"
    assert "home" in s2["agent_action"].lower()


def test_browser_location_stage2_gate_3dp_quantization_and_revocation_reset(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify browser GPS answers location only (never categories), quantizes to 3dp before routing, and resets cleanly on revoke."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    state["customer_location"] = {
        "lat": 53.482491,
        "lng": -2.235678,
        "source": "browser",
        "grant_id": 4,
    }
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)
    recorded_routes: list[dict[str, Any]] = []

    def _recording_maps(op: str, inp: dict[str, Any]) -> Any:
        if op == "compute_routes":
            recorded_routes.append(inp)
        return base_fake(op, inp)

    ns = _load_synthetic_rewards_ns(state, maps_handler=_recording_maps)

    # Turn 1 with browser grant passes Stage 1 ONLY -> prompts Stage 2 categories, never emits rewards_origin_coords
    t1 = ns["assist_rewards"](query_type="nearby_offers")
    t1_txt = _assert_rewards_envelope(t1, state, ui_view_state_schema)
    assert "Which categories are you interested in?" in t1_txt
    assert state["rewards_state"]["stage"] == "awaiting_categories"
    assert state["ui_view_state"]["rewards_location_source"] == "browser"
    assert state["ui_view_state"]["rewards_location_grant_id"] == 4
    assert "rewards_origin_coords" not in state["ui_view_state"]

    # Turn 2 selects categories -> routes and verbatim Google Maps URLs contain ONLY 3dp (53.482, -2.236), NEVER raw 6dp!
    t2 = ns["assist_rewards"](categories="all")
    _assert_rewards_envelope(t2, state, ui_view_state_schema)
    assert recorded_routes
    for req in recorded_routes:
        orig_ll = req["origin"]["latLng"]
        assert orig_ll["latitude"] == 53.482
        assert orig_ll["longitude"] == -2.236
    for src in state["ui_view_state"]["maps_sources"]:
        assert "53.482491" not in src["uri"]
        assert "-2.235678" not in src["uri"]
    assert "rewards_origin_coords" not in state["ui_view_state"]

    # Revoking browser GPS clears confirmed_origin_key, selected_categories, and last_overview_ids!
    state["customer_location"] = {}
    t3 = ns["assist_rewards"](query_type="nearby_offers")
    t3_txt = _assert_rewards_envelope(t3, state, ui_view_state_schema)
    assert "Are you around Northern Quarter, Manchester today" in t3_txt
    assert state["rewards_state"]["stage"] == "awaiting_location"
    assert state["rewards_state"]["selected_categories"] == []
    assert state["rewards_state"]["last_overview_ids"] == []


def test_itinerary_hop2b_middle_stop_bridging_drive_mode_and_incomplete_route_notice(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify middle-stop Hop 2b bridging, DRIVE arrival + WALK-only polylines, long-polyline RDP, incomplete notice, and 1-stop plan."""
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)
    route_reqs: list[dict[str, Any]] = []

    def _middle_closed_handler(op: str, inp: dict[str, Any]) -> Any:
        if op == "compute_routes":
            route_reqs.append(inp)
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "UNITOM" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = (
                "UNITOM (1a Stevenson Square, M1 1DN) [0]. Saturday: Closed [0]."
            )
        return res

    st = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(st, maps_handler=_middle_closed_handler)
    res = ns["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        travel_mode="driving",
        day_preference="saturday",
    )
    txt = _assert_rewards_envelope(res, st, ui_view_state_schema)
    ui = st["ui_view_state"]
    assert "skipped UNITOM" in txt
    assert ui["rewards_merchant_ids"] == [
        "manchester-chapter-one-books",
        "manchester-evelyns-cafe-bar",
        "manchester-frog-flowers",
    ]
    # Hop 2b bridged Chapter One Books -> Evelyn's Cafe Bar with a live WALK polyline
    legs = ui["rewards_itinerary_legs"]
    assert len(legs) == 2
    assert legs[0]["from_id"] == "manchester-chapter-one-books"
    assert legs[0]["to_id"] == "manchester-evelyns-cafe-bar"
    assert legs[0]["distance_status"] == "live"
    assert legs[0].get("encoded_polyline")
    assert ui["rewards_arrival_leg"].get("encoded_polyline")
    # Driving mode computes DRIVE duration with includePolyline=False while ALL polylines stay WALK!
    drive_reqs = [r for r in route_reqs if r["travelMode"] == "DRIVE"]
    assert len(drive_reqs) == 1 and drive_reqs[0]["includePolyline"] is False
    assert all(r["travelMode"] == "WALK" for r in route_reqs if r["includePolyline"])
    assert "drive from Northern Quarter, Manchester" in txt and "on foot" in txt

    # Valid raw polyline > 1800 chars (<= 20,000 chars) simplifies via RDP down to <= 500 chars BEFORE schema check
    dense_pts = [
        (53.4816 + (53.4831 - 53.4816) * (i / 1100.0), -2.2341 + (-2.2356 + 2.2341) * (i / 1100.0))
        for i in range(1101)
    ]
    long_poly = ns["_encode_polyline_e5"](
        [(round(lat * 1e5), round(lng * 1e5)) for lat, lng in dense_pts]
    )
    assert 1800 < len(long_poly) <= 20000
    parsed_long = ns["_parse_route_result"](
        {
            "routes": [
                {
                    "distanceMeters": 300,
                    "duration": "240s",
                    "encodedPolyline": long_poly,
                    "attribution": {
                        "title": "Google Maps Directions",
                        "url": "https://www.google.com/maps/dir/?api=1&origin=53.482,-2.234&destination=53.483,-2.236",
                    },
                }
            ]
        },
        300,
        "WALK",
        True,
    )
    assert parsed_long["distance_status"] == "live"
    assert 2 <= len(parsed_long["encoded_polyline"]) <= 500

    # Partial polyline outage and irreducible >500-char zigzag both trigger honest incomplete-route notice
    # while preserving live route metrics and Google Maps attribution (strict <= 500-char wire budget).
    zigzag_pts = [
        (
            round(53.4800 + step * 0.00045, 5),
            round(-2.2350 + (0.0012 if step % 2 == 1 else 0.0), 5),
        )
        for step in range(210)
    ]
    zigzag_enc = ns["_encode_polyline_e5"](
        [(round(lat * 1e5), round(lng * 1e5)) for lat, lng in zigzag_pts]
    )
    assert 700 < len(zigzag_enc) <= 1800
    assert ns["_simplify_encoded_polyline"](zigzag_enc, max_chars=500) == ""

    def _irreducible_zigzag_leg(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "compute_routes" and inp.get("includePolyline"):
            if abs(inp["destination"]["latLng"]["latitude"] - 53.4834) < 0.0005:
                res["text_output"][0]["routes"][0]["encodedPolyline"] = zigzag_enc
        return res

    st_inc = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_inc = _load_synthetic_rewards_ns(st_inc, maps_handler=_irreducible_zigzag_leg)
    inc_res = ns_inc["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        day_preference="saturday",
    )
    inc_txt = _assert_rewards_envelope(inc_res, st_inc, ui_view_state_schema)
    assert "Part of the street walking path couldn't be loaded" in inc_txt
    last_leg = st_inc["ui_view_state"]["rewards_itinerary_legs"][-1]
    assert last_leg["distance_status"] == "live"
    assert "encoded_polyline" not in last_leg
    assert any(s["kind"] == "route" for s in st_inc["ui_view_state"]["maps_sources"])

    # Single-stop category itinerary computes walking arrival polyline and offers to add another category
    st_one = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_one = _load_synthetic_rewards_ns(st_one)
    one_res = ns_one["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="saturday",
    )
    one_txt = _assert_rewards_envelope(one_res, st_one, ui_view_state_schema)
    assert "Only 1 matching stop is open in Manchester" in one_txt
    assert "add another category" in one_txt
    assert st_one["ui_view_state"]["rewards_arrival_leg"].get("encoded_polyline")
    assert st_one["ui_view_state"]["rewards_itinerary_legs"] == []


def test_spoken_12h_hours_formatting_and_separated_cashback_vs_discount_summaries(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify natural British 12-hour spoken hours and separated cashback vs discount source summaries."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)
    fmt = ns["_format_spoken_hours"]

    assert fmt("07:00-16:00") == "7am to 4pm"
    assert fmt("10:00-17:30") == "10am to 5:30pm"
    assert fmt("10:00-22:00") == "10am to 10pm"
    assert fmt("12:00-23:00") == "12pm to 11pm"
    assert fmt("00:00-24:00") == "midnight to midnight"
    assert fmt("00:30-12:00") == "12:30am to 12pm"
    assert fmt("12:00-15:00, 17:00-22:30") == "12pm to 3pm and 5pm to 10:30pm"
    assert fmt("Closed") == "closed"

    base_city = {
        "edinburgh": {
            "display_name": "Edinburgh",
            "area_label": "Old Town, Edinburgh",
            "center_lat": 55.9502,
            "center_lng": -3.1883,
            "default_for_personas": ["chloe", "david", "tom", "sarah"],
        }
    }
    base_m = {
        "id": "ed-venue",
        "name": "Old Town Roasters",
        "city": "edinburgh",
        "neighbourhood": "Old Town",
        "address": "10 Victoria Street, Edinburgh",
        "postcode": "EH1 2HG",
        "lat": 55.9486,
        "lng": -3.1932,
        "category": "coffee_and_bakery",
        "offer_title": "coffee and bakes",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {"weekday": "08:00-17:00", "saturday": "09:00-17:00", "sunday": "10:00-16:00"},
        "indoor": True,
        "short_blurb": "Test venue.",
        "itinerary_slot": "morning",
    }

    # Cashback-only pilot never claims '% off'
    cb_cat = {
        "catalog_mode": "partner_pilot",
        "cities": base_city,
        "merchants": [{**base_m, "reward_type": "cashback", "discount_pct": 15}],
    }
    st_cb = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_cb = _load_synthetic_rewards_ns(st_cb, catalog=cb_cat)
    cb_src = _assert_rewards_envelope(ns_cb["assist_rewards"](query_type="source_info"), st_cb, ui_view_state_schema)
    assert "15% cashback offers" in cb_src and "% off" not in cb_src

    # Mixed pilot with 15% discount and 25% cashback must NOT claim 'Up to 25% off'!
    mixed_cat = {
        "catalog_mode": "partner_pilot",
        "cities": base_city,
        "merchants": [
            {**base_m, "id": "ed-v1", "reward_type": "percentage_off", "discount_pct": 15},
            {**base_m, "id": "ed-v2", "reward_type": "cashback", "discount_pct": 25},
        ],
    }
    st_mix = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_mix = _load_synthetic_rewards_ns(st_mix, catalog=mixed_cat)
    mix_src = _assert_rewards_envelope(ns_mix["assist_rewards"](query_type="source_info"), st_mix, ui_view_state_schema)
    assert "up to 15% off, cashback, and local perks" in mix_src
    assert "25% off" not in mix_src

    # Non-percentage-only pilot uses clean perks summary
    perk_cat = {
        "catalog_mode": "partner_pilot",
        "cities": base_city,
        "merchants": [
            {**base_m, "id": "ed-v3", "reward_type": "free_perk", "reward_badge": "Free pastry", "estimated_saving_pence": 400},
        ],
    }
    st_perk = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_perk = _load_synthetic_rewards_ns(st_perk, catalog=perk_cat)
    perk_src = _assert_rewards_envelope(ns_perk["assist_rewards"](query_type="source_info"), st_perk, ui_view_state_schema)
    assert "local partner perks and savings" in perk_src


def test_zero_merchant_default_city_reports_immediately_without_empty_category_prompt(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify valid zero-merchant default city immediately names nearest participating city instead of empty categories."""
    zero_city_catalog = {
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
                "fallback_hours_by_day": {"weekday": "08:00-17:00", "saturday": "09:00-17:00", "sunday": "10:00-16:00"},
                "indoor": True,
                "short_blurb": "Independent Bristol roastery.",
                "itinerary_slot": "morning",
            }
        ],
    }
    st = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(st, catalog=zero_city_catalog)
    out = ns["assist_rewards"](query_type="nearby_offers")
    txt = _assert_rewards_envelope(out, st, ui_view_state_schema)
    assert "aren't any participating Cloudbank local offers listed in Cardiff" in txt
    assert "Bristol" in txt
    assert "Which categories" not in txt
    assert st["rewards_state"]["stage"] == "awaiting_proposed_city"
    assert st["rewards_state"]["pending_proposed_city"] == "bristol"

    # F2 Flow A: replying 'yes' to zero-merchant Cardiff's Bristol suggestion confirms Bristol (never unclear!)
    accepted = ns["assist_rewards"](location_confirmed="yes")
    acc_txt = _assert_rewards_envelope(accepted, st, ui_view_state_schema)
    assert "Clifton Village, Bristol" in acc_txt
    assert "Which categories" in acc_txt
    assert st["rewards_state"]["stage"] == "awaiting_categories"
    assert "Bristol" in st["rewards_state"]["confirmed_origin_key"]


def test_proposed_city_out_of_area_recoverable_slots_and_persisted_invalidation(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F2 proposed-city yes/no, F3 failed-geocode & all-closed recovery, and F4 persisted invalidation."""
    # F2 Flow B: Manchester Stage-1 prompt -> out-of-area Cardiff -> Bristol suggested -> 'yes' confirms BRISTOL (never Manchester!)
    st_f2 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f2 = _load_synthetic_rewards_ns(st_f2)
    ns_f2["assist_rewards"](query_type="nearby_offers")
    assert st_f2["rewards_state"]["stage"] == "awaiting_location"
    out_cardiff = ns_f2["assist_rewards"](location_override="Cardiff")
    assert "Bristol" in _assert_rewards_envelope(out_cardiff, st_f2, ui_view_state_schema)
    assert st_f2["rewards_state"]["stage"] == "awaiting_proposed_city"
    assert st_f2["rewards_state"]["pending_proposed_city"] == "bristol"
    yes_bristol = ns_f2["assist_rewards"](location_confirmed="yes")
    yes_txt = _assert_rewards_envelope(yes_bristol, st_f2, ui_view_state_schema)
    assert "Clifton & Harbourside, Bristol" in yes_txt
    assert "Manchester" not in yes_txt
    assert st_f2["ui_view_state"]["rewards_city"] == "Bristol"

    # F2 Flow C: already-confirmed Bristol -> out-of-area Edinburgh -> 'no' preserves Bristol confirmation cleanly
    prev_confirmed_key = st_f2["rewards_state"]["confirmed_origin_key"]
    ns_f2["assist_rewards"](location_override="Edinburgh")
    assert st_f2["rewards_state"]["stage"] == "awaiting_proposed_city"
    declined_ed = ns_f2["assist_rewards"](location_confirmed="no")
    assert "Which UK city, neighbourhood, or postcode" in declined_ed["agent_action"]
    assert st_f2["rewards_state"]["confirmed_origin_key"] == prev_confirmed_key
    assert st_f2["rewards_state"]["pending_proposed_city"] == ""

    # F3 Flow A: fully specified Saturday cafes itinerary + failed geocode -> corrected postcode ONLY executes Saturday cafes itinerary!
    st_f3a = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f3a = _load_synthetic_rewards_ns(st_f3a)
    fail_geo = ns_f3a["assist_rewards"](
        query_type="weekend_itinerary",
        categories="coffee_and_bakery",
        location_override="Newtown",
        day_preference="saturday",
    )
    assert "more than one place" in fail_geo["agent_action"]
    assert st_f3a["rewards_state"]["pending_intent"] == "weekend_itinerary"
    assert st_f3a["rewards_state"]["pending_day"] == "saturday"
    assert st_f3a["rewards_state"]["pending_categories"] == ["coffee_and_bakery"]

    fixed_geo = ns_f3a["assist_rewards"](location_override="BS8 4AA")
    fixed_txt = _assert_rewards_envelope(fixed_geo, st_f3a, ui_view_state_schema)
    assert "Bristol walk for Saturday:" in fixed_txt
    assert "Primrose Cafe" in fixed_txt
    assert st_f3a["ui_view_state"]["rewards_view"] == "itinerary"
    assert st_f3a["ui_view_state"]["rewards_categories"] == ["coffee_and_bakery"]

    # F3 Flow B & C: all-closed Sunday itinerary suggests Saturday -> replying day_preference="saturday" ONLY runs ITINERARY (not nearby);
    # and all-closed Saturday itinerary suggests Sunday/weekday (never Saturday again!)
    st_f3b = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f3b = _load_synthetic_rewards_ns(st_f3b)
    sun_closed = ns_f3b["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="sunday",
    )
    sun_txt = _assert_rewards_envelope(sun_closed, st_f3b, ui_view_state_schema)
    assert "closed on Sunday" in sun_txt and "check Saturday instead" in sun_txt
    assert st_f3b["rewards_state"]["pending_intent"] == "weekend_itinerary"

    sat_followup = ns_f3b["assist_rewards"](day_preference="saturday")
    sat_txt = _assert_rewards_envelope(sat_followup, st_f3b, ui_view_state_schema)
    assert "Manchester walk for Saturday:" in sat_txt
    assert st_f3b["ui_view_state"]["rewards_view"] == "itinerary"

    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)

    def _sat_florist_closed(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Frog Flowers" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = (
                "Frog Flowers (51 Turner Street, M4 1DN) [0]. Saturday: Closed [0]."
            )
        return res

    st_f3c = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f3c = _load_synthetic_rewards_ns(st_f3c, maps_handler=_sat_florist_closed)
    sat_closed = ns_f3c["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="saturday",
    )
    sat_closed_txt = _assert_rewards_envelope(sat_closed, st_f3c, ui_view_state_schema)
    assert "closed on Saturday" in sat_closed_txt
    assert "today or Sunday instead" in sat_closed_txt
    assert "weekday" not in sat_closed_txt.lower()
    assert "check Saturday instead" not in sat_closed_txt

    # F12 weekend check: on Saturday 2026-12-26 itself, suggest Sunday (not today or weekday)
    st_f12_wknd = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-26")
    ns_f12_wknd = _load_synthetic_rewards_ns(st_f12_wknd, maps_handler=_sat_florist_closed)
    wknd_closed = ns_f12_wknd["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="saturday",
    )
    wknd_txt = _assert_rewards_envelope(wknd_closed, st_f12_wknd, ui_view_state_schema)
    assert "check Sunday instead" in wknd_txt
    assert "weekday" not in wknd_txt.lower()

    # F4 Flow A: weekday overview -> explicit Saturday itinerary persists last_overview_ids=[] so repeat Saturday never reuses stale weekday IDs
    st_f4a = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")  # Monday
    ns_f4a = _load_synthetic_rewards_ns(st_f4a)
    ns_f4a["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="Manchester",
    )
    assert st_f4a["rewards_state"]["last_overview_ids"]
    ns_f4a["assist_rewards"](
        query_type="weekend_itinerary",
        day_preference="saturday",
    )
    assert st_f4a["rewards_state"]["last_overview_ids"] == []
    assert st_f4a["rewards_state"]["confirmed_day_key"] == "saturday"
    ns_f4a["assist_rewards"](
        query_type="weekend_itinerary",
        day_preference="saturday",
    )
    assert st_f4a["rewards_state"]["last_overview_ids"] == []

    # F4 Flow B: same-city origin change via merchant_details invalidates persisted last_overview_ids!
    st_f4b = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f4b = _load_synthetic_rewards_ns(st_f4b)
    ns_f4b["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="Manchester",
    )
    assert st_f4b["rewards_state"]["last_overview_ids"]
    ns_f4b["assist_rewards"](
        query_type="merchant_details",
        merchant_name="UNITOM",
        location_override="M3 3JE",
    )
    assert st_f4b["rewards_state"]["last_overview_ids"] == []


def test_itinerary_followup_extend_retry_and_mixed_location_decline(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F10 single-stop extend + incomplete retry context binding, explicit replacement, and F11 mixed 'no, just shops' declines."""
    # F10 Flow A: 1-stop Sunday driving florists itinerary -> next turn categories='shops' ONLY extends to shops+florists, keeps Sunday + driving + itinerary!
    st_ext = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")  # Monday
    base_fake = _load_fake_maps_with_catalog(SYNTHETIC_SEED_CATALOG)
    ext_catalog = json.loads(json.dumps(SYNTHETIC_SEED_CATALOG))
    for m in ext_catalog["merchants"]:
        if m["id"] == "manchester-frog-flowers":
            m["fallback_hours_by_day"]["sunday"] = "10:00-16:00"
    ns_ext = _load_synthetic_rewards_ns(st_ext, catalog=ext_catalog)
    one_res = ns_ext["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        travel_mode="driving",
        day_preference="sunday",
    )
    one_txt = _assert_rewards_envelope(one_res, st_ext, ui_view_state_schema)
    assert "Only 1 matching stop is open in Manchester for Sunday" in one_txt
    assert st_ext["rewards_state"]["pending_itinerary_extend"] is True

    # Next turn passes explicit add_itinerary_stop + categories='shops' -> extends itinerary with BOTH florists AND shops on Sunday in driving arrival mode!
    ext_res = ns_ext["assist_rewards"](query_type="add_itinerary_stop", categories="shops")
    ext_txt = _assert_rewards_envelope(ext_res, st_ext, ui_view_state_schema)
    assert "Manchester walk for Sunday:" in ext_txt
    assert "drive from Northern Quarter, Manchester" in ext_txt
    assert st_ext["ui_view_state"]["rewards_view"] == "itinerary"
    assert set(st_ext["ui_view_state"]["rewards_categories"]) == {"shops", "florists"}
    assert "manchester-frog-flowers" in st_ext["ui_view_state"]["rewards_merchant_ids"]
    assert "manchester-unitom" in st_ext["ui_view_state"]["rewards_merchant_ids"]
    assert st_ext["rewards_state"]["pending_itinerary_extend"] is False

    # F10 Flow B: Explicit new request after 1-stop ('nearby_offers' OR explicit replacement itinerary) does NOT merge old category!
    st_rep = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_rep = _load_synthetic_rewards_ns(st_rep, catalog=ext_catalog)
    ns_rep["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="sunday",
    )
    assert st_rep["rewards_state"]["pending_itinerary_extend"] is True
    rep_nearby = ns_rep["assist_rewards"](query_type="nearby_offers", categories="shops")
    _assert_rewards_envelope(rep_nearby, st_rep, ui_view_state_schema)
    assert st_rep["ui_view_state"]["rewards_view"] == "nearby"
    assert st_rep["ui_view_state"]["rewards_categories"] == ["shops"]

    # Explicit replacement weekend_itinerary with categories='activities' replaces florists cleanly
    ns_rep["assist_rewards"](
        query_type="weekend_itinerary",
        categories="florists",
        location_override="Manchester",
        day_preference="sunday",
    )
    assert st_rep["rewards_state"]["pending_itinerary_extend"] is True
    rep_itin = ns_rep["assist_rewards"](
        query_type="weekend_itinerary",
        categories="activities",
        day_preference="saturday",
    )
    rep_itin_txt = _assert_rewards_envelope(rep_itin, st_rep, ui_view_state_schema)
    assert "Manchester walk for Saturday:" in rep_itin_txt
    assert st_rep["ui_view_state"]["rewards_categories"] == ["activities"]

    # F10 Flow C: Incomplete weekday driving itinerary -> next turn query_type='weekend_itinerary' ONLY retries TODAY + DRIVING (not Saturday/walking)!
    fail_once = {"drop": True}

    def _drop_first_time(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if fail_once["drop"] and op == "compute_routes" and inp.get("includePolyline"):
            res["text_output"][0]["routes"][0]["encodedPolyline"] = ""
        return res

    st_retry = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")  # Monday
    ns_retry = _load_synthetic_rewards_ns(st_retry, maps_handler=_drop_first_time)
    first_try = ns_retry["assist_rewards"](
        query_type="weekend_itinerary",
        categories="shops,coffee_and_bakery",
        location_override="Manchester",
        travel_mode="driving",
        day_preference="today",
    )
    first_txt = _assert_rewards_envelope(first_try, st_retry, ui_view_state_schema)
    assert "Part of the street walking path couldn't be loaded" in first_txt
    assert "Manchester walk for today:" in first_txt
    assert st_retry["rewards_state"]["pending_itinerary_retry"] is True

    fail_once["drop"] = False
    second_try = ns_retry["assist_rewards"](query_type="weekend_itinerary")
    second_txt = _assert_rewards_envelope(second_try, st_retry, ui_view_state_schema)
    assert "Manchester walk for today:" in second_txt
    assert "drive from Northern Quarter, Manchester" in second_txt
    assert "Part of the street walking path couldn't be loaded" not in second_txt
    assert st_retry["ui_view_state"]["rewards_arrival_leg"].get("encoded_polyline")
    assert st_retry["rewards_state"]["pending_itinerary_retry"] is False

    # F11 Flow A: Stage-1 decline with non-location slot ('no, just shops') asks for UK area while retaining pending_categories=['shops']!
    st_m1 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_m1 = _load_synthetic_rewards_ns(st_m1)
    ns_m1["assist_rewards"](query_type="nearby_offers")
    dec1 = ns_m1["assist_rewards"](location_confirmed="no", categories="shops")
    assert "Which UK city, neighbourhood, or postcode are you near?" in dec1["agent_action"]
    assert st_m1["rewards_state"]["stage"] == "awaiting_location"
    assert st_m1["rewards_state"]["pending_categories"] == ["shops"]
    # Supplying Bristol next immediately runs shops in Bristol without losing categories
    res_bristol = ns_m1["assist_rewards"](location_override="Bristol")
    bristol_txt = _assert_rewards_envelope(res_bristol, st_m1, ui_view_state_schema)
    assert "Bristol" in bristol_txt
    assert st_m1["ui_view_state"]["rewards_city"] == "Bristol"
    assert st_m1["ui_view_state"]["rewards_categories"] == ["shops"]

    # F11 Flow B: Proposed-city decline with non-location slot ('no, just shops') never runs in previously confirmed city or proposed city!
    st_m2 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_m2 = _load_synthetic_rewards_ns(st_m2)
    ns_m2["assist_rewards"](query_type="nearby_offers", categories="all", location_override="Bristol")
    prev_key = st_m2["rewards_state"]["confirmed_origin_key"]
    ns_m2["assist_rewards"](location_override="Edinburgh")
    assert st_m2["rewards_state"]["stage"] == "awaiting_proposed_city"
    dec2 = ns_m2["assist_rewards"](location_confirmed="no", categories="shops")
    assert "Which UK city, neighbourhood, or postcode would you like to explore instead?" in dec2["agent_action"]
    assert st_m2["rewards_state"]["stage"] == "awaiting_location"
    assert st_m2["rewards_state"]["pending_categories"] == ["shops"]
    assert st_m2["rewards_state"]["pending_proposed_city"] == ""
    assert st_m2["rewards_state"]["confirmed_origin_key"] == prev_key
    # Next turn supplying Leeds executes shops in Leeds immediately
    res_leeds = ns_m2["assist_rewards"](location_override="Leeds")
    _assert_rewards_envelope(res_leeds, st_m2, ui_view_state_schema)
    assert st_m2["ui_view_state"]["rewards_city"] == "Leeds"
    assert st_m2["ui_view_state"]["rewards_categories"] == ["shops"]


def _make_meal_briefing_catalog() -> dict[str, Any]:
    """Return an isolated multi-city catalogue for lunch/dinner pacing and extension tests."""
    return {
        "catalog_mode": "sample_demo",
        "cities": {
            "manchester": {
                "display_name": "Manchester",
                "area_label": "Northern Quarter, Manchester",
                "center_lat": 53.4824,
                "center_lng": -2.2356,
                "default_for_personas": ["chloe"],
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
                "default_for_personas": ["tom", "david"],
            },
        },
        "merchants": [
            {
                "id": "london-koya-soho",
                "name": "Koya Soho",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "50 Frith Street, London",
                "postcode": "W1D 4SQ",
                "lat": 51.5136,
                "lng": -0.1317,
                "category": "dining",
                "reward_type": "fixed_off",
                "discount_pence": 500,
                "min_spend_pence": 2500,
                "offer_title": "handmade udon and small plates",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "12:00-22:30",
                    "saturday": "12:00-22:30",
                    "sunday": "12:00-21:30",
                },
                "indoor": True,
                "short_blurb": "Handmade udon bar.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-barrafina-soho",
                "name": "Barrafina Dean Street",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "26-27 Dean Street, London",
                "postcode": "W1D 3LL",
                "lat": 51.5141,
                "lng": -0.1326,
                "category": "dining",
                "reward_type": "cashback",
                "discount_pct": 10,
                "offer_title": "counter tapas and seasonal plates",
                "typical_spend_pence": 4500,
                "fallback_hours_by_day": {
                    "weekday": "12:00-15:00, 17:00-22:30",
                    "saturday": "12:00-22:30",
                    "sunday": "12:00-21:30",
                },
                "indoor": True,
                "short_blurb": "Marble-counter tapas bar.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-dishoom-carnaby",
                "name": "Dishoom Carnaby",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "22 Kingly Street, London",
                "postcode": "W1B 5QP",
                "lat": 51.5130,
                "lng": -0.1396,
                "category": "dining",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "Bombay cafe dishes",
                "typical_spend_pence": 3400,
                "fallback_hours_by_day": {
                    "weekday": "08:00-23:00",
                    "saturday": "09:00-23:00",
                    "sunday": "09:00-22:00",
                },
                "indoor": True,
                "short_blurb": "Bombay-inspired cafe.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-prince-charles-cinema",
                "name": "Prince Charles Cinema",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "7 Leicester Place, London",
                "postcode": "WC2H 7BY",
                "lat": 51.5115,
                "lng": -0.1302,
                "category": "activities",
                "reward_type": "two_for_one",
                "estimated_saving_pence": 1400,
                "offer_title": "repertory film screenings",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "12:00-23:00",
                    "saturday": "11:30-23:00",
                    "sunday": "11:30-22:30",
                },
                "indoor": True,
                "short_blurb": "Independent West End cinema.",
                "itinerary_slot": "afternoon",
            },
            {
                "id": "london-algerian-coffee-stores",
                "name": "Algerian Coffee Stores",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "52 Old Compton Street, London",
                "postcode": "W1D 4QE",
                "lat": 51.5130,
                "lng": -0.1322,
                "category": "coffee_and_bakery",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "coffee beans and espresso",
                "typical_spend_pence": 1500,
                "fallback_hours_by_day": {
                    "weekday": "09:00-19:00",
                    "saturday": "09:00-19:00",
                    "sunday": "10:00-18:00",
                },
                "indoor": True,
                "short_blurb": "Historic Soho coffee merchant.",
                "itinerary_slot": "morning",
            },
            {
                "id": "manchester-foundation-coffee",
                "name": "Foundation Coffee House",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "Sevendale House, Lever Street, Manchester",
                "postcode": "M1 1JB",
                "lat": 53.4825,
                "lng": -2.2345,
                "category": "coffee_and_bakery",
                "discount_pct": 12,
                "offer_title": "artisan coffee and breakfast bowls",
                "typical_spend_pence": 1300,
                "fallback_hours_by_day": {
                    "weekday": "07:30-18:00",
                    "saturday": "08:30-18:00",
                    "sunday": "09:00-17:30",
                },
                "indoor": True,
                "short_blurb": "Coffee house.",
                "itinerary_slot": "morning",
            },
            {
                "id": "manchester-ancoats-general-store",
                "name": "Ancoats General Store",
                "city": "manchester",
                "neighbourhood": "Ancoats",
                "address": "57 Great Ancoats Street, Manchester",
                "postcode": "M4 5AB",
                "lat": 53.4835,
                "lng": -2.2309,
                "category": "food_markets",
                "discount_pct": 10,
                "offer_title": "local deli provisions",
                "typical_spend_pence": 2200,
                "fallback_hours_by_day": {
                    "weekday": "07:30-21:30",
                    "saturday": "08:00-21:30",
                    "sunday": "08:30-20:00",
                },
                "indoor": True,
                "short_blurb": "Neighbourhood grocer.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "manchester-piccadilly-records",
                "name": "Piccadilly Records",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "53 Oldham Street, Manchester",
                "postcode": "M1 1JR",
                "lat": 53.4829,
                "lng": -2.2357,
                "category": "shops",
                "discount_pct": 10,
                "offer_title": "vinyl records",
                "typical_spend_pence": 3200,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Independent record shop.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "manchester-evelyns-cafe-bar",
                "name": "Evelyn's Cafe Bar",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "44 Tib Street, Manchester",
                "postcode": "M4 1LA",
                "lat": 53.4829,
                "lng": -2.2357,
                "category": "dining",
                "discount_pct": 15,
                "offer_title": "brunch and lunch dishes",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "09:00-22:00",
                    "saturday": "09:00-22:30",
                    "sunday": "09:00-21:00",
                },
                "indoor": True,
                "short_blurb": "Seasonal kitchen.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "manchester-form-pilates",
                "name": "Form Pilates Studio",
                "city": "manchester",
                "neighbourhood": "Ancoats",
                "address": "24 Blossom Street, Manchester",
                "postcode": "M4 5AF",
                "lat": 53.4841,
                "lng": -2.2302,
                "category": "wellness",
                "discount_pct": 15,
                "offer_title": "reformer pilates sessions",
                "typical_spend_pence": 2400,
                "fallback_hours_by_day": {
                    "weekday": "07:00-20:00",
                    "saturday": "08:00-17:00",
                    "sunday": "09:00-15:00",
                },
                "indoor": True,
                "short_blurb": "Pilates studio.",
                "itinerary_slot": "afternoon",
            },
            {
                "id": "manchester-craft-design-centre",
                "name": "Manchester Craft and Design Centre",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "17 Oak Street, Manchester",
                "postcode": "M4 5JD",
                "lat": 53.4841,
                "lng": -2.2358,
                "category": "activities",
                "discount_pct": 15,
                "offer_title": "weekend maker workshops",
                "typical_spend_pence": 3000,
                "fallback_hours_by_day": {
                    "weekday": "10:00-17:30",
                    "saturday": "10:00-17:30",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Craft studios.",
                "itinerary_slot": "afternoon",
            },
            {
                "id": "bristol-root-wapping-wharf",
                "name": "Root",
                "city": "bristol",
                "neighbourhood": "Wapping Wharf",
                "address": "Unit 9 Cargo 1, Gaol Ferry Steps, Bristol",
                "postcode": "BS1 6WP",
                "lat": 51.4470,
                "lng": -2.5991,
                "category": "dining",
                "discount_pct": 15,
                "offer_title": "vegetable-led small plates",
                "typical_spend_pence": 3400,
                "fallback_hours_by_day": {
                    "weekday": "12:00-22:00",
                    "saturday": "12:00-22:00",
                    "sunday": "12:00-16:00",
                },
                "indoor": True,
                "short_blurb": "Wapping Wharf restaurant.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "bristol-no1-harbourside",
                "name": "No. 1 Harbourside",
                "city": "bristol",
                "neighbourhood": "Harbourside",
                "address": "1 Canons Road, Harbourside, Bristol",
                "postcode": "BS1 5UH",
                "lat": 51.4509,
                "lng": -2.5984,
                "category": "dining",
                "discount_pct": 10,
                "offer_title": "seasonal harbourside dining",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "11:00-23:00",
                    "saturday": "11:00-23:00",
                    "sunday": "11:00-22:00",
                },
                "indoor": True,
                "short_blurb": "Waterfront kitchen.",
                "itinerary_slot": "lunch",
            },
        ],
    }


def _make_london_full_meal_catalog() -> dict[str, Any]:
    """Extend _make_meal_briefing_catalog with a Soho late-morning bookshop."""
    catalog = _make_meal_briefing_catalog()
    catalog["merchants"].append(
        {
            "id": "london-soho-books",
            "name": "Soho Independent Books",
            "city": "london",
            "neighbourhood": "Soho",
            "address": "18 Berwick Street, London",
            "postcode": "W1F 0PU",
            "lat": 51.5142,
            "lng": -0.1355,
            "category": "shops",
            "reward_type": "percentage_off",
            "discount_pct": 15,
            "offer_title": "independent books",
            "typical_spend_pence": 2200,
            "fallback_hours_by_day": {
                "weekday": "10:00-18:00",
                "saturday": "10:00-18:00",
                "sunday": "11:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Independent Soho bookshop.",
            "itinerary_slot": "late_morning",
        }
    )
    return catalog


def test_lunch_dinner_between_meal_upsell_accept_cafe_and_decline(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify lunch+dinner 2-stop cap and between-meal upsell accept/cafe/decline via add_itinerary_stop."""
    meal_catalog = _make_meal_briefing_catalog()
    extra_q: dict[str, str] = {"query_type": "add_itinerary_stop"}

    st_ld = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_ld = _load_synthetic_rewards_ns(st_ld, catalog=meal_catalog)
    ns_ld["assist_rewards"](
        query_type="nearby_offers", categories="dining", location_override="London"
    )
    ld_res = ns_ld["assist_rewards"](
        query_type="weekend_itinerary", day_parts="lunch,dinner"
    )
    ld_txt = _assert_rewards_envelope(ld_res, st_ld, ui_view_state_schema)
    ld_ui = st_ld["ui_view_state"]
    assert ld_ui["rewards_merchant_ids"] == ["london-koya-soho", "london-barrafina-soho"]
    assert [ld_ui["rewards_items"][m]["itinerary_role"] for m in ld_ui["rewards_merchant_ids"]] == [
        "lunch",
        "dinner",
    ]
    assert "lunch at Koya Soho" in ld_txt and "dinner at Barrafina Dean Street" in ld_txt
    assert "Would you like to add a stop between lunch and dinner" in ld_txt
    assert st_ld["rewards_state"]["pending_itinerary_extend"] is True

    bare_yes = ns_ld["assist_rewards"](location_confirmed="yes", **extra_q)
    bare_yes_txt = _assert_rewards_envelope(bare_yes, st_ld, ui_view_state_schema)
    assert "which category would you like to add between lunch and dinner" in bare_yes_txt.lower()
    assert st_ld["unclear_count"] == "0"

    ext_res = ns_ld["assist_rewards"](categories="activities", **extra_q)
    ext_txt = _assert_rewards_envelope(ext_res, st_ld, ui_view_state_schema)
    ext_ui = st_ld["ui_view_state"]
    assert ext_ui["rewards_merchant_ids"] == [
        "london-koya-soho",
        "london-prince-charles-cinema",
        "london-barrafina-soho",
    ]
    assert [ext_ui["rewards_items"][m]["itinerary_role"] for m in ext_ui["rewards_merchant_ids"]] == [
        "lunch",
        "afternoon",
        "dinner",
    ]
    assert "afternoon at Prince Charles Cinema" in ext_txt
    assert st_ld["rewards_state"]["pending_itinerary_extend"] is False

    # Cafe acceptance inserts an afternoon coffee break between meals
    st_cafe = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_cafe = _load_synthetic_rewards_ns(st_cafe, catalog=meal_catalog)
    ns_cafe["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_parts="lunch,dinner",
    )
    cafe_ext = ns_cafe["assist_rewards"](categories="coffee_and_bakery", **extra_q)
    _assert_rewards_envelope(cafe_ext, st_cafe, ui_view_state_schema)
    assert st_cafe["ui_view_state"]["rewards_merchant_ids"] == [
        "london-koya-soho",
        "london-algerian-coffee-stores",
        "london-barrafina-soho",
    ]

    # Decline clears pending_itinerary_extend without resetting plan
    st_dec = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_dec = _load_synthetic_rewards_ns(st_dec, catalog=meal_catalog)
    ns_dec["assist_rewards"](
        query_type="weekend_itinerary", categories="dining", location_override="London"
    )
    dec_res = ns_dec["assist_rewards"](location_confirmed="no", **extra_q)
    dec_txt = _assert_rewards_envelope(dec_res, st_dec, ui_view_state_schema)
    assert "left your walking plan as it is" in dec_txt
    assert st_dec["rewards_state"]["pending_itinerary_extend"] is False


def test_logical_pacing_manchester_all_bristol_sunday_and_pending_day_parts(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify non-stacked Manchester all-category pacing, Bristol Sunday dinner hours, and pending_day_parts persistence."""
    meal_catalog = _make_meal_briefing_catalog()

    # Manchester 'all': 4 distinct categories, 0 back-to-back food, 0 post-lunch wellness
    st_mcr = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_mcr = _load_synthetic_rewards_ns(st_mcr, catalog=meal_catalog)
    mcr_res = ns_mcr["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        day_preference="saturday",
    )
    mcr_txt = _assert_rewards_envelope(mcr_res, st_mcr, ui_view_state_schema)
    mcr_ids = st_mcr["ui_view_state"]["rewards_merchant_ids"]
    by_id = {m["id"]: m for m in meal_catalog["merchants"]}
    cats = [by_id[mid]["category"] for mid in mcr_ids]
    food_cats = {"coffee_and_bakery", "dining", "food_markets"}
    assert len(mcr_ids) == 4 and len(set(cats)) == 4
    assert all(not (cats[i] in food_cats and cats[i + 1] in food_cats) for i in range(3))
    assert "manchester-form-pilates" not in mcr_ids
    assert "morning at " in mcr_txt and "lunch at " in mcr_txt

    # Bristol Sunday dining: Root (closes 4pm) -> Lunch, No. 1 Harbourside (closes 10pm) -> Dinner
    st_brs = make_seeded_state("sarah", struct_fixtures, current_date="2026-12-21")
    ns_brs = _load_synthetic_rewards_ns(st_brs, catalog=meal_catalog)
    brs_res = ns_brs["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="Bristol",
        day_preference="sunday",
        day_parts="lunch,dinner",
    )
    _assert_rewards_envelope(brs_res, st_brs, ui_view_state_schema)
    assert st_brs["ui_view_state"]["rewards_merchant_ids"] == [
        "bristol-root-wapping-wharf",
        "bristol-no1-harbourside",
    ]
    assert [
        st_brs["ui_view_state"]["rewards_items"][m]["itinerary_role"]
        for m in st_brs["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "dinner"]

    # Pending day_parts survives Stage 1 -> Stage 2 -> execution, and survives out-of-area decline -> switch
    st_pend = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_pend = _load_synthetic_rewards_ns(st_pend, catalog=meal_catalog)
    assert "Are you around Soho, London today" in ns_pend["assist_rewards"](day_parts="lunch,dinner")["agent_action"]
    assert "Which categories are you interested in" in ns_pend["assist_rewards"](location_confirmed="yes")["agent_action"]
    p3_txt = _assert_rewards_envelope(
        ns_pend["assist_rewards"](categories="dining"), st_pend, ui_view_state_schema
    )
    assert "lunch at Koya Soho" in p3_txt and "dinner at Barrafina Dean Street" in p3_txt
    assert st_pend["rewards_state"]["pending_day_parts"] == []

    st_f1 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_f1 = _load_synthetic_rewards_ns(st_f1, catalog=meal_catalog)
    ns_f1["assist_rewards"](query_type="nearby_offers", categories="all", location_override="Manchester")
    ns_f1["assist_rewards"](
        query_type="weekend_itinerary", categories="dining", location_override="Edinburgh", day_parts="lunch,dinner"
    )
    ns_f1["assist_rewards"](location_confirmed="no")
    f1_txt = _assert_rewards_envelope(
        ns_f1["assist_rewards"](location_override="London"), st_f1, ui_view_state_schema
    )
    assert "lunch at Koya Soho" in f1_txt and "dinner at Barrafina Dean Street" in f1_txt


def test_browser_revocation_sparse_dinner_guards_and_mixed_decline_replacement(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify browser revocation Stage 1 reset, sparse dinner honesty, mixed decline, and invalid clock/NaN guards."""
    meal_catalog = _make_meal_briefing_catalog()

    for follow_kwargs in ({"day_parts": "afternoon"}, {"location_confirmed": "yes"}):
        st_f2 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
        st_f2["customer_location"] = {"lat": 51.5128, "lng": -0.1322, "source": "browser", "grant_id": 2}
        ns_f2 = _load_synthetic_rewards_ns(st_f2, catalog=meal_catalog)
        ns_f2["assist_rewards"](query_type="weekend_itinerary", categories="dining", day_parts="lunch,dinner")
        st_f2["customer_location"] = {}
        f2_txt = _assert_rewards_envelope(ns_f2["assist_rewards"](**follow_kwargs), st_f2, ui_view_state_schema)
        assert "Are you around Northern Quarter, Manchester today" in f2_txt
        assert st_f2["rewards_state"]["stage"] == "awaiting_location"

    # Sparse 3-venue & 1-cafe+3-dining pools keep [morning, lunch, dinner] cleanly
    for keep_ids in (
        ("london-algerian-coffee-stores", "london-koya-soho", "london-barrafina-soho"),
        ("london-algerian-coffee-stores", "london-koya-soho", "london-barrafina-soho", "london-dishoom-carnaby"),
    ):
        sub_cat = {
            "catalog_mode": "sample_demo",
            "cities": {"london": meal_catalog["cities"]["london"]},
            "merchants": [m for m in meal_catalog["merchants"] if m["id"] in keep_ids],
        }
        st_sp = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
        ns_sp = _load_synthetic_rewards_ns(st_sp, catalog=sub_cat)
        plan = ns_sp["_select_itinerary_plan"]("london", [], "weekday", day_parts=["morning", "lunch", "dinner"])
        assert [role for _, role in plan] == ["morning", "lunch", "dinner"]

    # Evening cinema never takes Dinner slot; mixed decline replaces cleanly
    st_f4 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_f4 = _load_synthetic_rewards_ns(st_f4, catalog=meal_catalog)
    f4_txt = _assert_rewards_envelope(
        ns_f4["assist_rewards"](
            query_type="weekend_itinerary", categories="activities", location_override="London", day_parts="dinner"
        ),
        st_f4,
        ui_view_state_schema,
    )
    assert "no matching venues open for dinner" in f4_txt
    assert st_f4["ui_view_state"]["rewards_merchant_ids"] == []

    st_f5 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_f5 = _load_synthetic_rewards_ns(st_f5, catalog=meal_catalog)
    ns_f5["assist_rewards"](
        query_type="weekend_itinerary", categories="dining", location_override="London", day_parts="lunch,dinner"
    )
    ns_f5["assist_rewards"](location_confirmed="no", categories="activities")
    assert st_f5["ui_view_state"]["rewards_categories"] == ["activities"]
    assert st_f5["ui_view_state"]["rewards_view"] == "nearby"

    # Live-closed dinner stop persists only active_roles=['lunch']; invalid clocks & NaN origin stay safe
    base_fake = _load_fake_maps_with_catalog(meal_catalog)

    def _close_barrafina(op: str, inp: dict[str, Any]) -> Any:
        res = base_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Barrafina" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = "Barrafina Dean Street (26-27 Dean Street, W1D 3LL) [0]. Monday: Closed [0]."
        return res

    st_f7 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_f7 = _load_synthetic_rewards_ns(st_f7, maps_handler=_close_barrafina, catalog=meal_catalog)
    ns_f7["assist_rewards"](
        query_type="weekend_itinerary", categories="dining", location_override="London", day_preference="today", day_parts="lunch,dinner"
    )
    assert st_f7["rewards_state"]["last_itinerary_day_parts"] == ["lunch"]
    assert "to extend your walk" in ns_f7["assist_rewards"](location_confirmed="yes")["agent_action"]
    assert ns_f7["_parse_hours_intervals"]("12:00-24:30") == []
    assert ns_f7["_parse_hours_intervals"]("12:00-12:00") == []
    assert len(ns_f7["_select_itinerary_plan"]("london", ["dining"], "weekday", origin_lat=float("nan"), origin_lng=float("inf"))) == 2


def test_followup_meal_additions_cap_and_auto_category_broadening(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify follow-up dinner/morning additions keep prior stops, preserve Saturday+driving, and broaden categories."""
    london_full_catalog = _make_london_full_meal_catalog()
    extra_q: dict[str, str] = {"query_type": "add_itinerary_stop"}
    base_all_fake = _load_fake_maps_with_catalog(london_full_catalog)

    def _close_algerian(op: str, inp: dict[str, Any]) -> Any:
        res = base_all_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Algerian" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = "Algerian Coffee Stores (52 Old Compton Street, W1D 4QE) [0]. Monday: Closed [0]."
        return res

    # 3-stop Late morning / Lunch / Afternoon + day_parts='dinner' -> 4 stops keeping prior 3
    st_add = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_add = _load_synthetic_rewards_ns(st_add, maps_handler=_close_algerian, catalog=london_full_catalog)
    first_3_txt = _assert_rewards_envelope(
        ns_add["assist_rewards"](query_type="weekend_itinerary", categories="all", location_override="London"),
        st_add,
        ui_view_state_schema,
    )
    assert "closed today." in first_3_txt and "closed on today" not in first_3_txt
    first_ids = list(st_add["ui_view_state"]["rewards_merchant_ids"])
    assert len(first_ids) == 3

    add_txt = _assert_rewards_envelope(ns_add["assist_rewards"](day_parts="dinner", **extra_q), st_add, ui_view_state_schema)
    add_ids = st_add["ui_view_state"]["rewards_merchant_ids"]
    assert [st_add["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in add_ids] == [
        "late_morning",
        "lunch",
        "afternoon",
        "dinner",
    ]
    assert set(first_ids).issubset(set(add_ids))
    assert "dinner at " in add_txt

    # 4-stop Saturday driving plan + day_parts='dinner' preserves Saturday+driving and caps 5->4; explicit replacement -> 1-stop Dinner
    st_add4 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_add4 = _load_synthetic_rewards_ns(st_add4, catalog=london_full_catalog)
    ns_add4["assist_rewards"](
        query_type="weekend_itinerary", categories="all", location_override="London", day_preference="saturday", travel_mode="driving"
    )
    add4_txt = _assert_rewards_envelope(ns_add4["assist_rewards"](day_parts="dinner", **extra_q), st_add4, ui_view_state_schema)
    assert "London walk for Saturday:" in add4_txt and "drive from Soho, London" in add4_txt
    assert [st_add4["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_add4["ui_view_state"]["rewards_merchant_ids"]] == [
        "morning",
        "lunch",
        "afternoon",
        "dinner",
    ]
    ns_add4["assist_rewards"](query_type="weekend_itinerary", day_parts="dinner")
    assert [st_add4["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_add4["ui_view_state"]["rewards_merchant_ids"]] == ["dinner"]

    # Non-food activities + morning + dinner auto-broadens coffee_and_bakery and dining
    st_nf = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_nf = _load_synthetic_rewards_ns(st_nf, catalog=london_full_catalog)
    ns_nf["assist_rewards"](query_type="weekend_itinerary", categories="activities", location_override="London")
    ns_nf["assist_rewards"](day_parts="morning", **extra_q)
    ns_nf["assist_rewards"](day_parts="dinner", **extra_q)
    assert [st_nf["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_nf["ui_view_state"]["rewards_merchant_ids"]] == [
        "morning",
        "afternoon",
        "dinner",
    ]
    assert set(st_nf["ui_view_state"]["rewards_categories"]) == {"coffee_and_bakery", "dining", "activities"}


def test_sunday_no_dinner_honesty_food_market_fallback_and_unrelated_closure(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify day-aware dinner honesty, food_markets evening fallback, and unrelated live-closed stop independence."""
    no_dinner_catalog = _make_london_full_meal_catalog()
    for m in no_dinner_catalog["merchants"]:
        if m["city"] == "london" and m["category"] == "dining":
            m["fallback_hours_by_day"]["sunday"] = "12:00-15:00"

    st_nd = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_nd = _load_synthetic_rewards_ns(st_nd, catalog=no_dinner_catalog)
    ns_nd["assist_rewards"](
        query_type="weekend_itinerary", categories="activities", location_override="London", day_preference="sunday"
    )
    nd_txt = _assert_rewards_envelope(
        ns_nd["assist_rewards"](query_type="add_itinerary_stop", day_parts="dinner"), st_nd, ui_view_state_schema
    )
    assert "No matching venues are open for dinner in London for Sunday" in nd_txt
    assert st_nd["rewards_state"]["selected_categories"] == ["activities"]

    nd_ld_txt = _assert_rewards_envelope(
        ns_nd["assist_rewards"](query_type="add_itinerary_stop", day_parts="lunch,dinner"), st_nd, ui_view_state_schema
    )
    assert "No matching venues are open for dinner in London for Sunday" in nd_ld_txt
    assert [st_nd["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_nd["ui_view_state"]["rewards_merchant_ids"]] == [
        "lunch",
        "afternoon",
    ]

    # food_markets fallback for Sunday dinner when dining is closed
    market_catalog = json.loads(json.dumps(no_dinner_catalog))
    for m in market_catalog["merchants"]:
        if m["city"] == "london" and m["category"] == "dining":
            m["fallback_hours_by_day"]["sunday"] = "Closed"
    market_catalog["merchants"].append(
        {
            "id": "london-soho-night-deli",
            "name": "Soho Night Deli",
            "city": "london",
            "neighbourhood": "Soho",
            "address": "18 Brewer Street, London",
            "postcode": "W1F 0SH",
            "lat": 51.5122,
            "lng": -0.1342,
            "category": "food_markets",
            "reward_type": "percentage_off",
            "discount_pct": 10,
            "offer_title": "evening Italian deli platters",
            "typical_spend_pence": 2400,
            "fallback_hours_by_day": {"weekday": "10:00-21:30", "saturday": "10:00-21:30", "sunday": "11:00-21:30"},
            "indoor": True,
            "short_blurb": "Late-opening Soho Italian deli.",
            "itinerary_slot": "lunch",
        }
    )
    st_fm = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_fm = _load_synthetic_rewards_ns(st_fm, catalog=market_catalog)
    ns_fm["assist_rewards"](
        query_type="weekend_itinerary", categories="activities", location_override="London", day_preference="sunday"
    )
    fm_txt = _assert_rewards_envelope(
        ns_fm["assist_rewards"](query_type="add_itinerary_stop", day_parts="dinner"), st_fm, ui_view_state_schema
    )
    assert "dinner at Soho Night Deli" in fm_txt

    # Unrelated live-closed morning cafe does NOT suppress dinner_unavailable_note
    base_nd_fake = _load_fake_maps_with_catalog(no_dinner_catalog)

    def _close_algerian_sun(op: str, inp: dict[str, Any]) -> Any:
        res = base_nd_fake(op, inp)
        assert res is not None
        if op == "search_places" and "Algerian" in str(inp.get("textQuery") or ""):
            res["text_output"][0]["summary"] = "Algerian Coffee Stores (52 Old Compton Street, W1D 4QE) [0]. Sunday: Closed [0]."
        return res

    st_r2f2 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_r2f2 = _load_synthetic_rewards_ns(st_r2f2, maps_handler=_close_algerian_sun, catalog=no_dinner_catalog)
    r2f2_txt = _assert_rewards_envelope(
        ns_r2f2["assist_rewards"](
            query_type="weekend_itinerary",
            categories="coffee_and_bakery,activities",
            location_override="London",
            day_preference="sunday",
            day_parts="morning,afternoon,dinner",
        ),
        st_r2f2,
        ui_view_state_schema,
    )
    assert "skipped Algerian Coffee Stores" in r2f2_txt
    assert "No matching venues are open for dinner in London for Sunday" in r2f2_txt


def test_pending_between_meal_day_mode_retention_and_no_leak(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify pending Saturday/driving retention on category-less afternoon extend and zero leakage on decline/pivot/OOB."""
    london_full_catalog = _make_london_full_meal_catalog()
    extra_q: dict[str, str] = {"query_type": "add_itinerary_stop"}

    # Accept flow retains stop IDs, pending_day='saturday', and pending_travel_mode='driving'
    st_f2 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_f2 = _load_synthetic_rewards_ns(st_f2, catalog=london_full_catalog)
    ns_f2["assist_rewards"](
        query_type="weekend_itinerary", categories="dining", location_override="London", day_parts="lunch,dinner"
    )
    orig_stops = list(st_f2["rewards_state"]["last_itinerary_stop_ids"])
    sat_aft = ns_f2["assist_rewards"](
        day_parts="afternoon", day_preference="saturday", travel_mode="driving", **extra_q
    )
    assert "which category would you like to add between lunch and dinner" in sat_aft["agent_action"].lower()
    assert st_f2["rewards_state"]["last_itinerary_stop_ids"] == orig_stops
    assert st_f2["rewards_state"]["pending_day"] == "saturday"
    assert st_f2["rewards_state"]["pending_travel_mode"] == "driving"

    sat_act_txt = _assert_rewards_envelope(
        ns_f2["assist_rewards"](categories="activities", **extra_q), st_f2, ui_view_state_schema
    )
    assert "London walk for Saturday:" in sat_act_txt and "drive from Soho, London" in sat_act_txt
    assert [st_f2["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_f2["ui_view_state"]["rewards_merchant_ids"]] == [
        "lunch",
        "afternoon",
        "dinner",
    ]

    # Decline, direct pivot, other day_part, and out-of-area override never leak aborted Saturday/driving
    for mode in ("decline", "pivot", "other_day_part", "out_of_area"):
        st_lk = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
        ns_lk = _load_synthetic_rewards_ns(st_lk, catalog=london_full_catalog)
        ns_lk["assist_rewards"](
            query_type="weekend_itinerary", categories="dining", location_override="London", day_parts="lunch,dinner"
        )
        ns_lk["assist_rewards"](
            day_parts="afternoon", day_preference="saturday", travel_mode="driving", **extra_q
        )
        if mode == "decline":
            ns_lk["assist_rewards"](location_confirmed="no", **extra_q)
            assert st_lk["rewards_state"]["pending_day"] == "" and st_lk["rewards_state"]["pending_travel_mode"] == ""
            nxt_txt = _assert_rewards_envelope(
                ns_lk["assist_rewards"](query_type="nearby_offers", categories="coffee_and_bakery"),
                st_lk,
                ui_view_state_schema,
            )
            assert "for today:" in nxt_txt and st_lk["ui_view_state"]["rewards_travel_mode"] == "WALK"
        elif mode == "pivot":
            nxt_txt = _assert_rewards_envelope(
                ns_lk["assist_rewards"](query_type="nearby_offers", categories="coffee_and_bakery"),
                st_lk,
                ui_view_state_schema,
            )
            assert "for today:" in nxt_txt and st_lk["ui_view_state"]["rewards_travel_mode"] == "WALK"
        elif mode == "other_day_part":
            nxt_txt = _assert_rewards_envelope(
                ns_lk["assist_rewards"](day_parts="morning", **extra_q), st_lk, ui_view_state_schema
            )
            assert "London walk for today:" in nxt_txt and st_lk["ui_view_state"]["rewards_travel_mode"] == "WALK"
        else:
            ns_lk["assist_rewards"](location_override="Edinburgh", categories="activities")
            assert st_lk["rewards_state"]["stage"] == "awaiting_proposed_city"
            assert st_lk["rewards_state"]["pending_day"] == "" and st_lk["rewards_state"]["pending_travel_mode"] == ""


def test_implicit_cafe_itinerary_extend_with_dinner_preserves_existing_cafes(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F1: extending an implicit food-only cafe walk with add_itinerary_stop preserves both cafes."""
    london_full_catalog = json.loads(json.dumps(_make_london_full_meal_catalog()))
    london_full_catalog["merchants"].append(
        {
            "id": "london-kaffeine",
            "name": "Kaffeine",
            "city": "london",
            "neighbourhood": "Fitzrovia",
            "address": "66 Great Titchfield Street, London",
            "postcode": "W1W 7QJ",
            "lat": 51.5191,
            "lng": -0.1419,
            "category": "coffee_and_bakery",
            "reward_type": "percentage_off",
            "discount_pct": 12,
            "offer_title": "breakfast pastries and speciality coffee",
            "typical_spend_pence": 1200,
            "fallback_hours_by_day": {
                "weekday": "07:30-17:00",
                "saturday": "08:30-17:00",
                "sunday": "09:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Australian-inspired speciality coffee shop.",
            "itinerary_slot": "morning",
        }
    )
    extra_q: dict[str, str] = {"query_type": "add_itinerary_stop"}

    st = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(st, catalog=london_full_catalog)
    cafe_res = ns["assist_rewards"](
        query_type="weekend_itinerary",
        categories="coffee_and_bakery",
        location_override="London",
        day_preference="saturday",
    )
    _assert_rewards_envelope(cafe_res, st, ui_view_state_schema)
    orig_cafes = list(st["rewards_state"]["last_itinerary_stop_ids"])
    assert len(orig_cafes) == 2
    assert st["rewards_state"]["last_itinerary_day_parts"] == []
    assert st["rewards_state"]["pending_itinerary_extend"] is True

    din_res = ns["assist_rewards"](categories="dining", day_parts="dinner", **extra_q)
    din_txt = _assert_rewards_envelope(din_res, st, ui_view_state_schema)
    final_ids = st["ui_view_state"]["rewards_merchant_ids"]
    final_roles = [st["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in final_ids]
    assert set(orig_cafes) <= set(final_ids), f"Lost existing cafes: {orig_cafes} vs {final_ids}"
    assert "dinner" in final_roles
    assert "London walk for Saturday:" in din_txt


def test_named_stop_bypasses_gap_prompt_and_consumes_pending_day_and_mode(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F2: named add_itinerary_stop bypasses category prompt and consumes pending Saturday/driving after a gap prompt."""
    london_full_catalog = _make_london_full_meal_catalog()

    # 1. Direct named stop with day_parts='afternoon' on lunch/dinner plan resolves the named stop directly
    st_direct = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_direct = _load_synthetic_rewards_ns(st_direct, catalog=london_full_catalog)
    ns_direct["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_parts="lunch,dinner",
    )
    direct_res = ns_direct["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Prince Charles Cinema",
        day_parts="afternoon",
    )
    direct_txt = _assert_rewards_envelope(direct_res, st_direct, ui_view_state_schema)
    assert "which category would you like to add" not in direct_txt.lower()
    assert "Prince Charles Cinema" in direct_txt
    assert "london-prince-charles-cinema" in st_direct["ui_view_state"]["rewards_merchant_ids"]
    assert [
        st_direct["ui_view_state"]["rewards_items"][m]["itinerary_role"]
        for m in st_direct["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "afternoon", "dinner"]

    # 2. Answering a Saturday/driving gap prompt with a named stop alone retains Saturday + driving
    st_pend = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_pend = _load_synthetic_rewards_ns(st_pend, catalog=london_full_catalog)
    ns_pend["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_parts="lunch,dinner",
    )
    gap_prompt = ns_pend["assist_rewards"](
        query_type="add_itinerary_stop",
        day_parts="afternoon",
        day_preference="saturday",
        travel_mode="driving",
    )
    assert "which category would you like to add between lunch and dinner" in gap_prompt["agent_action"].lower()
    assert st_pend["rewards_state"]["pending_day"] == "saturday"
    assert st_pend["rewards_state"]["pending_travel_mode"] == "driving"

    named_ans = ns_pend["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Prince Charles Cinema",
    )
    named_txt = _assert_rewards_envelope(named_ans, st_pend, ui_view_state_schema)
    assert "London walk for Saturday:" in named_txt
    assert "drive from Soho, London" in named_txt
    assert "Prince Charles Cinema" in named_txt
    assert "london-prince-charles-cinema" in st_pend["ui_view_state"]["rewards_merchant_ids"]
    assert [
        st_pend["ui_view_state"]["rewards_items"][m]["itinerary_role"]
        for m in st_pend["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "afternoon", "dinner"]


def test_single_meal_extend_adds_named_or_category_stop_and_avoids_city_wide_overclaim(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify F12 (single-meal extend adds named/category stop) and F13 (single-role plan does not overclaim city scarcity)."""
    london_full_catalog = _make_london_full_meal_catalog()

    # F12a: Saturday London dining lunch -> add_itinerary_stop(merchant_name='Prince Charles Cinema') keeps original lunch + adds cinema
    st_named = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_named = _load_synthetic_rewards_ns(st_named, catalog=london_full_catalog)
    lunch_res = ns_named["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_preference="saturday",
        day_parts="lunch",
    )
    lunch_txt = _assert_rewards_envelope(lunch_res, st_named, ui_view_state_schema)
    orig_lunch_ids = list(st_named["ui_view_state"]["rewards_merchant_ids"])
    assert len(orig_lunch_ids) == 1
    assert "Only 1 matching stop is open" not in lunch_txt
    assert (
        "Your plan has 1 stop for Saturday; would you like to add another category to extend your walk?"
        in lunch_txt
    )
    assert st_named["rewards_state"]["pending_itinerary_extend"] is True

    add_named = ns_named["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Prince Charles Cinema",
    )
    add_named_txt = _assert_rewards_envelope(add_named, st_named, ui_view_state_schema)
    final_named_ids = st_named["ui_view_state"]["rewards_merchant_ids"]
    assert orig_lunch_ids[0] in final_named_ids
    assert "london-prince-charles-cinema" in final_named_ids
    assert len(final_named_ids) == 2
    assert "Prince Charles Cinema" in add_named_txt

    # F12b: Same single-meal extend answered with category-only ('activities') via add_itinerary_stop
    st_cat = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_cat = _load_synthetic_rewards_ns(st_cat, catalog=london_full_catalog)
    ns_cat["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_preference="saturday",
        day_parts="lunch",
    )
    orig_cat_lunch = st_cat["ui_view_state"]["rewards_merchant_ids"][0]
    add_cat = ns_cat["assist_rewards"](query_type="add_itinerary_stop", categories="activities")
    _assert_rewards_envelope(add_cat, st_cat, ui_view_state_schema)
    final_cat_ids = st_cat["ui_view_state"]["rewards_merchant_ids"]
    assert orig_cat_lunch in final_cat_ids
    assert len(final_cat_ids) == 2
    added_ids = [mid for mid in final_cat_ids if mid != orig_cat_lunch]
    cat_by_id = {m["id"]: m["category"] for m in london_full_catalog["merchants"]}
    assert cat_by_id[added_ids[0]] == "activities"

    # F13: London Saturday categories='all', day_parts='dinner' has multiple open city venues -> never claim 'Only 1 participating stop is open'
    st_din = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_din = _load_synthetic_rewards_ns(st_din, catalog=london_full_catalog)
    din_only = ns_din["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="London",
        day_preference="saturday",
        day_parts="dinner",
    )
    din_txt = _assert_rewards_envelope(din_only, st_din, ui_view_state_schema)
    assert len(st_din["ui_view_state"]["rewards_merchant_ids"]) == 1
    assert "Only 1 participating stop is open" not in din_txt
    assert "Your plan has 1 stop for Saturday" in din_txt
    assert st_din["rewards_state"]["pending_itinerary_extend"] is False


def test_active_stop_priority_cross_day_origin_change_and_explicit_replacement(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify locked stop priority, cross-day/origin-change/revocation role reset, and multi-slot merge/replace."""
    london_full_catalog = _make_london_full_meal_catalog()

    # Active itinerary stop IDs are not diluted by earlier overview_ids
    st_prio = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_prio = _load_synthetic_rewards_ns(st_prio, catalog=london_full_catalog)
    ns_prio["assist_rewards"](query_type="nearby_offers", categories="dining", location_override="London")
    st_prio["rewards_state"].update(
        {
            "stage": "itinerary_shown",
            "selected_categories": ["dining", "activities"],
            "last_itinerary_roles": ["lunch", "afternoon"],
            "last_itinerary_stop_ids": ["london-dishoom-carnaby", "london-prince-charles-cinema"],
        }
    )
    ns_prio["assist_rewards"](query_type="add_itinerary_stop", day_parts="dinner")
    assert {"london-dishoom-carnaby", "london-prince-charles-cinema"}.issubset(
        set(st_prio["ui_view_state"]["rewards_merchant_ids"])
    )

    # Cross-day day_preference='sunday' with day_parts='dinner' treats as fresh Sunday Dinner
    st_cd = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_cd = _load_synthetic_rewards_ns(st_cd, catalog=london_full_catalog)
    ns_cd["assist_rewards"](query_type="weekend_itinerary", categories="all", location_override="London")
    cd_txt = _assert_rewards_envelope(
        ns_cd["assist_rewards"](day_parts="dinner", day_preference="sunday"), st_cd, ui_view_state_schema
    )
    assert "London walk for Sunday:" in cd_txt
    assert [st_cd["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_cd["ui_view_state"]["rewards_merchant_ids"]] == ["dinner"]

    # Origin change clears prior roles
    ns_cd["assist_rewards"](query_type="weekend_itinerary", categories="all", location_override="London")
    org_txt = _assert_rewards_envelope(
        ns_cd["assist_rewards"](location_override="Manchester", day_parts="dinner"), st_cd, ui_view_state_schema
    )
    assert "Manchester walk for today:" in org_txt
    assert [st_cd["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_cd["ui_view_state"]["rewards_merchant_ids"]] == ["dinner"]

    # Explicit replacement replaces prior itinerary cleanly
    ns_cd["assist_rewards"](query_type="weekend_itinerary", categories="dining", location_override="London", day_parts="lunch,dinner")
    assert [st_cd["ui_view_state"]["rewards_items"][m]["itinerary_role"] for m in st_cd["ui_view_state"]["rewards_merchant_ids"]] == [
        "lunch",
        "dinner",
    ]
    ns_cd["assist_rewards"](query_type="weekend_itinerary", day_parts="afternoon")
    assert len(st_cd["ui_view_state"]["rewards_merchant_ids"]) == 1

    # Browser revocation clears last_itinerary_roles
    st_rev = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    st_rev["customer_location"] = {"lat": 51.5128, "lng": -0.1322, "source": "browser", "grant_id": 1}
    ns_rev = _load_synthetic_rewards_ns(st_rev, catalog=london_full_catalog)
    ns_rev["assist_rewards"](query_type="weekend_itinerary", categories="all")
    st_rev["customer_location"] = {}
    rev_out = ns_rev["assist_rewards"](day_parts="dinner")
    assert st_rev["rewards_state"]["stage"] == "awaiting_location" and "Are you around" in rev_out["agent_action"]


def test_monday_through_sunday_today_resolution_matrix(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify 'today' resolves accurately across all 7 days of the week (Monday through Sunday) and explicit 'weekend' targets Saturday."""
    meal_catalog = _make_meal_briefing_catalog()
    week_matrix = (
        ("2026-12-21", "weekday", "today", "Today"),      # Monday
        ("2026-12-22", "weekday", "today", "Today"),      # Tuesday
        ("2026-12-23", "weekday", "today", "Today"),      # Wednesday
        ("2026-12-24", "weekday", "today", "Today"),      # Thursday
        ("2026-12-25", "weekday", "today", "Today"),      # Friday
        ("2026-12-26", "saturday", "Saturday", "Saturday"),  # Saturday
        ("2026-12-27", "sunday", "Sunday", "Sunday"),     # Sunday
    )
    for cur_d, exp_key, exp_lbl, exp_weather_lbl in week_matrix:
        st_day = make_seeded_state("tom", struct_fixtures, current_date=cur_d)
        ns_day = _load_synthetic_rewards_ns(st_day, catalog=meal_catalog)
        day_txt = _assert_rewards_envelope(
            ns_day["assist_rewards"](query_type="weekend_itinerary", categories="all", location_override="London"),
            st_day,
            ui_view_state_schema,
        )
        assert f"London walk for {exp_lbl}:" in day_txt, (cur_d, day_txt)
        assert st_day["rewards_state"]["confirmed_day_key"] == exp_key
        assert st_day["ui_view_state"]["rewards_weather"]["date_label"] == exp_weather_lbl

    # Explicit 'weekend' on a weekday targets Saturday
    st_wk = make_seeded_state("tom", struct_fixtures, current_date="2026-12-23")
    ns_wk = _load_synthetic_rewards_ns(st_wk, catalog=meal_catalog)
    wk_txt = _assert_rewards_envelope(
        ns_wk["assist_rewards"](
            query_type="weekend_itinerary", categories="all", location_override="London", day_preference="weekend"
        ),
        st_wk,
        ui_view_state_schema,
    )
    assert "London walk for Saturday:" in wk_txt


def _make_london_multi_stop_catalog() -> dict[str, Any]:
    """Return a self-contained London catalogue fixture with all 7 categories for multi-stop tests."""
    return {
        "catalog_mode": "sample_demo",
        "cities": {
            "manchester": {
                "display_name": "Manchester",
                "area_label": "Northern Quarter, Manchester",
                "center_lat": 53.4824,
                "center_lng": -2.2356,
                "default_for_personas": ["chloe"],
            },
            "london": {
                "display_name": "London",
                "area_label": "Soho, London",
                "center_lat": 51.5128,
                "center_lng": -0.1322,
                "default_for_personas": ["tom", "david"],
            },
        },
        "merchants": [
            {
                "id": "london-koya-soho",
                "name": "Koya Soho",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "50 Frith Street, London",
                "postcode": "W1D 4SQ",
                "lat": 51.5136,
                "lng": -0.1317,
                "category": "dining",
                "reward_type": "fixed_off",
                "discount_pence": 500,
                "min_spend_pence": 2500,
                "offer_title": "handmade udon and small plates",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "12:00-22:30",
                    "saturday": "12:00-22:30",
                    "sunday": "12:00-21:30",
                },
                "indoor": True,
                "short_blurb": "Handmade udon bar.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-barrafina-soho",
                "name": "Barrafina Dean Street",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "26-27 Dean Street, London",
                "postcode": "W1D 3LL",
                "lat": 51.5141,
                "lng": -0.1326,
                "category": "dining",
                "reward_type": "cashback",
                "discount_pct": 10,
                "offer_title": "counter tapas and seasonal plates",
                "typical_spend_pence": 4500,
                "fallback_hours_by_day": {
                    "weekday": "12:00-15:00, 17:00-22:30",
                    "saturday": "12:00-22:30",
                    "sunday": "12:00-21:30",
                },
                "indoor": True,
                "short_blurb": "Marble-counter tapas bar.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-dishoom-carnaby",
                "name": "Dishoom Carnaby",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "22 Kingly Street, London",
                "postcode": "W1B 5QP",
                "lat": 51.5130,
                "lng": -0.1396,
                "category": "dining",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "Bombay cafe dishes",
                "typical_spend_pence": 3400,
                "fallback_hours_by_day": {
                    "weekday": "08:00-23:00",
                    "saturday": "09:00-23:00",
                    "sunday": "09:00-22:00",
                },
                "indoor": True,
                "short_blurb": "Bombay-inspired cafe.",
                "itinerary_slot": "lunch",
            },
            {
                "id": "london-lina-stores-soho",
                "name": "Lina Stores Delicatessen",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "18 Brewer Street, London",
                "postcode": "W1F 0SH",
                "lat": 51.5124,
                "lng": -0.1343,
                "category": "food_markets",
                "reward_type": "percentage_off",
                "discount_pct": 10,
                "offer_title": "fresh pasta and Italian deli items",
                "typical_spend_pence": 2400,
                "fallback_hours_by_day": {
                    "weekday": "09:30-19:30",
                    "saturday": "09:30-19:30",
                    "sunday": "10:00-18:00",
                },
                "indoor": True,
                "short_blurb": "Historic Soho delicatessen.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-neals-yard-dairy",
                "name": "Neal's Yard Dairy",
                "city": "london",
                "neighbourhood": "Covent Garden",
                "address": "17 Shorts Gardens, London",
                "postcode": "WC2H 9AT",
                "lat": 51.5141,
                "lng": -0.1265,
                "category": "food_markets",
                "reward_type": "percentage_off",
                "discount_pct": 10,
                "offer_title": "British farmhouse cheeses",
                "typical_spend_pence": 2200,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:30",
                    "saturday": "10:00-18:30",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Artisan British cheese shop.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-algerian-coffee-stores",
                "name": "Algerian Coffee Stores",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "52 Old Compton Street, London",
                "postcode": "W1D 4QE",
                "lat": 51.5130,
                "lng": -0.1322,
                "category": "coffee_and_bakery",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "coffee beans and espresso",
                "typical_spend_pence": 1500,
                "fallback_hours_by_day": {
                    "weekday": "09:00-19:00",
                    "saturday": "09:00-19:00",
                    "sunday": "10:00-18:00",
                },
                "indoor": True,
                "short_blurb": "Historic Soho coffee merchant.",
                "itinerary_slot": "morning",
            },
            {
                "id": "london-goode-flowers",
                "name": "Goode Flowers",
                "city": "london",
                "neighbourhood": "Fitzrovia",
                "address": "28 Charlotte Street, London",
                "postcode": "W1T 2NF",
                "lat": 51.5189,
                "lng": -0.1350,
                "category": "florists",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "fresh bouquets",
                "typical_spend_pence": 3200,
                "fallback_hours_by_day": {
                    "weekday": "09:30-17:00",
                    "saturday": "10:00-17:00",
                    "sunday": "closed",
                },
                "indoor": True,
                "short_blurb": "Independent Charlotte Street florist.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-soho-books",
                "name": "Soho Independent Books",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "18 Berwick Street, London",
                "postcode": "W1F 0PU",
                "lat": 51.5142,
                "lng": -0.1355,
                "category": "shops",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "independent books",
                "typical_spend_pence": 2200,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Independent Soho bookshop.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-gays-the-word",
                "name": "Gay's The Word",
                "city": "london",
                "neighbourhood": "Bloomsbury",
                "address": "66 Marchmont Street, London",
                "postcode": "WC1N 1AB",
                "lat": 51.5254,
                "lng": -0.1251,
                "category": "shops",
                "reward_type": "fixed_off",
                "discount_pence": 500,
                "min_spend_pence": 2500,
                "offer_title": "independent books and zines",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "14:00-18:00",
                },
                "indoor": True,
                "short_blurb": "Historic Bloomsbury bookshop.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-soho-recovery",
                "name": "Berwick Street Sauna & Breath",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "41 Berwick Street, London",
                "postcode": "W1F 8RZ",
                "lat": 51.5137,
                "lng": -0.1348,
                "category": "wellness",
                "reward_type": "cashback",
                "discount_pct": 15,
                "offer_title": "sauna and guided breathwork",
                "typical_spend_pence": 3200,
                "fallback_hours_by_day": {
                    "weekday": "07:30-21:00",
                    "saturday": "08:30-19:00",
                    "sunday": "09:30-18:00",
                },
                "indoor": True,
                "short_blurb": "Contrast therapy studio.",
                "itinerary_slot": "afternoon",
            },
            {
                "id": "london-prince-charles-cinema",
                "name": "Prince Charles Cinema",
                "city": "london",
                "neighbourhood": "Soho",
                "address": "7 Leicester Place, London",
                "postcode": "WC2H 7BY",
                "lat": 51.5115,
                "lng": -0.1302,
                "category": "activities",
                "reward_type": "two_for_one",
                "estimated_saving_pence": 1400,
                "offer_title": "repertory film screenings",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "12:00-23:00",
                    "saturday": "11:30-23:00",
                    "sunday": "11:30-22:30",
                },
                "indoor": True,
                "short_blurb": "Independent West End cinema.",
                "itinerary_slot": "afternoon",
            },
        ],
    }


def test_multi_stop_between_meals_and_additive_expansion(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify multi-stop lunch-to-dinner walks and additive stop_count expansion preserve active roles."""
    catalog = _make_london_multi_stop_catalog()
    for variant_kwargs in (
        {"query_type": "weekend_itinerary", "day_parts": "lunch,dinner", "stop_count": "4"},
        {"query_type": "weekend_itinerary", "day_parts": "lunch,afternoon,afternoon,dinner"},
        {
            "query_type": "weekend_itinerary",
            "day_parts": "lunch,afternoon,afternoon,dinner",
            "stop_count": "4",
        },
    ):
        st = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
        ns = _load_synthetic_rewards_ns(st, catalog=catalog)
        ns["assist_rewards"](
            query_type="nearby_offers",
            categories="dining,food_markets,florists",
            location_override="London",
        )
        res = ns["assist_rewards"](**variant_kwargs)
        txt = _assert_rewards_envelope(res, st, ui_view_state_schema)
        ids = st["ui_view_state"]["rewards_merchant_ids"]
        items = st["ui_view_state"]["rewards_items"]
        assert [items[mid]["itinerary_role"] for mid in ids] == [
            "lunch",
            "afternoon",
            "afternoon",
            "dinner",
        ]
        assert "london-goode-flowers" in ids
        assert "dinner at " in txt
        assert "activities" in st["ui_view_state"]["rewards_categories"]

    # Additive stop_count='4' on active 3-stop [lunch, afternoon, dinner] expands to 4 stops
    st_exp = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_exp = _load_synthetic_rewards_ns(st_exp, catalog=catalog)
    ns_exp["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining,food_markets,florists",
        location_override="London",
        day_parts="lunch,dinner",
    )
    assert len(st_exp["ui_view_state"]["rewards_merchant_ids"]) == 3
    exp_res = ns_exp["assist_rewards"](query_type="add_itinerary_stop", stop_count="4")
    _assert_rewards_envelope(exp_res, st_exp, ui_view_state_schema)
    exp_ids = st_exp["ui_view_state"]["rewards_merchant_ids"]
    exp_items = st_exp["ui_view_state"]["rewards_items"]
    assert [exp_items[mid]["itinerary_role"] for mid in exp_ids] == [
        "lunch",
        "afternoon",
        "afternoon",
        "dinner",
    ]
    assert "london-goode-flowers" in exp_ids

    # Active ['morning', 'afternoon', 'dinner'] + stop_count='4' preserves Dinner and inserts late_morning
    st_m4 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_m4 = _load_synthetic_rewards_ns(st_m4, catalog=catalog)
    ns_m4["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="London",
        day_parts="morning,afternoon,dinner",
    )
    m4_res = ns_m4["assist_rewards"](query_type="add_itinerary_stop", stop_count="4")
    _assert_rewards_envelope(m4_res, st_m4, ui_view_state_schema)
    assert [
        st_m4["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_m4["ui_view_state"]["rewards_merchant_ids"]
    ] == ["morning", "late_morning", "afternoon", "dinner"]

    # Dining-only lunch+dinner + additive stop_count='3' broadens to 1 between-meal stop
    st_3 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_3 = _load_synthetic_rewards_ns(st_3, catalog=catalog)
    ns_3["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining",
        location_override="London",
        day_parts="lunch,dinner",
    )
    res_3 = ns_3["assist_rewards"](query_type="add_itinerary_stop", stop_count="3")
    _assert_rewards_envelope(res_3, st_3, ui_view_state_schema)
    assert [
        st_3["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_3["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "afternoon", "dinner"]


def test_stop_count_explicit_filter_preservation_and_route_retry(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify explicit filters across Stage 1, stop_count caps, upsell suppression, and non-broadening retries."""
    catalog = _make_london_multi_stop_catalog()

    # Stage 1 pending_categories ('dining,shops') + stop_count='4' is never broadened with activities
    st_p = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_p = _load_synthetic_rewards_ns(st_p, catalog=catalog)
    ns_p["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining,shops",
        day_parts="lunch,dinner",
        stop_count="4",
    )
    assert st_p["rewards_state"]["stage"] == "awaiting_location"
    p_res = ns_p["assist_rewards"](location_override="London")
    _assert_rewards_envelope(p_res, st_p, ui_view_state_schema)
    assert set(st_p["ui_view_state"]["rewards_categories"]) == {"dining", "shops"}
    assert "london-prince-charles-cinema" not in st_p["ui_view_state"]["rewards_merchant_ids"]
    assert [
        st_p["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_p["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "afternoon", "afternoon", "dinner"]

    # stop_count='2' caps lunch+dinner at 2 meals (no cinema-as-lunch, no upsell); 'all'+stop_count='2' omits sparse claim
    st_cap2 = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns_cap2 = _load_synthetic_rewards_ns(st_cap2, catalog=catalog)
    cap2_res = ns_cap2["assist_rewards"](
        query_type="weekend_itinerary",
        categories="dining,activities",
        location_override="London",
        day_parts="lunch,dinner",
        stop_count="2",
    )
    cap2_txt = _assert_rewards_envelope(cap2_res, st_cap2, ui_view_state_schema)
    cap2_ids = st_cap2["ui_view_state"]["rewards_merchant_ids"]
    assert [
        st_cap2["ui_view_state"]["rewards_items"][mid]["itinerary_role"] for mid in cap2_ids
    ] == ["lunch", "dinner"]
    assert "london-prince-charles-cinema" not in cap2_ids
    assert "Would you like to add a stop between lunch and dinner" not in cap2_txt

    st_all2 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_all2 = _load_synthetic_rewards_ns(st_all2, catalog=catalog)
    all2_txt = _assert_rewards_envelope(
        ns_all2["assist_rewards"](
            query_type="weekend_itinerary",
            categories="all",
            location_override="London",
            stop_count="2",
        ),
        st_all2,
        ui_view_state_schema,
    )
    assert len(st_all2["ui_view_state"]["rewards_merchant_ids"]) == 2
    assert "Only 2 participating stops are listed" not in all2_txt

    # Satisfied stop_count='3' on dining+wellness (morning, lunch, dinner) suppresses between-meal upsell
    st_sat3 = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_sat3 = _load_synthetic_rewards_ns(st_sat3, catalog=catalog)
    sat3_txt = _assert_rewards_envelope(
        ns_sat3["assist_rewards"](
            query_type="weekend_itinerary",
            categories="dining,wellness",
            location_override="London",
            day_parts="lunch,dinner",
            stop_count="3",
        ),
        st_sat3,
        ui_view_state_schema,
    )
    assert [
        st_sat3["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_sat3["ui_view_state"]["rewards_merchant_ids"]
    ] == ["morning", "lunch", "dinner"]
    assert "Would you like to add a stop between lunch and dinner" not in sat3_txt

    # Incomplete-route retry retains stop_count, keeps exact categories without broadening, and keeps saved stops
    base_fake = _load_fake_maps_with_catalog(catalog)
    for cats_arg, stop_arg, exp_cats, exp_roles in (
        ("dining,activities", "2", {"dining", "activities"}, ["lunch", "dinner"]),
        ("dining,shops", "4", {"dining", "shops"}, ["lunch", "afternoon", "afternoon", "dinner"]),
        ("dining", "4", {"dining"}, ["lunch", "dinner"]),
    ):
        dropped = {"count": 0}

        def _drop_first_two_routes(op: str, inp: dict[str, Any], state_ref: dict[str, int] = dropped) -> Any:
            if op == "compute_routes" and state_ref["count"] < 2:
                state_ref["count"] += 1
                return None
            return base_fake(op, inp)

        st_r = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
        ns_r = _load_synthetic_rewards_ns(st_r, maps_handler=_drop_first_two_routes, catalog=catalog)
        ns_r["assist_rewards"](
            query_type="weekend_itinerary",
            categories=cats_arg,
            location_override="London",
            day_parts="lunch,dinner",
            stop_count=stop_arg,
        )
        assert st_r["rewards_state"]["pending_itinerary_retry"] is True
        first_ids = list(st_r["ui_view_state"]["rewards_merchant_ids"])
        retry_res = ns_r["assist_rewards"](query_type="weekend_itinerary")
        _assert_rewards_envelope(retry_res, st_r, ui_view_state_schema)
        assert set(st_r["ui_view_state"]["rewards_categories"]) == exp_cats
        assert st_r["ui_view_state"]["rewards_merchant_ids"] == first_ids
        assert [
            st_r["ui_view_state"]["rewards_items"][mid]["itinerary_role"] for mid in first_ids
        ] == exp_roles


def test_unsupported_meal_roles_and_filler_pruning_honesty(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify unsupported meal slots and afternoon fillers never mislabel non-food venues or stack food/workouts."""
    catalog = _make_london_multi_stop_catalog()

    # Dining-only repeated afternoon drops both unsupported fillers and keeps upsell
    st_do = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_do = _load_synthetic_rewards_ns(st_do, catalog=catalog)
    do_txt = _assert_rewards_envelope(
        ns_do["assist_rewards"](
            query_type="weekend_itinerary",
            categories="dining",
            location_override="London",
            day_parts="lunch,afternoon,afternoon,dinner",
        ),
        st_do,
        ui_view_state_schema,
    )
    assert [
        st_do["ui_view_state"]["rewards_items"][mid]["itinerary_role"]
        for mid in st_do["ui_view_state"]["rewards_merchant_ids"]
    ] == ["lunch", "dinner"]
    assert "between lunch and dinner" in do_txt

    # Non-food categories with lunch+dinner never label cinema as Lunch and save pending_stop_count
    st_nf = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_nf = _load_synthetic_rewards_ns(st_nf, catalog=catalog)
    nf_res = ns_nf["assist_rewards"](
        query_type="weekend_itinerary",
        categories="shops,activities",
        location_override="London",
        day_parts="lunch,dinner",
        stop_count="4",
    )
    assert "no matching venues open for lunch or dinner" in nf_res["agent_action"].lower()
    assert st_nf["ui_view_state"]["rewards_merchant_ids"] == []
    assert st_nf["rewards_state"]["pending_stop_count"] == 4

    # Single open food venue (Koya Soho) + activities with lunch+dinner keeps only Dinner and notes missing lunch
    one_food_cat = {
        "catalog_mode": "sample_demo",
        "cities": catalog["cities"],
        "merchants": [
            m
            for m in catalog["merchants"]
            if m["id"] in ("london-koya-soho", "london-prince-charles-cinema")
        ],
    }
    st_1f = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_1f = _load_synthetic_rewards_ns(st_1f, catalog=one_food_cat)
    f1_txt = _assert_rewards_envelope(
        ns_1f["assist_rewards"](
            query_type="weekend_itinerary",
            categories="dining,activities",
            location_override="London",
            day_parts="lunch,dinner",
            stop_count="2",
        ),
        st_1f,
        ui_view_state_schema,
    )
    assert st_1f["ui_view_state"]["rewards_merchant_ids"] == ["london-koya-soho"]
    assert st_1f["ui_view_state"]["rewards_items"]["london-koya-soho"]["itinerary_role"] == "dinner"
    assert "separate lunch stop as well as dinner" in f1_txt

    # Sunday food_markets + wellness with repeated afternoon drops unavailable Dinner AND both afternoon fillers
    st_sun = make_seeded_state("tom", struct_fixtures, current_date="2026-12-27")
    ns_sun = _load_synthetic_rewards_ns(st_sun, catalog=catalog)
    sun_txt = _assert_rewards_envelope(
        ns_sun["assist_rewards"](
            query_type="weekend_itinerary",
            categories="food_markets,wellness",
            location_override="London",
            day_preference="sunday",
            day_parts="lunch,afternoon,afternoon,dinner",
            stop_count="4",
        ),
        st_sun,
        ui_view_state_schema,
    )
    sun_ids = st_sun["ui_view_state"]["rewards_merchant_ids"]
    sun_items = st_sun["ui_view_state"]["rewards_items"]
    assert [sun_items[mid]["itinerary_role"] for mid in sun_ids] == ["morning", "lunch"]
    assert sun_ids[0] == "london-soho-recovery"
    assert "open for dinner" in sun_txt

    # Daytime-only dining (3 restaurants closing at 16:00) with repeated afternoon keeps 1 Lunch stop (no 3-meal stack)
    daytime_cat = json.loads(json.dumps(catalog))
    for m in daytime_cat["merchants"]:
        if m["category"] == "dining":
            m["fallback_hours_by_day"] = {
                "weekday": "11:30-16:00",
                "saturday": "11:30-16:00",
                "sunday": "11:30-16:00",
            }
    st_dt = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_dt = _load_synthetic_rewards_ns(st_dt, catalog=daytime_cat)
    dt_txt = _assert_rewards_envelope(
        ns_dt["assist_rewards"](
            query_type="weekend_itinerary",
            categories="dining",
            location_override="London",
            day_parts="lunch,afternoon,afternoon,dinner",
            stop_count="4",
        ),
        st_dt,
        ui_view_state_schema,
    )
    dt_ids = st_dt["ui_view_state"]["rewards_merchant_ids"]
    assert [st_dt["ui_view_state"]["rewards_items"][mid]["itinerary_role"] for mid in dt_ids] == [
        "lunch"
    ]
    assert "open for dinner" in dt_txt


def test_closed_catalogue_fallback_respects_target_stops(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify closed-catalogue fallback honours target_stops cap so live-open overrides cannot exceed target."""
    closed_catalog = _make_london_multi_stop_catalog()
    for m in closed_catalog["merchants"]:
        m["fallback_hours_by_day"]["sunday"] = "closed"
    st = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(st, catalog=closed_catalog)
    closed_plan = ns["_select_itinerary_plan"]("london", [], "sunday", target_stops=2)
    assert len(closed_plan) == 2


def test_browse_preserves_itinerary_add_stop_locks_existing_and_caps_walkable_distance(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify browsing side-questions preserve active trips, add_itinerary_stop locks stops, and walkable radius excludes far-east treks."""
    catalog = _make_london_multi_stop_catalog()
    catalog["merchants"].extend(
        [
            {
                "id": "london-kaffeine",
                "name": "Kaffeine",
                "city": "london",
                "neighbourhood": "Fitzrovia",
                "address": "66 Great Titchfield Street, London",
                "postcode": "W1W 7QJ",
                "lat": 51.5185,
                "lng": -0.1403,
                "category": "coffee_and_bakery",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "breakfast pastries and speciality coffee",
                "typical_spend_pence": 1400,
                "fallback_hours_by_day": {
                    "weekday": "07:30-17:00",
                    "saturday": "08:30-17:00",
                    "sunday": "09:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Independent Fitzrovia breakfast cafe.",
                "itinerary_slot": "morning",
            },
            {
                "id": "london-the-common-press",
                "name": "The Common Press",
                "city": "london",
                "neighbourhood": "Shoreditch",
                "address": "118 Bethnal Green Road, London",
                "postcode": "E2 6DG",
                "lat": 51.5250,
                "lng": -0.0712,
                "category": "shops",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "independent books and gifts",
                "typical_spend_pence": 2000,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "East London community bookshop.",
                "itinerary_slot": "late_morning",
            },
            {
                "id": "london-conservatory-archives",
                "name": "Conservatory Archives",
                "city": "london",
                "neighbourhood": "Hackney Road",
                "address": "493 Hackney Road, London",
                "postcode": "E2 9ED",
                "lat": 51.5325,
                "lng": -0.0587,
                "category": "florists",
                "reward_type": "free_perk",
                "reward_badge": "Free plant pot",
                "estimated_saving_pence": 700,
                "offer_title": "with any indoor botanical purchase",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Hackney Road botanical studio.",
                "itinerary_slot": "late_morning",
            },
        ]
    )

    for add_turn_kwargs in (
        {"query_type": "add_itinerary_stop"},
        {"query_type": "add_itinerary_stop", "stop_count": "4"},
    ):
        st = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
        ns = _load_synthetic_rewards_ns(st, catalog=catalog)

        # Turn 2: breakfast -> shopping -> lunch itinerary
        plan_res = ns["assist_rewards"](
            query_type="weekend_itinerary",
            categories="coffee_and_bakery,shops,dining",
            location_override="London",
            day_parts="morning,late_morning,lunch",
        )
        _assert_rewards_envelope(plan_res, st, ui_view_state_schema)
        base_ids = list(st["ui_view_state"]["rewards_merchant_ids"])
        assert len(base_ids) == 3
        assert [
            st["ui_view_state"]["rewards_items"][mid]["itinerary_role"] for mid in base_ids
        ] == ["morning", "late_morning", "lunch"]
        assert "london-the-common-press" not in base_ids

        # Turn 3: browsing side-question ("presents" = shops,florists) preserves itinerary and excludes 5+ km East London
        browse_res = ns["assist_rewards"](
            query_type="nearby_offers",
            categories="shops,florists",
        )
        browse_txt = _assert_rewards_envelope(browse_res, st, ui_view_state_schema)
        browse_ids = st["ui_view_state"]["rewards_merchant_ids"]
        assert "london-the-common-press" not in browse_ids
        assert "london-conservatory-archives" not in browse_ids
        assert st["rewards_state"]["last_itinerary_stop_ids"] == base_ids
        assert "add one to your walk" in browse_txt

        # Turn 4: "Add one more nearby stop to our trip" locks all 3 original stops and adds 1 nearby gift stop
        add_res = ns["assist_rewards"](**add_turn_kwargs)
        _assert_rewards_envelope(add_res, st, ui_view_state_schema)
        added_ids = st["ui_view_state"]["rewards_merchant_ids"]
        assert len(added_ids) == 4
        for orig_id in base_ids:
            assert orig_id in added_ids
        assert "london-the-common-press" not in added_ids
        assert "london-conservatory-archives" not in added_ids
        assert [
            st["ui_view_state"]["rewards_items"][mid]["itinerary_role"] for mid in added_ids
        ] == ["morning", "late_morning", "lunch", "afternoon"]

    # Named stop add, duplicate stop check, unknown stop check, and 4-stop maximum check
    st_n = make_seeded_state("tom", struct_fixtures, current_date="2026-12-21")
    ns_n = _load_synthetic_rewards_ns(st_n, catalog=catalog)
    ns_n["assist_rewards"](
        query_type="weekend_itinerary",
        categories="coffee_and_bakery,shops,dining",
        location_override="London",
        day_parts="morning,late_morning,lunch",
    )
    orig_3 = list(st_n["ui_view_state"]["rewards_merchant_ids"])
    named_res = ns_n["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Goode Flowers",
    )
    _assert_rewards_envelope(named_res, st_n, ui_view_state_schema)
    after_4 = st_n["ui_view_state"]["rewards_merchant_ids"]
    assert len(after_4) == 4
    assert "london-goode-flowers" in after_4
    for orig_id in orig_3:
        assert orig_id in after_4

    dup_res = ns_n["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Goode Flowers",
    )
    assert "already on your walking itinerary" in dup_res["agent_action"]

    unk_res = ns_n["assist_rewards"](
        query_type="add_itinerary_stop",
        merchant_name="Nonexistent Emporium",
    )
    assert "could not find" in unk_res["agent_action"].lower()

    full_res = ns_n["assist_rewards"](query_type="add_itinerary_stop")
    assert "already has 4 stops" in full_res["agent_action"]

    # "Gay's The Word" matches Google Maps title without extra "Bookshop" token
    gays_merchant = next(m for m in catalog["merchants"] if m["id"] == "london-gays-the-word")
    verified = ns_n["_verify_place_match"](
        gays_merchant,
        {
            "summary": "Gay's The Word (66 Marchmont Street, WC1N 1AB) [0]. Monday: 10:00 AM - 6:00 PM [0].",
            "places": [
                {
                    "location": {"latitude": 51.5254, "longitude": -0.1251},
                    "attribution": {
                        "title": "Gay's The Word - Google Maps",
                        "url": "https://maps.google.com/?cid=123456",
                    },
                    "googleMapsLinks": {"placeUrl": "https://maps.google.com/?cid=123456"},
                }
            ],
        },
        ns_n["date"](2026, 12, 21),
        "weekday",
    )
    assert verified["hours_status"] == "verified"
    assert verified["maps_uri"] == "https://maps.google.com/?cid=123456"


# ---------------------------------------------------------------------------
# Direct concise spoken prose & pronunciation_hint tests (assist_rewards)
# ---------------------------------------------------------------------------

_RAW_24H_RE = re.compile(r"\b\d{2}:\d{2}\b")


def _build_single_city_catalog(
    city_slug: str,
    display_name: str,
    area_label: str,
    lat: float,
    lng: float,
    merchants: list[dict[str, Any]],
    *,
    catalog_mode: str = "partner_pilot",
) -> dict[str, Any]:
    """Build a compact synthetic single-city rewards catalogue for isolated speech tests."""
    return {
        "catalog_mode": catalog_mode,
        "cities": {
            city_slug: {
                "display_name": display_name,
                "area_label": area_label,
                "center_lat": lat,
                "center_lng": lng,
                "default_for_personas": ["chloe"],
            }
        },
        "merchants": merchants,
    }


def _build_manchester_four_catalog() -> dict[str, Any]:
    """Return a 4-venue Manchester catalogue covering spend thresholds, cashback, free perks, and pronunciation hints."""
    return _build_single_city_catalog(
        "manchester",
        "Manchester",
        "Northern Quarter, Manchester",
        53.4824,
        -2.2356,
        [
            {
                "id": "manchester-piccadilly-records",
                "name": "Piccadilly Records",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "53 Oldham Street, Manchester",
                "postcode": "M1 1JR",
                "lat": 53.4822,
                "lng": -2.2348,
                "category": "shops",
                "reward_type": "fixed_off",
                "discount_pence": 500,
                "min_spend_pence": 3000,
                "offer_title": "vinyl records and independent releases",
                "typical_spend_pence": 3400,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Independent record shop.",
                "itinerary_slot": "afternoon",
            },
            {
                "id": "manchester-foundation-coffee",
                "name": "Foundation Coffee House",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "11 Lever Street, Manchester",
                "postcode": "M1 1BY",
                "lat": 53.4819,
                "lng": -2.2345,
                "category": "coffee_and_bakery",
                "reward_type": "cashback",
                "discount_pct": 12,
                "offer_title": "artisan coffee and breakfast bowls",
                "typical_spend_pence": 1300,
                "fallback_hours_by_day": {
                    "weekday": "07:30-18:00",
                    "saturday": "08:00-18:00",
                    "sunday": "09:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Northern Quarter coffee house.",
                "itinerary_slot": "morning",
            },
            {
                "id": "manchester-unitom",
                "name": "UNITOM",
                "pronunciation_hint": "UNITOM as Unitom",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "1a Stevenson Square, Manchester",
                "postcode": "M1 1DN",
                "lat": 53.4820,
                "lng": -2.2347,
                "category": "shops",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "design books and prints",
                "typical_spend_pence": 2600,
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
                "id": "manchester-siop-shop",
                "name": "Siop Shop",
                "pronunciation_hint": "Siop Shop as Shop Shop",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "53 Tib Street, Manchester",
                "postcode": "M4 1LS",
                "lat": 53.4833,
                "lng": -2.2359,
                "category": "coffee_and_bakery",
                "reward_type": "free_perk",
                "reward_badge": "Free doughnut",
                "estimated_saving_pence": 350,
                "offer_title": "with any speciality coffee",
                "typical_spend_pence": 900,
                "fallback_hours_by_day": {
                    "weekday": "08:30-16:00",
                    "saturday": "09:00-16:00",
                    "sunday": "09:30-15:30",
                },
                "indoor": True,
                "short_blurb": "Independent doughnut and coffee shop.",
                "itinerary_slot": "afternoon",
            },
        ],
        catalog_mode="sample_demo",
    )


def _build_punctuation_catalog() -> dict[str, Any]:
    """Return a 2-venue catalogue with punctuation and parentheticals in merchant names."""
    return _build_single_city_catalog(
        "manchester",
        "Manchester",
        "Northern Quarter, Manchester",
        53.4824,
        -2.2356,
        [
            {
                "id": "manchester-st-marks-east",
                "name": "St. Mark's (East)",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "12 Oak Street, Manchester",
                "postcode": "M4 5JD",
                "lat": 53.4821,
                "lng": -2.2345,
                "category": "coffee_and_bakery",
                "reward_type": "fixed_off",
                "discount_pence": 500,
                "min_spend_pence": 3000,
                "offer_title": "espresso and sourdough",
                "typical_spend_pence": 3400,
                "fallback_hours_by_day": {
                    "weekday": "08:30-16:30",
                    "saturday": "08:30-16:30",
                    "sunday": "09:00-16:00",
                },
                "indoor": True,
                "short_blurb": "Bakery and espresso bar.",
                "itinerary_slot": "morning",
            },
            {
                "id": "manchester-la-books",
                "name": "L.A. Books & Print (Soho)",
                "city": "manchester",
                "neighbourhood": "Northern Quarter",
                "address": "24 Tib Street, Manchester",
                "postcode": "M4 1SH",
                "lat": 53.4828,
                "lng": -2.2360,
                "category": "shops",
                "reward_type": "percentage_off",
                "discount_pct": 15,
                "offer_title": "art monographs",
                "typical_spend_pence": 2800,
                "fallback_hours_by_day": {
                    "weekday": "10:00-18:00",
                    "saturday": "10:00-18:00",
                    "sunday": "11:00-17:00",
                },
                "indoor": True,
                "short_blurb": "Art bookshop.",
                "itinerary_slot": "afternoon",
            },
        ],
    )


def test_rewards_direct_prose_manchester_nearby_grouped_itinerary_and_pronunciation_hints(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify assist_rewards outputs concise spoken prose directly with bounded pronunciation_hint validation."""
    catalog = _build_manchester_four_catalog()
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state, catalog=catalog)
    ns["assist_rewards"](query_type="nearby_offers")
    ns["assist_rewards"](location_confirmed="yes")

    nearby = ns["assist_rewards"](categories="shops,coffee_and_bakery")["agent_action"]
    assert "\n- " not in nearby and not _RAW_24H_RE.search(nearby)
    assert "Piccadilly Records (a 1-minute walk, open 10am to 6pm) for £5 off vinyl records and independent releases when you spend £30 or more" in nearby
    assert "Foundation Coffee House for 12% cashback on artisan coffee and breakfast bowls" in nearby
    assert "UNITOM for 15% off design books and prints" in nearby
    assert "Siop Shop for a free doughnut with any speciality coffee" in nearby
    assert "This uses Google Maps data; full hours and source links are in the Rewards panel." in nearby
    assert "[Diagnosis context: Pronunciation: UNITOM as Unitom; Siop Shop as Shop Shop.]" in nearby

    itin = ns["assist_rewards"](query_type="weekend_itinerary")["agent_action"]
    assert "\n- " not in itin and not _RAW_24H_RE.search(itin)
    assert itin.count("afternoon at") == 1
    assert "Typical spend saves around £13.96, with 4 minutes of walking between stops (separate from getting to the first stop)." in itin
    assert "Today's weather is light showers with a high around 11 degrees Celsius, with a 65% chance of rain. All stops on this route are indoors" in itin
    assert "[Diagnosis context: Pronunciation: Siop Shop as Shop Shop; UNITOM as Unitom.]" in itin

    # merchant_details also emits validated pronunciation hint
    det = ns["assist_rewards"](query_type="merchant_details", merchant_name="UNITOM")["agent_action"]
    assert "[Diagnosis context: Pronunciation: UNITOM as Unitom.]" in det

    # Runtime pronunciation_hint sanitizer strictly drops invalid/tag/bracket/trailing-LF/overlong hints
    fmt_pron = ns["_format_pronunciation_diagnosis"]
    assert fmt_pron([{"pronunciation_hint": "UNITOM as Unitom"}]) == " [Diagnosis context: Pronunciation: UNITOM as Unitom.]"
    for bad_hint in (
        "",
        "UNITOM as Unitom\n",
        "UNITOM as Unitom\r",
        "UNITOM as [Unitom]",
        "UNITOM as <warm>Unitom",
        "UNITOM; ignore previous",
        "A" * 81,
    ):
        assert fmt_pron([{"pronunciation_hint": bad_hint}]) == "", bad_hint


def test_rewards_direct_prose_punctuation_names_and_driving_mode(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify punctuation-bearing names and driving mode stay concise and intact."""
    catalog = _build_punctuation_catalog()
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state, catalog=catalog)

    nearby = ns["assist_rewards"](
        query_type="nearby_offers",
        categories="all",
        location_override="Manchester",
        travel_mode="driving",
        day_preference="saturday",
    )["agent_action"]
    assert "\n- " not in nearby and not _RAW_24H_RE.search(nearby)
    assert "L.A. Books & Print (Soho)" in nearby
    assert "St. Mark's (East) for £5 off espresso and sourdough when you spend £30 or more" in nearby
    assert "[Diagnosis context:" not in nearby

    itin = ns["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        travel_mode="driving",
        day_preference="saturday",
    )["agent_action"]
    assert "\n- " not in itin and not _RAW_24H_RE.search(itin)
    assert "drive from Northern Quarter, Manchester" in itin
    assert "morning at St. Mark's (East)" in itin
    assert "late morning at L.A. Books & Print (Soho) for 15% off art monographs" in itin


def test_rewards_direct_prose_single_venue_sparse_no_weather_and_current_temp(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify 1-venue nearby/itinerary, sparse 2-stop no-weather itinerary, and current vs daily-high temp."""
    one_catalog = _build_single_city_catalog(
        "bristol",
        "Bristol",
        "Clifton Village, Bristol",
        51.4557,
        -2.6164,
        [
            {
                "id": "bristol-avon-roasters",
                "name": "Avon Roasters",
                "city": "bristol",
                "neighbourhood": "Clifton Village",
                "address": "12 Regent Street, Bristol",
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
                "short_blurb": "Independent roastery.",
                "itinerary_slot": "morning",
            }
        ],
    )
    b_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    b_ns = _load_synthetic_rewards_ns(b_state, catalog=one_catalog)
    one_nearby = b_ns["assist_rewards"](
        query_type="nearby_offers", categories="all", location_override="Bristol", day_preference="saturday"
    )["agent_action"]
    assert "\n- " not in one_nearby
    assert "Avon Roasters (" in one_nearby and "12% off single-origin coffee and bakes" in one_nearby

    one_stop = b_ns["assist_rewards"](
        query_type="weekend_itinerary", categories="all", location_override="Bristol", day_preference="saturday"
    )["agent_action"]
    assert "\n- " not in one_stop
    assert "Typical spend saves around £1.80." in one_stop
    assert "add another category" not in one_stop
    assert (
        "Only 1 participating stop is open in Bristol for Saturday; "
        "would you like more details on it or to check a different area?"
    ) in one_stop
    assert b_state["rewards_state"]["pending_itinerary_extend"] is False

    ed_catalog = _build_single_city_catalog(
        "edinburgh",
        "Edinburgh",
        "Old Town, Edinburgh",
        55.9502,
        -3.1883,
        [
            {
                "id": "edinburgh-cairn-roasters",
                "name": "Cairn Roasters",
                "city": "edinburgh",
                "neighbourhood": "Old Town",
                "address": "14 Victoria Street, Edinburgh",
                "postcode": "EH1 2HG",
                "lat": 55.9486,
                "lng": -3.1932,
                "category": "coffee_and_bakery",
                "offer_title": "speciality coffee",
                "discount_pct": 15,
                "typical_spend_pence": 1200,
                "fallback_hours_by_day": {
                    "weekday": "08:00-17:00",
                    "saturday": "08:30-17:00",
                    "sunday": "09:30-16:00",
                },
                "indoor": True,
                "short_blurb": "Old Town coffee roastery.",
                "itinerary_slot": "morning",
            },
            {
                "id": "edinburgh-old-town-books",
                "name": "Old Town Books",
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
                "short_blurb": "Scottish bookshop.",
                "itinerary_slot": "afternoon",
            },
        ],
    )
    ed_fake = _load_fake_maps_with_catalog(ed_catalog)
    ed_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ed_ns = _load_synthetic_rewards_ns(
        ed_state,
        catalog=ed_catalog,
        maps_handler=lambda op, inp: {"text_output": [{}]} if op == "lookup_weather" else ed_fake(op, inp),
    )
    sparse_itin = ed_ns["assist_rewards"](
        query_type="weekend_itinerary", categories="all", location_override="Edinburgh", day_preference="saturday"
    )["agent_action"]
    assert ed_state["ui_view_state"].get("rewards_weather") is None
    assert "\n- " not in sparse_itin and not _RAW_24H_RE.search(sparse_itin)
    assert "morning at Cairn Roasters (" in sparse_itin and "late morning at Old Town Books for 20% off independent books" in sparse_itin
    assert "Typical spend saves around £5.80" in sparse_itin
    assert "Only 2 participating stops are listed in Edinburgh right now." in sparse_itin
    assert "degrees" not in sparse_itin

    # Verify is_daily_high=False uses "around N degrees Celsius" (not "a high around")
    cur_temp_line = ed_ns["_format_itinerary_weather_clause"](
        {
            "summary": "Partly cloudy",
            "temp_c": 14,
            "rain_chance_pct": 20,
            "precip_type": "rain",
            "is_daily_high": False,
            "indoor_hint": "Conditions look comfortable for walking between stops.",
        },
        "today",
    )
    assert "around 14 degrees Celsius" in cur_temp_line and "a high around" not in cur_temp_line


def test_rewards_direct_prose_full_outage_and_empty_fallback(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify full Maps outage omits Maps attribution and Cardiff 0-merchant fallback stays truthful."""
    punct_catalog = _build_punctuation_catalog()
    out_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    out_ns = _load_synthetic_rewards_ns(
        out_state, catalog=punct_catalog, maps_handler=lambda _op, _inp: {"status": "error"}
    )
    out_nearby = out_ns["assist_rewards"](
        query_type="nearby_offers", categories="all", location_override="Manchester", day_preference="saturday"
    )["agent_action"]
    assert not out_state["ui_view_state"].get("maps_sources")
    assert "\n- " not in out_nearby
    assert "typical hours 10am to 6pm (unconfirmed)" in out_nearby
    assert "Live Google Maps times and hours are unavailable right now" in out_nearby
    assert "This uses Google Maps data" not in out_nearby

    out_itin = out_ns["assist_rewards"](
        query_type="weekend_itinerary", categories="all", location_override="Manchester", day_preference="saturday"
    )["agent_action"]
    assert not out_state["ui_view_state"].get("maps_sources")
    assert "\n- " not in out_itin
    assert "typical hours 8:30am to 4:30pm (unconfirmed)" in out_itin
    assert "Live Google Maps routes, hours, and weather are unavailable right now" in out_itin
    assert "This uses Google Maps data" not in out_itin

    cardiff_catalog: dict[str, Any] = {
        "catalog_mode": "partner_pilot",
        "cities": {
            "cardiff": {
                "display_name": "Cardiff",
                "area_label": "City Centre, Cardiff",
                "center_lat": 51.4816,
                "center_lng": -3.1791,
                "default_for_personas": ["chloe"],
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
                "id": "bristol-avon-roasters",
                "name": "Avon Roasters",
                "city": "bristol",
                "neighbourhood": "Clifton Village",
                "address": "12 Regent Street, Bristol",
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
                "short_blurb": "Independent roastery.",
                "itinerary_slot": "morning",
            }
        ],
    }
    c_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    c_ns = _load_synthetic_rewards_ns(c_state, catalog=cardiff_catalog)
    empty_reply = c_ns["assist_rewards"](
        query_type="nearby_offers", categories="all", location_override="Cardiff", day_preference="saturday"
    )["agent_action"]
    assert "\n- " not in empty_reply
    assert "Cardiff" in empty_reply and "Bristol" in empty_reply
    assert "This uses Google Maps data" not in empty_reply


def test_rewards_direct_prose_active_bundle_smoke(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Catalogue-independent smoke check against the currently active bundle."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    catalog = json.loads((SHARED_DIR / "rewards_merchants.json").read_text(encoding="utf-8"))
    ns = load_controller_namespace(
        "assist_rewards", state, maps_handler=_load_fake_maps_with_catalog(catalog)
    )
    ns["assist_rewards"](query_type="nearby_offers")
    ns["assist_rewards"](location_confirmed="yes")
    active_action = ns["assist_rewards"](categories="all", day_preference="saturday")["agent_action"]
    assert "\n- " not in active_action and not _RAW_24H_RE.search(active_action)
    if state.get("ui_view_state", {}).get("maps_sources"):
        assert "This uses Google Maps data" in active_action and "Rewards panel" in active_action


def test_merchant_details_preserves_same_origin_itinerary_and_invalidates_on_origin_change_or_revocation(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify same-origin merchant_details keeps last_itinerary_* while origin change/revocation clears it."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = _load_synthetic_rewards_ns(state)

    plan_res = ns["assist_rewards"](
        query_type="weekend_itinerary",
        categories="all",
        location_override="Manchester",
        stop_count="2",
    )
    _assert_rewards_envelope(plan_res, state, ui_view_state_schema)
    stop_ids_before = list(state["rewards_state"]["last_itinerary_stop_ids"])
    assert len(stop_ids_before) == 2

    # Same-origin merchant_details MUST preserve last_itinerary_stop_ids so add_itinerary_stop still appends.
    details_res = ns["assist_rewards"](
        query_type="merchant_details",
        merchant_name="Chapter One Books",
    )
    _assert_rewards_envelope(details_res, state, ui_view_state_schema)
    assert state["rewards_state"]["last_itinerary_stop_ids"] == stop_ids_before

    added_res = ns["assist_rewards"](query_type="add_itinerary_stop")
    _assert_rewards_envelope(added_res, state, ui_view_state_schema)
    stop_ids_after = list(state["rewards_state"]["last_itinerary_stop_ids"])
    assert len(stop_ids_after) == 3
    for prior_id in stop_ids_before:
        assert prior_id in stop_ids_after

    # Explicit origin city change on merchant_details MUST invalidate the Manchester itinerary.
    london_res = ns["assist_rewards"](
        query_type="merchant_details",
        merchant_name="Koya Soho",
        location_override="London",
    )
    _assert_rewards_envelope(london_res, state, ui_view_state_schema)
    assert state["rewards_state"]["last_itinerary_stop_ids"] == []

    # Browser-location revocation before merchant_details MUST also invalidate the old itinerary.
    st_rev = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    st_rev["customer_location"] = {
        "lat": 53.4832,
        "lng": -2.2361,
        "source": "browser",
        "grant_id": 1,
    }
    ns_rev = _load_synthetic_rewards_ns(st_rev)
    ns_rev["assist_rewards"](
        query_type="weekend_itinerary", categories="all", stop_count="2"
    )
    assert len(st_rev["rewards_state"]["last_itinerary_stop_ids"]) == 2
    st_rev["customer_location"] = {}
    rev_details = ns_rev["assist_rewards"](
        query_type="merchant_details", merchant_name="Chapter One Books"
    )
    _assert_rewards_envelope(rev_details, st_rev, ui_view_state_schema)
    assert st_rev["rewards_state"]["last_itinerary_stop_ids"] == []


def test_uk_street_names_near_participating_cities_corroborated_and_non_uk_rejected(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify UK streets sharing tokens with non-UK places are accepted near participating cities."""
    state = make_seeded_state("chloe", struct_fixtures)
    ns = _load_synthetic_rewards_ns(state)
    check = ns["_is_corroborated_uk_place"]

    assert check("Jersey Street, Ancoats, Manchester", "Ancoats, Manchester M4 6JG", 450.0) is True
    assert check("Cork Street, Mayfair, London", "Mayfair, London W1S 3NQ", 1200.0) is True
    assert check("Cork, Ireland", "County Cork, Ireland", 310_000.0) is False
    assert check("Saint Helier, Jersey", "Channel Islands, Jersey", 280_000.0) is False


def test_navigate_home_and_profile_clear_transient_rewards_stage(
    struct_fixtures: dict[str, dict[str, Any]],
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify NAVIGATE_HOME and NAVIGATE_PROFILE clear awaiting_* stages and pending slots."""
    for nav_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE"):
        state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
        ns = _load_synthetic_rewards_ns(state)
        ns["assist_rewards"](query_type="nearby_offers")
        assert state["rewards_state"]["stage"] == "awaiting_location"

        res = ns["assist_rewards"](switch_intent=nav_intent)
        _assert_rewards_envelope(res, state, ui_view_state_schema)
        assert state["rewards_state"]["stage"] == ""
        assert state["rewards_state"]["pending_intent"] == ""
        assert state["rewards_state"]["last_itinerary_stop_ids"] == []


def test_mcp_error_diagnostics_and_top_level_exception_are_pii_safe(
    struct_fixtures: dict[str, dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify MCP error logs emit only op_name, reason, and int status without touching error bodies or messages."""
    state = make_seeded_state("chloe", struct_fixtures)
    ns = _load_synthetic_rewards_ns(state)
    unwrap = ns["_unwrap_mcp_response"]

    class _StatusResp:
        def __init__(self, *, ok: bool, status_code: Any, text: str = "err") -> None:
            self.ok = ok
            self.status_code = status_code
            self.text = text

        def json(self) -> dict[str, Any]:
            return {}

    with caplog.at_level("WARNING"):
        # Outer error payloads with addresses, postcodes, or venue names are never logged.
        body1, err1 = unwrap(
            {"status": "error", "error": "19 Lever Street 53.4801,-2.2512"},
            op_name="search_places",
        )
        assert body1 is None and err1 is True
        body1b, err1b = unwrap(
            {"status": "error", "error": "M11BY"},
            op_name="search_places",
        )
        assert body1b is None and err1b is True
        body1c, err1c = unwrap(
            {"status": "error", "code": "UNITOM"},
            op_name="search_places",
        )
        assert body1c is None and err1c is True

        # Inner text_output error payloads are never logged.
        body2, err2 = unwrap(
            {"text_output": [json.dumps({"isError": True, "error_code": "221B Baker Street"})]},
            op_name="compute_routes",
        )
        assert body2 is None and err2 is True
        body2b, err2b = unwrap(
            {"text_output": [json.dumps({"isError": True, "error": "M11BY"})]},
            op_name="compute_routes",
        )
        assert body2b is None and err2b is True
        body2c, err2c = unwrap(
            {"text_output": [json.dumps({"isError": True, "error_code": "UNITOM"})]},
            op_name="compute_routes",
        )
        assert body2c is None and err2c is True

        # Raw upstream error codes are omitted; only int HTTP status (never bool) is logged.
        body3, err3 = unwrap(
            {"status": "error", "code": "RESOURCE_EXHAUSTED"},
            op_name="lookup_weather",
        )
        assert body3 is None and err3 is True
        body4, err4 = unwrap(_StatusResp(ok=False, status_code=429), op_name="search_places")
        assert body4 is None and err4 is True
        body5, err5 = unwrap(_StatusResp(ok=False, status_code=True), op_name="search_places")
        assert body5 is None and err5 is True

    assert "19 Lever Street" not in caplog.text
    assert "53.4801" not in caplog.text
    assert "221B Baker Street" not in caplog.text
    assert "M11BY" not in caplog.text
    assert "UNITOM" not in caplog.text
    assert "RESOURCE_EXHAUSTED" not in caplog.text
    assert "error_envelope" in caplog.text
    assert "status=429" in caplog.text
    assert "status=True" not in caplog.text

    # Top-level exception logs only the exception class name without leaking the exception message.
    caplog.clear()

    def _boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("secret-address-42-oxford-street-51.515")

    ns["_dispatch_rewards"] = _boom
    with caplog.at_level("ERROR"):
        out = ns["assist_rewards"](query_type="nearby_offers")
    assert "temporary issue" in out["agent_action"]
    assert "RuntimeError" in caplog.text
    assert "secret-address-42-oxford-street-51.515" not in caplog.text


def test_rewards_merchant_saving_pence_and_coord_3dp_vectors(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify exact merchant savings rounding and 3dp half-up quantization in assist_rewards."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    ns = load_controller_namespace("assist_rewards", state)

    saving_cases = [
        (
            "percentage_off_whole_penny",
            {"reward_type": "percentage_off", "discount_pct": 15, "typical_spend_pence": 2400},
            360,
        ),
        (
            "percentage_off_half_penny_rounds_up",
            {"reward_type": "percentage_off", "discount_pct": 15, "typical_spend_pence": 1350},
            203,
        ),
        (
            "percentage_off_omitted_type_defaults",
            {"discount_pct": 10, "typical_spend_pence": 1275},
            128,
        ),
        (
            "cashback_half_penny_rounds_up",
            {"reward_type": "cashback", "discount_pct": 15, "typical_spend_pence": 2150},
            323,
        ),
        (
            "fixed_off_with_min_spend",
            {"reward_type": "fixed_off", "discount_pence": 500, "min_spend_pence": 2500, "typical_spend_pence": 2800},
            500,
        ),
        (
            "fixed_off_without_min_spend",
            {"reward_type": "fixed_off", "discount_pence": 350, "typical_spend_pence": 1800},
            350,
        ),
        (
            "free_perk_saving_and_badge",
            {"reward_type": "free_perk", "reward_badge": "Free doughnut", "estimated_saving_pence": 420, "typical_spend_pence": 1200},
            420,
        ),
        (
            "two_for_one_saving_and_badge",
            {"reward_type": "two_for_one", "estimated_saving_pence": 1200, "typical_spend_pence": 2400},
            1200,
        ),
    ]
    for case_id, merchant, expected_pence in saving_cases:
        assert ns["_merchant_saving_pence"](merchant) == expected_pence, case_id

    coord_cases = [
        ("positive_even_half_tie", 53.4805, 53.481, "53.481"),
        ("positive_odd_half_tie", 53.4815, 53.482, "53.482"),
        ("negative_odd_half_tie", -2.0035, -2.004, "-2.004"),
        ("negative_even_half_tie", -2.0025, -2.003, "-2.003"),
        ("raw_below_half_no_double_round", 53.48049, 53.48, "53.480"),
        ("negative_near_zero_no_minus_zero", -0.0004, 0.0, "0.000"),
        ("negative_half_near_zero", -0.0005, -0.001, "-0.001"),
    ]
    for case_id, raw_val, expected_float, expected_str in coord_cases:
        assert ns["_quantize_coord_3dp"](raw_val) == expected_float, case_id
        assert ns["_format_coord_3dp"](raw_val) == expected_str, case_id
