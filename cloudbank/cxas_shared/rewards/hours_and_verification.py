import re
from datetime import date
from typing import Any

_UK_POSTCODE_RE = re.compile(
    r"\b([A-Za-z]{1,2}\d[A-Za-z\d]?)\s+(\d[A-Za-z]{2})\b"
)
# Exclude Crown Dependency postcodes (JE Jersey, GY Guernsey, IM Isle of Man) from UK corroboration.
_UK_ONLY_POSTCODE_RE = re.compile(
    r"\b(?!(?:JE|GY|IM)\d)([A-Za-z]{1,2}\d[A-Za-z\d]?)\s+(\d[A-Za-z]{2})\b",
    re.IGNORECASE,
)
_UK_CORROBORATOR_RE = re.compile(
    r"\b(?:united kingdom|great britain|england|scotland|wales|northern ireland|uk)\b",
    re.IGNORECASE,
)
_CITATION_RE = re.compile(r"\[(\d{1,2})\]")
_CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", re.IGNORECASE)
_SUBDEPT_SPLIT_RE = re.compile(r"\s*/\s*\[")
_EXCEPTION_SPLIT_RE = re.compile(r"\[exception\]", re.IGNORECASE)
_CONTACT_URL_RE = re.compile(r"@|https?://", re.IGNORECASE)

_DAY_TOKEN_TO_IDX: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}


def _extract_uk_postcodes(text: str) -> set[str]:
    """Find normalised UK postcodes ('m1 1by') in text."""
    return {
        f"{m.group(1).lower()} {m.group(2).lower()}"
        for m in _UK_POSTCODE_RE.finditer(text)
    }


def _is_corroborated_uk_place(
    title: str, scoped_summary: str, nearest_dist_m: float
) -> bool:
    """Accept places within 25 km of a participating UK city or carrying positive UK corroboration."""
    if nearest_dist_m <= _OUT_OF_AREA_METERS:
        return True
    combined = f"{title} {scoped_summary}"
    return bool(
        _UK_CORROBORATOR_RE.search(combined) or _UK_ONLY_POSTCODE_RE.search(combined)
    )


def _single_citation_segments(summary: str, citation_idx: int) -> list[str]:
    """Return summary sentences citing ONLY [citation_idx] (rejecting mixed multi-venue citations)."""
    if not summary or f"[{citation_idx}]" not in summary:
        return []
    matched: list[str] = []
    for line in summary.splitlines():
        for sentence in line.split(". "):
            cited = {int(n) for n in _CITATION_RE.findall(sentence)}
            if cited == {citation_idx}:
                matched.append(sentence)
    return matched


def _strip_citation_brackets(text: str) -> str:
    """Remove [N] citation tags from a clause and collapse whitespace."""
    return " ".join(_CITATION_RE.sub("", text).split())


def _parse_clock_minutes(token: str, *, allow_24: bool = False) -> int | None:
    """Parse strict 24h ('09:00', optional '24:00') or 12h ('9am', '5:30 pm') clock into minutes."""
    m = _CLOCK_RE.match(" ".join(token.strip().split()))
    if m is None:
        return None
    hour = int(m.group(1))
    min_str = m.group(2)
    ampm = (m.group(3) or "").lower()
    if min_str is None and not ampm:
        return None
    minute = int(min_str) if min_str is not None else 0
    if not (0 <= minute <= 59):
        return None
    if ampm:
        if not (1 <= hour <= 12):
            return None
        hour = (0 if hour == 12 else hour) if ampm == "am" else (12 if hour == 12 else hour + 12)
    elif allow_24 and hour == 24 and minute == 0:
        return 1440
    elif not (0 <= hour <= 23):
        return None
    return hour * 60 + minute


