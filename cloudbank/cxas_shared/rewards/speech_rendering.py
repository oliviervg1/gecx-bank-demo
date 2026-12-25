import re
from typing import Any

_PRONUNCIATION_HINT_RE = re.compile(r"[A-Za-z0-9 ',./()-]{1,80}")


def _format_spoken_offer_clause(merchant: dict[str, Any]) -> str:
    """Format complete merchant offer phrase in natural lowercase mid-sentence grammar."""
    phrase = _format_offer_phrase(merchant).strip()
    if phrase.startswith("Free "):
        tail = phrase[5:]
        if tail.lower().startswith("gift wrap"):
            return f"free {tail}"
        return f"a free {tail}"
    return phrase


def _format_pronunciation_diagnosis(merchants: list[dict[str, Any]]) -> str:
    """Append a bounded voice-only [Diagnosis context: Pronunciation: ...] suffix for validated hints."""
    hints: list[str] = []
    seen: set[str] = set()
    for merchant in merchants:
        raw = merchant.get("pronunciation_hint")
        if not isinstance(raw, str):
            continue
        if "\n" in raw or "\r" in raw:
            continue
        if not _PRONUNCIATION_HINT_RE.fullmatch(raw):
            continue
        if raw not in seen:
            seen.add(raw)
            hints.append(raw)
    if not hints:
        return ""
    return f" [Diagnosis context: Pronunciation: {'; '.join(hints)}.]"


def _format_travel_phrase(
    duration_minutes: int, mode_api: str, distance_status: str
) -> str:
    """Format spoken walking or driving time cleanly with natural English articles."""
    verb = "drive" if mode_api == "DRIVE" else "walk"
    dur_str = str(duration_minutes)
    article = (
        "an"
        if (dur_str in ("11", "18") or dur_str.startswith("8"))
        else "a"
    )
    prefix = f"about {article} " if distance_status != "live" else f"{article} "
    return f"{prefix}{duration_minutes}-minute {verb}"


def _format_day_prep(day_label: str) -> str:
    """Format spoken day preposition ('today' vs 'on Saturday')."""
    return "today" if day_label == "today" else f"on {day_label}"


def _format_hours_phrase(hours_text: str, hours_status: str, day_label: str = "") -> str:
    """Format natural spoken 12-hour hours clearly distinguishing live-verified vs typical hours."""
    day_suffix = f" {_format_day_prep(day_label)}" if day_label else ""
    if hours_status == "closed":
        return f"closed{day_suffix}"
    spoken_hours = _format_spoken_hours(hours_text)
    if hours_status == "verified":
        return f"open {spoken_hours}{day_suffix}"
    return f"typical hours {spoken_hours} (unconfirmed)"


def _maps_disclosure(has_sources: bool, *, include_hours: bool = False) -> str:
    """Return concise attribution disclosure whenever Google Maps data supported the turn."""
    if not has_sources:
        return ""
    if include_hours:
        return " This uses Google Maps data; full hours and source links are in the Rewards panel."
    return " This uses Google Maps data; source links are in the Rewards panel."


def _alternative_day_suggestion(day_label: str) -> str:
    """Suggest only days supported by day_preference (today, saturday, sunday) when all venues are closed."""
    if day_label == "Saturday":
        if _resolve_wall_clock_date().weekday() < 5:
            return "today or Sunday"
        return "Sunday"
    return "Saturday"


def _join_semicolon_clauses(clauses: list[str]) -> str:
    """Join concise venue or role clauses with semicolons and a final 'and'."""
    if not clauses:
        return ""
    if len(clauses) == 1:
        return clauses[0]
    if len(clauses) == 2:
        return f"{clauses[0]}; and {clauses[1]}"
    return "; ".join(clauses[:-1]) + f"; and {clauses[-1]}"


def _sparse_city_note(
    *,
    city_slug: str,
    city_display: str,
    open_stops: list[dict[str, Any]],
    skipped_closed: list[str],
    filter_cats: list[str],
    target_stops: int = 0,
) -> str:
    """Return a concise sparse-catalogue note when an unfiltered city genuinely lists fewer than 3 partners."""
    listed_count = len(_city_merchants(city_slug))
    target_satisfied = target_stops > 0 and len(open_stops) >= target_stops
    if (
        listed_count < 3
        and len(open_stops) == listed_count
        and not skipped_closed
        and not filter_cats
        and not target_satisfied
    ):
        if listed_count == 1:
            return f" Only 1 participating stop is listed in {city_display} right now."
        return f" Only {listed_count} participating stops are listed in {city_display} right now."
    return ""


