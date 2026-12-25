from typing import Any


def _merchant_reward_type(merchant: dict[str, Any]) -> str:
    """Return canonical reward_type for merchant (defaulting to percentage_off)."""
    return str(merchant.get("reward_type") or "percentage_off").strip()


def _merchant_saving_pence(merchant: dict[str, Any]) -> int:
    """Compute deterministic integer-pence estimated saving across all 5 reward variants."""
    rtype = _merchant_reward_type(merchant)
    if rtype in ("percentage_off", "cashback"):
        return _half_up(
            int(merchant["typical_spend_pence"]) * int(merchant["discount_pct"]), 100
        )
    if rtype == "fixed_off":
        return int(merchant["discount_pence"])
    if rtype in ("free_perk", "two_for_one"):
        return int(merchant["estimated_saving_pence"])
    return 0


def _format_offer_phrase(merchant: dict[str, Any]) -> str:
    """Compose natural British English offer phrasing across all 5 reward variants."""
    rtype = _merchant_reward_type(merchant)
    title = str(merchant["offer_title"])
    if rtype == "percentage_off":
        return f"{int(merchant['discount_pct'])}% off {title}"
    if rtype == "cashback":
        return f"{int(merchant['discount_pct'])}% cashback on {title}"
    if rtype == "fixed_off":
        disc = _format_gbp(int(merchant["discount_pence"]))
        min_spend = int(merchant.get("min_spend_pence") or 0)
        if min_spend > 0:
            return f"{disc} off {title} when you spend {_format_gbp(min_spend)} or more"
        return f"{disc} off {title}"
    if rtype == "free_perk":
        badge = str(merchant["reward_badge"])
        if title.lower().startswith(("with ", "on ", "for ", "when ")):
            return f"{badge} {title}"
        return f"{badge} on {title}"
    if rtype == "two_for_one":
        return f"2-for-1 on {title}"
    return title


def _catalogue_spoken_summary(
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    catalog_mode: str,
) -> tuple[str, str]:
    """Return (kind, spoken_phrase) separating percentage_off discounts from cashback and perks."""
    discount_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "percentage_off"
        }
    )
    cashback_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "cashback"
        }
    )
    has_non_pct = any(
        _merchant_reward_type(m) in ("fixed_off", "free_perk", "two_for_one")
        for m in merchants
    )

    if discount_pcts and not cashback_pcts and not has_non_pct:
        phrase = (
            f"{discount_pcts[0]}%"
            if len(discount_pcts) == 1
            else f"{discount_pcts[0]}% to {discount_pcts[-1]}%"
        )
        return "only_discount", phrase
    if cashback_pcts and not discount_pcts and not has_non_pct:
        phrase = (
            f"{cashback_pcts[0]}%"
            if len(cashback_pcts) == 1
            else f"{cashback_pcts[0]}% to {cashback_pcts[-1]}%"
        )
        return "only_cashback", phrase
    if discount_pcts:
        if cashback_pcts:
            return "mixed", f"up to {discount_pcts[-1]}% off, cashback, and local perks"
        return "mixed", f"up to {discount_pcts[-1]}% off and local perks"
    if cashback_pcts:
        return "mixed", f"up to {cashback_pcts[-1]}% cashback and local perks"
    if catalog_mode == "sample_demo":
        return "mixed", "local rewards and perks"
    return "mixed", "local partner perks and savings"


def _join_natural_list(items: list[str], conj: str = "and") -> str:
    """Join a list of phrases in British English with commas and a conjunction."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} {conj} {items[1]}"
    return ", ".join(items[:-1]) + f", {conj} {items[-1]}"


def _canonicalize_categories(tokens: list[str], *, allow_mix: bool = False) -> list[str]:
    """Normalize category tokens into canonical display order with ['all'] precedence."""
    all_tokens = ("all", "mix") if allow_mix else ("all",)
    if any(tok in all_tokens for tok in tokens):
        return ["all"]
    found = {tok for tok in tokens if tok in _CATEGORY_DISPLAY_NAMES}
    return [cat for cat in _CANONICAL_CATEGORIES if cat in found]


def _parse_categories_arg(raw: str) -> tuple[list[str], bool]:
    """Parse comma-separated categories or 'all'/'mix'; returns (canonical_list, was_provided)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return [], False
    tokens = [
        tok.strip().lower()
        for tok in cleaned.replace(";", ",").split(",")
        if tok.strip()
    ]
    if not tokens:
        return [], False
    return _canonicalize_categories(tokens, allow_mix=True), True