def _minutes_to_hhmm(total_min: int) -> str:
    """Format 0..1439 minutes since midnight as 'HH:MM'."""
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def _parse_single_hours_interval(raw_interval: str) -> tuple[int, int] | None:
    """Parse one strict 'HH:MM-HH:MM' / '10AM-5:30PM' / '1:30-6PM' range into (start_min, end_min)."""
    normalized = raw_interval.strip().replace("\u2013", "-").replace(" to ", "-")
    parts = [p.strip() for p in normalized.split("-")]
    if len(parts) != 2:
        return None

    left_m = _CLOCK_RE.match(" ".join(parts[0].split()))
    right_m = _CLOCK_RE.match(" ".join(parts[1].split()))
    if left_m is None or right_m is None:
        return None
    left_mer = (left_m.group(3) or "").lower()
    right_mer = (right_m.group(3) or "").lower()
    # Reject mixed half-marked ranges where only the left endpoint has AM/PM (e.g. '9AM-5:30').
    if left_mer and not right_mer:
        return None

    end_min = _parse_clock_minutes(parts[1])
    if end_min is None:
        return None
    if not left_mer and right_mer:
        start_min = _parse_clock_minutes(f"{parts[0]}{right_mer}")
        if start_min is None or start_min >= end_min:
            return None
    else:
        start_min = _parse_clock_minutes(parts[0])
        if start_min is None or start_min == end_min:
            return None
    return start_min, end_min


def _format_interval_pair(pair: tuple[int, int]) -> str:
    """Format a (start_min, end_min) pair as 'HH:MM-HH:MM'."""
    return f"{_minutes_to_hhmm(pair[0])}-{_minutes_to_hhmm(pair[1])}"


def _parse_strict_hours_value(raw_val: str) -> tuple[str, str] | None:
    """Parse exact 'closed', one strict hours range, or two chronological split service ranges."""
    cleaned = _strip_citation_brackets(raw_val).strip(" .,)")
    if not cleaned:
        return None
    if cleaned.lower() == "closed":
        return "Closed", "closed"

    segments = [seg.strip() for seg in cleaned.split(",")]
    if len(segments) not in (1, 2):
        return None
    parsed: list[tuple[int, int]] = []
    for seg in segments:
        pair = _parse_single_hours_interval(seg)
        if pair is None:
            return None
        parsed.append(pair)
    if len(parsed) == 1:
        return _format_interval_pair(parsed[0]), "verified"

    (m1, m2), (m3, m4) = parsed[0], parsed[1]
    if not (m1 < m2 < m3 < m4):
        return None
    return f"{_format_interval_pair(parsed[0])}, {_format_interval_pair(parsed[1])}", "verified"


def _format_12h_time(hhmm: str) -> str | None:
    """Convert 24-hour 'HH:MM' into natural British 12-hour speech ('7am', '5:30pm', '12pm', 'midnight')."""
    text = hhmm.strip()
    if len(text) != 5 or text[2] != ":":
        return None
    total = _parse_clock_minutes(text, allow_24=True)
    if total is None:
        return None
    if total in (0, 1440):
        return "midnight"
    hour, minute = divmod(total, 60)
    if hour == 0:
        return f"12:{minute:02d}am"
    if hour < 12:
        return f"{hour}am" if minute == 0 else f"{hour}:{minute:02d}am"
    if hour == 12:
        return "12pm" if minute == 0 else f"12:{minute:02d}pm"
    h12 = hour - 12
    return f"{h12}pm" if minute == 0 else f"{h12}:{minute:02d}pm"


def _format_spoken_hours(hours_text: str) -> str:
    """Format 24-hour intervals (including split service hours) into natural spoken British 12-hour prose."""
    cleaned = hours_text.strip()
    if not cleaned:
        return ""
    if cleaned.lower() == "closed":
        return "closed"

    spoken_parts: list[str] = []
    for raw_seg in cleaned.split(","):
        bounds = [b.strip() for b in raw_seg.strip().replace("\u2013", "-").split("-")]
        if len(bounds) != 2:
            return cleaned
        start_spoken = _format_12h_time(bounds[0])
        end_spoken = _format_12h_time(bounds[1])
        if start_spoken is None or end_spoken is None:
            return cleaned
        spoken_parts.append(f"{start_spoken} to {end_spoken}")
    return " and ".join(spoken_parts) if spoken_parts else cleaned


