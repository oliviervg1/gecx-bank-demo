from datetime import date
from typing import Any


def _extract_uk_postcodes(text: str) -> set[str]:
    """Find normalised UK postcodes ('m1 1by') in text without regex."""
    tokens = _norm_tokens(text)
    found: set[str] = set()
    for idx in range(len(tokens) - 1):
        outward = tokens[idx]
        inward = tokens[idx + 1]
        if (
            2 <= len(outward) <= 4
            and outward[0].isalpha()
            and any(ch.isdigit() for ch in outward)
            and len(inward) == 3
            and inward[0].isdigit()
            and inward[1].isalpha()
            and inward[2].isalpha()
        ):
            found.add(f"{outward} {inward}")
    return found


def _is_corroborated_uk_place(
    title: str, scoped_summary: str, nearest_dist_m: float
) -> bool:
    """Reject non-UK locations inside the lat/lng rectangle and require positive UK corroboration."""
    if nearest_dist_m <= _OUT_OF_AREA_METERS:
        return True
    combined = f"{title} {scoped_summary}"
    low_combined = combined.lower()
    has_northern_ireland = "northern ireland" in low_combined
    # Strip 'northern ireland' before checking 'ireland' so Belfast, Northern Ireland is not falsely rejected.
    scrubbed_for_non_uk = low_combined.replace("northern ireland", " ")
    if set(_norm_tokens(scrubbed_for_non_uk)) & _NON_UK_GEO_TOKENS:
        return False
    if has_northern_ireland or "united kingdom" in low_combined or "great britain" in low_combined:
        return True
    if set(_norm_tokens(combined)) & _UK_GEO_CORROBORATORS:
        return True
    return bool(_extract_uk_postcodes(combined))


def _street_number_tokens(address: str) -> set[str]:
    """Extract leading building/house number tokens from the first segment of an address."""
    first_part = address.split(",", 1)[0]
    tokens = _norm_tokens(first_part)
    numbers: set[str] = set()
    for tok in tokens[:2]:
        if tok and tok[0].isdigit():
            numbers.add(tok)
    return numbers


def _has_conflicting_street_number(
    combined_tokens: list[str], street_tokens: list[str], expected_numbers: set[str]
) -> bool:
    """Return True when a different street number immediately precedes a matched street token."""
    if not expected_numbers or not street_tokens:
        return False
    street_set = set(street_tokens)
    for idx, tok in enumerate(combined_tokens):
        if tok in street_set and idx > 0:
            prev = combined_tokens[idx - 1]
            if prev and prev[0].isdigit() and prev not in expected_numbers:
                return True
    return False


def _significant_venue_tokens(name: str) -> list[str]:
    """Extract distinguishing lowercase words from a venue name."""
    tokens = _norm_tokens(name)
    filtered = [tok for tok in tokens if len(tok) >= 2 and tok not in _GENERIC_VENUE_TOKENS]
    return filtered if filtered else [tok for tok in tokens if len(tok) >= 2]


def _street_core_tokens(address: str, city_name: str) -> list[str]:
    """Extract distinguishing street tokens from the first segment of a venue address."""
    first_part = address.split(",", 1)[0]
    city_tokens = set(_norm_tokens(city_name))
    tokens = [
        tok
        for tok in _norm_tokens(first_part)
        if len(tok) >= 3
        and not tok.isdigit()
        and tok not in _GENERIC_STREET_TOKENS
        and tok not in city_tokens
    ]
    return tokens


def _citation_indices_in_text(segment: str) -> set[int]:
    """Extract all numeric [N] citation indices appearing inside segment."""
    indices: set[int] = set()
    pos = 0
    while True:
        start = segment.find("[", pos)
        if start == -1:
            break
        end = segment.find("]", start + 1)
        if end == -1:
            break
        inner = segment[start + 1 : end]
        if inner.isdigit() and 1 <= len(inner) <= 2:
            indices.add(int(inner))
        pos = end + 1
    return indices


def _single_citation_segments(summary: str, citation_idx: int) -> list[str]:
    """Return summary sentences citing ONLY [citation_idx] (rejecting mixed multi-venue citations)."""
    if not summary or f"[{citation_idx}]" not in summary:
        return []
    matched: list[str] = []
    for line in summary.splitlines():
        for sentence in line.split(". "):
            cited = _citation_indices_in_text(sentence)
            if cited == {citation_idx}:
                matched.append(sentence)
    return matched


