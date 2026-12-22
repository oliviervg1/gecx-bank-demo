from typing import Any


def _clear_last_itinerary(rewards_st: dict[str, Any]) -> None:
    """Clear persisted itinerary follow-up metadata consistently across state transitions."""
    rewards_st["last_itinerary_day_pref"] = ""
    rewards_st["last_itinerary_travel_mode"] = ""
    rewards_st["last_itinerary_categories"] = []
    rewards_st["last_itinerary_day_parts"] = []
    rewards_st["last_itinerary_roles"] = []
    rewards_st["last_itinerary_stop_ids"] = []
    rewards_st["last_itinerary_stop_count"] = 0


def _clear_transient_stage(rewards_st: dict[str, Any]) -> None:
    """Clear transient multi-turn stage, pending slots, itinerary follow-up flags, and proposed-city state."""
    rewards_st["stage"] = ""
    rewards_st["pending_intent"] = ""
    rewards_st["pending_day"] = ""
    rewards_st["pending_travel_mode"] = ""
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = []
    rewards_st["pending_stop_count"] = 0
    rewards_st["pending_proposed_city"] = ""
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    _clear_last_itinerary(rewards_st)


def _save_pending_slots(
    rewards_st: dict[str, Any],
    *,
    stage: str,
    intent: str,
    day: str,
    travel_mode: str,
    categories: list[str],
    day_parts: list[str] | None = None,
    stop_count: int = 0,
    proposed_city: str = "",
) -> None:
    """Persist recoverable multi-turn intent and slots in rewards_state."""
    rewards_st["stage"] = stage
    rewards_st["pending_intent"] = intent
    rewards_st["pending_day"] = day
    rewards_st["pending_travel_mode"] = travel_mode
    rewards_st["pending_categories"] = list(categories)
    rewards_st["pending_day_parts"] = list(day_parts or [])
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(stop_count)
    rewards_st["pending_proposed_city"] = proposed_city
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st


def _resolve_effective_intent(
    query: str,
    pending_intent: str,
    day_preference: str,
    stage: str,
    *,
    cats_provided: bool = False,
    day_parts_provided: bool = False,
    stop_count_provided: bool = False,
    pending_itinerary_extend: bool = False,
    location_confirmed: str = "",
) -> str:
    """Apply explicit intent precedence: explicit query > day_parts/stop_count > pending_intent > extend > inferred."""
    if query == "add_itinerary_stop":
        return "weekend_itinerary"
    if query in ("nearby_offers", "weekend_itinerary"):
        return query
    if day_parts_provided or stop_count_provided:
        return "weekend_itinerary"
    if pending_intent in ("nearby_offers", "weekend_itinerary"):
        return pending_intent
    if (
        stage == "itinerary_shown"
        and pending_itinerary_extend
        and cats_provided
        and location_confirmed != "no"
    ):
        return "weekend_itinerary"
    if day_preference in ("saturday", "sunday", "weekend") and stage not in (
        "offers_shown",
        "awaiting_categories",
    ):
        return "weekend_itinerary"
    return "nearby_offers"


def _handle_location_decline(
    rewards_st: dict[str, Any],
    stage: str,
    eff_intent: str,
    pre_day: str,
    pre_mode: str,
    pre_cats: list[str],
    pre_day_parts: list[str],
    pre_stop_count: int = 0,
) -> dict:
    """Handle location_confirmed='no' at awaiting_location or awaiting_proposed_city while preserving non-location slots."""
    context.state["unclear_count"] = "0"
    _save_pending_slots(
        rewards_st,
        stage="awaiting_location",
        intent=eff_intent,
        day=pre_day,
        travel_mode=pre_mode,
        categories=pre_cats,
        day_parts=pre_day_parts,
        stop_count=pre_stop_count,
        proposed_city="",
    )
    if stage == "awaiting_location":
        rewards_st["override_location"] = {}
        rewards_st["confirmed_origin_key"] = ""
        rewards_st["last_overview_ids"] = []
        context.state["rewards_state"] = rewards_st
        return {
            "agent_action": (
                "No problem. Which UK city, neighbourhood, or postcode are you near? "
                "You can also tap Use my location on the left if you prefer."
            )
        }
    return {
        "agent_action": (
            "No problem. Which UK city, neighbourhood, or postcode would you like to explore instead? "
            "You can also tap Use my location on the left if you prefer."
        )
    }


def _handle_itinerary_extend_reply(
    rewards_st: dict[str, Any],
    location_confirmed: str,
    city_slug: str,
) -> dict:
    """Handle bare yes/no or category-less follow-ups to a between-meal or single-stop itinerary upsell."""
    context.state["unclear_count"] = "0"
    if location_confirmed == "no":
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        context.state["rewards_state"] = rewards_st
        return {
            "agent_action": (
                "No problem, I have left your walking plan as it is. "
                "Would you like more details on any of these stops, or help with anything else?"
            )
        }
    saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
    avail = _city_available_categories(city_slug)
    last_parts = _coerce_saved_day_parts(rewards_st.get("last_itinerary_day_parts"))
    is_lunch_dinner_gap = (
        "lunch" in last_parts
        and "dinner" in last_parts
        and "afternoon" not in last_parts
    )
    preferred_order = (
        ("activities", "shops", "coffee_and_bakery", "florists")
        if is_lunch_dinner_gap
        else ("activities", "shops", "coffee_and_bakery", "florists", "wellness")
    )
    suggestions = [
        _CATEGORY_DISPLAY_NAMES[c]
        for c in preferred_order
        if c in avail and c not in saved_cats
    ][:3]
    if not suggestions:
        suggestions = [
            _CATEGORY_DISPLAY_NAMES[c]
            for c in avail
            if c not in saved_cats and (not is_lunch_dinner_gap or c != "wellness")
        ][:3]
    sugg_text = _join_natural_list(suggestions, "or") if suggestions else "another local category"
    gap_phrase = "between lunch and dinner" if is_lunch_dinner_gap else "to extend your walk"
    return {
        "agent_action": (
            f"Sure, which category would you like to add {gap_phrase}? "
            f"We can add {sugg_text}, or you can say all."
        )
    }


def _handle_bare_confirmation_or_empty(
    rewards_st: dict[str, Any],
    stage: str,
    location_confirmed: str,
) -> tuple[str, dict | None]:
    """Handle bare yes/empty turns (declines are handled earlier in _dispatch_rewards)."""
    if location_confirmed == "yes":
        if stage == "awaiting_proposed_city":
            proposed_slug = str(rewards_st.get("pending_proposed_city") or "").strip()
            if proposed_slug in _REWARDS_CITIES and _city_merchants(proposed_slug):
                rewards_st["pending_proposed_city"] = ""
                context.state["rewards_state"] = rewards_st
                return str(_REWARDS_CITIES[proposed_slug]["display_name"]), None
            return "", _handle_unclear_in_stage(rewards_st)
        if stage == "awaiting_location":
            return "", None
        return "", _handle_unclear_in_stage(rewards_st)

    return "", _handle_unclear_in_stage(rewards_st)


def _sync_origin_change_and_revocation(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    city_slug: str,
) -> tuple[str, bool, list[str]]:
    """Persist browser revocation reset and origin-change invalidation directly onto rewards_state."""
    confirmed_origin_key = str(rewards_st.get("confirmed_origin_key") or "")
    was_browser = (
        str(rewards_st.get("last_origin_source") or "") == "browser"
        or confirmed_origin_key.startswith("browser|")
    )
    if was_browser and str(origin["source"]) == "persona":
        confirmed_origin_key = ""
        rewards_st["confirmed_origin_key"] = ""
        rewards_st["selected_categories"] = []
        rewards_st["last_overview_ids"] = []
        rewards_st["confirmed_day_key"] = ""
        rewards_st["confirmed_day_preference"] = ""
        rewards_st["stage"] = ""
        rewards_st["pending_proposed_city"] = ""
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        rewards_st["pending_day_parts"] = []
        rewards_st["pending_stop_count"] = 0
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_itinerary_retry"] = False
        _clear_last_itinerary(rewards_st)
        rewards_st["last_origin_source"] = "persona"
        context.state["rewards_state"] = rewards_st

    cur_origin_key = _origin_key(origin)
    origin_changed = bool(confirmed_origin_key) and (cur_origin_key != confirmed_origin_key)
    city_avail_cats = _city_available_categories(city_slug)
    if origin_changed:
        rewards_st["last_overview_ids"] = []
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_itinerary_retry"] = False
        if str(rewards_st.get("stage") or "") == "itinerary_shown":
            rewards_st["pending_day"] = ""
            rewards_st["pending_travel_mode"] = ""
            rewards_st["pending_stop_count"] = 0
        _clear_last_itinerary(rewards_st)
        saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
        if (
            saved_cats
            and saved_cats != ["all"]
            and not any(c in city_avail_cats for c in saved_cats)
        ):
            rewards_st["selected_categories"] = []
        context.state["rewards_state"] = rewards_st
    return cur_origin_key, origin_changed, city_avail_cats