def _expand_day_spec(spec: str) -> tuple[set[int], bool] | None:
    """Expand a strict weekday selector ('Mon-Sat', 'Mon-Wed, Fri-Sat', 'Saturday', 'Weekday')."""
    cleaned = re.sub(r"^\[[^\]]+\]\s*", "", spec.strip())
    if cleaned.lower().startswith("hours"):
        cleaned = cleaned[5:].lstrip(" :-")
    if not cleaned:
        return None

    days: set[int] = set()
    is_generic_weekday = False
    for raw_part in cleaned.split(","):
        part = raw_part.strip().lower().replace("\u2013", "-")
        if not part:
            return None
        if part in ("weekday", "weekdays"):
            days.update((0, 1, 2, 3, 4))
            is_generic_weekday = True
            continue
        if "-" in part:
            bounds = [b.strip() for b in part.split("-")]
            if (
                len(bounds) != 2
                or bounds[0] not in _DAY_TOKEN_TO_IDX
                or bounds[1] not in _DAY_TOKEN_TO_IDX
            ):
                return None
            cur, end = _DAY_TOKEN_TO_IDX[bounds[0]], _DAY_TOKEN_TO_IDX[bounds[1]]
            while True:
                days.add(cur)
                if cur == end:
                    break
                cur = (cur + 1) % 7
        elif part in _DAY_TOKEN_TO_IDX:
            days.add(_DAY_TOKEN_TO_IDX[part])
        else:
            return None
    return (days, is_generic_weekday) if days else None


def _split_primary_and_exceptions(chunk: str) -> tuple[str, list[str]]:
    """Separate primary venue regular hours from [Exception] blocks, skipping sub-departments."""
    sections = _SUBDEPT_SPLIT_RE.split(chunk)
    primary_parts = _EXCEPTION_SPLIT_RE.split(sections[0])
    primary_regular = primary_parts[0].strip()
    exc_blocks = [p.strip() for p in primary_parts[1:] if p.strip()]
    for sec in sections[1:]:
        if sec.lower().startswith("exception]"):
            tail_parts = _EXCEPTION_SPLIT_RE.split(sec[len("exception]") :])
            exc_blocks.extend(p.strip() for p in tail_parts if p.strip())
    return primary_regular, exc_blocks


def _extract_exception_hours(
    exc_blocks: list[str], target_date: date
) -> tuple[str, tuple[str, str] | None]:
    """Return ('absent'|'matched'|'uncertain', parsed_hours) for target_date across [Exception] blocks."""
    target_iso = target_date.isoformat()
    matched_values: set[tuple[str, str]] = set()
    for block in exc_blocks:
        for raw_clause in block.split(";"):
            clause = _strip_citation_brackets(raw_clause).strip()
            if not clause:
                continue
            if ":" not in clause:
                if target_iso in clause:
                    return "uncertain", None
                continue
            date_part, val_part = (s.strip() for s in clause.split(":", 1))
            matched_date = False
            if " to " in date_part:
                start_raw, end_raw = date_part.split(" to ", 1)
                start_d = _parse_iso_date_strict(start_raw)
                end_d = _parse_iso_date_strict(end_raw)
                if start_d is not None and end_d is not None:
                    matched_date = start_d <= target_date <= end_d
                elif target_iso in date_part:
                    return "uncertain", None
            else:
                single_d = _parse_iso_date_strict(date_part)
                if single_d is not None:
                    matched_date = single_d == target_date
                elif target_iso in date_part:
                    return "uncertain", None
            if matched_date:
                parsed = _parse_strict_hours_value(val_part)
                if parsed is None:
                    return "uncertain", None
                matched_values.add(parsed)
    if not matched_values:
        return "absent", None
    return ("matched", next(iter(matched_values))) if len(matched_values) == 1 else ("uncertain", None)


def _trim_parenthetical_tail(chunk: str) -> str:
    """Strip prose trailing an unmatched closing ')' from a Google Maps metadata chunk."""
    depth = 0
    for idx, ch in enumerate(chunk):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return chunk[:idx].strip()
            depth -= 1
    return chunk.strip()


def _parse_regular_hours_clause(
    raw_clause: str, target_wd: int
) -> tuple[int, tuple[str, str]] | None:
    """Parse one regular-hours clause and return (specificity_rank, (hours, status)) or None."""
    clause = raw_clause.strip()
    if not clause or _CONTACT_URL_RE.search(clause):
        return None
    colon_idx = clause.find(":")
    if colon_idx > 0 and not clause[colon_idx - 1].isdigit():
        left, right = clause[:colon_idx], clause[colon_idx + 1 :]
        if left.strip().lower() == "hours":
            parts_sp = right.strip().split(None, 1)
            if len(parts_sp) != 2:
                return None
            day_spec_text, val_text = parts_sp
        else:
            day_spec_text, val_text = left, right
    else:
        parts_sp = clause.split(None, 1)
        if len(parts_sp) != 2:
            return None
        day_spec_text, val_text = parts_sp

    expanded = _expand_day_spec(day_spec_text)
    if expanded is None:
        return None
    matched_days, is_generic_weekday = expanded
    if target_wd not in matched_days:
        return None
    parsed = _parse_strict_hours_value(val_text)
    if parsed is None:
        return None
    priority = 0 if len(matched_days) == 1 else (2 if is_generic_weekday else 1)
    return priority, parsed


