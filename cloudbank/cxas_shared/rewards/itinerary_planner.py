from typing import Any


def _parse_hours_intervals(hours_str: str) -> list[tuple[int, int]]:
    """Parse comma-separated 24-hour HH:MM-HH:MM spans into (start_min, end_min) pairs."""
    cleaned = (hours_str or "").strip()
    if not cleaned or cleaned.lower() == "closed":
        return []
    intervals: list[tuple[int, int]] = []
    for part in cleaned.split(","):
        seg = part.strip()
        if "-" not in seg:
            continue
        pieces = seg.split("-", 1)
        start_tok = pieces[0].strip()
        end_tok = pieces[1].strip()
        if ":" not in start_tok or ":" not in end_tok:
            continue
        sh_s, sm_s = start_tok.split(":", 1)
        eh_s, em_s = end_tok.split(":", 1)
        if not (sh_s.isdigit() and sm_s.isdigit() and eh_s.isdigit() and em_s.isdigit()):
            continue
        sh, sm, eh, em = int(sh_s), int(sm_s), int(eh_s), int(em_s)
        if not (0 <= sh <= 24 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
            continue
        if (sh == 24 and sm != 0) or (eh == 24 and em != 0):
            continue
        start_min = sh * 60 + sm
        end_min = eh * 60 + em
        if end_min == start_min:
            continue
        if end_min < start_min:
            end_min += 1440
        intervals.append((start_min, end_min))
    return intervals


def _is_dinner_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue's hours cover evening dinner service (>= 17:00 start or >= 19:30 close)."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    return any(start >= 1020 or end >= 1170 for start, end in intervals)


def _dinner_service_score(merchant: dict[str, Any], day_key: str) -> int:
    """Rank dinner suitability: 2 for split evening shift (>= 17:00), 1 for late close (>= 22:00), else 0."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    if len(intervals) >= 2 and any(start >= 1020 for start, _ in intervals):
        return 2
    if any(end >= 1320 for _, end in intervals):
        return 1
    return 0


def _is_morning_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue opens by 10:30am on day_key."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    return bool(intervals) and intervals[0][0] <= 630


def _pair_distance_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Return integer haversine metres between two WGS-84 points (matches TypeScript parity kernel)."""
    return int(math.floor(_haversine_meters(lat1, lng1, lat2, lng2) + 0.5))


def _merchant_coords(merchant: dict[str, Any]) -> tuple[float, float] | None:
    """Extract finite (lat, lng) coordinates from a merchant dict when present."""
    lat = _as_finite_coord(merchant.get("lat"), -90.0, 90.0)
    lng = _as_finite_coord(merchant.get("lng"), -180.0, 180.0)
    if lat is None or lng is None:
        return None
    return lat, lng


def _preferred_cats_for_role(
    role: str,
    has_non_food: bool,
    has_food: bool,
    has_non_workout_non_food: bool,
    has_cafe: bool,
    has_meal_food: bool,
) -> tuple[str, ...]:
    """Return preferred category tuple for an itinerary day-part role."""
    if role == "morning":
        if has_food:
            return ("coffee_and_bakery", "wellness")
        return ("wellness", "shops", "florists", "activities")
    if role == "late_morning":
        if has_non_food:
            return ("shops", "florists", "wellness", "activities")
        return ("food_markets", "coffee_and_bakery", "dining")
    if role == "lunch":
        if has_meal_food:
            return ("dining", "food_markets")
        if has_food:
            return ("coffee_and_bakery",)
        return ("shops", "florists", "activities", "wellness")
    if role == "afternoon":
        if has_non_workout_non_food:
            return ("activities", "shops", "florists")
        if has_cafe and has_food:
            return ("coffee_and_bakery",)
        if has_non_food:
            return ("wellness",)
        return ("food_markets", "dining")
    if has_food:
        return ("dining", "food_markets")
    return ("activities", "shops", "florists", "wellness")


def _role_specs_explicit(
    city_open: list[dict[str, Any]],
    explicit_day_parts: list[str],
    day_key: str,
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    non_food_open: list[dict[str, Any]],
    non_workout_non_food: list[dict[str, Any]],
    has_meal_food: bool,
    target_stops: int = 0,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs when the caller explicitly requested meal or time-of-day parts."""
    has_food = bool(food_open)
    has_non_food = bool(non_food_open)
    has_non_workout = bool(non_workout_non_food)
    cafe_open = [m for m in city_open if str(m["category"]) == "coffee_and_bakery"]
    has_cafe = bool(cafe_open)
    # Only food/meal venues open in the evening qualify for the Dinner slot (never cinemas/gyms).
    meal_dinner_open = [
        m
        for m in city_open
        if str(m["category"]) in _HEAVY_FOOD_CATEGORIES and _is_dinner_suitable(m, day_key)
    ]

    requested_meal_pair = (
        "lunch" in explicit_day_parts and "dinner" in explicit_day_parts
    )
    roles = list(explicit_day_parts)
    if "dinner" in roles and not meal_dinner_open:
        roles = [r for r in roles if r != "dinner"]
    # Two distinct meal roles require at least two distinct open food venues so non-food venues are never labelled Lunch.
    if "lunch" in roles and (not has_food or ("dinner" in roles and len(food_open) < 2)):
        roles = [r for r in roles if r != "lunch"]
    if not roles:
        return []

    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    max_slots = min(len(city_open), effective_cap)
    # Require a dedicated second cafe when morning is already requested so one cafe does not stack 4 meals.
    has_cafe_afternoon_filler = (
        has_cafe
        and "dining" in avail_cats
        and ("morning" not in roles or len(cafe_open) >= 2)
    )
    has_afternoon_filler = has_non_workout or has_cafe_afternoon_filler
    if requested_meal_pair:
        # Remove unsupported afternoon fillers whenever a meal pair was requested, even if lunch or dinner dropped.
        max_between_afternoon = (
            2
            if len(non_workout_non_food) >= 2
            else (1 if has_afternoon_filler else 0)
        )
        while roles.count("afternoon") > max_between_afternoon:
            roles.remove("afternoon")
        if "afternoon" not in roles and len(roles) < max_slots:
            if has_afternoon_filler and "lunch" in roles and "dinner" in roles:
                lunch_idx = roles.index("lunch")
                roles = roles[: lunch_idx + 1] + ["afternoon"] + roles[lunch_idx + 1 :]
            elif (
                "wellness" in avail_cats
                and "morning" not in roles
                and ("lunch" in roles or "dinner" in roles)
            ):
                roles = ["morning"] + roles
        if (
            "lunch" in roles
            and "dinner" in roles
            and target_stops >= 4
            and roles.count("afternoon") == 1
            and len(roles) < max_slots
            and len(non_workout_non_food) >= 2
        ):
            aft_idx = roles.index("afternoon")
            roles = roles[: aft_idx + 1] + ["afternoon"] + roles[aft_idx + 1 :]
    needed_non_food_for_late_morning = (
        1
        + (0 if has_cafe else 1)
        + (roles.count("afternoon") if has_non_workout else 0)
    )
    if (
        "morning" in explicit_day_parts
        and "morning" in roles
        and "lunch" in roles
        and "late_morning" not in roles
        and len(roles) < max_slots
        and len(non_food_open) >= needed_non_food_for_late_morning
    ):
        morn_idx = roles.index("morning")
        roles = roles[: morn_idx + 1] + ["late_morning"] + roles[morn_idx + 1 :]

    if len(roles) > max_slots:
        if max_slots == 2 and "lunch" in roles and "dinner" in roles:
            roles = ["lunch", "dinner"]
        elif "dinner" in roles and max_slots >= 2:
            while len(roles) > max_slots and roles.count("afternoon") >= 2:
                roles.remove("afternoon")
            if len(roles) > max_slots:
                roles = roles[: max_slots - 1] + ["dinner"]
        else:
            roles = roles[:max_slots]
    return [
        (
            role,
            _preferred_cats_for_role(
                role, has_non_food, has_food, has_non_workout, has_cafe, has_meal_food
            ),
        )
        for role in roles
    ]


def _role_specs_food_only(
    city_open: list[dict[str, Any]],
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    dining_open: list[dict[str, Any]],
    dining_dinner_open: list[dict[str, Any]],
    has_cafe: bool,
    has_meal_food: bool,
    max_slots: int = _MAX_ITINERARY_STOPS,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs for food-only selections without stacking 3+ consecutive lunches."""
    if avail_cats == {"dining"}:
        roles = (
            ["lunch", "dinner"]
            if len(dining_open) >= 2 and bool(dining_dinner_open)
            else ["lunch"]
        )
    elif len(avail_cats) == 1:
        first_role = "morning" if has_cafe else "late_morning"
        roles = [first_role, "afternoon"] if len(food_open) >= 2 else [first_role]
    else:
        roles = []
        if has_cafe:
            roles.append("morning")
        elif "food_markets" in avail_cats:
            roles.append("late_morning")
        if "dining" in avail_cats or (
            "food_markets" in avail_cats and "late_morning" not in roles
        ):
            roles.append("lunch")
        if len(dining_open) >= 2 and bool(dining_dinner_open) and len(roles) < 3:
            roles.append("dinner")
        if not roles:
            roles = ["lunch"]
    roles = roles[: min(len(roles), len(city_open), max_slots, 3)]
    return [
        (
            role,
            _preferred_cats_for_role(
                role, False, True, False, has_cafe, has_meal_food
            ),
        )
        for role in roles
    ]


def _role_specs_non_food_only(
    non_food_open: list[dict[str, Any]],
    *,
    avail_cats: set[str],
    has_non_workout: bool,
    max_slots: int = _MAX_ITINERARY_STOPS,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs for non-food-only selections (never labelling shops/arts as Lunch or Dinner)."""
    count = min(max_slots, len(non_food_open))
    if count == 1:
        raw_slot = str(non_food_open[0].get("itinerary_slot") or "afternoon")
        roles = [
            raw_slot
            if raw_slot in ("morning", "late_morning", "afternoon")
            else "afternoon"
        ]
    elif count == 2:
        roles = (
            ["morning", "afternoon"]
            if "wellness" in avail_cats
            else ["late_morning", "afternoon"]
        )
    elif count == 3:
        roles = ["morning", "late_morning", "afternoon"]
    else:
        roles = ["morning", "late_morning", "afternoon", "afternoon"]
    return [
        (
            role,
            _preferred_cats_for_role(role, True, False, has_non_workout, False, False),
        )
        for role in roles
    ]


def _role_specs_mixed(
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    non_food_open: list[dict[str, Any]],
    dining_dinner_open: list[dict[str, Any]],
    has_non_workout: bool,
    has_cafe: bool,
    has_meal_food: bool,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build alternating food/non-food role specs that never schedule wellness after dining."""
    if not has_non_workout:
        if has_cafe and "dining" in avail_cats:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("wellness",)),
                ("lunch", ("dining",)),
            ]
        if has_meal_food:
            return [
                ("morning", ("wellness",)),
                ("lunch", ("dining", "food_markets")),
            ]
        return [
            ("morning", ("wellness",)),
            ("late_morning", ("coffee_and_bakery",)),
        ]

    if len(non_food_open) >= 2 and len(food_open) >= 2:
        if has_cafe or "wellness" in avail_cats:
            if has_meal_food:
                return [
                    ("morning", ("coffee_and_bakery", "wellness")),
                    ("late_morning", ("shops", "florists", "wellness", "activities")),
                    ("lunch", ("dining", "food_markets")),
                    ("afternoon", ("activities", "shops", "florists")),
                ]
            return [
                ("morning", ("coffee_and_bakery", "wellness")),
                ("late_morning", ("shops", "florists", "wellness", "activities")),
                ("afternoon", ("coffee_and_bakery",)),
                ("afternoon", ("activities", "shops", "florists")),
            ]
        if bool(dining_dinner_open):
            return [
                ("late_morning", ("shops", "florists", "activities")),
                ("lunch", ("dining", "food_markets")),
                ("afternoon", ("activities", "shops", "florists")),
                ("dinner", ("dining", "food_markets")),
            ]
        return [
            ("late_morning", ("shops", "florists", "activities")),
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]

    if len(non_food_open) == 1 and len(food_open) >= 2:
        if "dining" in avail_cats and bool(dining_dinner_open) and not has_cafe:
            return [
                ("lunch", ("dining", "food_markets")),
                ("afternoon", ("activities", "shops", "florists")),
                ("dinner", ("dining", "food_markets")),
            ]
        if has_cafe and has_meal_food:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "activities")),
                ("lunch", ("dining", "food_markets")),
            ]
        if has_cafe:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "activities")),
                ("afternoon", ("coffee_and_bakery",)),
            ]
        return [
            ("late_morning", ("shops", "florists", "activities")),
            ("lunch", ("dining", "food_markets")),
        ]

    if len(food_open) == 1 and len(non_food_open) >= 2:
        if str(food_open[0]["category"]) == "coffee_and_bakery":
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "wellness", "activities")),
                ("afternoon", ("activities", "shops", "florists")),
            ]
        return [
            ("late_morning", ("shops", "florists", "wellness", "activities")),
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]

    if str(food_open[0]["category"]) == "coffee_and_bakery":
        return [
            ("morning", ("coffee_and_bakery",)),
            ("late_morning", ("shops", "florists", "wellness", "activities")),
        ]
    if (
        str(non_food_open[0]["category"]) == "activities"
        or str(non_food_open[0].get("itinerary_slot") or "") == "afternoon"
    ):
        return [
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]
    return [
        ("late_morning", ("shops", "florists", "wellness")),
        ("lunch", ("dining", "food_markets")),
    ]