def _coerce_saved_categories(raw: Any) -> list[str]:
    """Safely normalize persisted category list from rewards_state."""
    if not isinstance(raw, list):
        return []
    str_vals = [str(item).strip().lower() for item in raw if isinstance(item, str)]
    return _canonicalize_categories(str_vals)


def _normalize_day_parts(raw_roles: Any) -> list[str]:
    """Order canonical itinerary day_parts chronologically, allowing up to two afternoon slots within 4 stops."""
    if not isinstance(raw_roles, (list, tuple, set)):
        return []
    found: set[str] = set()
    afternoon_count = 0
    for item in raw_roles:
        if not isinstance(item, str):
            continue
        norm = item.strip().lower()
        if norm in _ITINERARY_ROLE_LABELS:
            found.add(norm)
            if norm == "afternoon":
                afternoon_count += 1
    distinct = [role for role in _ITINERARY_ROLES if role in found]
    if len(distinct) > _MAX_ITINERARY_STOPS:
        return ["morning", "lunch", "afternoon", "dinner"]
    if afternoon_count >= 2 and len(distinct) < _MAX_ITINERARY_STOPS:
        idx = distinct.index("afternoon")
        distinct.insert(idx + 1, "afternoon")
    return distinct


def _parse_stop_count_arg(raw: Any) -> int:
    """Parse an optional desired stop count ("2", "3", or "4") into an integer (0 when unset/invalid)."""
    if isinstance(raw, bool) or raw is None:
        return 0
    if isinstance(raw, (int, float)):
        val = int(raw)
        return val if float(val) == float(raw) and val in (2, 3, 4) else 0
    cleaned = str(raw).strip()
    if cleaned in ("2", "3", "4"):
        return int(cleaned)
    return 0


def _parse_day_parts_arg(raw: str) -> tuple[list[str], bool]:
    """Parse comma-separated canonical itinerary day_parts; returns (ordered_roles, valid_found)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return [], False
    tokens = [
        tok.strip().lower().replace("-", "_").replace(" ", "_")
        for tok in cleaned.replace(";", ",").split(",")
        if tok.strip()
    ]
    ordered = _normalize_day_parts(tokens)
    return ordered, bool(ordered)


def _city_merchants(city_slug: str) -> list[dict[str, Any]]:
    """Return all active catalogue merchants belonging to city_slug."""
    return [m for m in _REWARDS_MERCHANTS if m["city"] == city_slug]


def _city_available_categories(city_slug: str) -> list[str]:
    """Return canonical category slugs present in city_slug in canonical display order."""
    present = {str(m["category"]) for m in _REWARDS_MERCHANTS if m["city"] == city_slug}
    return [cat for cat in _CANONICAL_CATEGORIES if cat in present]


def _format_categories_display_list(cat_slugs: list[str]) -> str:
    """Format canonical category slugs into human display names joined with commas and 'and'."""
    labels = [_CATEGORY_DISPLAY_NAMES[c] for c in cat_slugs if c in _CATEGORY_DISPLAY_NAMES]
    return _join_natural_list(labels)


def _format_categories_spoken_list(cat_slugs: list[str]) -> str:
    """Format canonical category slugs into lowercase spoken phrases."""
    if not cat_slugs:
        return "local businesses"
    labels = [_CATEGORY_SPOKEN_NAMES[c] for c in cat_slugs if c in _CATEGORY_SPOKEN_NAMES]
    return _join_natural_list(labels) if labels else "local businesses"


def _participating_cities_phrase() -> str:
    """Return natural comma-separated participating city names from active catalogue."""
    names = [str(meta["display_name"]) for meta in _REWARDS_CITIES.values()]
    if not names:
        return "our participating UK cities"
    return _join_natural_list(names)


def _default_city_slug() -> str:
    """Resolve active persona's default city slug from synced catalogue."""
    persona_id = str(context.state.get("persona_id") or "").strip().lower()
    for slug, meta in _REWARDS_CITIES.items():
        if persona_id in (meta.get("default_for_personas") or ()):
            return slug
    return next(iter(_REWARDS_CITIES))


def _nearest_city(
    lat: float, lng: float, *, require_merchants: bool = False
) -> tuple[str, float]:
    """Return (city_slug, distance_meters) for the closest participating city."""
    best_slug = next(iter(_REWARDS_CITIES))
    best_dist = float("inf")
    for slug, meta in _REWARDS_CITIES.items():
        if require_merchants and not _city_merchants(slug):
            continue
        dist = _haversine_meters(
            lat, lng, float(meta["center_lat"]), float(meta["center_lng"])
        )
        if dist < best_dist:
            best_dist = dist
            best_slug = slug
    return best_slug, best_dist