def _extract_day_hours(
    summary: str,
    citation_idx: int,
    target_date: date,
    fallback_hours: str,
) -> tuple[str, str]:
    """Extract strict day-specific hours and holiday exceptions from single-citation segments."""
    fallback_clean = _safe_ui_text(fallback_hours, 40)
    fallback_status = "closed" if fallback_clean.lower() == "closed" else "unverified"
    segments = _single_citation_segments(summary, citation_idx)
    if not segments:
        return fallback_clean, fallback_status

    for seg in segments:
        low_seg = seg.lower()
        if "permanently closed" in low_seg or "temporarily closed" in low_seg:
            return "Closed", "closed"

    regular_sections: list[str] = []
    exception_blocks: list[str] = []
    for seg in segments:
        for raw_chunk in seg.split("\u00b7"):
            chunk = _trim_parenthetical_tail(raw_chunk)
            if not chunk or _CONTACT_URL_RE.search(chunk):
                continue
            regular_part, exc_blocks = _split_primary_and_exceptions(chunk)
            if regular_part:
                regular_sections.append(regular_part)
            exception_blocks.extend(exc_blocks)

    exc_status, exc_value = _extract_exception_hours(exception_blocks, target_date)
    if exc_status == "matched" and exc_value is not None:
        return exc_value
    if exc_status == "uncertain":
        return fallback_clean, fallback_status

    target_wd = target_date.weekday()
    matches_by_priority: dict[int, set[tuple[str, str]]] = {}
    for section in regular_sections:
        for clause in section.split(";"):
            candidate = _parse_regular_hours_clause(clause, target_wd)
            if candidate is not None:
                matches_by_priority.setdefault(candidate[0], set()).add(candidate[1])

    if matches_by_priority:
        best_values = matches_by_priority[min(matches_by_priority)]
        if len(best_values) == 1:
            return next(iter(best_values))
    return fallback_clean, fallback_status


def _contains_token_seq(haystack: list[str], needle: list[str]) -> bool:
    """Return True when needle appears as a contiguous whole-token sequence inside haystack."""
    if not needle or len(needle) > len(haystack):
        return False
    return any(
        haystack[i : i + len(needle)] == needle
        for i in range(len(haystack) - len(needle) + 1)
    )


def _matches_unpinned_place(
    merchant: dict[str, Any],
    lat: float,
    lng: float,
    attr_title: str,
    scoped_text: str,
) -> bool:
    """Verify unpinned place match: <=250m, whole-token name, non-conflicting street number, and address/postcode."""
    if (
        _haversine_meters(float(merchant["lat"]), float(merchant["lng"]), lat, lng)
        > _PLACE_MATCH_MAX_METERS
    ):
        return False
    combined = f"{attr_title} {scoped_text}"
    combined_tokens = _norm_tokens(combined)
    name_tokens = _norm_tokens(str(merchant["name"]))
    if not _contains_token_seq(combined_tokens, name_tokens):
        return False

    expected_postcode = " ".join(_norm_tokens(str(merchant["postcode"])))
    found_postcodes = _extract_uk_postcodes(combined)
    if found_postcodes and expected_postcode not in found_postcodes:
        return False

    first_line_tokens = _norm_tokens(str(merchant["address"]).split(",", 1)[0])
    # Always reject a conflicting building number on the same street before accepting address or postcode.
    if len(first_line_tokens) >= 2 and first_line_tokens[0][0].isdigit():
        expected_num = first_line_tokens[0]
        street_tail = first_line_tokens[1:]
        tail_len = len(street_tail)
        for idx in range(1, len(combined_tokens) - tail_len + 1):
            if combined_tokens[idx : idx + tail_len] == street_tail:
                prev_tok = combined_tokens[idx - 1]
                if prev_tok[0].isdigit() and prev_tok != expected_num:
                    return False

    return _contains_token_seq(combined_tokens, first_line_tokens) or (
        expected_postcode in found_postcodes
    )