def _auto_add_day_part_categories(
    city_slug: str,
    day_key: str,
    eff_categories: list[str],
    eff_day_parts: list[str],
    *,
    target_stops: int = 0,
) -> list[str]:
    """Include qualifying meal, cafe, or between-meal non-food categories only when open venues exist."""
    if not eff_categories or eff_categories == ["all"]:
        return eff_categories
    city_open = [
        m
        for m in _city_merchants(city_slug)
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    merged = set(eff_categories)
    requested = set(eff_day_parts)

    if "dinner" in requested:
        has_dinner_now = any(
            str(m["category"]) in merged
            and str(m["category"]) in _HEAVY_FOOD_CATEGORIES
            and _is_dinner_suitable(m, day_key)
            for m in city_open
        )
        if not has_dinner_now:
            for cand_cat in ("dining", "food_markets"):
                if any(
                    str(m["category"]) == cand_cat and _is_dinner_suitable(m, day_key)
                    for m in city_open
                ):
                    merged.add(cand_cat)
                    break
    if "lunch" in requested and not (merged & _HEAVY_FOOD_CATEGORIES):
        for cand_cat in ("dining", "food_markets"):
            if any(str(m["category"]) == cand_cat for m in city_open):
                merged.add(cand_cat)
                break

    if "morning" in requested:
        has_morning_now = any(
            str(m["category"]) in merged and _is_morning_suitable(m, day_key)
            for m in city_open
        )
        if not has_morning_now and any(
            str(m["category"]) == "coffee_and_bakery" and _is_morning_suitable(m, day_key)
            for m in city_open
        ):
            merged.add("coffee_and_bakery")

    if "lunch" in requested and "dinner" in requested:
        non_aft_count = sum(1 for r in eff_day_parts if r != "afternoon")
        target_aft_need = (target_stops - non_aft_count) if target_stops >= 3 else 0
        needed_afternoon = min(
            2, max(eff_day_parts.count("afternoon"), target_aft_need)
        )
        if needed_afternoon > 0:
            open_non_workout_cats = {
                c
                for c in ("activities", "shops", "florists")
                if c in merged and any(str(m["category"]) == c for m in city_open)
            }
            for cand_cat in ("activities", "shops", "florists"):
                if len(open_non_workout_cats) >= needed_afternoon:
                    break
                if cand_cat not in merged and any(
                    str(m["category"]) == cand_cat for m in city_open
                ):
                    merged.add(cand_cat)
                    open_non_workout_cats.add(cand_cat)

    return [c for c in _CANONICAL_CATEGORIES if c in merged]


def _expand_active_roles_for_stop_count(
    active_roles: list[str],
    target_stops: int,
    eff_categories: list[str],
) -> list[str]:
    """Preserve active itinerary roles when expanding or shrinking via stop_count."""
    if target_stops <= len(active_roles):
        return list(active_roles)
    if "lunch" in active_roles and "dinner" in active_roles:
        expanded = list(active_roles)
        if "afternoon" not in expanded:
            lunch_idx = expanded.index("lunch")
            expanded.insert(lunch_idx + 1, "afternoon")
        return expanded
    expanded = list(active_roles)
    has_food_cat = (
        not eff_categories
        or eff_categories == ["all"]
        or any(c in _FOOD_CATEGORIES for c in eff_categories)
    )
    if "lunch" in active_roles and "afternoon" not in active_roles:
        missing_order = (
            ("afternoon", "late_morning", "morning", "lunch")
            if has_food_cat
            else ("afternoon", "late_morning", "morning")
        )
    else:
        missing_order = (
            ("late_morning", "afternoon", "morning", "lunch")
            if has_food_cat
            else ("late_morning", "afternoon", "morning")
        )
    for role in missing_order:
        if len(expanded) >= target_stops:
            break
        if role not in expanded:
            expanded.append(role)
    if len(expanded) < target_stops and expanded.count("afternoon") < 2:
        expanded.append("afternoon")
    return _normalize_day_parts(expanded)


def _merge_category_filters(base_cats: list[str], added_cats: list[str]) -> list[str]:
    """Union two canonical category lists while preserving ['all'] precedence."""
    if base_cats == ["all"] or added_cats == ["all"]:
        return ["all"]
    merged = set(base_cats) | set(added_cats)
    return [c for c in _CANONICAL_CATEGORIES if c in merged]


def _is_pending_between_meal_gap_prompt(
    *,
    stage: str,
    pending_extend: bool,
    location_confirmed: str,
    origin_changed: bool,
    query: str,
    cats_provided: bool,
    has_named_stop: bool,
    day_parts_provided: bool,
    parsed_day_parts: list[str],
    stop_count_provided: bool,
    categories: list[str],
) -> bool:
    """Return True when a category-less, unnamed afternoon follow-up on a food-only itinerary should ask for a category."""
    return (
        stage == "itinerary_shown"
        and pending_extend
        and location_confirmed != "no"
        and not origin_changed
        and query in ("", "add_itinerary_stop")
        and not cats_provided
        and not has_named_stop
        and day_parts_provided
        and parsed_day_parts == ["afternoon"]
        and not stop_count_provided
        and bool(categories)
        and categories != ["all"]
        and all(c in _FOOD_CATEGORIES for c in categories)
    )


def _resolve_followup_flags(
    *,
    stage: str,
    query: str,
    eff_intent: str,
    cats_provided: bool,
    has_named_stop: bool,
    day_parts_provided: bool,
    parsed_day_parts: list[str],
    stop_count_provided: bool,
    location_confirmed: str,
    origin_changed: bool,
    day_changed: bool,
    pending_extend: bool,
    pending_retry: bool,
    saved_cats: list[str],
    last_itin_stop_ids: list[str],
    last_itin_roles: list[str],
) -> dict[str, bool]:
    """Classify active-itinerary extension, addition, gap-prompt, and retry flags."""
    same_origin_itinerary = (
        not origin_changed
        and stage == "itinerary_shown"
        and eff_intent == "weekend_itinerary"
    )
    has_saved_itinerary = (
        not origin_changed
        and eff_intent == "weekend_itinerary"
        and bool(last_itin_stop_ids)
        and bool(last_itin_roles)
    )
    is_additive_query = query in ("", "add_itinerary_stop")
    is_itinerary_extend = (
        same_origin_itinerary
        and pending_extend
        and is_additive_query
        and (cats_provided or has_named_stop)
        and location_confirmed != "no"
    )
    is_explicit_add_stop = (
        query == "add_itinerary_stop"
        and has_saved_itinerary
        and location_confirmed != "no"
        and not day_changed
    )
    is_day_part_add = (
        has_saved_itinerary
        and not query
        and day_parts_provided
        and location_confirmed != "no"
        and not day_changed
    )
    is_stop_expand = (
        has_saved_itinerary
        and not query
        and stop_count_provided
        and location_confirmed != "no"
        and not day_changed
    )
    is_itinerary_retry = (
        same_origin_itinerary
        and pending_retry
        and not cats_provided
        and not day_parts_provided
        and not stop_count_provided
    )
    is_pending_gap_prompt = _is_pending_between_meal_gap_prompt(
        stage=stage,
        pending_extend=pending_extend,
        location_confirmed=location_confirmed,
        origin_changed=origin_changed,
        query=query,
        cats_provided=cats_provided,
        has_named_stop=has_named_stop,
        day_parts_provided=day_parts_provided,
        parsed_day_parts=parsed_day_parts,
        stop_count_provided=stop_count_provided,
        categories=saved_cats,
    )
    return {
        "is_itinerary_extend": is_itinerary_extend,
        "is_explicit_add_stop": is_explicit_add_stop,
        "is_day_part_add": is_day_part_add,
        "is_stop_expand": is_stop_expand,
        "is_itinerary_retry": is_itinerary_retry,
        "is_additive_followup": (
            is_itinerary_extend
            or is_day_part_add
            or is_stop_expand
            or is_explicit_add_stop
        ),
        "is_pending_gap_prompt": is_pending_gap_prompt,
    }


def _resolve_effective_categories_and_parts(
    *,
    flags: dict[str, bool],
    stage: str,
    eff_intent: str,
    city_slug: str,
    resolved_day_key: str,
    parsed_cats: list[str],
    cats_provided: bool,
    pending_cats: list[str],
    saved_cats: list[str],
    last_itin_cats: list[str],
    parsed_day_parts: list[str],
    day_parts_provided: bool,
    pending_day_parts: list[str],
    last_itin_day_parts: list[str],
    last_itin_roles: list[str],
    eff_stop_count: int,
    has_named_stop: bool,
) -> tuple[list[str], list[str]]:
    """Resolve effective category filters and chronological day_parts for the turn."""
    itin_base_cats = last_itin_cats or saved_cats
    if flags["is_additive_followup"]:
        if cats_provided:
            eff_categories = _merge_category_filters(itin_base_cats, parsed_cats)
        elif stage == "offers_shown" and saved_cats:
            eff_categories = _merge_category_filters(itin_base_cats, saved_cats)
        elif (
            flags["is_explicit_add_stop"]
            and not day_parts_provided
            and not has_named_stop
        ):
            eff_categories = ["all"]
        else:
            eff_categories = list(itin_base_cats)
    elif cats_provided:
        eff_categories = parsed_cats
    elif pending_cats:
        eff_categories = pending_cats
    elif saved_cats:
        eff_categories = saved_cats
    else:
        eff_categories = []

    if flags["is_day_part_add"] or (
        (flags["is_explicit_add_stop"] or flags["is_itinerary_extend"])
        and day_parts_provided
        and bool(last_itin_roles)
    ):
        eff_day_parts = _normalize_day_parts(list(last_itin_roles) + list(parsed_day_parts))
    elif flags["is_itinerary_extend"]:
        if (
            last_itin_day_parts
            and not ("lunch" in last_itin_day_parts and "dinner" in last_itin_day_parts)
            and last_itin_roles
            and len(last_itin_day_parts) <= len(last_itin_roles)
        ):
            eff_day_parts = _expand_active_roles_for_stop_count(
                last_itin_roles,
                eff_stop_count or min(_MAX_ITINERARY_STOPS, len(last_itin_roles) + 1),
                eff_categories,
            )
        else:
            eff_day_parts = _normalize_day_parts(
                list(last_itin_day_parts)
                + (list(parsed_day_parts) if day_parts_provided else [])
            )
    elif flags["is_stop_expand"] or flags["is_explicit_add_stop"]:
        eff_day_parts = _expand_active_roles_for_stop_count(
            last_itin_roles,
            eff_stop_count or min(_MAX_ITINERARY_STOPS, len(last_itin_roles) + 1),
            eff_categories,
        )
    elif day_parts_provided:
        eff_day_parts = list(parsed_day_parts)
    elif pending_day_parts:
        eff_day_parts = list(pending_day_parts)
    elif flags["is_itinerary_retry"]:
        eff_day_parts = list(last_itin_day_parts)
    else:
        eff_day_parts = []

    explicit_cats_for_request = cats_provided or (
        not flags["is_additive_followup"] and bool(pending_cats)
    )
    wants_between_meal_broaden = (
        eff_intent == "weekend_itinerary"
        and "lunch" in eff_day_parts
        and "dinner" in eff_day_parts
        and ("afternoon" in eff_day_parts or eff_stop_count >= 3)
    )
    if (
        not explicit_cats_for_request
        and not flags["is_pending_gap_prompt"]
        and not flags["is_itinerary_retry"]
    ):
        if flags["is_day_part_add"] or (flags["is_explicit_add_stop"] and day_parts_provided):
            eff_categories = _auto_add_day_part_categories(
                city_slug,
                resolved_day_key,
                eff_categories,
                eff_day_parts if wants_between_meal_broaden else parsed_day_parts,
                target_stops=eff_stop_count,
            )
        elif wants_between_meal_broaden:
            eff_categories = _auto_add_day_part_categories(
                city_slug,
                resolved_day_key,
                eff_categories,
                eff_day_parts,
                target_stops=eff_stop_count,
            )
    return eff_categories, eff_day_parts


def _resolve_effective_slots(
    rewards_st: dict[str, Any],
    query: str,
    eff_intent: str,
    parsed_cats: list[str],
    cats_provided: bool,
    parsed_day_parts: list[str],
    day_parts_provided: bool,
    parsed_stop_count: int,
    stop_count_provided: bool,
    travel_mode: str,
    day_preference: str,
    location_confirmed: str,
    origin_changed: bool,
    city_slug: str,
    *,
    has_named_stop: bool = False,
) -> tuple[str, str, list[str], list[str], list[str], list[str], int, bool]:
    """Resolve travel mode, day, categories, carryover, locked stops, day_parts, stop_count, and day_changed."""
    stage = str(rewards_st.get("stage") or "")
    pending_day = str(rewards_st.get("pending_day") or "")
    pending_mode = str(rewards_st.get("pending_travel_mode") or "")
    pending_cats = _coerce_saved_categories(rewards_st.get("pending_categories"))
    pending_day_parts = _coerce_saved_day_parts(rewards_st.get("pending_day_parts"))
    pending_stop_count = _parse_stop_count_arg(rewards_st.get("pending_stop_count"))
    saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
    confirmed_day_key = str(rewards_st.get("confirmed_day_key") or "")
    confirmed_day_pref = str(rewards_st.get("confirmed_day_preference") or "")
    last_itin_day = str(rewards_st.get("last_itinerary_day_pref") or "")
    last_itin_mode = str(rewards_st.get("last_itinerary_travel_mode") or "")
    last_itin_cats = _coerce_saved_categories(rewards_st.get("last_itinerary_categories"))
    last_itin_day_parts = _coerce_saved_day_parts(rewards_st.get("last_itinerary_day_parts"))
    last_itin_roles = _coerce_saved_day_parts(rewards_st.get("last_itinerary_roles"))
    last_itin_stop_count = _parse_stop_count_arg(rewards_st.get("last_itinerary_stop_count"))
    last_itin_stop_ids = [
        str(x) for x in (rewards_st.get("last_itinerary_stop_ids") or []) if isinstance(x, str)
    ]
    pending_extend = bool(rewards_st.get("pending_itinerary_extend"))
    pending_retry = bool(rewards_st.get("pending_itinerary_retry"))
    overview_ids = [
        str(x) for x in (rewards_st.get("last_overview_ids") or []) if isinstance(x, str)
    ]

    if day_preference and confirmed_day_key:
        explicit_day_key, _, _ = _resolve_target_day(day_preference)
        day_changed = explicit_day_key != confirmed_day_key
    else:
        day_changed = False

    flags = _resolve_followup_flags(
        stage=stage,
        query=query,
        eff_intent=eff_intent,
        cats_provided=cats_provided,
        has_named_stop=has_named_stop,
        day_parts_provided=day_parts_provided,
        parsed_day_parts=parsed_day_parts,
        stop_count_provided=stop_count_provided,
        location_confirmed=location_confirmed,
        origin_changed=origin_changed,
        day_changed=day_changed,
        pending_extend=pending_extend,
        pending_retry=pending_retry,
        saved_cats=saved_cats,
        last_itin_stop_ids=last_itin_stop_ids,
        last_itin_roles=last_itin_roles,
    )

    use_pending_day_mode = (
        stage != "itinerary_shown"
        or flags["is_itinerary_extend"]
    )
    eff_travel_mode = travel_mode or (pending_mode if use_pending_day_mode else "")
    if (
        not eff_travel_mode
        and (flags["is_additive_followup"] or flags["is_itinerary_retry"])
        and last_itin_mode
    ):
        eff_travel_mode = last_itin_mode

    eff_day = day_preference or (pending_day if use_pending_day_mode else "")
    if (
        not eff_day
        and (flags["is_additive_followup"] or flags["is_itinerary_retry"])
        and last_itin_day
    ):
        eff_day = last_itin_day
    elif (
        not eff_day
        and eff_intent == "weekend_itinerary"
        and stage == "offers_shown"
        and overview_ids
        and not origin_changed
        and confirmed_day_pref
    ):
        eff_day = confirmed_day_pref

    eff_stop_count = parsed_stop_count or (pending_stop_count if use_pending_day_mode else 0)
    is_non_pair_explicit_extend = (
        flags["is_itinerary_extend"]
        and bool(last_itin_day_parts)
        and not ("lunch" in last_itin_day_parts and "dinner" in last_itin_day_parts)
    )
    if (
        not eff_stop_count
        and not day_parts_provided
        and (
            (flags["is_explicit_add_stop"] and not flags["is_itinerary_extend"])
            or is_non_pair_explicit_extend
        )
    ):
        eff_stop_count = min(_MAX_ITINERARY_STOPS, len(last_itin_stop_ids) + 1)
    if not eff_stop_count and flags["is_itinerary_retry"] and last_itin_stop_count:
        eff_stop_count = last_itin_stop_count

    resolved_day_key, _, _ = _resolve_target_day(eff_day)
    if confirmed_day_key and resolved_day_key != confirmed_day_key:
        day_changed = True
        overview_ids = []
        last_itin_stop_ids = []

    eff_categories, eff_day_parts = _resolve_effective_categories_and_parts(
        flags=flags,
        stage=stage,
        eff_intent=eff_intent,
        city_slug=city_slug,
        resolved_day_key=resolved_day_key,
        parsed_cats=parsed_cats,
        cats_provided=cats_provided,
        pending_cats=pending_cats,
        saved_cats=saved_cats,
        last_itin_cats=last_itin_cats,
        parsed_day_parts=parsed_day_parts,
        day_parts_provided=day_parts_provided,
        pending_day_parts=pending_day_parts,
        last_itin_day_parts=last_itin_day_parts,
        last_itin_roles=last_itin_roles,
        eff_stop_count=eff_stop_count,
        has_named_stop=has_named_stop,
    )

    same_day_origin = not origin_changed and not day_changed
    locked_ids: list[str] = []
    if (
        same_day_origin
        and (flags["is_additive_followup"] or flags["is_itinerary_retry"])
        and last_itin_stop_ids
    ):
        prioritized = list(last_itin_stop_ids)
        target_plan_len = max(len(eff_day_parts), eff_stop_count)
        if flags["is_additive_followup"] and (
            flags["is_itinerary_extend"] or len(last_itin_stop_ids) < target_plan_len
        ):
            locked_ids = list(last_itin_stop_ids)
    elif same_day_origin:
        prioritized = overview_ids
    else:
        prioritized = []
    return (
        eff_travel_mode,
        eff_day,
        eff_categories,
        prioritized,
        locked_ids,
        eff_day_parts,
        eff_stop_count,
        day_changed,
    )


def _validate_add_itinerary_stop(
    rewards_st: dict[str, Any],
    city_slug: str,
    merchant_name: str,
    eff_categories: list[str],
    locked_ids: list[str],
    *,
    origin_changed: bool,
    day_changed: bool,
    day_parts_provided: bool,
) -> tuple[list[str], list[str], dict | None]:
    """Validate named-stop lookup, duplicate guard, and 4-stop cap for add_itinerary_stop."""
    explicit_include_ids: list[str] = []
    saved_stop_ids = [
        str(x) for x in (rewards_st.get("last_itinerary_stop_ids") or []) if isinstance(x, str)
    ]
    if merchant_name:
        added_m = _match_merchant_by_name(merchant_name, city_slug)
        if added_m is None or str(added_m["city"]) != city_slug:
            city_display = str(_REWARDS_CITIES[city_slug]["display_name"])
            return (
                eff_categories,
                explicit_include_ids,
                {
                    "agent_action": (
                        f"I could not find {merchant_name} among our participating stops in {city_display}. "
                        "Would you like to add another nearby stop to your walking itinerary?"
                    )
                },
            )
        added_id = str(added_m["id"])
        if not origin_changed and not day_changed and added_id in saved_stop_ids:
            return (
                eff_categories,
                explicit_include_ids,
                {
                    "agent_action": (
                        f"{added_m['name']} is already on your walking itinerary. "
                        "Would you like to add a different nearby stop instead?"
                    )
                },
            )
        eff_categories = _merge_category_filters(eff_categories, [str(added_m["category"])])
        if added_id not in locked_ids:
            locked_ids.append(added_id)
        explicit_include_ids.append(added_id)
    elif (
        not origin_changed
        and not day_changed
        and not day_parts_provided
        and len(saved_stop_ids) >= _MAX_ITINERARY_STOPS
    ):
        return (
            eff_categories,
            explicit_include_ids,
            {
                "agent_action": (
                    "Your walking itinerary already has 4 stops, which is the maximum for one route. "
                    "Would you like to swap out one of the stops or start a new itinerary?"
                )
            },
        )
    return eff_categories, explicit_include_ids, None


def _resolve_pre_origin_reply(
    rewards_st: dict[str, Any],
    *,
    stage: str,
    eff_intent: str,
    location_override: str,
    location_confirmed: str,
    has_other_slot: bool,
    is_bare_extend_candidate: bool,
    pre_day: str,
    pre_mode: str,
    pre_cats: list[str],
    pre_day_parts: list[str],
    pre_stop_count: int,
) -> tuple[str, dict | None]:
    """Handle pre-origin decline, proposed-city confirmation, and bare empty turns."""
    effective_override = location_override
    if (
        location_confirmed == "no"
        and not effective_override
        and stage in ("awaiting_location", "awaiting_proposed_city")
    ):
        return (
            effective_override,
            _handle_location_decline(
                rewards_st,
                stage,
                eff_intent,
                pre_day,
                pre_mode,
                pre_cats,
                pre_day_parts,
                pre_stop_count,
            ),
        )
    if not has_other_slot and not is_bare_extend_candidate:
        proposed_override, immediate = _handle_bare_confirmation_or_empty(
            rewards_st, stage, location_confirmed
        )
        if immediate is not None:
            return effective_override, immediate
        if proposed_override:
            effective_override = proposed_override
    elif (
        location_confirmed == "yes"
        and not effective_override
        and stage == "awaiting_proposed_city"
    ):
        proposed_slug = str(rewards_st.get("pending_proposed_city") or "").strip()
        if proposed_slug in _REWARDS_CITIES and _city_merchants(proposed_slug):
            rewards_st["pending_proposed_city"] = ""
            context.state["rewards_state"] = rewards_st
            effective_override = str(_REWARDS_CITIES[proposed_slug]["display_name"])
    return effective_override, None


def _prepare_dispatch_context(
    rewards_st: dict[str, Any],
    *,
    query: str,
    categories_raw: str,
    location_override: str,
    location_confirmed: str,
    travel_mode: str,
    day_preference: str,
    day_parts_raw: str,
    stop_count_raw: str,
    merchant_name: str,
) -> tuple[dict[str, Any], dict | None]:
    """Parse raw slot arguments, compute pre-origin pending context, and check early shortcuts."""
    stage = str(rewards_st.get("stage") or "")
    parsed_cats, cats_provided = _parse_categories_arg(categories_raw)
    parsed_day_parts, day_parts_provided = _parse_day_parts_arg(day_parts_raw)
    parsed_stop_count = _parse_stop_count_arg(stop_count_raw)
    stop_count_provided = parsed_stop_count > 0
    has_non_query_slot = bool(
        cats_provided
        or day_parts_provided
        or stop_count_provided
        or location_override
        or travel_mode
        or day_preference
        or merchant_name
    )
    has_other_slot = bool(query or has_non_query_slot)

    pending_intent = str(rewards_st.get("pending_intent") or "")
    pending_day = str(rewards_st.get("pending_day") or "")
    pending_mode = str(rewards_st.get("pending_travel_mode") or "")
    pending_cats = _coerce_saved_categories(rewards_st.get("pending_categories"))
    pending_day_parts = _coerce_saved_day_parts(rewards_st.get("pending_day_parts"))
    pending_stop_count = _parse_stop_count_arg(rewards_st.get("pending_stop_count"))
    pending_extend = bool(rewards_st.get("pending_itinerary_extend"))
    eff_intent = _resolve_effective_intent(
        query,
        pending_intent,
        day_preference,
        stage,
        cats_provided=cats_provided,
        day_parts_provided=day_parts_provided,
        stop_count_provided=stop_count_provided,
        pending_itinerary_extend=pending_extend,
        location_confirmed=location_confirmed,
    )
    carry_itinerary_pending = stage != "itinerary_shown" or (
        pending_extend
        and query in ("", "add_itinerary_stop")
        and not location_override
        and (cats_provided or bool(merchant_name))
        and location_confirmed != "no"
    )
    pre_day = day_preference or (pending_day if carry_itinerary_pending else "")
    pre_mode = travel_mode or (pending_mode if carry_itinerary_pending else "")
    pre_cats = parsed_cats if cats_provided else pending_cats
    pre_day_parts = parsed_day_parts if day_parts_provided else pending_day_parts
    pre_stop_count = parsed_stop_count or (pending_stop_count if carry_itinerary_pending else 0)
    is_bare_extend_candidate = (
        stage == "itinerary_shown"
        and pending_extend
        and query in ("", "add_itinerary_stop")
        and not has_non_query_slot
        and location_confirmed in ("yes", "no")
    )

    effective_override, shortcut_reply = _resolve_pre_origin_reply(
        rewards_st,
        stage=stage,
        eff_intent=eff_intent,
        location_override=location_override,
        location_confirmed=location_confirmed,
        has_other_slot=has_other_slot,
        is_bare_extend_candidate=is_bare_extend_candidate,
        pre_day=pre_day,
        pre_mode=pre_mode,
        pre_cats=pre_cats,
        pre_day_parts=pre_day_parts,
        pre_stop_count=pre_stop_count,
    )
    ctx: dict[str, Any] = {
        "parsed_cats": parsed_cats,
        "cats_provided": cats_provided,
        "parsed_day_parts": parsed_day_parts,
        "day_parts_provided": day_parts_provided,
        "parsed_stop_count": parsed_stop_count,
        "stop_count_provided": stop_count_provided,
        "eff_intent": eff_intent,
        "pre_day": pre_day,
        "pre_mode": pre_mode,
        "pre_cats": pre_cats,
        "pre_day_parts": pre_day_parts,
        "pre_stop_count": pre_stop_count,
        "is_bare_extend_candidate": is_bare_extend_candidate,
        "effective_override": effective_override,
    }
    return ctx, shortcut_reply


def _resolve_in_area_origin(
    rewards_st: dict[str, Any],
    ctx: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str, dict | None]:
    """Resolve origin and fail early on geocode error, out-of-area distance, or empty city."""
    mode_api = "DRIVE" if ctx["pre_mode"] == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(ctx["effective_override"], rewards_st)
    if err_msg or origin is None:
        _save_pending_slots(
            rewards_st,
            stage="awaiting_location",
            intent=ctx["eff_intent"],
            day=ctx["pre_day"],
            travel_mode=ctx["pre_mode"],
            categories=ctx["pre_cats"],
            day_parts=ctx["pre_day_parts"],
            stop_count=ctx["pre_stop_count"],
        )
        return None, [], "", {"agent_action": err_msg}

    if float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS:
        context.state["unclear_count"] = "0"
        return (
            None,
            [],
            "",
            _handle_out_of_area(
                rewards_st, origin, geo_sources, ctx["eff_intent"], ctx["pre_day"],
                ctx["pre_mode"], ctx["pre_cats"], ctx["pre_day_parts"], mode_api,
                ctx["pre_stop_count"],
            ),
        )

    city_slug = str(origin["city_slug"])
    if not _city_merchants(city_slug):
        context.state["unclear_count"] = "0"
        return (
            None,
            [],
            "",
            _handle_zero_merchant_city(
                rewards_st, origin, geo_sources, ctx["eff_intent"], ctx["pre_day"],
                ctx["pre_mode"], ctx["pre_cats"], ctx["pre_day_parts"], mode_api,
                ctx["pre_stop_count"],
            ),
        )
    return origin, geo_sources, city_slug, None


def _dispatch_confirmed_rewards(
    rewards_st: dict[str, Any],
    *,
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    city_slug: str,
    city_avail_cats: list[str],
    cur_origin_key: str,
    origin_changed: bool,
    day_changed: bool,
    query: str,
    eff_intent: str,
    eff_travel_mode: str,
    eff_day: str,
    eff_categories: list[str],
    prioritized: list[str],
    locked_ids: list[str],
    eff_day_parts: list[str],
    eff_stop_count: int,
    cats_provided: bool,
    day_parts_provided: bool,
    merchant_name: str,
) -> dict:
    """Confirm origin, validate categories and add-stop constraints, persist state, and run handler."""
    rewards_st["confirmed_origin_key"] = cur_origin_key
    rewards_st["last_origin_source"] = str(origin["source"])
    rewards_st["pending_proposed_city"] = ""
    context.state["rewards_state"] = rewards_st

    explicit_include_ids: list[str] = []
    if query == "add_itinerary_stop":
        eff_categories, explicit_include_ids, add_err = _validate_add_itinerary_stop(
            rewards_st, city_slug, merchant_name, eff_categories, locked_ids,
            origin_changed=origin_changed, day_changed=day_changed,
            day_parts_provided=day_parts_provided,
        )
        if add_err is not None:
            return add_err

    if not eff_categories:
        context.state["unclear_count"] = "0"
        return _handle_category_prompt(
            rewards_st, origin, geo_sources, eff_intent, eff_day, eff_travel_mode,
            eff_day_parts, city_avail_cats, pending_stop_count=eff_stop_count,
            unrecognised_category=cats_provided,
        )

    if eff_categories == ["all"]:
        active_filter_cats: list[str] = []
    else:
        valid_cats = [c for c in eff_categories if c in city_avail_cats]
        if not valid_cats:
            context.state["unclear_count"] = "0"
            return _handle_unavailable_categories(
                rewards_st, origin, geo_sources, eff_intent, eff_day, eff_travel_mode,
                eff_day_parts, eff_categories, city_avail_cats,
                pending_stop_count=eff_stop_count,
            )
        active_filter_cats = valid_cats
        eff_categories = valid_cats

    context.state["unclear_count"] = "0"
    rewards_st["selected_categories"] = list(eff_categories)
    rewards_st["pending_intent"] = ""
    rewards_st["pending_day"] = ""
    rewards_st["pending_travel_mode"] = ""
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = []
    rewards_st["pending_stop_count"] = 0
    rewards_st["pending_proposed_city"] = ""
    context.state["rewards_state"] = rewards_st

    if eff_intent == "weekend_itinerary":
        return _handle_weekend_itinerary(
            rewards_st, origin, geo_sources, active_filter_cats, eff_travel_mode,
            eff_day, prioritized, eff_day_parts, target_stops=eff_stop_count,
            locked_ids=locked_ids, explicit_include_ids=explicit_include_ids,
        )
    return _handle_nearby_offers(
        rewards_st, origin, geo_sources, active_filter_cats, eff_travel_mode, eff_day
    )


def _dispatch_rewards(
    rewards_st: dict[str, Any],
    query: str,
    categories_raw: str,
    location_override: str,
    location_confirmed: str,
    travel_mode: str,
    day_preference: str,
    day_parts_raw: str,
    stop_count_raw: str,
    merchant_name: str,
) -> dict:
    """Run explicit precedence dispatch and the 4-stage conversational discovery state machine."""
    if query == "source_info":
        context.state["unclear_count"] = "0"
        return _handle_source_info()
    if query == "merchant_details" or (merchant_name and query != "add_itinerary_stop"):
        context.state["unclear_count"] = "0"
        return _handle_merchant_details(
            rewards_st, merchant_name, location_override, travel_mode, day_preference
        )

    ctx, shortcut_reply = _prepare_dispatch_context(
        rewards_st,
        query=query,
        categories_raw=categories_raw,
        location_override=location_override,
        location_confirmed=location_confirmed,
        travel_mode=travel_mode,
        day_preference=day_preference,
        day_parts_raw=day_parts_raw,
        stop_count_raw=stop_count_raw,
        merchant_name=merchant_name,
    )
    if shortcut_reply is not None:
        return shortcut_reply

    origin, geo_sources, city_slug, origin_reply = _resolve_in_area_origin(rewards_st, ctx)
    if origin_reply is not None or origin is None:
        return origin_reply or {"agent_action": "Sorry, I couldn't resolve that location."}

    cur_origin_key, origin_changed, city_avail_cats = _sync_origin_change_and_revocation(
        rewards_st, origin, city_slug
    )
    cur_stage = str(rewards_st.get("stage") or "")
    cur_pending_extend = bool(rewards_st.get("pending_itinerary_extend"))

    if ctx["is_bare_extend_candidate"]:
        if cur_stage == "itinerary_shown" and cur_pending_extend and not origin_changed:
            return _handle_itinerary_extend_reply(rewards_st, location_confirmed, city_slug)
        if not str(rewards_st.get("confirmed_origin_key") or "") and str(origin["source"]) != "browser":
            context.state["unclear_count"] = "0"
            return _handle_location_prompt(
                rewards_st, origin, ctx["eff_intent"], ctx["pre_day"], ctx["pre_mode"], [], []
            )
        return _handle_unclear_in_stage(rewards_st)

    if cur_stage == "itinerary_shown" and cur_pending_extend and location_confirmed == "no":
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        rewards_st["pending_stop_count"] = 0
        cur_pending_extend = False
        context.state["rewards_state"] = rewards_st

    (
        eff_travel_mode,
        eff_day,
        eff_categories,
        prioritized,
        locked_ids,
        eff_day_parts,
        eff_stop_count,
        day_changed,
    ) = _resolve_effective_slots(
        rewards_st, query, ctx["eff_intent"], ctx["parsed_cats"], ctx["cats_provided"],
        ctx["parsed_day_parts"], ctx["day_parts_provided"], ctx["parsed_stop_count"],
        ctx["stop_count_provided"], travel_mode, day_preference, location_confirmed,
        origin_changed, city_slug, has_named_stop=bool(merchant_name),
    )

    # Category-less, unnamed between-meal follow-up on a food-only plan prompts for which category to add
    # BEFORE any day-change clears saved stops, supporting both explicit add_itinerary_stop and legacy omitted query.
    if _is_pending_between_meal_gap_prompt(
        stage=cur_stage,
        pending_extend=cur_pending_extend,
        location_confirmed=location_confirmed,
        origin_changed=origin_changed,
        query=query,
        cats_provided=ctx["cats_provided"],
        has_named_stop=bool(merchant_name),
        day_parts_provided=ctx["day_parts_provided"],
        parsed_day_parts=ctx["parsed_day_parts"],
        stop_count_provided=ctx["stop_count_provided"],
        categories=eff_categories,
    ):
        if day_preference:
            rewards_st["pending_day"] = day_preference
        if travel_mode:
            rewards_st["pending_travel_mode"] = travel_mode
        if day_preference or travel_mode:
            context.state["rewards_state"] = rewards_st
        return _handle_itinerary_extend_reply(rewards_st, "yes", city_slug)

    if day_changed:
        rewards_st["last_overview_ids"] = []
        rewards_st["last_itinerary_stop_ids"] = []
        context.state["rewards_state"] = rewards_st

    confirmed_origin_key = str(rewards_st.get("confirmed_origin_key") or "")
    location_answered = (
        bool(ctx["effective_override"])
        or str(origin["source"]) == "browser"
        or (cur_stage == "awaiting_location" and location_confirmed == "yes")
        or (bool(confirmed_origin_key) and confirmed_origin_key == cur_origin_key)
    )
    if not location_answered:
        context.state["unclear_count"] = "0"
        return _handle_location_prompt(
            rewards_st, origin, ctx["eff_intent"], eff_day, eff_travel_mode,
            ctx["pre_cats"], ctx["pre_day_parts"], eff_stop_count,
        )

    return _dispatch_confirmed_rewards(
        rewards_st,
        origin=origin,
        geo_sources=geo_sources,
        city_slug=city_slug,
        city_avail_cats=city_avail_cats,
        cur_origin_key=cur_origin_key,
        origin_changed=origin_changed,
        day_changed=day_changed,
        query=query,
        eff_intent=ctx["eff_intent"],
        eff_travel_mode=eff_travel_mode,
        eff_day=eff_day,
        eff_categories=eff_categories,
        prioritized=prioritized,
        locked_ids=locked_ids,
        eff_day_parts=eff_day_parts,
        eff_stop_count=eff_stop_count,
        cats_provided=ctx["cats_provided"],
        day_parts_provided=ctx["day_parts_provided"],
        merchant_name=merchant_name,
    )


def _handle_location_prompt(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    pending_stop_count: int = 0,
) -> dict:
    """Stage 1: Preview default city on screen and confirm the caller's UK area."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_location"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = list(pending_cats)
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    rewards_st["last_origin_source"] = str(origin["source"])
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[
                str(m["id"]) for m in _city_merchants(city_slug)[:_MAX_NEARBY_CANDIDATES]
            ],
        )
    )
    return {
        "agent_action": (
            f"I can check your Cloudbank local rewards. Are you around {origin['area_label']} today, "
            "or somewhere else in the UK? You can also tap Use my location on the left if you prefer."
        )
    }


def _handle_category_prompt(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_day_parts: list[str],
    available_cats: list[str],
    *,
    pending_stop_count: int = 0,
    unrecognised_category: bool = False,
) -> dict:
    """Stage 2: Update Rewards UI for the confirmed area and suggest available city categories."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_categories"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[
                str(m["id"]) for m in _city_merchants(city_slug)[:_MAX_NEARBY_CANDIDATES]
            ],
            sources=geo_sources,
        )
    )
    cats_text = _format_categories_display_list(available_cats)
    itinerary_hint = (
        " for your walking itinerary" if eff_intent == "weekend_itinerary" else ""
    )
    if unrecognised_category:
        return {
            "agent_action": (
                f"I don't have that category listed in {origin['area_label']}. "
                f"Locally we have {cats_text}. You can pick one, combine a few, or say all."
                f"{_maps_disclosure(bool(geo_sources))}"
            )
        }
    return {
        "agent_action": (
            f"Great, I've set your area to {origin['area_label']}. "
            f"Which categories are you interested in{itinerary_hint}? "
            f"Locally we have {cats_text}. You can pick one, combine a few, or say all."
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_unavailable_categories(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_day_parts: list[str],
    requested_cats: list[str],
    available_cats: list[str],
    *,
    pending_stop_count: int = 0,
) -> dict:
    """Report cleanly when requested canonical categories have zero venues in the active city."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_categories"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=requested_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[],
            sources=geo_sources,
        )
    )
    req_label = _format_categories_spoken_list(requested_cats)
    avail_text = _format_categories_display_list(available_cats)
    return {
        "agent_action": (
            f"There aren't any participating {req_label} listed in {city_meta['display_name']} right now. "
            f"Locally we have {avail_text}. Which would you like to explore, or would you like to see all?"
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_zero_merchant_city(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    mode_api: str,
    pending_stop_count: int = 0,
) -> dict:
    """Immediately report when a valid catalogue city currently lists zero participating offers."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    nearest_slug, _ = _nearest_city(
        float(origin["lat"]), float(origin["lng"]), require_merchants=True
    )
    nearest_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    has_alternative = nearest_slug != city_slug and bool(_city_merchants(nearest_slug))
    _save_pending_slots(
        rewards_st,
        stage="awaiting_proposed_city" if has_alternative else "awaiting_location",
        intent=eff_intent,
        day=eff_day,
        travel_mode=eff_travel_mode,
        categories=pending_cats,
        day_parts=pending_day_parts,
        stop_count=pending_stop_count,
        proposed_city=nearest_slug if has_alternative else "",
    )
    note = (
        f"No participating partners listed in {city_meta['display_name']} right now. "
        f"Nearest participating city: {nearest_name}."
    )
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    if has_alternative:
        return {
            "agent_action": (
                f"There aren't any participating Cloudbank local offers listed in {city_meta['display_name']} right now. "
                f"The closest participating city with offers is {nearest_name}. "
                f"Would you like to explore local offers in {nearest_name} instead?{_maps_disclosure(bool(geo_sources))}"
            )
        }
    return {
        "agent_action": (
            f"There aren't any participating Cloudbank local offers listed in {city_meta['display_name']} right now."
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_source_info() -> dict:
    """Explain offer catalogue provenance and Google Maps live enrichment clearly."""
    summary_kind, spoken_summary = _catalogue_spoken_summary(
        _REWARDS_MERCHANTS, _REWARDS_CATALOG_MODE
    )
    cities_phrase = _participating_cities_phrase()
    current_ui = dict(context.state.get("ui_view_state") or {})
    if current_ui.get("page") != "rewards":
        default_slug = _default_city_slug()
        city_meta = _REWARDS_CITIES[default_slug]
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                categories=[],
                city_display=str(city_meta["display_name"]),
                area_label=str(city_meta["area_label"]),
                location_source="persona",
                origin_coords={
                    "lat": _quantize_coord_3dp(float(city_meta["center_lat"])),
                    "lng": _quantize_coord_3dp(float(city_meta["center_lng"])),
                },
                mode_api="WALK",
                merchant_ids=[
                    str(m["id"])
                    for m in _city_merchants(default_slug)[:_MAX_NEARBY_CANDIDATES]
                ],
            )
        )

    has_live_sources = bool(
        current_ui.get("page") == "rewards" and current_ui.get("maps_sources")
    )
    maps_links_clause = (
        "Live walking and driving times, opening hours, and local weather come from Google Maps, "
        "and you can review the source links in the Rewards panel."
        if has_live_sources
        else (
            "Live walking and driving times, opening hours, and local weather come from Google Maps; "
            "when live data is available, source links appear in the Rewards panel."
        )
    )

    if _REWARDS_CATALOG_MODE == "sample_demo":
        if summary_kind == "only_discount":
            lead = (
                f"These {spoken_summary} Cloudbank local rewards across {cities_phrase} "
                "are demo sample partner offers built for this preview."
            )
        elif summary_kind == "only_cashback":
            lead = (
                f"These {spoken_summary} cashback Cloudbank local rewards across {cities_phrase} "
                "are demo sample partner offers built for this preview."
            )
        else:
            lead = (
                f"These Cloudbank local rewards across {cities_phrase} ({spoken_summary}) "
                "are demo sample partner offers built for this preview."
            )
        return {"agent_action": f"{lead} {maps_links_clause}"}

    if summary_kind == "only_discount":
        lead = (
            f"These {spoken_summary} discounts come from Cloudbank's local partner "
            f"rewards programme across {cities_phrase}."
        )
    elif summary_kind == "only_cashback":
        lead = (
            f"These {spoken_summary} cashback offers come from Cloudbank's local partner "
            f"rewards programme across {cities_phrase}."
        )
    else:
        lead = (
            f"These local partner offers ({spoken_summary}) come from Cloudbank's local "
            f"partner rewards programme across {cities_phrase}."
        )
    return {"agent_action": f"{lead} {maps_links_clause}"}


def _handle_out_of_area(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    mode_api: str,
    pending_stop_count: int = 0,
) -> dict:
    """Emit out-of-area Rewards screen and record proposed nearest city for explicit yes/no resolution."""
    nearest_slug, _ = _nearest_city(
        float(origin["lat"]), float(origin["lng"]), require_merchants=True
    )
    nearest_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    has_alt = bool(_city_merchants(nearest_slug))
    _save_pending_slots(
        rewards_st,
        stage="awaiting_proposed_city" if has_alt else "awaiting_location",
        intent=eff_intent,
        day=eff_day,
        travel_mode=eff_travel_mode,
        categories=pending_cats,
        day_parts=pending_day_parts,
        stop_count=pending_stop_count,
        proposed_city=nearest_slug if has_alt else "",
    )
    area_label = str(origin["area_label"])
    note = f"No participating partners near {area_label} yet. Nearest participating city: {nearest_name}."
    ui_cats = [c for c in pending_cats if c in _CATEGORY_DISPLAY_NAMES]
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=ui_cats,
            city_display=nearest_name,
            area_label=area_label,
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    return {
        "agent_action": (
            f"There aren't any participating Cloudbank local partner offers near {area_label} just yet. "
            f"Current participating cities are {_participating_cities_phrase()}, with {nearest_name} the closest. "
            f"Would you like to explore local offers in {nearest_name} instead?{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _select_nearby_candidates(
    city_slug: str,
    filter_cats: list[str],
    day_key: str,
    o_lat: float,
    o_lng: float,
    *,
    travel_mode: str = "",
) -> list[dict[str, Any]]:
    """Rank up to 6 city candidates, preferring walkable open venues when not driving."""
    cat_set = set(filter_cats)
    matching = [
        m
        for m in _REWARDS_MERCHANTS
        if m["city"] == city_slug and (not cat_set or m["category"] in cat_set)
    ]
    open_cands = [
        m
        for m in matching
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    closed_cands = [
        m
        for m in matching
        if str(m["fallback_hours_by_day"][day_key]).lower() == "closed"
    ]
    open_cands.sort(
        key=lambda m: _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
    )
    closed_cands.sort(
        key=lambda m: _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
    )
    if travel_mode != "driving":
        walkable_open = [
            m
            for m in open_cands
            if _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
            <= _MAX_WALKABLE_METERS
        ]
        if walkable_open:
            return walkable_open[:_MAX_NEARBY_CANDIDATES]
    return (open_cands + closed_cands)[:_MAX_NEARBY_CANDIDATES]


def _fetch_nearby_enriched_offers(
    selected: list[dict[str, Any]],
    geo_sources: list[dict[str, str]],
    o_lat3: float,
    o_lng3: float,
    mode_api: str,
    target_date: Any,
    day_key: str,
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[str], list[dict[str, str]], int, int]:
    """Fetch live place hours and travel times for candidate nearby venues."""
    specs: list[tuple[str, str, dict[str, Any]]] = []
    for m in selected:
        mid = str(m["id"])
        specs.append((f"place:{mid}", "search_places", _build_place_search_request(m)))
        specs.append(
            (
                f"route:{mid}",
                "compute_routes",
                _build_route_request(o_lat3, o_lng3, float(m["lat"]), float(m["lng"]), mode_api, False),
            )
        )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    enriched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    closed_names: list[str] = []
    for m in selected:
        mid = str(m["id"])
        p_info = _verify_place_match(m, batch.get(f"place:{mid}"), target_date, day_key)
        _add_source(sources, seen_uris, p_info["source"])
        if p_info["hours_status"] == "closed":
            closed_names.append(str(m["name"]))
            continue
        approx_m = _approx_distance_meters(o_lat3, o_lng3, float(m["lat"]), float(m["lng"]))
        r_info = _parse_route_result(
            batch.get(f"route:{mid}"),
            approx_m,
            mode_api,
            False,
            route_label=f"Directions to {m['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, r_info["source"])
        item_ui = _format_item_entry(p_info, r_info)
        if item_ui is not None:
            enriched.append((m, item_ui))
    enriched.sort(key=lambda pair: pair[1]["distance_meters"])
    return enriched, closed_names, sources, attempted, failed


def _handle_nearby_offers(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    filter_cats: list[str],
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Stage 3: Find up to 6 open matching venues, update UI, and return concise spoken summary."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    day_key, target_date, day_label = _resolve_target_day(day_preference)
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    selected = _select_nearby_candidates(
        city_slug, filter_cats, day_key, o_lat3, o_lng3, travel_mode=travel_mode
    )
    enriched, closed_names, sources, attempted, failed = _fetch_nearby_enriched_offers(
        selected, geo_sources, o_lat3, o_lng3, mode_api, target_date, day_key
    )
    full_outage = attempted > 0 and failed == attempted
    partial_outage = 0 < failed < attempted
    open_ids = [str(m["id"]) for m, _ in enriched]

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=filter_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=open_ids,
            items={str(m["id"]): item for m, item in enriched},
            sources=sources,
        )
    )

    if not enriched:
        rewards_st["last_overview_ids"] = []
        _save_pending_slots(
            rewards_st,
            stage="awaiting_categories",
            intent="nearby_offers",
            day=day_preference,
            travel_mode=travel_mode,
            categories=[],
        )
        closed_clause = f" ({', '.join(closed_names[:2])})" if closed_names else ""
        cat_label = _format_categories_spoken_list(filter_cats)
        alt_day = _alternative_day_suggestion(day_label)
        day_prep = "today" if day_label == "today" else f"on {day_label}"
        return {
            "agent_action": (
                f"Participating {cat_label} near {origin['area_label']}{closed_clause} are closed "
                f"{day_prep}. Would you like to check {alt_day} instead, or look at another category?"
                f"{_maps_disclosure(bool(sources))}"
            )
        }

    rewards_st["stage"] = "offers_shown"
    rewards_st["last_overview_ids"] = open_ids
    rewards_st["confirmed_day_key"] = day_key
    rewards_st["confirmed_day_preference"] = day_preference or (
        "today" if day_key == "weekday" else day_key
    )
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    has_active_itinerary = bool(rewards_st.get("last_itinerary_stop_ids"))
    context.state["rewards_state"] = rewards_st

    return {
        "agent_action": _render_nearby_speech(
            area_label=str(origin["area_label"]),
            day_label=day_label,
            mode_api=mode_api,
            top_items=enriched[:4],
            has_active_itinerary=has_active_itinerary,
            full_outage=full_outage,
            partial_outage=partial_outage,
            has_sources=bool(sources),
        )
    }


def _handle_empty_itinerary_stops(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    city_slug: str,
    city_meta: dict[str, Any],
    filter_cats: list[str],
    day_key: str,
    day_label: str,
    day_preference: str,
    travel_mode: str,
    mode_api: str,
    day_parts: list[str],
    target_stops: int,
) -> dict:
    """Emit empty itinerary UI and ask for an alternative day or category when no stops match."""
    _save_pending_slots(
        rewards_st,
        stage="awaiting_categories",
        intent="weekend_itinerary",
        day=day_preference,
        travel_mode=travel_mode,
        categories=[],
        day_parts=day_parts,
        stop_count=target_stops,
    )
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary",
            categories=filter_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
        )
    )
    alt_day = _alternative_day_suggestion(day_label)
    has_daytime_open = any(
        m["city"] == city_slug
        and (not filter_cats or m["category"] in filter_cats)
        and str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
        for m in _REWARDS_MERCHANTS
    )
    if ("dinner" in day_parts or "lunch" in day_parts) and has_daytime_open:
        if "lunch" in day_parts and "dinner" in day_parts:
            meal_word = "lunch or dinner"
        elif "dinner" in day_parts:
            meal_word = "dinner"
        else:
            meal_word = "lunch"
        dining_hint = "" if "dining" in filter_cats else ", try Restaurants & Pubs"
        return {
            "agent_action": (
                f"There are no matching venues open for {meal_word} in {city_meta['display_name']} for {day_label}. "
                f"Would you like to check daytime stops{dining_hint}, or check {alt_day} instead?"
                f"{_maps_disclosure(bool(geo_sources))}"
            )
        }
    return {
        "agent_action": (
            f"There are no matching open stops in {city_meta['display_name']} for {day_label}. "
            f"Would you like to check {alt_day} instead, or add another category?{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _fetch_itinerary_places_routes_and_weather(
    o_lat3: float,
    o_lng3: float,
    stops: list[dict[str, Any]],
    roles_by_id: dict[str, str],
    city_meta: dict[str, Any],
    geo_sources: list[dict[str, str]],
    mode_api: str,
    target_date: Any,
    day_key: str,
    day_label: str,
) -> dict[str, Any]:
    """Execute Hop 2 + Hop 2b MCP batch for itinerary places, routes, and weather."""
    route_specs = _build_itinerary_route_specs(o_lat3, o_lng3, stops, mode_api)
    planned_leg_keys = {key for key, _, _ in route_specs if key.startswith("leg:")}
    specs: list[tuple[str, str, dict[str, Any]]] = [
        (f"place:{m['id']}", "search_places", _build_place_search_request(m))
        for m in stops
    ]
    specs.extend(route_specs)
    specs.append(
        ("weather", "lookup_weather", _build_weather_request(str(city_meta["display_name"]), target_date))
    )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    open_stops: list[dict[str, Any]] = []
    skipped_closed: list[str] = []
    place_results: dict[str, dict[str, Any]] = {}
    for m in stops:
        mid = str(m["id"])
        p_info = _verify_place_match(m, batch.get(f"place:{mid}"), target_date, day_key)
        _add_source(sources, seen_uris, p_info["source"])
        if p_info["hours_status"] == "closed":
            skipped_closed.append(str(m["name"]))
            continue
        open_stops.append(m)
        place_results[mid] = p_info

    active_routes, b_attempted, b_failed = _bridge_closed_itinerary_routes(
        o_lat3, o_lng3, stops, open_stops, planned_leg_keys, mode_api, batch, skipped_closed
    )
    arrival_leg_ui, arr_walk_info, arr_drive_info, itinerary_legs, items_ui = (
        _parse_itinerary_routes_and_items(
            o_lat3, o_lng3, open_stops, roles_by_id, place_results,
            active_routes, mode_api, sources, seen_uris,
        )
    )
    all_indoor = bool(open_stops) and all(bool(m["indoor"]) for m in open_stops)
    weather_ui, weather_source = _parse_weather_result(batch.get("weather"), day_label, all_indoor)
    if weather_ui is not None and open_stops:
        _add_source(sources, seen_uris, weather_source)
    elif not open_stops:
        weather_ui = None

    total_attempted = attempted + b_attempted
    total_failed = failed + b_failed
    arrival_has_poly = bool(arrival_leg_ui and arrival_leg_ui.get("encoded_polyline"))
    legs_complete = (
        len(itinerary_legs) == max(0, len(open_stops) - 1)
        and all(bool(leg.get("encoded_polyline")) for leg in itinerary_legs)
    )
    return {
        "sources": sources,
        "open_stops": open_stops,
        "skipped_closed": skipped_closed,
        "place_results": place_results,
        "arrival_leg_ui": arrival_leg_ui,
        "arr_walk_info": arr_walk_info,
        "arr_drive_info": arr_drive_info,
        "itinerary_legs": itinerary_legs,
        "items_ui": items_ui,
        "weather_ui": weather_ui,
        "full_outage": total_attempted > 0 and total_failed == total_attempted,
        "partial_outage": 0 < total_failed < total_attempted,
        "has_incomplete_route": bool(open_stops) and (not arrival_has_poly or not legs_complete),
    }


def _handle_weekend_itinerary(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    filter_cats: list[str],
    travel_mode: str,
    day_preference: str,
    prioritized_ids: list[str],
    day_parts: list[str],
    *,
    target_stops: int = 0,
    locked_ids: list[str] | None = None,
    explicit_include_ids: list[str] | None = None,
) -> dict:
    """Orchestrate Hop 2 + Hop 2b walking itinerary lookup, UI emission, and spoken summary."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    day_key, target_date, day_label = _resolve_target_day(day_preference)
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    planned = _select_itinerary_plan(
        city_slug, filter_cats, day_key, prioritized_ids=prioritized_ids,
        origin_lat=o_lat3, origin_lng=o_lng3, day_parts=day_parts,
        target_stops=target_stops, locked_ids=locked_ids,
        explicit_include_ids=explicit_include_ids,
    )
    stops = [m for m, _ in planned]
    roles_by_id = {str(m["id"]): role for m, role in planned}

    if not stops:
        return _handle_empty_itinerary_stops(
            rewards_st, origin, geo_sources, city_slug, city_meta, filter_cats,
            day_key, day_label, day_preference, travel_mode, mode_api, day_parts, target_stops,
        )

    fetched = _fetch_itinerary_places_routes_and_weather(
        o_lat3, o_lng3, stops, roles_by_id, city_meta, geo_sources,
        mode_api, target_date, day_key, day_label,
    )
    open_stops = fetched["open_stops"]
    sources = fetched["sources"]

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary",
            categories=filter_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[str(m["id"]) for m in open_stops],
            items=fetched["items_ui"],
            arrival_leg=fetched["arrival_leg_ui"],
            legs=fetched["itinerary_legs"],
            weather=fetched["weather_ui"],
            sources=sources,
        )
    )

    if not open_stops:
        _save_pending_slots(
            rewards_st, stage="awaiting_categories", intent="weekend_itinerary",
            day=day_preference, travel_mode=travel_mode, categories=[],
            day_parts=day_parts, stop_count=target_stops,
        )
        alt_day = _alternative_day_suggestion(day_label)
        day_prep = "today" if day_label == "today" else f"on {day_label}"
        return {
            "agent_action": (
                f"All matching stops in {city_meta['display_name']} appear closed {day_prep}. "
                f"Would you like to check {alt_day} instead, or add another category?{_maps_disclosure(bool(sources))}"
            )
        }

    active_roles = [roles_by_id[str(m["id"])] for m in open_stops]
    missing_meals = [
        meal for meal in ("lunch", "dinner")
        if meal in day_parts and meal not in active_roles and meal not in roles_by_id.values()
    ]
    dinner_unavailable_note = ""
    if missing_meals:
        alt_day = _alternative_day_suggestion(day_label)
        if len(missing_meals) == 2:
            meal_phrase = "lunch or dinner"
        elif missing_meals[0] == "lunch" and "dinner" in active_roles:
            meal_phrase = "a separate lunch stop as well as dinner"
        else:
            meal_phrase = missing_meals[0]
        dinner_unavailable_note = (
            f" No matching venues are open for {meal_phrase} in {city_meta['display_name']} "
            f"for {day_label}; you could also check {alt_day}."
        )
    upsell_note, should_extend, is_lunch_dinner_gap = _build_itinerary_upsell_note(
        city_slug=city_slug, city_display=str(city_meta["display_name"]),
        day_key=day_key, day_label=day_label, open_stops=open_stops,
        active_roles=active_roles, skipped_closed=fetched["skipped_closed"],
        filter_cats=filter_cats, target_stops=target_stops,
    )

    resolved_day_pref = day_preference or ("today" if day_key == "weekday" else day_key)
    rewards_st["stage"] = "itinerary_shown"
    rewards_st["confirmed_day_key"] = day_key
    rewards_st["confirmed_day_preference"] = resolved_day_pref
    rewards_st["last_itinerary_day_pref"] = resolved_day_pref
    rewards_st["last_itinerary_travel_mode"] = travel_mode
    rewards_st["last_itinerary_categories"] = list(filter_cats) if filter_cats else ["all"]
    rewards_st["last_itinerary_day_parts"] = (
        list(active_roles) if (day_parts or is_lunch_dinner_gap) else []
    )
    rewards_st["last_itinerary_roles"] = list(active_roles)
    rewards_st["last_itinerary_stop_ids"] = [str(m["id"]) for m in open_stops]
    rewards_st["last_itinerary_stop_count"] = target_stops
    rewards_st["pending_itinerary_extend"] = should_extend
    rewards_st["pending_itinerary_retry"] = fetched["has_incomplete_route"]
    context.state["rewards_state"] = rewards_st

    return {
        "agent_action": _render_itinerary_speech(
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            day_label=day_label,
            mode_api=mode_api,
            open_stops=open_stops,
            roles_by_id=roles_by_id,
            place_results=fetched["place_results"],
            arr_walk_info=fetched["arr_walk_info"],
            arr_drive_info=fetched["arr_drive_info"],
            itinerary_legs=fetched["itinerary_legs"],
            weather_ui=fetched["weather_ui"],
            skipped_closed=fetched["skipped_closed"],
            dinner_unavailable_note=dinner_unavailable_note,
            upsell_or_sparse_note=upsell_note,
            full_outage=fetched["full_outage"],
            partial_outage=fetched["partial_outage"],
            has_incomplete_route=fetched["has_incomplete_route"],
            has_sources=bool(sources),
        )
    }


def _handle_unknown_merchant_details(
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    preferred_city: str,
    merchant_name: str,
    mode_api: str,
) -> dict:
    """Handle merchant_details when merchant_name does not match any participating venue."""
    city_meta = _REWARDS_CITIES[preferred_city]
    city_merchants = _city_merchants(preferred_city)
    sample_names = ", ".join(str(m["name"]) for m in city_merchants[:4])
    is_origin_out = float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS
    note = (
        f"No participating partners near {origin['area_label']} yet. Nearest participating city: {city_meta['display_name']}."
        if is_origin_out
        else ""
    )
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[]
            if is_origin_out
            else [str(m["id"]) for m in city_merchants[:_MAX_NEARBY_CANDIDATES]],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    if is_origin_out:
        detail_tail = (
            f" There aren't any participating partners near {origin['area_label']} yet. "
            f"The nearest participating city is {city_meta['display_name']}."
        )
    elif sample_names:
        detail_tail = (
            f" Participating venues in {city_meta['display_name']} include {sample_names}."
        )
    else:
        detail_tail = ""
    return {
        "agent_action": (
            f"I don't have a participating Cloudbank local offer listed for {merchant_name or 'that venue'}."
            f"{detail_tail}"
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_merchant_details(
    rewards_st: dict[str, Any],
    merchant_name: str,
    location_override: str,
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Return offer, address, natural spoken hours, and bounded route for one participating merchant."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(location_override, rewards_st)
    if err_msg or origin is None:
        return {"agent_action": err_msg}

    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    rewards_st["pending_day_parts"] = []
    _sync_origin_change_and_revocation(rewards_st, origin, str(origin["city_slug"]))
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    if (
        (location_override or str(origin["source"]) == "browser")
        and float(origin["nearest_dist_m"]) <= _OUT_OF_AREA_METERS
    ):
        prev_key = str(rewards_st.get("confirmed_origin_key") or "")
        new_key = _origin_key(origin)
        if prev_key and new_key != prev_key:
            rewards_st["last_overview_ids"] = []
        rewards_st["confirmed_origin_key"] = new_key
        rewards_st["last_origin_source"] = str(origin["source"])
        rewards_st["pending_proposed_city"] = ""
        context.state["rewards_state"] = rewards_st

    preferred_city = str(origin["city_slug"])
    merchant = _match_merchant_by_name(merchant_name, preferred_city)
    if merchant is None:
        return _handle_unknown_merchant_details(
            origin, geo_sources, preferred_city, merchant_name, mode_api
        )

    day_key, target_date, day_label = _resolve_target_day(day_preference)
    mid = str(merchant["id"])
    city_meta = _REWARDS_CITIES[str(merchant["city"])]
    dist_from_origin = _haversine_meters(
        o_lat3, o_lng3, float(merchant["lat"]), float(merchant["lng"])
    )
    is_distant = dist_from_origin > _OUT_OF_AREA_METERS

    specs: list[tuple[str, str, dict[str, Any]]] = [
        ("place", "search_places", _build_place_search_request(merchant))
    ]
    if not is_distant:
        specs.append(
            (
                "route",
                "compute_routes",
                _build_route_request(o_lat3, o_lng3, float(merchant["lat"]), float(merchant["lng"]), mode_api, False),
            )
        )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    p_info = _verify_place_match(merchant, batch.get("place"), target_date, day_key)
    _add_source(sources, seen_uris, p_info["source"])

    items_ui: dict[str, dict[str, Any]] = {}
    if is_distant:
        out_of_area_note = (
            f"{merchant['name']} is in {city_meta['display_name']}, outside {origin['area_label']}."
        )
        travel_clause = f"is in {city_meta['display_name']}, outside {origin['area_label']}"
    else:
        out_of_area_note = ""
        approx_m = _approx_distance_meters(o_lat3, o_lng3, float(merchant["lat"]), float(merchant["lng"]))
        r_info = _parse_route_result(
            batch.get("route"), approx_m, mode_api, False,
            route_label=f"Directions to {merchant['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, r_info["source"])
        entry = _format_item_entry(p_info, r_info)
        if entry is not None:
            items_ui[mid] = entry
            travel_clause = (
                f"is {_format_travel_phrase(int(entry['duration_minutes']), mode_api, str(entry['distance_status']))} "
                f"from {origin['area_label']}"
            )
        else:
            travel_clause = f"is in {city_meta['display_name']}"

    full_outage = attempted > 0 and failed == attempted
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=[str(merchant["category"])],
            city_display=str(city_meta["display_name"]),
            area_label=str(city_meta["area_label"] if is_distant else origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[mid],
            items=items_ui or None,
            sources=sources,
            selected_merchant_id=mid,
            out_of_area_note=out_of_area_note,
        )
    )

    hours_clause = _format_hours_phrase(
        str(p_info["hours_text"]), str(p_info["hours_status"]), day_label
    )
    hours_sentence = (
        f"It's {hours_clause}."
        if p_info["hours_status"] in ("verified", "closed")
        else f"{hours_clause[0].upper()}{hours_clause[1:]}."
    )
    outage_note = (
        (
            " Live Google Maps details are unavailable right now, so typical hours are shown."
            if is_distant
            else " Live Google Maps details are unavailable right now, so approximate times and typical hours are shown."
        )
        if full_outage
        else ""
    )
    followup = (
        " Would you like me to build a walking itinerary around here, or check another category?"
        if not is_distant
        else ""
    )
    pron_diag = _format_pronunciation_diagnosis([merchant])
    return {
        "agent_action": (
            f"{merchant['name']} at {merchant['address']}, {merchant['postcode']} offers "
            f"{_format_offer_phrase(merchant)} with Cloudbank. It {travel_clause}. "
            f"{hours_sentence}{outage_note}{_maps_disclosure(bool(sources))}{followup}{pron_diag}"
        )
    }


def _handle_switch_intent(switch_intent: str) -> dict:
    """Handle local navigation, capabilities, farewell, or cross-spoke pivots."""
    if switch_intent == "FAREWELL":
        context.state["rewards_state"] = {}
        return _farewell_response()

    if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE", "CAPABILITIES"):
        if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE"):
            rewards_st = dict(context.state.get("rewards_state") or {})
            if rewards_st:
                _clear_transient_stage(rewards_st)
                rewards_st["last_overview_ids"] = []
                context.state["rewards_state"] = rewards_st
        return _shared_navigation_response(switch_intent)

    if switch_intent in ("EVERYDAY_BANKING", "SAVINGS", "MORTGAGES"):
        targets = {
            "EVERYDAY_BANKING": (
                "everyday_banking_agent",
                "everyday banking and spending",
            ),
            "SAVINGS": ("savings_agent", "savings projections"),
            "MORTGAGES": ("mortgage_agent", "mortgage options"),
        }
        target, label = targets[switch_intent]
        if int(context.state.get("pass_count") or "0") > 4:
            return _stage_spoke_transfer(target, label, clear_handoff=True)
        # Clear transient multi-turn stage and pending slots on cross-spoke pivots.
        rewards_st = dict(context.state.get("rewards_state") or {})
        if rewards_st:
            _clear_transient_stage(rewards_st)
            rewards_st["last_overview_ids"] = []
            context.state["rewards_state"] = rewards_st
        return _stage_spoke_transfer(target, label, clear_handoff=True)

    return _handle_unclear()


def _handle_unclear_in_stage(rewards_st: dict[str, Any]) -> dict:
    """Apply two-strike unclear ladder respecting active location/proposed-city/category prompts."""
    stage = str(rewards_st.get("stage") or "")
    if stage == "awaiting_location":
        strike_one = _increment_unclear(
            "Sorry, I didn't quite catch that. Are you in that local area today, or somewhere else in the UK?"
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    if stage == "awaiting_proposed_city":
        proposed = str(rewards_st.get("pending_proposed_city") or "")
        city_name = (
            str(_REWARDS_CITIES[proposed]["display_name"])
            if proposed in _REWARDS_CITIES
            else "our nearest participating city"
        )
        strike_one = _increment_unclear(
            f"Sorry, I didn't quite catch that. Would you like to explore local offers in {city_name}, or somewhere else in the UK?"
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    if stage == "awaiting_categories":
        strike_one = _increment_unclear(
            "Sorry, I didn't quite catch which categories you'd like. You can pick one or more local categories, or say all."
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    return _handle_unclear()


def _handle_unclear() -> dict:
    """Two-strike non-terminating unclear input ladder."""
    strike_one = _increment_unclear(
        "Sorry, I didn't quite catch that. Would you like help with local rewards, everyday banking, savings, or your mortgage?"
    )
    if strike_one is not None:
        return strike_one
    return _unclear_reset_home_response()