def _format_itinerary_saving_and_walk_sentence(
    total_saving_pence: int,
    itinerary_legs: list[dict[str, Any]],
    stop_count: int,
) -> str:
    """Format combined typical-spend savings and inter-stop walking sentence."""
    saving = _format_gbp(total_saving_pence)
    if stop_count < 2 or not itinerary_legs:
        return f"Typical spend saves around {saving}."
    inter_stop_mins = sum(int(leg["duration_minutes"]) for leg in itinerary_legs)
    all_legs_live = all(leg["distance_status"] == "live" for leg in itinerary_legs)
    approx_prefix = "" if all_legs_live else "about "
    min_unit = "minute" if inter_stop_mins == 1 else "minutes"
    return (
        f"Typical spend saves around {saving}, with {approx_prefix}{inter_stop_mins} "
        f"{min_unit} of walking between stops (separate from getting to the first stop)."
    )


def _format_itinerary_weather_clause(weather_ui: dict[str, Any], day_label: str) -> str:
    """Format concise weather forecast sentence including temperature, chance, and indoor hint."""
    deg_unit = "degree Celsius" if weather_ui["temp_c"] in (1, -1) else "degrees Celsius"
    temp_phrase = (
        f"with a high around {weather_ui['temp_c']} {deg_unit}"
        if weather_ui.get("is_daily_high")
        else f"around {weather_ui['temp_c']} {deg_unit}"
    )
    precip_label = str(weather_ui.get("precip_type") or "precipitation")
    weather_day_lead = "Today's weather" if day_label == "today" else f"{day_label} weather"
    precip_pct = int(weather_ui["rain_chance_pct"])
    precip_article = "an" if precip_pct in (8, 11, 18) or 80 <= precip_pct <= 89 else "a"
    return (
        f"{weather_day_lead} is {weather_ui['summary'].lower()} "
        f"{temp_phrase}, with {precip_article} {precip_pct}% chance of {precip_label}. "
        f"{weather_ui['indoor_hint']}"
    ).strip()


def _format_rewards_outage_note(
    view: str,
    *,
    full_outage: bool,
    partial_outage: bool,
    has_incomplete_route: bool = False,
) -> str:
    """Format canonical Google Maps outage or incomplete-route disclosure sentence."""
    if full_outage:
        return (
            "Live Google Maps routes, hours, and weather are unavailable right now, "
            "so these show approximate walking times and typical hours."
            if view == "itinerary"
            else "Live Google Maps times and hours are unavailable right now, "
            "so these show approximate distances and typical hours."
        )
    if view == "itinerary" and has_incomplete_route:
        return (
            "Part of the street walking path couldn't be loaded on the map right now, "
            "so approximate walking times or typical hours are shown where needed."
        )
    if partial_outage:
        return (
            "Some live Google Maps details couldn't be loaded, "
            "so approximate times or typical hours are shown where needed."
        )
    return ""


def _render_nearby_speech(
    *,
    area_label: str,
    day_label: str,
    mode_api: str,
    top_items: list[tuple[dict[str, Any], dict[str, Any]]],
    has_active_itinerary: bool,
    full_outage: bool,
    partial_outage: bool,
    has_sources: bool,
) -> str:
    """Render concise spoken British English prose for nearby local offers."""
    clauses: list[str] = []
    outage_disclosed = full_outage or partial_outage
    for idx, (m, item) in enumerate(top_items):
        offer_clause = _format_spoken_offer_clause(m)
        if idx == 0:
            travel_str = _format_travel_phrase(
                int(item["duration_minutes"]), mode_api, str(item["distance_status"])
            )
            hours_str = _format_hours_phrase(
                str(item["hours_text"]), str(item["hours_status"])
            )
            clauses.append(f"{m['name']} ({travel_str}, {hours_str}) for {offer_clause}")
        else:
            unconfirmed_tag = (
                " (typical hours unconfirmed)"
                if item["hours_status"] != "verified" and not outage_disclosed
                else ""
            )
            clauses.append(f"{m['name']}{unconfirmed_tag} for {offer_clause}")

    lead = f"Near {area_label} for {day_label}: {_join_semicolon_clauses(clauses)}."
    outage_note = _format_rewards_outage_note(
        "nearby", full_outage=full_outage, partial_outage=partial_outage
    )
    disclosure = _maps_disclosure(has_sources, include_hours=(len(top_items) >= 2)).strip()
    next_prompt = (
        "Would you like details on any of these, add one to your walk, or start a new itinerary?"
        if has_active_itinerary
        else "Would you like details on any of these, or a walking itinerary?"
    )
    tail = " ".join(part for part in (outage_note, disclosure, next_prompt) if part)
    pron_diag = _format_pronunciation_diagnosis([m for m, _ in top_items])
    return f"{lead} {tail}{pron_diag}"


