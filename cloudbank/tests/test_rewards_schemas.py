"""Schema and invariant tests for rewards_merchants.json, ui_view_state, and ws_protocol."""

from __future__ import annotations

import copy
import json
from typing import Any

import jsonschema
import pytest
from conftest import PERSONA_IDS, SHARED_DIR
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7


def validate_rewards_catalog(catalog: dict[str, Any], schema: dict[str, Any]) -> None:
    """Validate structural invariants for both sample_demo and partner_pilot catalogues."""
    jsonschema.Draft7Validator.check_schema(schema)
    jsonschema.Draft7Validator(schema).validate(catalog)

    cities = catalog["cities"]
    covered_personas: set[str] = set()
    for meta in cities.values():
        for pid in meta["default_for_personas"]:
            assert pid not in covered_personas, f"Persona {pid} mapped to multiple cities"
            covered_personas.add(pid)
    assert covered_personas == set(PERSONA_IDS), (
        f"Every persona must have a default city; missing {set(PERSONA_IDS) - covered_personas}"
    )

    merchants = catalog["merchants"]
    ids = [m["id"] for m in merchants]
    assert len(ids) == len(set(ids)), "Merchant IDs must be unique"

    by_city: dict[str, list[dict[str, Any]]] = {slug: [] for slug in cities}
    for merchant in merchants:
        assert merchant["city"] in cities, (
            f"Merchant {merchant['id']} references unknown city {merchant['city']!r}"
        )
        assert "%" not in merchant["offer_title"], (
            f"Merchant {merchant['id']} offer_title must stay rate-neutral: {merchant['offer_title']!r}"
        )
        by_city[merchant["city"]].append(merchant)

    # Full 4-category / 4-slot coverage is a seed-catalogue invariant only; partner_pilot
    # deployments may legitimately cover a subset of cities or categories.
    if catalog["catalog_mode"] == "sample_demo":
        expected_categories = {"food_and_drink", "florists", "shops", "activities"}
        expected_slots = {"morning", "late_morning", "lunch", "afternoon"}
        for city_slug, items in by_city.items():
            assert len(items) >= 4, f"Seed city {city_slug} should have at least 4 venues"
            assert {m["category"] for m in items} == expected_categories, (
                f"Seed city {city_slug} missing categories"
            )
            assert {m["itinerary_slot"] for m in items} == expected_slots, (
                f"Seed city {city_slug} missing itinerary slots"
            )


def test_rewards_merchants_catalog_conforms_to_schema_and_cross_references() -> None:
    """Verify the active rewards_merchants.json passes shared validation rules."""
    schema = json.loads(
        (SHARED_DIR / "rewards_merchants.schema.json").read_text(encoding="utf-8")
    )
    catalog = json.loads(
        (SHARED_DIR / "rewards_merchants.json").read_text(encoding="utf-8")
    )
    validate_rewards_catalog(catalog, schema)


def test_sparse_partner_pilot_catalog_passes_push_validator() -> None:
    """Verify a sparse partner_pilot replacement passes the exact validator run by push.sh."""
    schema = json.loads(
        (SHARED_DIR / "rewards_merchants.schema.json").read_text(encoding="utf-8")
    )
    sparse_pilot = {
        "catalog_mode": "partner_pilot",
        "cities": {
            "edinburgh": {
                "display_name": "Edinburgh",
                "area_label": "Old Town, Edinburgh",
                "center_lat": 55.9502,
                "center_lng": -3.1883,
                "default_for_personas": ["chloe", "david", "tom", "sarah"],
            }
        },
        "merchants": [
            {
                "id": "edinburgh-pilot-florist",
                "name": "Pilot Blooms",
                "city": "edinburgh",
                "neighbourhood": "Old Town",
                "address": "10 Victoria Street, Edinburgh",
                "postcode": "EH1 2HG",
                "lat": 55.9486,
                "lng": -3.1932,
                "category": "florists",
                "offer_title": "seasonal bouquets",
                "discount_pct": 15,
                "typical_spend_pence": 3000,
                "fallback_hours_by_day": {
                    "weekday": "09:00-17:30",
                    "saturday": "09:30-17:00",
                    "sunday": "closed",
                },
                "indoor": True,
                "short_blurb": "Independent pilot florist in Edinburgh Old Town.",
                "itinerary_slot": "late_morning",
            }
        ],
    }
    validate_rewards_catalog(sparse_pilot, schema)

    # Trailing newline injection must be rejected on city keys, slugs, postcodes, and strings
    bad_city_key = copy.deepcopy(sparse_pilot)
    bad_city_key["cities"]["edinburgh\n"] = bad_city_key["cities"].pop("edinburgh")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft7Validator(schema).validate(bad_city_key)

    for field_name, bad_val in (
        ("id", "edinburgh-pilot-florist\n"),
        ("city", "edinburgh\n"),
        ("postcode", "EH1 2HG\n"),
        ("name", "Pilot Blooms\n"),
    ):
        mutated = copy.deepcopy(sparse_pilot)
        mutated["merchants"][0][field_name] = bad_val
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.Draft7Validator(schema).validate(mutated)