def _strip_citation_brackets(text: str) -> str:
    """Remove [N] citation tags from a clause without regex."""
    out: list[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        if text[idx] == "[":
            end = text.find("]", idx + 1)
            if end != -1 and text[idx + 1 : end].isdigit():
                idx = end + 1
                continue
        out.append(text[idx])
        idx += 1
    return " ".join("".join(out).split())


def _parse_single_clock(token: str) -> str | None:
    """Parse strict 24h ('09:00') or 12h ('9am', '5:30 pm') clock time; reject invalid clocks."""
    raw = " ".join(token.strip().lower().split())
    if not raw:
        return None
    ampm = ""
    if raw.endswith("am") or raw.endswith("pm"):
        ampm = raw[-2:]
        raw = raw[:-2].strip()
    if not raw:
        return None
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or len(parts[1]) != 2:
            return None
        hour = int(parts[0])
        minute = int(parts[1])
    elif ampm and raw.isdigit():
        hour = int(raw)
        minute = 0
    else:
        return None
    if not (0 <= minute <= 59):
        return None
    if ampm:
        if not (1 <= hour <= 12):
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    elif not (0 <= hour <= 23):
        return None
    return f"{hour:02d}:{minute:02d}"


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


def _clock_meridiem(token: str) -> str:
    """Return explicit trailing 'am' or 'pm' meridiem, or empty string if absent."""
    low = " ".join(token.strip().lower().split())
    if low.endswith("am") or low.endswith("pm"):
        return low[-2:]
    return ""


def _clock_to_minutes(hhmm: str) -> int:
    """Convert normalized 'HH:MM' string into minutes since midnight."""
    h_s, m_s = hhmm.split(":", 1)
    return int(h_s) * 60 + int(m_s)


def _parse_single_hours_interval(raw_interval: str) -> str | None:
    """Parse one strict 'HH:MM-HH:MM' / '10AM-5:30PM' / '1:30-6PM' range with zero noise."""
    normalized = raw_interval.strip().replace("\u2013", "-").replace(" to ", "-")
    parts = [p.strip() for p in normalized.split("-")]
    if len(parts) != 2:
        return None

    left_mer = _clock_meridiem(parts[0])
    right_mer = _clock_meridiem(parts[1])
    # Reject mixed half-marked ranges where only the left endpoint has AM/PM (e.g. '9AM-5:30').
    if left_mer and not right_mer:
        return None

    end_norm = _parse_single_clock(parts[1])
    if end_norm is None:
        return None

    if not left_mer and right_mer:
        # Resolve unmarked left endpoint strictly in the right endpoint's meridiem first.
        start_norm = _parse_single_clock(f"{parts[0]}{right_mer}")
        if start_norm is None:
            return None
        if _clock_to_minutes(start_norm) >= _clock_to_minutes(end_norm):
            return None
    else:
        start_norm = _parse_single_clock(parts[0])
        if start_norm is None or start_norm == end_norm:
            return None

    return f"{start_norm}-{end_norm}"


def _parse_strict_hours_value(raw_val: str) -> tuple[str, str] | None:
    """Parse exact 'closed', one strict hours range, or two chronological split service ranges."""
    cleaned = _strip_citation_brackets(raw_val).strip(" .,)")
    if not cleaned:
        return None
    if cleaned.lower() == "closed":
        return "Closed", "closed"

    segments = [seg.strip() for seg in cleaned.split(",")]
    if len(segments) == 1:
        parsed = _parse_single_hours_interval(segments[0])
        return (parsed, "verified") if parsed is not None else None
    if len(segments) == 2:
        first = _parse_single_hours_interval(segments[0])
        second = _parse_single_hours_interval(segments[1])
        if first is None or second is None:
            return None
        s1, e1 = first.split("-", 1)
        s2, e2 = second.split("-", 1)
        if not (
            _clock_to_minutes(s1)
            < _clock_to_minutes(e1)
            < _clock_to_minutes(s2)
            < _clock_to_minutes(e2)
        ):
            return None
        return f"{first}, {second}", "verified"
    return None


def _format_12h_time(hhmm: str) -> str | None:
    """Convert 24-hour 'HH:MM' into natural British 12-hour speech ('7am', '5:30pm', '12pm', 'midnight')."""
    text = hhmm.strip()
    if len(text) != 5 or text[2] != ":":
        return None
    h_s, m_s = text[:2], text[3:]
    if not (h_s.isdigit() and m_s.isdigit()):
        return None
    hour = int(h_s)
    minute = int(m_s)
    if not (0 <= minute <= 59):
        return None
    if hour == 24 and minute == 0:
        return "midnight"
    if not (0 <= hour <= 23):
        return None
    if hour == 0 and minute == 0:
        return "midnight"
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
        seg = raw_seg.strip().replace("\u2013", "-")
        bounds = [b.strip() for b in seg.split("-")]
        if len(bounds) != 2:
            return cleaned
        start_spoken = _format_12h_time(bounds[0])
        end_spoken = _format_12h_time(bounds[1])
        if start_spoken is None or end_spoken is None:
            return cleaned
        spoken_parts.append(f"{start_spoken} to {end_spoken}")
    if not spoken_parts:
        return cleaned
    return " and ".join(spoken_parts)


def _expand_day_spec(spec: str) -> tuple[set[int], bool] | None:
    """Expand a strict weekday selector ('Mon-Sat', 'Mon-Wed, Fri-Sat', 'Saturday', 'Weekday')."""
    cleaned = spec.strip()
    if cleaned.startswith("["):
        bracket_end = cleaned.find("]")
        if bracket_end == -1:
            return None
        cleaned = cleaned[bracket_end + 1 :].strip()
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
            cur = _DAY_TOKEN_TO_IDX[bounds[0]]
            end = _DAY_TOKEN_TO_IDX[bounds[1]]
            while True:
                days.add(cur)
                if cur == end:
                    break
                cur = (cur + 1) % 7
            continue
        if part in _DAY_TOKEN_TO_IDX:
            days.add(_DAY_TOKEN_TO_IDX[part])
            continue
        return None
    return (days, is_generic_weekday) if days else None


def _is_contact_text(text: str) -> bool:
    """Return True if text contains URL or email markers that must never be parsed as hours."""
    low = text.lower()
    return "@" in low or "http://" in low or "https://" in low


def _split_exception_blocks(text: str) -> tuple[str, list[str]]:
    """Split text on '[Exception]' (case-insensitive) into (before_text, exception_blocks)."""
    marker = "[exception]"
    low = text.lower()
    idx = low.find(marker)
    if idx == -1:
        return text.strip(), []
    before = text[:idx].strip()
    blocks: list[str] = []
    pos = idx + len(marker)
    while True:
        nxt = low.find(marker, pos)
        if nxt == -1:
            tail = text[pos:].strip()
            if tail:
                blocks.append(tail)
            break
        part = text[pos:nxt].strip()
        if part:
            blocks.append(part)
        pos = nxt + len(marker)
    return before, blocks


def _split_primary_and_exceptions(chunk: str) -> tuple[str, list[str]]:
    """Separate primary venue regular hours from [Exception] blocks, skipping sub-departments."""
    normalized = chunk.replace("/[", " / [").replace("/ [", " / [")
    sections = normalized.split(" / [")
    primary_regular, exc_blocks = _split_exception_blocks(sections[0])
    for sec in sections[1:]:
        if sec.lower().startswith("exception]"):
            first_exc, extra_excs = _split_exception_blocks(sec[len("exception]") :])
            if first_exc:
                exc_blocks.append(first_exc)
            exc_blocks.extend(extra_excs)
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
            date_part, val_part = clause.split(":", 1)
            date_part = date_part.strip()
            matched_date = False
            if " to " in date_part:
                bounds = date_part.split(" to ", 1)
                start_d = _parse_iso_date_strict(bounds[0])
                end_d = _parse_iso_date_strict(bounds[1])
                if start_d is not None and end_d is not None:
                    if start_d <= target_date <= end_d:
                        matched_date = True
                elif target_iso in date_part:
                    return "uncertain", None
            else:
                single_d = _parse_iso_date_strict(date_part)
                if single_d is not None:
                    if single_d == target_date:
                        matched_date = True
                elif target_iso in date_part:
                    return "uncertain", None
            if matched_date:
                parsed = _parse_strict_hours_value(val_part)
                if parsed is None:
                    return "uncertain", None
                matched_values.add(parsed)
    if not matched_values:
        return "absent", None
    if len(matched_values) > 1:
        return "uncertain", None
    return "matched", next(iter(matched_values))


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
    if not clause or _is_contact_text(clause):
        return None
    day_spec_text = ""
    val_text = ""
    colon_idx = clause.find(":")
    if colon_idx > 0 and not clause[colon_idx - 1].isdigit():
        left = clause[:colon_idx]
        right = clause[colon_idx + 1 :]
        if left.strip().lower() == "hours":
            parts_sp = right.strip().split(None, 1)
            if len(parts_sp) == 2:
                day_spec_text, val_text = parts_sp[0], parts_sp[1]
        else:
            day_spec_text, val_text = left, right
    else:
        parts_sp = clause.split(None, 1)
        if len(parts_sp) == 2:
            day_spec_text, val_text = parts_sp[0], parts_sp[1]

    if not day_spec_text or not val_text:
        return None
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
            if not chunk or _is_contact_text(chunk):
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
            if candidate is None:
                continue
            priority, parsed = candidate
            matches_by_priority.setdefault(priority, set()).add(parsed)

    if matches_by_priority:
        best_values = matches_by_priority[min(matches_by_priority)]
        if len(best_values) == 1:
            return next(iter(best_values))
    return fallback_clean, fallback_status


def _verify_place_match(
    merchant: dict[str, Any],
    body: dict[str, Any] | None,
    target_date: date,
    day_key: str,
) -> dict[str, Any]:
    """Verify PlaceView strictly: pinned place_id if set, else <=250m + name + street/postcode."""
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
    sig_tokens = _significant_venue_tokens(str(merchant["name"]))
    city_name = str(_REWARDS_CITIES[str(merchant["city"])]["display_name"])
    street_tokens = _street_core_tokens(str(merchant["address"]), city_name)
    street_numbers = _street_number_tokens(str(merchant["address"]))
    expected_postcode = " ".join(_norm_tokens(str(merchant["postcode"])))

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

        # When catalogue pins place_id, require exact match (never accept a conflicting branch ID).
        if merchant_pid:
            if str(place.get("id") or "").strip() != merchant_pid:
                continue
        else:
            dist = _haversine_meters(
                float(merchant["lat"]), float(merchant["lng"]), lat, lng
            )
            if dist > _PLACE_MATCH_MAX_METERS:
                continue
            attr_raw = place.get("attribution")
            attr_title = (
                str(attr_raw.get("title") or "") if isinstance(attr_raw, dict) else ""
            )
            scoped_text = " ".join(_single_citation_segments(summary, idx))
            combined = f"{attr_title} {scoped_text}"
            combined_tokens = _norm_tokens(combined)
            haystack = set(combined_tokens)
            if sig_tokens and not all(tok in haystack for tok in sig_tokens):
                continue
            found_postcodes = _extract_uk_postcodes(combined)
            if found_postcodes and expected_postcode not in found_postcodes:
                continue
            if _has_conflicting_street_number(combined_tokens, street_tokens, street_numbers):
                continue
            has_postcode = expected_postcode in found_postcodes
            has_street = bool(street_tokens) and any(
                st in haystack for st in street_tokens
            )
            if not (has_postcode or has_street):
                continue

        # Require valid Google Maps attribution before surfacing live hours or links.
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

    # For unpinned matches, require a single unambiguous branch; multiple indistinguishable branches fall back.
    if len(matched_candidates) == 1:
        return matched_candidates[0]
    return fallback_result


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
                        if isinstance(raw_poly, str):
                            simplified = _simplify_encoded_polyline(
                                raw_poly,
                                max_chars=_MAX_POLYLINE_TARGET_CHARS,
                                max_raw_chars=_MAX_RAW_POLYLINE_CHARS,
                            )
                            if simplified and _is_valid_polyline(simplified):
                                poly = simplified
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
        temp_obj = weather["temperature"]
        is_daily_high = False
    elif isinstance(weather.get("maxTemperature"), dict):
        temp_obj = weather["maxTemperature"]
        is_daily_high = True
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
    if not math.isfinite(frain) or not (0.0 <= frain <= 100.0):
        return None, None
    if not summary:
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