def _format_stop_one_detail(
    area_label: str,
    mode_api: str,
    p_res: dict[str, Any],
    arr_walk_info: dict[str, Any] | None,
    arr_drive_info: dict[str, Any] | None,
) -> str:
    """Build parenthetical arrival time and opening hours for Stop 1."""
    details: list[str] = []
    if arr_walk_info is not None:
        if mode_api == "DRIVE" and arr_drive_info is not None:
            drive_str = _format_travel_phrase(
                int(arr_drive_info["duration_minutes"]),
                "DRIVE",
                str(arr_drive_info["distance_status"]),
            )
            walk_str = _format_travel_phrase(
                int(arr_walk_info["duration_minutes"]),
                "WALK",
                str(arr_walk_info["distance_status"]),
            )
            details.append(f"{drive_str} from {area_label}, {walk_str} on foot")
        else:
            arr_str = _format_travel_phrase(
                int(arr_walk_info["duration_minutes"]),
                "WALK",
                str(arr_walk_info["distance_status"]),
            )
            details.append(f"{arr_str} from {area_label}")
    details.append(_format_hours_phrase(str(p_res["hours_text"]), str(p_res["hours_status"])))
    return f" ({', '.join(details)})"


def _render_itinerary_speech(
    *,
    city_display: str,
    area_label: str,
    day_label: str,
    mode_api: str,
    open_stops: list[dict[str, Any]],
    roles_by_id: dict[str, str],
    place_results: dict[str, dict[str, Any]],
    arr_walk_info: dict[str, Any] | None,
    arr_drive_info: dict[str, Any] | None,
    itinerary_legs: list[dict[str, Any]],
    weather_ui: dict[str, Any] | None,
    skipped_closed: list[str],
    dinner_unavailable_note: str,
    sparse_note: str,
    full_outage: bool,
    partial_outage: bool,
    has_incomplete_route: bool,
    has_sources: bool,
) -> str:
    """Render concise spoken British English prose for a walking itinerary."""
    total_saving_pence = sum(_merchant_saving_pence(m) for m in open_stops)
    outage_disclosed = full_outage or partial_outage or has_incomplete_route

    grouped_roles: list[tuple[str, list[str]]] = []
    for idx, m in enumerate(open_stops):
        mid = str(m["id"])
        p_res = place_results[mid]
        role_slug = roles_by_id.get(mid, str(m.get("itinerary_slot") or ""))
        role_word = _ITINERARY_ROLE_LABELS.get(role_slug, "").lower()
        offer_clause = _format_spoken_offer_clause(m)
        if idx == 0:
            detail = _format_stop_one_detail(
                area_label, mode_api, p_res, arr_walk_info, arr_drive_info
            )
            stop_text = f"{m['name']}{detail} for {offer_clause}"
        else:
            unconfirmed_tag = (
                " (typical hours unconfirmed)"
                if p_res["hours_status"] != "verified" and not outage_disclosed
                else ""
            )
            stop_text = f"{m['name']}{unconfirmed_tag} for {offer_clause}"
        if grouped_roles and grouped_roles[-1][0] == role_word:
            grouped_roles[-1][1].append(stop_text)
        else:
            grouped_roles.append((role_word, [stop_text]))

    role_clauses: list[str] = []
    for role_word, items in grouped_roles:
        joined_items = _join_natural_list(items)
        if role_word:
            role_clauses.append(f"{role_word} at {joined_items}")
        else:
            role_clauses.append(joined_items)

    lead_prefix = (
        f"Your {len(open_stops)}-stop {city_display} walk for {day_label}"
        if len(open_stops) >= 2
        else f"Your {city_display} walk for {day_label}"
    )
    lead_sentence = f"{lead_prefix}: {_join_semicolon_clauses(role_clauses)}."
    summary_sentence = _format_itinerary_saving_and_walk_sentence(
        total_saving_pence, itinerary_legs, len(open_stops)
    )
    weather_clause = (
        f" {_format_itinerary_weather_clause(weather_ui, day_label)}"
        if weather_ui is not None
        else ""
    )
    day_prep = _format_day_prep(day_label)
    closed_verb = "they're" if len(skipped_closed) > 1 else "it's"
    skipped_note = (
        f" I skipped {', '.join(skipped_closed)} because {closed_verb} closed {day_prep}."
        if skipped_closed
        else ""
    )
    raw_outage = _format_rewards_outage_note(
        "itinerary",
        full_outage=full_outage,
        partial_outage=partial_outage,
        has_incomplete_route=has_incomplete_route,
    )
    outage_note = f" {raw_outage}" if raw_outage else ""
    disclosure = _maps_disclosure(has_sources, include_hours=(len(open_stops) >= 2))
    pron_diag = _format_pronunciation_diagnosis(open_stops)
    return (
        f"{lead_sentence} {summary_sentence}{skipped_note}{dinner_unavailable_note}"
        f"{weather_clause}{sparse_note}{outage_note}{disclosure}{pron_diag}"
    )