def _build_itinerary_role_specs(
    city_open: list[dict[str, Any]],
    explicit_day_parts: list[str],
    day_key: str,
    *,
    target_stops: int = 0,
) -> list[tuple[str, tuple[str, ...]]]:
    """Dispatch chronological day-part role planning to focused branch helpers."""
    if not city_open:
        return []
    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    max_slots = min(len(city_open), effective_cap)
    avail_cats = {str(m["category"]) for m in city_open}
    food_open = [m for m in city_open if str(m["category"]) in _FOOD_CATEGORIES]
    non_food_open = [m for m in city_open if str(m["category"]) in _NON_FOOD_CATEGORIES]
    non_workout_non_food = [
        m for m in non_food_open if str(m["category"]) != "wellness"
    ]
    has_non_workout = bool(non_workout_non_food)
    has_cafe = "coffee_and_bakery" in avail_cats
    has_meal_food = "dining" in avail_cats or "food_markets" in avail_cats
    dining_open = [m for m in city_open if str(m["category"]) == "dining"]
    dining_dinner_open = [m for m in dining_open if _is_dinner_suitable(m, day_key)]

    if explicit_day_parts:
        return _role_specs_explicit(
            city_open,
            explicit_day_parts,
            day_key,
            avail_cats=avail_cats,
            food_open=food_open,
            non_food_open=non_food_open,
            non_workout_non_food=non_workout_non_food,
            has_meal_food=has_meal_food,
            target_stops=target_stops,
        )
    if food_open and not non_food_open:
        return _role_specs_food_only(
            city_open,
            avail_cats=avail_cats,
            food_open=food_open,
            dining_open=dining_open,
            dining_dinner_open=dining_dinner_open,
            has_cafe=has_cafe,
            has_meal_food=has_meal_food,
            max_slots=max_slots,
        )
    if non_food_open and not food_open:
        return _role_specs_non_food_only(
            non_food_open,
            avail_cats=avail_cats,
            has_non_workout=has_non_workout,
            max_slots=max_slots,
        )
    return _role_specs_mixed(
        avail_cats=avail_cats,
        food_open=food_open,
        non_food_open=non_food_open,
        dining_dinner_open=dining_dinner_open,
        has_non_workout=has_non_workout,
        has_cafe=has_cafe,
        has_meal_food=has_meal_food,
    )[:max_slots]


