from typing import Any


def _parse_hours_intervals(hours_str: str) -> list[tuple[int, int]]:
    """Parse comma-separated 24-hour HH:MM-HH:MM spans into (start_min, end_min) pairs."""
    cleaned = (hours_str or "").strip()
    if not cleaned or cleaned.lower() == "closed":
        return []
    intervals: list[tuple[int, int]] = []
    for part in cleaned.split(","):
        pieces = part.strip().split("-", 1)
        if len(pieces) != 2 or ":" not in pieces[0] or ":" not in pieces[1]:
            continue
        start_min = _parse_clock_minutes(pieces[0], allow_24=True)
        end_min = _parse_clock_minutes(pieces[1], allow_24=True)
        if start_min is None or end_min is None or end_min == start_min:
            continue
        if end_min < start_min:
            end_min += 1440
        intervals.append((start_min, end_min))
    return intervals


def _merchant_hours(merchant: dict[str, Any], day_key: str) -> str:
    """Return fallback hours string for merchant on day_key."""
    return str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")


def _is_dinner_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue's hours cover evening dinner service (>= 17:00 start or >= 19:30 close)."""
    intervals = _parse_hours_intervals(_merchant_hours(merchant, day_key))
    return any(start >= 1020 or end >= 1170 for start, end in intervals)


