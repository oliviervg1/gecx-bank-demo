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
        assert "%" not in merchant["offer_title"] and "£" not in merchant["offer_title"], (
            f"Merchant {merchant['id']} offer_title must stay rate-neutral: {merchant['offer_title']!r}"
        )
        rtype = str(merchant.get("reward_type") or "percentage_off")
        typical_spend = int(merchant["typical_spend_pence"])
        if rtype == "fixed_off":
            assert int(merchant["discount_pence"]) <= typical_spend, (
                f"Merchant {merchant['id']} discount_pence exceeds typical_spend_pence"
            )
            if "min_spend_pence" in merchant:
                assert int(merchant["min_spend_pence"]) <= typical_spend, (
                    f"Merchant {merchant['id']} min_spend_pence exceeds typical_spend_pence"
                )
        elif rtype in ("free_perk", "two_for_one"):
            assert int(merchant["estimated_saving_pence"]) <= typical_spend, (
                f"Merchant {merchant['id']} estimated_saving_pence exceeds typical_spend_pence"
            )
        by_city[merchant["city"]].append(merchant)

    # Full 7-category / 5-reward / 4-slot coverage is a seed-catalogue invariant only; partner_pilot
    # deployments may legitimately cover a subset of cities, categories, or reward types.
    if catalog["catalog_mode"] == "sample_demo":
        expected_categories = {
            "coffee_and_bakery",
            "dining",
            "food_markets",
            "shops",
            "florists",
            "wellness",
            "activities",
        }
        expected_reward_types = {
            "percentage_off",
            "cashback",
            "fixed_off",
            "free_perk",
            "two_for_one",
        }
        expected_slots = {"morning", "late_morning", "lunch", "afternoon"}
        original_20_ids = {
            "manchester-siop-shop",
            "manchester-frog-flowers",
            "manchester-unitom",
            "manchester-evelyns-cafe-bar",
            "manchester-home",
            "leeds-laynes-espresso",
            "leeds-the-plant-point",
            "leeds-friends-of-ham",
            "leeds-village-books",
            "leeds-corn-exchange-makers",
            "bristol-primrose-cafe",
            "bristol-floral-design",
            "bristol-heron-books",
            "bristol-no1-harbourside",
            "bristol-watershed",
            "london-algerian-coffee-stores",
            "london-goode-flowers",
            "london-koya-soho",
            "london-the-common-press",
            "london-prince-charles-cinema",
        }
        assert original_20_ids.issubset(set(ids)), (
            f"Original 20 merchant IDs must be preserved; missing {original_20_ids - set(ids)}"
        )
        assert len(merchants) >= 64, "Seed catalogue should contain at least 64 UK venues"
        # ONSPD provenance consistency: identical postcodes in sample_demo must share identical centroid coords.
        coords_by_postcode: dict[str, tuple[float, float]] = {}
        for m in merchants:
            norm_pc = " ".join(str(m["postcode"]).strip().upper().split())
            coord_pair = (float(m["lat"]), float(m["lng"]))
            if norm_pc in coords_by_postcode:
                assert coords_by_postcode[norm_pc] == coord_pair, (
                    f"Same-postcode coordinate mismatch for {norm_pc!r} ({m['id']})"
                )
            else:
                coords_by_postcode[norm_pc] = coord_pair
        for city_slug, items in by_city.items():
            assert len(items) >= 16, f"Seed city {city_slug} should have at least 16 venues"
            assert {m["category"] for m in items} == expected_categories, (
                f"Seed city {city_slug} missing categories"
            )
            assert {str(m.get("reward_type") or "percentage_off") for m in items} == expected_reward_types, (
                f"Seed city {city_slug} missing reward variants"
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
        ("category", "unknown_category"),
        ("pronunciation_hint", ""),
        ("pronunciation_hint", "UNITOM as Unitom\n"),
        ("pronunciation_hint", "UNITOM as Unitom\r"),
        ("pronunciation_hint", "UNITOM as [Unitom]"),
        ("pronunciation_hint", "UNITOM as <Unitom>"),
        ("pronunciation_hint", "UNITOM as {Unitom}"),
        ("pronunciation_hint", "UNITOM; Siop Shop"),
        ("pronunciation_hint", "A" * 81),
    ):
        mutated = copy.deepcopy(sparse_pilot)
        mutated["merchants"][0][field_name] = bad_val
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.Draft7Validator(schema).validate(mutated)

    valid_hint_pilot = copy.deepcopy(sparse_pilot)
    valid_hint_pilot["merchants"][0]["pronunciation_hint"] = "Pilot Blooms as Pilot Blooms"
    validate_rewards_catalog(valid_hint_pilot, schema)

    # Disjoint oneOf reward variant conflicts must be rejected by JSON Schema
    base_merchant = {
        "id": "edinburgh-variant-test",
        "name": "Variant Test",
        "city": "edinburgh",
        "neighbourhood": "Old Town",
        "address": "10 Victoria Street, Edinburgh",
        "postcode": "EH1 2HG",
        "lat": 55.9486,
        "lng": -3.1932,
        "category": "coffee_and_bakery",
        "offer_title": "coffee and pastries",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "09:00-17:30",
            "saturday": "09:30-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent test venue.",
        "itinerary_slot": "morning",
    }
    invalid_reward_variants = (
        {"reward_type": "percentage_off", "discount_pct": 10, "discount_pence": 500},
        {"reward_type": "percentage_off", "discount_pct": 10, "reward_badge": "10% off"},
        {"reward_type": "cashback", "discount_pct": 10, "estimated_saving_pence": 200},
        {"reward_type": "cashback", "discount_pence": 500},
        {"reward_type": "fixed_off", "discount_pence": 500, "discount_pct": 10},
        {"reward_type": "fixed_off", "discount_pence": 500, "reward_badge": "£5 off"},
        {"reward_type": "free_perk", "reward_badge": "Free pastry"},
        {"reward_type": "free_perk", "reward_badge": "Free pastry", "estimated_saving_pence": 400, "min_spend_pence": 1000},
        {"reward_type": "two_for_one", "estimated_saving_pence": 800, "reward_badge": "2-for-1"},
        {"reward_type": "two_for_one", "discount_pct": 50},
    )
    for bad_fields in invalid_reward_variants:
        bad_cat = copy.deepcopy(sparse_pilot)
        bad_cat["merchants"] = [{**base_merchant, **bad_fields}]
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.Draft7Validator(schema).validate(bad_cat)

    # Cross-field bounds (min_spend / discount / estimated_saving > typical_spend) fail validator
    for bad_cross in (
        {"reward_type": "fixed_off", "discount_pence": 500, "min_spend_pence": 2500},
        {"reward_type": "fixed_off", "discount_pence": 2500},
        {"reward_type": "free_perk", "reward_badge": "Free cake", "estimated_saving_pence": 2500},
        {"reward_type": "two_for_one", "estimated_saving_pence": 2500},
    ):
        bad_cat = copy.deepcopy(sparse_pilot)
        bad_cat["merchants"] = [{**base_merchant, **bad_cross}]
        with pytest.raises(AssertionError):
            validate_rewards_catalog(bad_cat, schema)