def _score_itinerary_candidate(
    seq: list[dict[str, Any]],
    role_specs: list[tuple[str, tuple[str, ...]]],
    day_key: str,
    prio_set: set[str],
    cat_index: dict[str, int],
    origin_coords: tuple[float, float] | None,
    locked_set: set[str] | None = None,
) -> tuple[Any, ...]:
    """Compute lexicographic pacing + locked stops + hours + variety + shortest-path cost (lower is better)."""
    k = len(seq)
    adjacent_food = sum(
        1
        for i in range(k - 1)
        if str(seq[i]["category"]) in _FOOD_CATEGORIES
        and str(seq[i + 1]["category"]) in _FOOD_CATEGORIES
    )
    post_dining_wellness = sum(
        1
        for i in range(k)
        if str(seq[i]["category"]) in _HEAVY_FOOD_CATEGORIES
        for j in range(i + 1, k)
        if str(seq[j]["category"]) == "wellness"
    )
    non_dinner_in_dinner = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "dinner"
        and (
            str(seq[i]["category"]) not in _HEAVY_FOOD_CATEGORIES
            or not _is_dinner_suitable(seq[i], day_key)
        )
    )
    non_lunch_in_lunch = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "lunch"
        and any(cat in _FOOD_CATEGORIES for cat in role_specs[i][1])
        and str(seq[i]["category"]) not in _FOOD_CATEGORIES
    )
    chosen_ids = {str(m["id"]) for m in seq}
    missing_locked = (
        sum(1 for lid in locked_set if lid not in chosen_ids) if locked_set else 0
    )
    non_morning_in_morning = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "morning" and not _is_morning_suitable(seq[i], day_key)
    )
    preferred_matches = sum(
        1 for i in range(k) if str(seq[i]["category"]) in role_specs[i][1]
    )
    distinct_cats = len({str(m["category"]) for m in seq})
    dinner_bonus = sum(
        _dinner_service_score(seq[i], day_key)
        for i in range(k)
        if role_specs[i][0] == "dinner"
    )
    prio_overlap = sum(1 for m in seq if str(m["id"]) in prio_set)

    total_meters = 0
    prev_coords = origin_coords
    for m in seq:
        cur_coords = _merchant_coords(m)
        if prev_coords is not None and cur_coords is not None:
            total_meters += _pair_distance_meters(
                prev_coords[0], prev_coords[1], cur_coords[0], cur_coords[1]
            )
        prev_coords = cur_coords

    index_tiebreak = tuple(cat_index.get(str(m["id"]), 9999) for m in seq)
    return (
        non_dinner_in_dinner,
        non_lunch_in_lunch,
        missing_locked,
        adjacent_food,
        post_dining_wellness,
        non_morning_in_morning,
        -preferred_matches,
        -distinct_cats,
        -dinner_bonus,
        -prio_overlap,
        total_meters,
        index_tiebreak,
    )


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
        if coords is None:
            return 0
        return _pair_distance_meters(
            origin_coords[0], origin_coords[1], coords[0], coords[1]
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
        or _pair_distance_meters(a_coords[0], a_coords[1], mc[0], mc[1])
        <= _MAX_WALKABLE_METERS
    ]
    return clustered or city_open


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
    explicit_include_ids: list[str] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """Deterministically plan logically paced, walkable, geographically coherent (merchant, role) stops."""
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
    city_closed = [
        m
        for m in city_merchants
        if str(m["fallback_hours_by_day"][day_key]).lower() == "closed"
    ]

    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    if not city_open:
        role_rank = {role: idx for idx, role in enumerate(_ITINERARY_ROLES)}
        fallback_stops = list(city_closed[:effective_cap])
        fallback_stops.sort(
            key=lambda m: (
                role_rank.get(str(m.get("itinerary_slot") or ""), 99),
                cat_index.get(str(m["id"]), 9999),
            )
        )
        return [
            (
                m,
                str(m.get("itinerary_slot") or "afternoon")
                if str(m.get("itinerary_slot") or "") in _ITINERARY_ROLE_LABELS
                else "afternoon",
            )
            for m in fallback_stops
        ]

    valid_lat = _as_finite_coord(origin_lat, -90.0, 90.0)
    valid_lng = _as_finite_coord(origin_lng, -180.0, 180.0)
    origin_coords = (
        (valid_lat, valid_lng)
        if (valid_lat is not None and valid_lng is not None)
        else None
    )
    prio_set = {mid for mid in (prioritized_ids or []) if isinstance(mid, str)}
    raw_locked_set = {mid for mid in (locked_ids or []) if isinstance(mid, str)}
    keep_walkable_ids = raw_locked_set | {
        mid for mid in (explicit_include_ids or []) if isinstance(mid, str)
    }
    city_open = _filter_walkable_open_merchants(city_open, origin_coords, keep_walkable_ids)
    open_ids = {str(m["id"]) for m in city_open}
    active_locked_set = {mid for mid in raw_locked_set if mid in open_ids}

    explicit_parts = _normalize_day_parts(day_parts)
    role_specs = _build_itinerary_role_specs(
        city_open, explicit_parts, day_key, target_stops=target_stops
    )
    if not role_specs:
        return []

    def _origin_dist(m: dict[str, Any]) -> int:
        coords = _merchant_coords(m)
        if origin_coords is None or coords is None:
            return 0
        return _pair_distance_meters(
            origin_coords[0], origin_coords[1], coords[0], coords[1]
        )

    locked_merchants = [m for m in city_open if str(m["id"]) in active_locked_set]
    slot_candidates: list[list[dict[str, Any]]] = []
    for role, pref_cats in role_specs:
        ranked = sorted(
            city_open,
            key=lambda m, r=role, pc=pref_cats: (
                0 if str(m["category"]) in pc else 1,
                0
                if (
                    (
                        r == "dinner"
                        and str(m["category"]) in _HEAVY_FOOD_CATEGORIES
                        and _is_dinner_suitable(m, day_key)
                    )
                    or (r == "morning" and _is_morning_suitable(m, day_key))
                    or r not in ("dinner", "morning")
                )
                else 1,
                0 if str(m["id"]) in active_locked_set else 1,
                0 if str(m["id"]) in prio_set else 1,
                _origin_dist(m),
                cat_index.get(str(m["id"]), 9999),
            ),
        )
        cands = ranked[:_MAX_SLOT_CANDIDATES]
        cand_ids = {str(m["id"]) for m in cands}
        for lm in locked_merchants:
            if str(lm["id"]) not in cand_ids:
                cands.append(lm)
                cand_ids.add(str(lm["id"]))
        slot_candidates.append(cands)

    best_score: tuple[Any, ...] | None = None
    best_seq: list[dict[str, Any]] = []
    num_slots = len(role_specs)

    def _search(slot_idx: int, chosen: list[dict[str, Any]], used_ids: set[str]) -> None:
        nonlocal best_score, best_seq
        if slot_idx == num_slots:
            score = _score_itinerary_candidate(
                chosen,
                role_specs,
                day_key,
                prio_set,
                cat_index,
                origin_coords,
                active_locked_set,
            )
            if best_score is None or score < best_score:
                best_score = score
                best_seq = list(chosen)
            return
        for cand in slot_candidates[slot_idx]:
            cid = str(cand["id"])
            if cid in used_ids:
                continue
            _search(slot_idx + 1, chosen + [cand], used_ids | {cid})

    _search(0, [], set())
    return [(best_seq[i], role_specs[i][0]) for i in range(len(best_seq))]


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