def _verify_place_match(
    merchant: dict[str, Any],
    body: dict[str, Any] | None,
    target_date: date,
    day_key: str,
) -> dict[str, Any]:
    """Verify PlaceView strictly: pinned place_id if set, else <=250m + name + postcode/address."""
    fallback_hours = _safe_ui_text(str(merchant["fallback_hours_by_day"][day_key]), 40)
    fallback_status = "closed" if fallback_hours.lower() == "closed" else "unverified"
    fallback_result = {
        "hours_text": fallback_hours,
        "hours_status": fallback_status,
        "maps_uri": "",
        "source": None,
    }
    if not isinstance(body, dict):
        return fallback_result

    summary = str(body.get("summary") or "")
    merchant_pid = str(merchant.get("place_id") or "").strip()
    matched_candidates: list[dict[str, Any]] = []

    for idx, place in enumerate(body.get("places") or []):
        if not isinstance(place, dict):
            continue
        loc = place.get("location")
        if not isinstance(loc, dict):
            continue
        lat = _as_finite_coord(loc.get("latitude"), -90.0, 90.0)
        lng = _as_finite_coord(loc.get("longitude"), -180.0, 180.0)
        if lat is None or lng is None:
            continue

        if merchant_pid:
            if str(place.get("id") or "").strip() != merchant_pid:
                continue
        else:
            attr_raw = place.get("attribution")
            attr_title = str(attr_raw.get("title") or "") if isinstance(attr_raw, dict) else ""
            scoped_text = " ".join(_single_citation_segments(summary, idx))
            if not _matches_unpinned_place(merchant, lat, lng, attr_title, scoped_text):
                continue

        valid_source = _extract_valid_attribution(place.get("attribution"), "place")
        if valid_source is None:
            continue

        hours_text, hours_status = _extract_day_hours(
            summary, idx, target_date, fallback_hours
        )
        links = place.get("googleMapsLinks")
        maps_uri = ""
        if isinstance(links, dict):
            for key in ("placeUrl", "directionsUrl"):
                cand = str(links.get(key) or "").strip()
                if _is_valid_google_maps_link(cand):
                    maps_uri = cand
                    break

        candidate_entry = {
            "hours_text": hours_text,
            "hours_status": hours_status,
            "maps_uri": maps_uri,
            "source": valid_source,
        }
        if merchant_pid:
            return candidate_entry
        matched_candidates.append(candidate_entry)

    return matched_candidates[0] if len(matched_candidates) == 1 else fallback_result


def _parse_strict_duration_minutes(duration_str: Any) -> int | None:
    """Parse exact Google Routes duration string (e.g. '360s') into minutes >= 1, or None."""
    if not isinstance(duration_str, str) or not duration_str.endswith("s"):
        return None
    try:
        seconds = float(duration_str[:-1])
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return max(1, int(math.floor(seconds / 60.0 + 0.5)))


def _parse_route_result(
    body: dict[str, Any] | None,
    fallback_dist_m: int,
    mode_api: str,
    want_polyline: bool,
    route_label: str = "",
) -> dict[str, Any]:
    """Parse published Maps MCP compute_routes; require complete metrics, bounds, and attribution."""
    if isinstance(body, dict):
        routes = body.get("routes")
        if isinstance(routes, list) and routes and isinstance(routes[0], dict):
            route = routes[0]
            valid_source = _extract_valid_attribution(route.get("attribution"), "route")
            raw_dist = route.get("distanceMeters")
            dur_min = _parse_strict_duration_minutes(route.get("duration"))
            if (
                valid_source is not None
                and dur_min is not None
                and isinstance(raw_dist, (int, float))
                and not isinstance(raw_dist, bool)
                and math.isfinite(float(raw_dist))
                and float(raw_dist) >= 0
            ):
                dist_m = int(math.floor(float(raw_dist) + 0.5))
                if _is_within_route_bounds(dist_m, dur_min):
                    poly = ""
                    if want_polyline:
                        raw_poly = route.get("encodedPolyline")
                        if _is_valid_polyline(raw_poly):
                            poly = raw_poly
                    raw_title = valid_source["title"]
                    if route_label and (
                        raw_title.startswith("(")
                        or raw_title.lower() == "google maps directions"
                    ):
                        valid_source = {
                            **valid_source,
                            "title": _safe_ui_text(route_label, 120),
                        }
                    return {
                        "distance_meters": dist_m,
                        "duration_minutes": dur_min,
                        "distance_status": "live",
                        "encoded_polyline": poly,
                        "source": valid_source,
                        "within_bounds": True,
                    }

    approx_dur = _approx_duration_minutes(fallback_dist_m, mode_api)
    return {
        "distance_meters": fallback_dist_m,
        "duration_minutes": approx_dur,
        "distance_status": "approximate",
        "encoded_polyline": "",
        "source": None,
        "within_bounds": _is_within_route_bounds(fallback_dist_m, approx_dur),
    }


