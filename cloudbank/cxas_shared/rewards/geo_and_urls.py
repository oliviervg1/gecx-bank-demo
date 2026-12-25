import math
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

_COORD_3DP_QUANT = Decimal("0.001")


def _quantize_coord_3dp_decimal(coord: float) -> Decimal:
    """Quantize a finite WGS-84 coordinate to exact 3dp (~110 m) using Decimal ROUND_HALF_UP."""
    quantized = Decimal(str(float(coord))).quantize(
        _COORD_3DP_QUANT, rounding=ROUND_HALF_UP
    )
    return Decimal("0.000") if quantized == 0 else quantized


def _quantize_coord_3dp(coord: float) -> float:
    """Return exact half-up 3dp quantized float coordinate (never -0.0)."""
    val = float(_quantize_coord_3dp_decimal(coord))
    return 0.0 if val == 0.0 else val


def _format_coord_3dp(coord: float) -> str:
    """Format exact half-up 3dp quantized coordinate string (e.g. '53.481', '-2.004', '0.000')."""
    return str(_quantize_coord_3dp_decimal(coord))


def _strip_control_chars(raw_text: str, disallowed: str, max_len: int) -> str:
    """Strip control chars and disallowed delimiters, collapse whitespace, and cap length."""
    filtered = "".join(
        ch for ch in (raw_text or "") if ch >= " " and ch != "\x7f" and ch not in disallowed
    )
    return " ".join(filtered.split())[:max_len]


def _clean_text_input(raw_text: str) -> str:
    """Strip control characters and angle/square brackets and cap free-text length."""
    return _strip_control_chars(raw_text, "<>[]", _MAX_INPUT_CHARS)


def _safe_ui_text(raw_text: str, max_len: int) -> str:
    """Format a safe bounded UI string with no control chars or angle brackets."""
    return _strip_control_chars(raw_text, "<>", max_len)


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


# Aligned with shared/ui_view_state.schema.json (safeGoogleMapsHttpsUri / safeMapsAttributionHttpsUri).
_MAPS_LINK_RE = re.compile(
    r"^https://(?:maps\.google\.com(?:/|\?|$)|www\.google\.com/maps(?:/|\?|$)|maps\.app\.goo\.gl/[^\s#/?])"
)
_MAPS_ATTRIBUTION_RE = re.compile(
    r"^https://(?:maps\.google\.com(?:/|\?|$)|www\.google\.com/maps(?:/|\?|$)|maps\.app\.goo\.gl/[^\s#/?]|www\.google\.com/search\?[^\s#])"
)
_UNSAFE_URL_CHARS_RE = re.compile(r"(?:\.\.|%2[eE]|%5[cC]|\\|[<>\s\x00-\x1f\x7f])")


def _matches_maps_url(raw_url: str, pattern: re.Pattern[str]) -> bool:
    """Validate bounded strict lowercase HTTPS Maps/attribution URL against schema regex."""
    if not isinstance(raw_url, str) or not (24 <= len(raw_url) <= 512):
        return False
    if _UNSAFE_URL_CHARS_RE.search(raw_url) or not pattern.match(raw_url):
        return False
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.username is None and parsed.password is None


def _is_valid_maps_attribution_url(raw_url: str) -> bool:
    """Allow exact Google Maps and Google Search attribution HTTPS URLs matching ui_view_state schema."""
    return _matches_maps_url(raw_url, _MAPS_ATTRIBUTION_RE)


def _is_valid_google_maps_link(raw_url: str) -> bool:
    """Allow exact Google Maps deep links (never Google Search URLs) for venue buttons."""
    return _matches_maps_url(raw_url, _MAPS_LINK_RE)


def _is_valid_polyline(raw_poly: Any) -> bool:
    """Validate Google encoded polyline charset, length 2..1800, and >=2 complete WGS-84 varint pairs."""
    if not isinstance(raw_poly, str) or not (2 <= len(raw_poly) <= _MAX_POLYLINE_CHARS):
        return False
    if not all(0x3F <= ord(ch) <= 0x7E for ch in raw_poly):
        return False
    n = len(raw_poly)
    idx = 0
    lat_e5 = 0
    lng_e5 = 0
    points = 0
    while idx < n:
        deltas: list[int] = []
        for _ in range(2):
            result = 0
            shift = 0
            while True:
                if idx >= n or shift >= 35:
                    return False
                chunk = ord(raw_poly[idx]) - 63
                idx += 1
                result |= (chunk & 0x1F) << shift
                shift += 5
                if chunk < 0x20:
                    break
            deltas.append(~(result >> 1) if (result & 1) else (result >> 1))
        lat_e5 += deltas[0]
        lng_e5 += deltas[1]
        if abs(lat_e5) > 9_000_000 or abs(lng_e5) > 18_000_000:
            return False
        points += 1
    return points >= 2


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
    uri = str(attribution.get("url") or attribution.get("uri") or "").strip()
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