def _origin_key(origin: dict[str, Any]) -> str:
    """Build a stable coarse 3dp location key for Stage-1 confirmation and overview correlation."""
    lat_str = _format_coord_3dp(float(origin["lat"]))
    lng_str = _format_coord_3dp(float(origin["lng"]))
    src = str(origin["source"])
    if src == "browser":
        gid = _coerce_grant_id(origin.get("grant_id")) or 0
        return f"browser|{gid}|{lat_str}|{lng_str}"
    return f"{src}|{origin['area_label']}|{lat_str}|{lng_str}"


def _restore_saved_override_source(saved: dict[str, Any]) -> list[dict[str, str]]:
    """Re-validate persisted geocode attribution carried with a spoken override."""
    valid = _extract_valid_attribution(saved.get("source_attribution"), "place")
    return [valid] if valid is not None else []


def _resolve_spoken_override_origin(
    clean_override: str, rewards_st: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str]:
    """Resolve a spoken city, neighbourhood, address, or UK postcode override."""
    low_override = clean_override.lower()
    for slug, meta in _REWARDS_CITIES.items():
        if low_override == slug or low_override == str(meta["display_name"]).lower():
            origin = {
                "lat": float(meta["center_lat"]),
                "lng": float(meta["center_lng"]),
                "city_slug": slug,
                "area_label": str(meta["area_label"]),
                "nearest_dist_m": 0.0,
                "source": "spoken",
            }
            if _city_merchants(slug):
                rewards_st["override_location"] = {
                    "lat": origin["lat"],
                    "lng": origin["lng"],
                    "city_slug": slug,
                    "area_label": origin["area_label"],
                }
            return origin, [], ""

    batch, _, failed = _execute_mcp_batch(
        [("geo", "search_places", _build_geocode_request(clean_override))]
    )
    geo_body = batch.get("geo")
    if failed or geo_body is None:
        return (
            None,
            [],
            (
                "I could not look up that location on Google Maps right now. "
                f"You can try again in a moment, or ask for offers in {_participating_cities_phrase()}."
            ),
        )

    summary = str(geo_body.get("summary") or "")
    uk_candidates: list[tuple[float, float, dict[str, str], str, float]] = []
    for idx, place in enumerate(geo_body.get("places") or []):
        if not isinstance(place, dict):
            continue
        loc = place.get("location")
        if not isinstance(loc, dict):
            continue
        lat = _as_finite_coord(loc.get("latitude"), 49.0, 61.5)
        lng = _as_finite_coord(loc.get("longitude"), -9.0, 2.5)
        if lat is None or lng is None:
            continue
        valid_src = _extract_valid_attribution(place.get("attribution"), "place")
        if valid_src is None:
            continue
        nearest_slug, nearest_dist = _nearest_city(lat, lng)
        scoped = " ".join(_single_citation_segments(summary, idx))
        if not _is_corroborated_uk_place(valid_src["title"], scoped, nearest_dist):
            continue
        uk_candidates.append((lat, lng, valid_src, nearest_slug, nearest_dist))

    if not uk_candidates:
        return (
            None,
            [],
            f"I could not verify {clean_override} in the UK. Could you share a UK postcode, neighbourhood, or city?",
        )
    if len(uk_candidates) >= 2:
        spread = _haversine_meters(
            uk_candidates[0][0],
            uk_candidates[0][1],
            uk_candidates[1][0],
            uk_candidates[1][1],
        )
        if spread > _AMBIGUOUS_CITY_METERS:
            return (
                None,
                [],
                f"There is more than one place matching {clean_override} in the UK. Could you include the city or postcode?",
            )

    lat, lng, geo_source, nearest_slug, nearest_dist = uk_candidates[0]
    city_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    if nearest_dist <= _OUT_OF_AREA_METERS and city_name.lower() not in low_override:
        area_label = _safe_ui_text(f"{clean_override}, {city_name}", 120)
    else:
        area_label = _safe_ui_text(clean_override, 120)

    origin = {
        "lat": lat,
        "lng": lng,
        "city_slug": nearest_slug,
        "area_label": area_label,
        "nearest_dist_m": nearest_dist,
        "source": "spoken",
    }
    # Only persist in-area overrides so out-of-area probes never overwrite a valid confirmed area.
    if nearest_dist <= _OUT_OF_AREA_METERS and _city_merchants(nearest_slug):
        rewards_st["override_location"] = {
            "lat": lat,
            "lng": lng,
            "city_slug": nearest_slug,
            "area_label": area_label,
            "source_attribution": geo_source,
        }
    return origin, [geo_source], ""


