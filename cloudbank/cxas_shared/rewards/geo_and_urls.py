import math
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


def _clean_text_input(raw_text: str) -> str:
    """Strip control characters and angle/square brackets and cap free-text length."""
    filtered = "".join(
        ch
        for ch in (raw_text or "")
        if ch >= " " and ch != "\x7f" and ch not in "<>[]"
    )
    return " ".join(filtered.split())[:_MAX_INPUT_CHARS]


def _safe_ui_text(raw_text: str, max_len: int) -> str:
    """Format a safe bounded UI string with no control chars or angle brackets."""
    filtered = "".join(
        ch for ch in (raw_text or "") if ch >= " " and ch != "\x7f" and ch not in "<>"
    )
    return " ".join(filtered.split())[:max_len]


def _norm_tokens(text: str) -> list[str]:
    """Return lowercase alphanumeric tokens from text."""
    cleaned = "".join(ch if ch.isalnum() or ch == " " else " " for ch in text.lower())
    return cleaned.split()


def _as_finite_coord(val: Any, low: float, high: float) -> float | None:
    """Return finite float inside [low, high] (rejecting bool), or None."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    if math.isfinite(fval) and low <= fval <= high:
        return fval
    return None


def _haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres between two WGS-84 coordinates."""
    radius = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2.0) * math.sin(dphi / 2.0)
        + math.cos(phi1)
        * math.cos(phi2)
        * math.sin(dlambda / 2.0)
        * math.sin(dlambda / 2.0)
    )
    return radius * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _approx_distance_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Return integer haversine metres (minimum 50 m)."""
    return max(50, int(math.floor(_haversine_meters(lat1, lng1, lat2, lng2) + 0.5)))


def _approx_duration_minutes(dist_meters: int, mode_api: str) -> int:
    """Estimate travel duration from straight-line distance when live routing is unavailable."""
    if mode_api == "DRIVE":
        return max(2, int(math.floor(dist_meters / 350.0 + 1.5)))
    return max(1, int(math.floor(dist_meters / 75.0 + 0.5)))


def _is_within_route_bounds(dist_meters: int, duration_minutes: int) -> bool:
    """Return True when distance and duration fit ui_view_state.schema.json bounds."""
    return (
        0 <= dist_meters <= _MAX_ROUTE_DISTANCE_METERS
        and 0 <= duration_minutes <= _MAX_ROUTE_DURATION_MINUTES
    )


def _parse_strict_https_url(raw_url: str) -> tuple[str, str, str] | None:
    """Validate strict lowercase HTTPS URL aligned character-for-character with ui_view_state.schema.json."""
    if not isinstance(raw_url, str) or not (24 <= len(raw_url) <= 512):
        return None
    if not raw_url.startswith("https://"):
        return None
    if any(
        ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() or ch in "<>\\"
        for ch in raw_url
    ):
        return None
    low_raw = raw_url.lower()
    if ".." in raw_url or "%2e" in low_raw:
        return None
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
        return None
    # Exact lowercase netloc rejects mixed-case hosts, explicit :443 ports, userinfo, and trailing dots.
    netloc = parsed.netloc
    if netloc not in ("maps.google.com", "www.google.com", "maps.app.goo.gl"):
        return None
    # Match schema boundary: reject fragment immediately after host or /maps without '/' or '?'.
    if parsed.fragment and not parsed.query:
        if netloc == "maps.google.com" and not parsed.path:
            return None
        if netloc == "www.google.com" and parsed.path == "/maps":
            return None
    for candidate_path in (parsed.path, unquote(parsed.path)):
        if "\\" in candidate_path or any(seg == ".." for seg in candidate_path.split("/")):
            return None
    return netloc, parsed.path, parsed.query


def _is_valid_maps_attribution_url(raw_url: str) -> bool:
    """Allow exact Google Maps and Google Search attribution HTTPS URLs matching ui_view_state schema."""
    parts = _parse_strict_https_url(raw_url)
    if parts is None:
        return False
    host, path, query = parts
    if host == "maps.google.com":
        return path == "" or path.startswith("/")
    if host == "maps.app.goo.gl":
        return path.startswith("/") and len(path) > 1
    if host == "www.google.com":
        if path == "/maps" or path.startswith("/maps/"):
            return True
        if path == "/search" and bool(query):
            return True
    return False


def _is_valid_google_maps_link(raw_url: str) -> bool:
    """Allow exact Google Maps deep links (never Google Search URLs) for venue buttons."""
    parts = _parse_strict_https_url(raw_url)
    if parts is None:
        return False
    host, path, _ = parts
    if host == "maps.google.com":
        return path == "" or path.startswith("/")
    if host == "maps.app.goo.gl":
        return path.startswith("/") and len(path) > 1
    if host == "www.google.com":
        return path == "/maps" or path.startswith("/maps/")
    return False


def _is_valid_polyline(raw_poly: Any) -> bool:
    """Validate Google encoded polyline charset (ASCII 0x3F..0x7E) and schema length 2..1800."""
    return _is_valid_polyline_chars(raw_poly, _MAX_POLYLINE_CHARS)


def _coerce_grant_id(raw_val: Any) -> int | None:
    """Coerce an exact integer or integral Protobuf Struct float in 1..1_000_000."""
    if isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, int):
        return raw_val if 1 <= raw_val <= 1_000_000 else None
    if isinstance(raw_val, float) and math.isfinite(raw_val) and raw_val.is_integer():
        val = int(raw_val)
        return val if 1 <= val <= 1_000_000 else None
    return None


def _extract_valid_attribution(attribution: Any, kind: str) -> dict[str, str] | None:
    """Return validated {title, uri, kind} dict or None when attribution is absent/invalid."""
    if not isinstance(attribution, dict):
        return None
    title = _safe_ui_text(str(attribution.get("title") or ""), 120)
    uri = str(attribution.get("url") or "").strip()
    if not title or not _is_valid_maps_attribution_url(uri):
        return None
    return {"title": title, "uri": uri, "kind": kind}


def _add_source(
    sources: list[dict[str, str]],
    seen_uris: set[str],
    entry: dict[str, str] | None,
) -> None:
    """Append a validated Maps attribution source deduplicated by URI up to _MAX_MAPS_SOURCES."""
    if entry is None:
        return
    uri = entry["uri"]
    if uri not in seen_uris and len(sources) < _MAX_MAPS_SOURCES:
        seen_uris.add(uri)
        sources.append(entry)


def _resolve_wall_clock_date() -> date:
    """Resolve current London wall-clock date from platform current_date (never demo_date)."""
    raw = str(context.state.get(_PLATFORM_CURRENT_DATE_KEY) or "").strip()
    parsed = _parse_iso_date_strict(raw, min_year=2000, max_year=2100)
    if parsed is not None:
        return parsed
    try:
        return datetime.now(ZoneInfo("Europe/London")).date()
    except Exception:
        return date.today()


def _resolve_target_day(day_preference: str) -> tuple[str, date, str]:
    """Return (day_key, calendar_date, spoken_day_label); defaults to today unless weekend/Saturday/Sunday is requested."""
    today = _resolve_wall_clock_date()
    wd = today.weekday()  # Monday=0 .. Saturday=5, Sunday=6

    if day_preference == "saturday":
        return "saturday", today + timedelta(days=(5 - wd) % 7), "Saturday"
    if day_preference == "sunday":
        return "sunday", today + timedelta(days=(6 - wd) % 7), "Sunday"
    if day_preference == "weekend":
        if wd == 6:
            return "sunday", today, "Sunday"
        return "saturday", today + timedelta(days=(5 - wd) % 7), "Saturday"

    if wd == 5:
        return "saturday", today, "Saturday"
    if wd == 6:
        return "sunday", today, "Sunday"
    return "weekday", today, "today"