def _parse_weather_result(
    body: dict[str, Any] | None,
    day_label: str,
    all_indoor: bool,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Parse published Maps MCP lookup_weather; require CELSIUS, bounded temp/precip, and attribution."""
    if not isinstance(body, dict):
        return None, None
    weather = body.get("weather")
    if not isinstance(weather, dict):
        return None, None
    valid_source = _extract_valid_attribution(weather.get("attribution"), "weather")
    if valid_source is None:
        return None, None

    cond = weather.get("weatherCondition")
    desc_obj = cond.get("description") if isinstance(cond, dict) else None
    summary = _safe_ui_text(
        str(desc_obj.get("text") or "") if isinstance(desc_obj, dict) else "", 80
    )
    if isinstance(weather.get("temperature"), dict):
        temp_obj, is_daily_high = weather["temperature"], False
    elif isinstance(weather.get("maxTemperature"), dict):
        temp_obj, is_daily_high = weather["maxTemperature"], True
    else:
        return None, None
    if temp_obj.get("unit") != "CELSIUS":
        return None, None
    raw_temp = temp_obj.get("degrees")
    if isinstance(raw_temp, bool) or not isinstance(raw_temp, (int, float)):
        return None, None
    ftemp = float(raw_temp)
    if not math.isfinite(ftemp) or not (-40.0 <= ftemp <= 60.0):
        return None, None

    precip_obj = weather.get("precipitation")
    prob_obj = precip_obj.get("probability") if isinstance(precip_obj, dict) else None
    if not isinstance(prob_obj, dict) or "percent" not in prob_obj:
        return None, None
    raw_rain = prob_obj.get("percent")
    if isinstance(raw_rain, bool) or not isinstance(raw_rain, (int, float)):
        return None, None
    frain = float(raw_rain)
    if not math.isfinite(frain) or not (0.0 <= frain <= 100.0) or not summary:
        return None, None

    raw_ptype = str(prob_obj.get("type") or "").strip().upper()
    precip_type = _PRECIP_TYPE_MAP.get(raw_ptype, "precipitation")
    temp_c = int(math.floor(ftemp + 0.5))
    rain_pct = int(math.floor(frain + 0.5))
    if rain_pct >= 50:
        if precip_type == "rain":
            indoor_hint = (
                "All stops on this route are indoors if showers arrive."
                if all_indoor
                else "Bring an umbrella, as showers are likely."
            )
        elif precip_type in ("snow", "sleet", "hail"):
            indoor_hint = (
                "All stops on this route are indoors if wintry weather arrives."
                if all_indoor
                else "Wrap up warmly, as wintry weather is likely."
            )
        else:
            indoor_hint = (
                "All stops on this route are indoors if wet weather arrives."
                if all_indoor
                else "Bring a waterproof layer, as wet weather is likely."
            )
    else:
        indoor_hint = (
            "Conditions look comfortable for walking between stops."
            if rain_pct <= 30
            else "Pack a light layer for walking between stops."
        )

    return (
        {
            "summary": summary,
            "temp_c": temp_c,
            "rain_chance_pct": rain_pct,
            "precip_type": precip_type,
            "is_daily_high": is_daily_high,
            "date_label": _safe_ui_text(
                "Today" if day_label == "today" else day_label, 40
            ),
            "indoor_hint": _safe_ui_text(indoor_hint, 120),
        },
        valid_source,
    )