def _resolve_origin(
    clean_override: str, rewards_st: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str]:
    """Resolve active origin: consume reset -> spoken override -> browser -> persona."""
    cust_loc = dict(context.state.get("customer_location") or {})
    # Step 1: Consume any strictly newer monotonic browser grant_id BEFORE applying current turn's
    # spoken override. Explicit browser grants increment grant_id (clearing prior spoken overrides);
    # passive reconnect replays keep the same grant_id and older IDs are ignored (preserving any
    # spoken override set after that grant).
    browser_grant_id = _coerce_grant_id(cust_loc.get("grant_id"))
    last_browser_grant_id = _coerce_grant_id(rewards_st.get("last_browser_grant_id"))
    if browser_grant_id is not None and (
        last_browser_grant_id is None or browser_grant_id > last_browser_grant_id
    ):
        rewards_st["override_location"] = {}
        rewards_st["last_browser_grant_id"] = browser_grant_id
        last_browser_grant_id = browser_grant_id

    # Step 2: Spoken location override on this turn.
    if clean_override:
        return _resolve_spoken_override_origin(clean_override, rewards_st)

    # Step 3: Persisted spoken override from an earlier turn (preserving its geocode source).
    saved = rewards_st.get("override_location")
    if isinstance(saved, dict):
        saved_lat = _as_finite_coord(saved.get("lat"), -90.0, 90.0)
        saved_lng = _as_finite_coord(saved.get("lng"), -180.0, 180.0)
        if saved_lat is not None and saved_lng is not None:
            nearest_slug, nearest_dist = _nearest_city(saved_lat, saved_lng)
            return (
                {
                    "lat": saved_lat,
                    "lng": saved_lng,
                    "city_slug": nearest_slug,
                    "area_label": _safe_ui_text(
                        str(
                            saved.get("area_label")
                            or _REWARDS_CITIES[nearest_slug]["area_label"]
                        ),
                        120,
                    ),
                    "nearest_dist_m": nearest_dist,
                    "source": "spoken",
                },
                _restore_saved_override_source(saved),
                "",
            )

    # Step 4: Opt-in browser geolocation from customer_location (ignoring stale grant IDs older
    # than the stored high-water mark even when no spoken override is saved).
    browser_lat = _as_finite_coord(cust_loc.get("lat"), -90.0, 90.0)
    browser_lng = _as_finite_coord(cust_loc.get("lng"), -180.0, 180.0)
    if (
        browser_lat is not None
        and browser_lng is not None
        and browser_grant_id is not None
        and (last_browser_grant_id is None or browser_grant_id >= last_browser_grant_id)
    ):
        nearest_slug, nearest_dist = _nearest_city(browser_lat, browser_lng)
        city_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
        area_label = (
            f"Near your location, {city_name}"
            if nearest_dist <= _OUT_OF_AREA_METERS
            else "Your current location"
        )
        return (
            {
                "lat": browser_lat,
                "lng": browser_lng,
                "city_slug": nearest_slug,
                "area_label": area_label,
                "nearest_dist_m": nearest_dist,
                "source": "browser",
                "grant_id": browser_grant_id,
            },
            [],
            "",
        )

    # Step 5: Active persona's default UK city anchor.
    slug = _default_city_slug()
    meta = _REWARDS_CITIES[slug]
    return (
        {
            "lat": float(meta["center_lat"]),
            "lng": float(meta["center_lng"]),
            "city_slug": slug,
            "area_label": str(meta["area_label"]),
            "nearest_dist_m": 0.0,
            "source": "persona",
        },
        [],
        "",
    )