def test_ui_view_state_schema_validates_rewards_payload_and_attribution_bounds(
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify rewards ui_view_state payloads, 16-source cap, polyline charset, and URI guards."""
    validator = jsonschema.Draft7Validator(ui_view_state_schema)

    valid_payload = {
        "seq": 4,
        "page": "rewards",
        "rewards_view": "itinerary",
        "rewards_category": "all",
        "rewards_city": "Manchester",
        "rewards_area_label": "Northern Quarter, Manchester",
        "rewards_location_source": "persona",
        "rewards_travel_mode": "WALK",
        "rewards_sample_offers": True,
        "rewards_merchant_ids": [
            "manchester-chapter-one-books",
            "manchester-frog-flowers",
        ],
        "rewards_selected_merchant_id": "manchester-chapter-one-books",
        "rewards_items": {
            "manchester-chapter-one-books": {
                "distance_meters": 240,
                "duration_minutes": 3,
                "distance_status": "live",
                "hours_text": "09:00-19:00",
                "hours_status": "verified",
                "maps_uri": "https://www.google.com/maps/place/?q=place_id:ChIJTest",
            }
        },
        "rewards_itinerary_legs": [
            {
                "from_id": "manchester-chapter-one-books",
                "to_id": "manchester-frog-flowers",
                "distance_meters": 310,
                "duration_minutes": 4,
                "distance_status": "live",
                "encoded_polyline": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
            }
        ],
        "rewards_weather": {
            "summary": "Light showers",
            "temp_c": 11,
            "rain_chance_pct": 65,
            "precip_type": "rain",
            "is_daily_high": True,
            "date_label": "Saturday",
            "indoor_hint": "All stops on this route are indoors.",
        },
        "maps_sources": [
            {
                "title": f"Source {i}",
                "uri": (
                    f"https://www.google.com/search?q=venue+{i}"
                    if i % 2 == 0
                    else f"https://maps.google.com/?cid={i}"
                ),
                "kind": "place" if i < 10 else ("route" if i < 15 else "weather"),
            }
            for i in range(16)
        ],
    }
    validator.validate(valid_payload)

    # 17 sources must fail (maxItems=16)
    too_many_sources = copy.deepcopy(valid_payload)
    too_many_sources["maps_sources"].append(
        {
            "title": "Extra source",
            "uri": "https://maps.google.com/?cid=99",
            "kind": "place",
        }
    )
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(too_many_sources)

    # Non-Google host, dot-segment traversal, and trailing LF must fail
    for bad_uri in (
        "https://evil.example.com/maps",
        "https://www.google.com/maps/../evil",
        "https://www.google.com/maps/%2e%2e/evil",
        "https://www.google.com/maps/place/?q=ok\n",
        "https://maps.google.com/?cid=1\n",
    ):
        bad_source = copy.deepcopy(valid_payload)
        bad_source["maps_sources"] = [
            {"title": "Bad", "uri": bad_uri, "kind": "place"}
        ]
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(bad_source)

    # Trailing LF in slug or polyline and >60-char city must fail
    for mutate_fn in (
        lambda p: p.__setitem__("rewards_city", "A" * 61),
        lambda p: p.__setitem__("rewards_selected_merchant_id", "manchester-unitom\n"),
        lambda p: p["rewards_itinerary_legs"][0].__setitem__(
            "encoded_polyline", "_p~iF~ps|U\n"
        ),
        lambda p: p["rewards_itinerary_legs"][0].__setitem__(
            "encoded_polyline", "invalid polyline with spaces!"
        ),
        lambda p: p["rewards_weather"].__setitem__("precip_type", "tornado"),
        lambda p: p["rewards_weather"].__setitem__("is_daily_high", "yes"),
    ):
        bad_payload = copy.deepcopy(valid_payload)
        mutate_fn(bad_payload)
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(bad_payload)


def test_ws_protocol_schema_validates_client_location_and_revocation(
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify ClientLocation accepts paired coords or paired nulls and rejects half-nulls."""
    ws_schema = json.loads(
        (SHARED_DIR / "ws_protocol.schema.json").read_text(encoding="utf-8")
    )
    registry = [
        Resource.from_contents(ui_view_state_schema, default_specification=DRAFT7),
        Resource.from_contents(ws_schema, default_specification=DRAFT7),
    ] @ Registry()
    validator = jsonschema.Draft7Validator(ws_schema, registry=registry)

    validator.validate(
        {"type": "location", "lat": 53.4824, "lng": -2.2356, "resetOverride": True}
    )
    validator.validate({"type": "location", "lat": None, "lng": None})

    for invalid in (
        {"type": "location", "lat": 53.4824, "lng": None},
        {"type": "location", "lat": None, "lng": -2.2356},
        {"type": "location", "lat": 91.0, "lng": 0.0},
        {"type": "location", "lat": 0.0, "lng": -181.0},
        {"type": "location", "lat": 53.48, "lng": -2.23, "extra": 1},
    ):
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(invalid)