def _opens_before_noon(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue opens before 12:00 on day_key."""
    intervals = _parse_hours_intervals(_merchant_hours(merchant, day_key))
    return bool(intervals) and intervals[0][0] < 720


def _is_morning_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue opens by 10:30am on day_key."""
    intervals = _parse_hours_intervals(_merchant_hours(merchant, day_key))
    return bool(intervals) and intervals[0][0] <= 630


def _pair_distance_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Return integer haversine metres between two WGS-84 points."""
    return int(math.floor(_haversine_meters(lat1, lng1, lat2, lng2) + 0.5))


def _merchant_coords(merchant: dict[str, Any]) -> tuple[float, float] | None:
    """Extract finite (lat, lng) coordinates from a merchant dict when present."""
    lat = _as_finite_coord(merchant.get("lat"), -90.0, 90.0)
    lng = _as_finite_coord(merchant.get("lng"), -180.0, 180.0)
    return (lat, lng) if (lat is not None and lng is not None) else None


def _filter_walkable_open_merchants(
    city_open: list[dict[str, Any]],
    origin_coords: tuple[float, float] | None,
    keep_ids: set[str],
) -> list[dict[str, Any]]:
    """Keep open venues within walkable range of origin (or clustered around the nearest open venue)."""
    if origin_coords is None or not city_open:
        return city_open

    def _dist_from_origin(m: dict[str, Any]) -> int:
        coords = _merchant_coords(m)
        return (
            0
            if coords is None
            else _pair_distance_meters(origin_coords[0], origin_coords[1], coords[0], coords[1])
        )

    nearby = [
        m
        for m in city_open
        if _dist_from_origin(m) <= _MAX_WALKABLE_METERS or str(m["id"]) in keep_ids
    ]
    if any(_dist_from_origin(m) <= _MAX_WALKABLE_METERS for m in nearby):
        return nearby

    anchor = min(city_open, key=_dist_from_origin)
    a_coords = _merchant_coords(anchor)
    if a_coords is None:
        return city_open
    clustered = [
        m
        for m in city_open
        if str(m["id"]) in keep_ids
        or (mc := _merchant_coords(m)) is None
        or _pair_distance_meters(a_coords[0], a_coords[1], mc[0], mc[1]) <= _MAX_WALKABLE_METERS
    ]
    return clustered or city_open


def _build_slot_roles(
    city_open: list[dict[str, Any]],
    explicit_parts: list[str],
    day_key: str,
    max_slots: int,
    target_stops: int = 0,
) -> list[str]:
    """Build chronological itinerary slot labels from explicit day_parts or open catalogue mix."""
    food_open = [m for m in city_open if str(m["category"]) in _FOOD_CATEGORIES]
    non_food_open = [m for m in city_open if str(m["category"]) in _NON_FOOD_CATEGORIES]
    non_wellness_non_food = [m for m in non_food_open if str(m["category"]) != "wellness"]
    cafe_open = [m for m in food_open if str(m["category"]) == "coffee_and_bakery"]
    dining_open = [m for m in city_open if str(m["category"]) == "dining"]
    dinner_open = [
        m
        for m in city_open
        if str(m["category"]) in _HEAVY_FOOD_CATEGORIES and _is_dinner_suitable(m, day_key)
    ]
    avail_cats = {str(m["category"]) for m in city_open}

    if explicit_parts:
        requested_meal_pair = "lunch" in explicit_parts and "dinner" in explicit_parts
        roles = list(explicit_parts)
        if "dinner" in roles and not dinner_open:
            roles = [r for r in roles if r != "dinner"]
        if "lunch" in roles and (not food_open or ("dinner" in roles and len(food_open) < 2)):
            roles = [r for r in roles if r != "lunch"]
        if not roles:
            return []
        has_cafe_filler = (
            bool(cafe_open)
            and bool(dining_open)
            and ("morning" not in roles or len(cafe_open) >= 2)
        )
        has_between_filler = bool(non_wellness_non_food) or has_cafe_filler
        if requested_meal_pair:
            max_aft = 2 if len(non_wellness_non_food) >= 2 else (1 if has_between_filler else 0)
            while roles.count("afternoon") > max_aft:
                roles.remove("afternoon")
            if "afternoon" not in roles and len(roles) < max_slots:
                if has_between_filler and "lunch" in roles and "dinner" in roles:
                    roles.insert(roles.index("dinner"), "afternoon")
                elif "wellness" in avail_cats and "morning" not in roles:
                    roles.insert(0, "morning")
            if (
                "lunch" in roles
                and "dinner" in roles
                and target_stops >= 4
                and roles.count("afternoon") == 1
                and len(roles) < max_slots
                and len(non_wellness_non_food) >= 2
            ):
                roles.insert(roles.index("dinner"), "afternoon")
        if len(roles) > max_slots:
            if max_slots == 2 and "lunch" in roles and "dinner" in roles:
                roles = ["lunch", "dinner"]
            elif "dinner" in roles and max_slots >= 2:
                roles = roles[: max_slots - 1] + ["dinner"]
            else:
                roles = roles[:max_slots]
        return roles

    if not non_food_open:
        if avail_cats == {"dining"}:
            return ["lunch", "dinner"][:max_slots] if (len(dining_open) >= 2 and dinner_open) else ["lunch"]
        roles = []
        if "coffee_and_bakery" in avail_cats:
            roles.append("morning")
        elif "food_markets" in avail_cats:
            roles.append("late_morning")
        if "dining" in avail_cats or ("food_markets" in avail_cats and "late_morning" not in roles):
            roles.append("lunch")
        if len(roles) < min(max_slots, 3) and len(food_open) > len(roles):
            roles.append("dinner" if (len(dining_open) >= 2 and dinner_open) else "afternoon")
        return roles[:max_slots]

    if not food_open:
        early_count = sum(1 for m in non_food_open if _opens_before_noon(m, day_key))
        if max_slots == 1:
            slot = str(non_food_open[0].get("itinerary_slot") or "afternoon")
            if slot in ("morning", "late_morning") and early_count == 0:
                return ["afternoon"]
            return [slot if slot in ("morning", "late_morning", "afternoon") else "afternoon"]
        if early_count == 0:
            return ["afternoon", "afternoon"][:max_slots]
        base = (
            ["morning", "late_morning", "afternoon", "afternoon"]
            if ("wellness" in avail_cats or max_slots >= 3)
            else ["late_morning", "afternoon"]
        )
        return base[:max_slots]

    has_meal_food = bool(dining_open) or "food_markets" in avail_cats
    if not non_wellness_non_food:
        if cafe_open and dining_open:
            return ["morning", "late_morning", "lunch"][:max_slots]
        if has_meal_food:
            return ["morning", "lunch"][:max_slots]
        return ["morning", "late_morning"][:max_slots]

    if len(non_wellness_non_food) >= 2 and len(food_open) >= 2:
        if cafe_open or "wellness" in avail_cats:
            roles = (
                ["morning", "late_morning", "lunch", "afternoon"]
                if has_meal_food
                else ["morning", "late_morning", "afternoon", "afternoon"]
            )
        elif dinner_open:
            roles = ["late_morning", "lunch", "afternoon", "dinner"]
        else:
            roles = ["late_morning", "lunch", "afternoon"]
        return roles[:max_slots]

    if len(non_wellness_non_food) == 1 and len(food_open) >= 2:
        if dining_open and dinner_open and not cafe_open:
            roles = ["lunch", "afternoon", "dinner"]
        elif cafe_open and has_meal_food:
            roles = ["morning", "late_morning", "lunch"]
        elif cafe_open:
            roles = ["morning", "late_morning", "afternoon"]
        else:
            roles = ["late_morning", "lunch"]
        return roles[:max_slots]

    if len(food_open) == 1 and len(non_wellness_non_food) >= 2:
        roles = (
            ["morning", "late_morning", "afternoon"]
            if cafe_open
            else ["late_morning", "lunch", "afternoon"]
        )
        return roles[:max_slots]

    if cafe_open:
        return ["morning", "late_morning"][:max_slots]
    sole_nf = non_wellness_non_food[0]
    if (
        str(sole_nf["category"]) == "activities"
        or str(sole_nf.get("itinerary_slot") or "") == "afternoon"
    ):
        return ["lunch", "afternoon"][:max_slots]
    return ["late_morning", "lunch"][:max_slots]


def _is_eligible_for_role(
    merchant: dict[str, Any], role: str, day_key: str, has_food: bool
) -> bool:
    """Enforce hard meal and before-noon eligibility so incompatible venues never fill those slots."""
    cat = str(merchant["category"])
    if role == "dinner":
        return cat in _HEAVY_FOOD_CATEGORIES and _is_dinner_suitable(merchant, day_key)
    if role == "lunch" and has_food:
        return cat in _FOOD_CATEGORIES
    if role in ("morning", "late_morning"):
        return _opens_before_noon(merchant, day_key)
    return True


def _dinner_rank(merchant: dict[str, Any], day_key: str) -> tuple[int, int]:
    """Rank evening dining suitability: dedicated evening shift (>=17:00), then latest close."""
    ivs = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    shift_tier = (
        0
        if (len(ivs) >= 2 and any(s >= 1020 for s, _ in ivs))
        else (1 if any(e >= 1320 for _, e in ivs) else 2)
    )
    return shift_tier, -max((e for _, e in ivs), default=0)


def _role_preference_rank(
    merchant: dict[str, Any], role: str, day_key: str, has_food: bool, has_non_food: bool
) -> int:
    """Return 0 (strong match), 1 (acceptable), or 2 (poor fit) for placing merchant in role."""
    cat = str(merchant["category"])
    slot = str(merchant.get("itinerary_slot") or "")
    if role == "dinner":
        return 0
    if role == "lunch":
        return 0 if cat in _HEAVY_FOOD_CATEGORIES else 1
    if role == "morning":
        if not _is_morning_suitable(merchant, day_key):
            return 2
        return 0 if cat in ("coffee_and_bakery", "wellness") else 1
    if role == "late_morning":
        if has_non_food:
            return 0 if cat in ("shops", "florists", "wellness", "activities") else 1
        return 0 if slot == "late_morning" else 1
    # afternoon: prefer non-workout non-food, then cafes, avoiding post-meal wellness or extra dining.
    if cat in ("activities", "shops", "florists"):
        return 0
    if cat == "coffee_and_bakery":
        return 1
    return 2 if has_food else 1


def _pick_best_for_slot(
    candidates: list[dict[str, Any]],
    *,
    role: str,
    day_key: str,
    has_food: bool,
    has_non_food: bool,
    prev_coords: tuple[float, float] | None,
    neighbor_food: bool,
    remaining_locked: set[str],
    used_cats: set[str],
    prio_set: set[str],
    cat_index: dict[str, int],
) -> dict[str, Any]:
    """Select the single best eligible candidate for one itinerary slot."""
    def _rank(merchant: dict[str, Any]) -> tuple[Any, ...]:
        mid = str(merchant["id"])
        cat = str(merchant["category"])
        pref = _role_preference_rank(merchant, role, day_key, has_food, has_non_food)
        dinner_tier, dinner_close = (
            _dinner_rank(merchant, day_key) if role == "dinner" else (0, 0)
        )
        adj_food = 1 if (neighbor_food and cat in _FOOD_CATEGORIES and has_non_food) else 0
        mc = _merchant_coords(merchant)
        dist = (
            0
            if (prev_coords is None or mc is None)
            else _pair_distance_meters(prev_coords[0], prev_coords[1], mc[0], mc[1])
        )
        return (
            pref,
            0 if mid in remaining_locked else 1,
            dinner_tier,
            dinner_close,
            adj_food,
            0 if cat not in used_cats else 1,
            0 if mid in prio_set else 1,
            dist,
            cat_index.get(mid, 9999),
        )

    return min(candidates, key=_rank)


def _select_itinerary_plan(
    city_slug: str,
    selected_categories: list[str],
    day_key: str,
    prioritized_ids: list[str] | None = None,
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    day_parts: list[str] | None = None,
    target_stops: int = 0,
    locked_ids: list[str] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """Greedily plan slot-ordered, walkable (merchant, role) stops preferring distinct categories."""
    pool_src = _REWARDS_MERCHANTS if merchants is None else merchants
    cat_index = {str(m["id"]): idx for idx, m in enumerate(pool_src)}
    filter_set = {c for c in selected_categories if c in _CATEGORY_DISPLAY_NAMES}
    city_merchants = [
        m
        for m in pool_src
        if m["city"] == city_slug and (not filter_set or m["category"] in filter_set)
    ]
    city_open = [
        m
        for m in city_merchants
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    if not city_open:
        role_rank = {role: idx for idx, role in enumerate(_ITINERARY_ROLES)}
        closed_stops = sorted(
            city_merchants[:effective_cap],
            key=lambda m: (
                role_rank.get(str(m.get("itinerary_slot") or ""), 99),
                cat_index.get(str(m["id"]), 9999),
            ),
        )
        return [
            (
                m,
                str(m.get("itinerary_slot") or "afternoon")
                if str(m.get("itinerary_slot") or "") in _ITINERARY_ROLE_LABELS
                else "afternoon",
            )
            for m in closed_stops
        ]

    valid_lat = _as_finite_coord(origin_lat, -90.0, 90.0)
    valid_lng = _as_finite_coord(origin_lng, -180.0, 180.0)
    origin_coords = (
        (valid_lat, valid_lng) if (valid_lat is not None and valid_lng is not None) else None
    )
    prio_set = {mid for mid in (prioritized_ids or []) if isinstance(mid, str)}
    raw_locked = {mid for mid in (locked_ids or []) if isinstance(mid, str)}
    city_open = _filter_walkable_open_merchants(city_open, origin_coords, raw_locked)
    active_locked = {mid for mid in raw_locked if any(str(m["id"]) == mid for m in city_open)}

    max_slots = min(len(city_open), effective_cap)
    roles = _build_slot_roles(
        city_open, _normalize_day_parts(day_parts), day_key, max_slots, target_stops
    )
    if not roles:
        return []

    has_food = any(str(m["category"]) in _FOOD_CATEGORIES for m in city_open)
    has_non_food = any(str(m["category"]) in _NON_FOOD_CATEGORIES for m in city_open)
    # Reserve strict meal slots first (dinner, then lunch) so optional slots never steal sole meal venues.
    slot_order = (
        [i for i, r in enumerate(roles) if r == "dinner"]
        + [i for i, r in enumerate(roles) if r == "lunch"]
        + [i for i, r in enumerate(roles) if r not in ("dinner", "lunch")]
    )
    picked_by_slot: dict[int, dict[str, Any]] = {}
    used_ids: set[str] = set()
    used_cats: set[str] = set()
    prev_coords = origin_coords

    for step_idx, slot_idx in enumerate(slot_order):
        role = roles[slot_idx]
        remaining_slots = len(slot_order) - step_idx
        remaining_locked = active_locked - used_ids
        eligible = [
            m
            for m in city_open
            if str(m["id"]) not in used_ids
            and _is_eligible_for_role(m, role, day_key, has_food)
        ]
        if not eligible:
            continue
        locked_eligible = [m for m in eligible if str(m["id"]) in remaining_locked]
        must_pick_locked = bool(locked_eligible) and len(remaining_locked) >= remaining_slots
        candidates = locked_eligible if must_pick_locked else eligible
        # Reserve scarce before-noon openers for unfilled morning/late_morning slots when alternatives exist.
        if role not in ("morning", "late_morning"):
            early_slots_left = sum(
                1
                for j in range(len(roles))
                if roles[j] in ("morning", "late_morning") and j not in picked_by_slot
            )
            if early_slots_left > 0:
                early_left = {
                    str(m["id"])
                    for m in city_open
                    if str(m["id"]) not in used_ids and _opens_before_noon(m, day_key)
                }
                if 0 < len(early_left) <= early_slots_left:
                    non_early = [m for m in candidates if str(m["id"]) not in early_left]
                    if non_early:
                        candidates = non_early

        prev_slot_m = picked_by_slot.get(slot_idx - 1)
        next_slot_m = picked_by_slot.get(slot_idx + 1)
        neighbor_food = (
            (prev_slot_m is not None and str(prev_slot_m["category"]) in _FOOD_CATEGORIES)
            or (next_slot_m is not None and str(next_slot_m["category"]) in _FOOD_CATEGORIES)
        )
        pick = _pick_best_for_slot(
            candidates,
            role=role,
            day_key=day_key,
            has_food=has_food,
            has_non_food=has_non_food,
            prev_coords=prev_coords,
            neighbor_food=neighbor_food,
            remaining_locked=remaining_locked,
            used_cats=used_cats,
            prio_set=prio_set,
            cat_index=cat_index,
        )
        picked_by_slot[slot_idx] = pick
        used_ids.add(str(pick["id"]))
        used_cats.add(str(pick["category"]))
        if role not in ("dinner", "lunch"):
            prev_coords = _merchant_coords(pick)

    return [(picked_by_slot[i], roles[i]) for i in range(len(roles)) if i in picked_by_slot]


def _build_itinerary_route_specs(
    o_lat3: float,
    o_lng3: float,
    stops: list[dict[str, Any]],
    mode_api: str,
    *,
    include_arrival: bool = True,
    skip_leg_keys: set[str] | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    """Build ordered WALK arrival + optional DRIVE arrival + inter-stop WALK compute_routes specs."""
    specs: list[tuple[str, str, dict[str, Any]]] = []
    if not stops:
        return specs
    if include_arrival:
        first = stops[0]
        specs.append(
            (
                "arrival_walk",
                "compute_routes",
                _build_route_request(
                    o_lat3, o_lng3, float(first["lat"]), float(first["lng"]), "WALK", True
                ),
            )
        )
        if mode_api == "DRIVE":
            specs.append(
                (
                    "arrival_drive",
                    "compute_routes",
                    _build_route_request(
                        o_lat3, o_lng3, float(first["lat"]), float(first["lng"]), "DRIVE", False
                    ),
                )
            )
    excluded = skip_leg_keys or set()
    for idx in range(len(stops) - 1):
        src_m, dst_m = stops[idx], stops[idx + 1]
        leg_key = f"leg:{src_m['id']}:{dst_m['id']}"
        if leg_key in excluded:
            continue
        specs.append(
            (
                leg_key,
                "compute_routes",
                _build_route_request(
                    float(src_m["lat"]),
                    float(src_m["lng"]),
                    float(dst_m["lat"]),
                    float(dst_m["lng"]),
                    "WALK",
                    True,
                ),
            )
        )
    return specs


def _bridge_closed_itinerary_routes(
    o_lat3: float,
    o_lng3: float,
    stops: list[dict[str, Any]],
    open_stops: list[dict[str, Any]],
    planned_leg_keys: set[str],
    mode_api: str,
    batch: dict[str, dict[str, Any] | None],
    skipped_closed: list[str],
) -> tuple[dict[str, dict[str, Any] | None], int, int]:
    """Reuse valid Hop 2 routes and run Hop 2b bridging for closed first or middle stops."""
    first_remained = bool(open_stops) and str(open_stops[0]["id"]) == str(stops[0]["id"])
    active_routes: dict[str, dict[str, Any] | None] = {}
    if first_remained:
        if "arrival_walk" in batch:
            active_routes["arrival_walk"] = batch["arrival_walk"]
        if mode_api == "DRIVE" and "arrival_drive" in batch:
            active_routes["arrival_drive"] = batch["arrival_drive"]
    for leg_key in planned_leg_keys:
        if leg_key in batch:
            active_routes[leg_key] = batch[leg_key]

    if not open_stops or not skipped_closed:
        return active_routes, 0, 0

    bridge_specs = _build_itinerary_route_specs(
        o_lat3,
        o_lng3,
        open_stops,
        mode_api,
        include_arrival=not first_remained,
        skip_leg_keys=planned_leg_keys,
    )
    if not bridge_specs:
        return active_routes, 0, 0
    bridge_batch, b_attempted, b_failed = _execute_mcp_batch(bridge_specs)
    for key, val in bridge_batch.items():
        active_routes[key] = val
    return active_routes, b_attempted, b_failed


def _parse_itinerary_routes_and_items(
    o_lat3: float,
    o_lng3: float,
    open_stops: list[dict[str, Any]],
    roles_by_id: dict[str, str],
    place_results: dict[str, dict[str, Any]],
    active_routes: dict[str, dict[str, Any] | None],
    mode_api: str,
    sources: list[dict[str, str]],
    seen_uris: set[str],
) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    """Parse arrival route, inter-stop WALK legs, and per-stop rewards_items entries."""
    arr_walk_info: dict[str, Any] | None = None
    arr_drive_info: dict[str, Any] | None = None
    arrival_leg_ui: dict[str, Any] | None = None
    if open_stops:
        active_first = open_stops[0]
        arr_approx = _approx_distance_meters(
            o_lat3, o_lng3, float(active_first["lat"]), float(active_first["lng"])
        )
        parsed_walk: dict[str, Any] = _parse_route_result(
            active_routes.get("arrival_walk"),
            arr_approx,
            "WALK",
            True,
            route_label=f"Walk to {active_first['name']} - Google Maps",
        )
        arr_walk_info = parsed_walk
        _add_source(sources, seen_uris, parsed_walk["source"])
        if parsed_walk["within_bounds"]:
            arrival_leg_ui = {
                "to_id": str(active_first["id"]),
                "distance_meters": parsed_walk["distance_meters"],
                "duration_minutes": parsed_walk["duration_minutes"],
                "distance_status": parsed_walk["distance_status"],
            }
            if parsed_walk["encoded_polyline"]:
                arrival_leg_ui["encoded_polyline"] = parsed_walk["encoded_polyline"]
        if mode_api == "DRIVE":
            parsed_drive: dict[str, Any] = _parse_route_result(
                active_routes.get("arrival_drive"),
                arr_approx,
                "DRIVE",
                False,
                route_label=f"Drive to {active_first['name']} - Google Maps",
            )
            arr_drive_info = parsed_drive
            _add_source(sources, seen_uris, parsed_drive["source"])

    itinerary_legs: list[dict[str, Any]] = []
    for idx in range(len(open_stops) - 1):
        src_m, dst_m = open_stops[idx], open_stops[idx + 1]
        leg_key = f"leg:{src_m['id']}:{dst_m['id']}"
        approx_leg = _approx_distance_meters(
            float(src_m["lat"]),
            float(src_m["lng"]),
            float(dst_m["lat"]),
            float(dst_m["lng"]),
        )
        leg_info = _parse_route_result(
            active_routes.get(leg_key),
            approx_leg,
            "WALK",
            True,
            route_label=f"Walk: {src_m['name']} to {dst_m['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, leg_info["source"])
        if leg_info["within_bounds"]:
            leg_ui: dict[str, Any] = {
                "from_id": str(src_m["id"]),
                "to_id": str(dst_m["id"]),
                "distance_meters": leg_info["distance_meters"],
                "duration_minutes": leg_info["duration_minutes"],
                "distance_status": leg_info["distance_status"],
            }
            if leg_info["encoded_polyline"]:
                leg_ui["encoded_polyline"] = leg_info["encoded_polyline"]
            itinerary_legs.append(leg_ui)

    items_ui: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(open_stops):
        mid = str(m["id"])
        if idx == 0 and (arr_drive_info is not None or arr_walk_info is not None):
            r_info = (
                arr_drive_info
                if (mode_api == "DRIVE" and arr_drive_info is not None)
                else arr_walk_info
            )
        else:
            approx_d = _approx_distance_meters(
                o_lat3, o_lng3, float(m["lat"]), float(m["lng"])
            )
            r_info = _parse_route_result(None, approx_d, mode_api, False)
        if r_info is not None:
            entry = _format_item_entry(
                place_results[mid], r_info, itinerary_role=roles_by_id.get(mid, "")
            )
            if entry is not None:
                items_ui[mid] = entry

    return arrival_leg_ui, arr_walk_info, arr_drive_info, itinerary_legs, items_ui