def _build_rewards_ui_payload(
    *,
    view: str,
    categories: list[str],
    city_display: str,
    area_label: str,
    location_source: str,
    mode_api: str,
    merchant_ids: list[str],
    items: dict[str, dict[str, Any]] | None = None,
    arrival_leg: dict[str, Any] | None = None,
    legs: list[dict[str, Any]] | None = None,
    weather: dict[str, Any] | None = None,
    sources: list[dict[str, str]] | None = None,
    selected_merchant_id: str = "",
    out_of_area_note: str = "",
    location_grant_id: int | None = None,
    origin_coords: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Assemble schema-compliant v2 Rewards ui_view_state payload with strict privacy invariants."""
    clean_cats = [c for c in _CANONICAL_CATEGORIES if c in set(categories)]
    payload: dict[str, Any] = {
        "page": "rewards",
        "rewards_view": view,
        "rewards_categories": clean_cats,
        "rewards_city": _safe_ui_text(city_display, 60),
        "rewards_area_label": _safe_ui_text(area_label, 120),
        "rewards_location_source": location_source,
        "rewards_travel_mode": mode_api,
        "rewards_sample_offers": (_REWARDS_CATALOG_MODE == "sample_demo"),
        "rewards_merchant_ids": merchant_ids[:6],
    }
    if (
        location_source == "browser"
        and isinstance(location_grant_id, int)
        and not isinstance(location_grant_id, bool)
    ):
        payload["rewards_location_grant_id"] = location_grant_id
    elif location_source in ("spoken", "persona") and isinstance(origin_coords, dict):
        o_lat = _as_finite_coord(origin_coords.get("lat"), -90.0, 90.0)
        o_lng = _as_finite_coord(origin_coords.get("lng"), -180.0, 180.0)
        if o_lat is not None and o_lng is not None:
            payload["rewards_origin_coords"] = {
                "lat": _quantize_coord_3dp(o_lat),
                "lng": _quantize_coord_3dp(o_lng),
            }
    if selected_merchant_id:
        payload["rewards_selected_merchant_id"] = selected_merchant_id
    if out_of_area_note:
        payload["rewards_out_of_area_note"] = _safe_ui_text(out_of_area_note, 180)
    if items:
        payload["rewards_items"] = items
    if arrival_leg is not None:
        payload["rewards_arrival_leg"] = arrival_leg
    if legs is not None:
        payload["rewards_itinerary_legs"] = legs[:5]
    if weather is not None:
        payload["rewards_weather"] = weather
    if sources:
        payload["maps_sources"] = sources[:_MAX_MAPS_SOURCES]
    return payload


def _format_item_entry(
    place_info: dict[str, Any],
    route_info: dict[str, Any],
    itinerary_role: str = "",
) -> dict[str, Any] | None:
    """Build a schema-valid rewards_items entry or None if route metrics exceed schema bounds."""
    if not route_info["within_bounds"]:
        return None
    entry: dict[str, Any] = {
        "distance_meters": route_info["distance_meters"],
        "duration_minutes": route_info["duration_minutes"],
        "distance_status": route_info["distance_status"],
        "hours_text": place_info["hours_text"],
        "hours_status": place_info["hours_status"],
    }
    if place_info["maps_uri"]:
        entry["maps_uri"] = place_info["maps_uri"]
    if itinerary_role in _ITINERARY_ROLE_LABELS:
        entry["itinerary_role"] = itinerary_role
    return entry


def _origin_coords_for_ui(origin: dict[str, Any]) -> dict[str, float] | None:
    """Return coarse 3dp origin coordinates ONLY for non-browser origins (never browser GPS)."""
    if str(origin.get("source") or "") not in ("spoken", "persona"):
        return None
    return {
        "lat": _quantize_coord_3dp(float(origin["lat"])),
        "lng": _quantize_coord_3dp(float(origin["lng"])),
    }


def _emit_rewards_view(
    origin: dict[str, Any],
    *,
    view: str,
    mode_api: str,
    merchant_ids: list[str],
    categories: list[str] | None = None,
    city_display: str | None = None,
    area_label: str | None = None,
    items: dict[str, dict[str, Any]] | None = None,
    arrival_leg: dict[str, Any] | None = None,
    legs: list[dict[str, Any]] | None = None,
    weather: dict[str, Any] | None = None,
    sources: list[dict[str, str]] | None = None,
    selected_merchant_id: str = "",
    out_of_area_note: str = "",
) -> None:
    """Emit a Rewards ui_view_state update with centralized origin-privacy projection."""
    resolved_city = (
        city_display
        if city_display is not None
        else str(_REWARDS_CITIES[str(origin["city_slug"])]["display_name"])
    )
    _emit_ui_view(
        _build_rewards_ui_payload(
            view=view,
            categories=categories or [],
            city_display=resolved_city,
            area_label=str(origin["area_label"]) if area_label is None else area_label,
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=merchant_ids,
            items=items,
            arrival_leg=arrival_leg,
            legs=legs,
            weather=weather,
            sources=sources,
            selected_merchant_id=selected_merchant_id,
            out_of_area_note=out_of_area_note,
        )
    )


def _match_merchant_by_name(query_name: str, preferred_city: str) -> dict[str, Any] | None:
    """Match a participating venue by exact normalised name or whole-token sequence."""
    needle = _norm_tokens(query_name)
    if not needle:
        return None
    matches: list[dict[str, Any]] = []
    for m in _REWARDS_MERCHANTS:
        m_tokens = _norm_tokens(str(m["name"]))
        if m_tokens == needle:
            matches.insert(0, m)
        elif _contains_token_seq(m_tokens, needle):
            matches.append(m)
    if not matches:
        return None
    for m in matches:
        if m["city"] == preferred_city:
            return m
    return matches[0]