def test_ui_view_state_schema_validates_rewards_payload_and_attribution_bounds(
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify rewards ui_view_state payloads, 16-source cap, polyline charset, and URI guards."""
    validator = jsonschema.Draft7Validator(ui_view_state_schema)

    valid_payload = {
        "seq": 4,
        "page": "rewards",
        "rewards_view": "itinerary",
        "rewards_categories": ["coffee_and_bakery", "shops"],
        "rewards_city": "Manchester",
        "rewards_area_label": "Northern Quarter, Manchester",
        "rewards_location_source": "persona",
        "rewards_origin_coords": {"lat": 53.482, "lng": -2.236},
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
                "itinerary_role": "dinner",
            }
        },
        "rewards_arrival_leg": {
            "to_id": "manchester-chapter-one-books",
            "distance_meters": 180,
            "duration_minutes": 2,
            "distance_status": "live",
            "encoded_polyline": "_p~iF~ps|U_ulLnnqC",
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
        lambda p: p.__setitem__("rewards_categories", ["shops", "shops"]),
        lambda p: p.__setitem__("rewards_categories", ["unknown_category"]),
        lambda p: p.__setitem__("rewards_location_grant_id", 2),
        lambda p: p.__setitem__("rewards_location_source", "browser"),
        lambda p: p["rewards_items"]["manchester-chapter-one-books"].__setitem__(
            "itinerary_role", "supper"
        ),
    ):
        bad_payload = copy.deepcopy(valid_payload)
        mutate_fn(bad_payload)
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(bad_payload)

    # Browser source requires rewards_location_grant_id and strictly forbids rewards_origin_coords
    browser_valid = {
        "seq": 5,
        "page": "rewards",
        "rewards_location_source": "browser",
        "rewards_location_grant_id": 7,
        "rewards_arrival_leg": {
            "to_id": "manchester-unitom",
            "distance_meters": 120,
            "duration_minutes": 2,
            "distance_status": "live",
            "encoded_polyline": "_p~iF~ps|U_ulLnnqC",
        },
    }
    validator.validate(browser_valid)

    for bad_privacy_payload in (
        {"seq": 6, "page": "rewards", "rewards_location_source": "browser"},
        {
            "seq": 6,
            "page": "rewards",
            "rewards_location_source": "browser",
            "rewards_location_grant_id": 7,
            "rewards_origin_coords": {"lat": 53.482, "lng": -2.236},
        },
        {"seq": 6, "page": "rewards", "rewards_location_grant_id": 7},
        {
            "seq": 6,
            "page": "rewards",
            "rewards_origin_coords": {"lat": 53.482, "lng": -2.236},
        },
        {
            "seq": 6,
            "page": "rewards",
            "rewards_arrival_leg": {
                "to_id": "manchester-unitom",
                "distance_meters": 120,
                "duration_minutes": 2,
                "distance_status": "live",
            },
        },
    ):
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(bad_privacy_payload)


def test_ws_protocol_schema_validates_client_location_and_revocation(
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify ClientStart, ClientLocation.grantId pairing rules, and Maps URL schema/controller parity."""
    from conftest import load_controller_namespace, make_seeded_state

    ws_schema = json.loads(
        (SHARED_DIR / "ws_protocol.schema.json").read_text(encoding="utf-8")
    )
    registry = [
        Resource.from_contents(ui_view_state_schema, default_specification=DRAFT7),
        Resource.from_contents(ws_schema, default_specification=DRAFT7),
    ] @ Registry()
    validator = jsonschema.Draft7Validator(ws_schema, registry=registry)

    validator.validate({"type": "start", "persona": "chloe"})
    validator.validate(
        {
            "type": "location",
            "lat": 53.4824,
            "lng": -2.2356,
            "grantId": 3,
        }
    )
    validator.validate({"type": "location", "lat": None, "lng": None})
    validator.validate({"type": "location", "lat": None, "lng": None, "grantId": None})

    for invalid in (
        {"type": "start", "persona": "chloe", "clientVersion": 3},
        {"type": "location", "lat": 53.4824, "lng": None},
        {"type": "location", "lat": None, "lng": -2.2356},
        {"type": "location", "lat": 53.4824, "lng": -2.2356},
        {"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": None},
        {"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": 0},
        {"type": "location", "lat": None, "lng": None, "grantId": 3},
        {"type": "location", "lat": 91.0, "lng": 0.0, "grantId": 1},
        {"type": "location", "lat": 0.0, "lng": -181.0, "grantId": 1},
        {"type": "location", "lat": 53.48, "lng": -2.23, "grantId": 1, "extra": 1},
    ):
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(invalid)

    # Verify exact Maps link & attribution URL parity between ui_view_state.schema.json and assist_rewards.
    ui_validator = jsonschema.Draft7Validator(ui_view_state_schema)
    chloe_fixture = json.loads((SHARED_DIR / "personas" / "chloe.json").read_text(encoding="utf-8"))
    ns = load_controller_namespace(
        "assist_rewards", make_seeded_state("chloe", {"chloe": chloe_fixture})
    )
    ctrl_link = ns["_is_valid_google_maps_link"]
    ctrl_attr = ns["_is_valid_maps_attribution_url"]

    def _schema_link(uri: str) -> bool:
        return ui_validator.is_valid(
            {
                "seq": 1,
                "page": "rewards",
                "rewards_items": {
                    "m-1": {
                        "distance_meters": 100,
                        "duration_minutes": 2,
                        "distance_status": "live",
                        "hours_text": "Open 09:00-17:00",
                        "hours_status": "verified",
                        "maps_uri": uri,
                    }
                },
            }
        )

    def _schema_attr(uri: str) -> bool:
        return ui_validator.is_valid(
            {
                "seq": 1,
                "page": "rewards",
                "maps_sources": [{"title": "Google Maps", "uri": uri, "kind": "place"}],
            }
        )

    url_cases: list[tuple[str, bool, bool]] = [
        ("https://maps.google.com/?cid=1234567890", True, True),
        ("https://www.google.com/maps/place/?q=place_id:ChIJ1", True, True),
        ("https://maps.app.goo.gl/abcDEF123456", True, True),
        ("https://www.google.com/search?q=weather+Manchester", False, True),
        ("https://www.google.com/search?", False, False),
        ("https://www.google.com/search?#frag1234567890", False, False),
        ("https://maps.app.goo.gl/", False, False),
        ("https://maps.app.goo.gl/?q=1234567890", False, False),
        ("https://maps.google.com:443/?cid=1234567890", False, False),
        ("https://MAPS.GOOGLE.COM/?cid=1234567890", False, False),
        ("https://maps.google.com#frag1234567890", False, False),
        ("https://www.google.com/maps#frag1234567890", False, False),
        ("https://www.google.com/maps/../evil12345", False, False),
        ("https://www.google.com/maps/%2e%2e/evil1", False, False),
        ("https://www.google.com/maps/%5cevil12345", False, False),
        ("https://help.netflix.com/en/node/407", False, False),
    ]
    for uri, expect_link, expect_attr in url_cases:
        assert ctrl_link(uri) is expect_link, f"controller link mismatch: {uri}"
        assert _schema_link(uri) is expect_link, f"schema link mismatch: {uri}"
        assert ctrl_attr(uri) is expect_attr, f"controller attr mismatch: {uri}"
        assert _schema_attr(uri) is expect_attr, f"schema attr mismatch: {uri}"
