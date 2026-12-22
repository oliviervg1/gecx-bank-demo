"""Stateless Google Maps Static API URL builder backed by server-owned merchant coordinates.

ToS & security invariants:
- Never fetches, proxies, or caches Google Maps image bytes; returns a direct
  `https://maps.googleapis.com/maps/api/staticmap?...` URL (or `None` when
  `PROXY_MAPS_STATIC_API_KEY` is unset) so the browser loads the image directly
  from Google with the official watermark intact.
- Resolves merchant coordinates strictly from server-owned
  `cloudbank/shared/rewards_merchants.json` validated against
  `cloudbank/shared/rewards_merchants.schema.json`.
- Rounds optional user `origin` to 3 decimal places (~110 m) and includes it
  ONLY when `showOriginPin` is explicitly `True`.
- Enforces an 8,192-character application cap (including `&signature=...` when
  HMAC-SHA1 URL signing is enabled): when itinerary polylines exceed the cap,
  progressively compacts them across bounded-error Ramer-Douglas-Peucker
  tolerances (up to 22 E5, ~24 m) so all routes keep their street bends, and
  falls back to markers-only (never fabricating straight chords) if over-budget
  polylines cannot decode or still exceed the cap at the maximum tolerance.
- Never logs request payloads, coordinates, API keys, signing secrets, or
  generated URLs.
"""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import hmac
import json
import math
import os
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

from jsonschema.validators import validator_for
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

_CLOUDBANK_DIR = Path(__file__).resolve().parents[3]
_SHARED_DIR = _CLOUDBANK_DIR / "shared"
_MERCHANTS_PATH = _SHARED_DIR / "rewards_merchants.json"
_MERCHANTS_SCHEMA_PATH = _SHARED_DIR / "rewards_merchants.schema.json"

MAX_STATIC_MAP_REQUEST_BYTES = 16 * 1024
MAX_STATIC_MAP_URL_LEN = 8192

_STATIC_MAP_HOST = "https://maps.googleapis.com"
_STATIC_MAP_PATH = "/maps/api/staticmap"
_STATIC_MAP_PATH_STYLE = "color:0x0A4D35FF|weight:5"
_MERCHANT_ID_RE = re.compile(r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_POLYLINE_RE = re.compile(r"\A[?-~]{2,1800}\Z")
_API_KEY_RE = re.compile(r"\A[A-Za-z0-9_-]{8,256}\Z")
_B64URL_RE = re.compile(r"\A[A-Za-z0-9_-]+={0,2}\Z")

# BEGIN SYNCED_POLYLINE_UTILS
_MIN_POLYLINE_CHARS = 2
_MAX_WIRE_POLYLINE_CHARS = 1800
_MAX_RAW_POLYLINE_CHARS = 20000
_MAX_LAT_E5 = 9_000_000
_MAX_LNG_E5 = 18_000_000
_COORD_3DP_QUANT = Decimal("0.001")
# Bounded street-level tolerances in 1e5 degree units (~2.2 m to ~24.5 m max deviation).
_RDP_TOLERANCES_E5 = (
    2.0,
    4.0,
    8.0,
    12.0,
    16.0,
    22.0,
)


def _quantize_coord_3dp_decimal(coord: float) -> Decimal:
    """Quantize a finite WGS-84 degree coordinate to exact 3dp (~110 m) using Decimal ROUND_HALF_UP."""
    quantized = Decimal(str(float(coord))).quantize(
        _COORD_3DP_QUANT, rounding=ROUND_HALF_UP
    )
    if quantized == 0:
        return Decimal("0.000")
    return quantized


def _quantize_coord_3dp(coord: float) -> float:
    """Return exact half-up 3dp quantized float coordinate (never -0.0)."""
    val = float(_quantize_coord_3dp_decimal(coord))
    return 0.0 if val == 0.0 else val


def _format_coord_3dp(coord: float) -> str:
    """Format exact half-up 3dp quantized coordinate string (e.g. '53.481', '-2.004', '0.000')."""
    return str(_quantize_coord_3dp_decimal(coord))


def _is_valid_polyline_chars(
    raw_poly: Any, max_chars: int = _MAX_WIRE_POLYLINE_CHARS
) -> bool:
    """Validate encoded polyline ASCII charset (0x3F..0x7E) and bounded length."""
    if not isinstance(raw_poly, str):
        return False
    length = len(raw_poly)
    if length < _MIN_POLYLINE_CHARS or length > max_chars:
        return False
    return all(0x3F <= ord(ch) <= 0x7E for ch in raw_poly)


def _round_e5(coord: float) -> int:
    """Convert a finite degree coordinate to nearest integer 1e5 units without round()."""
    scaled = coord * 100000.0
    if scaled >= 0.0:
        return int(math.floor(scaled + 0.5))
    return -int(math.floor(-scaled + 0.5))


def _decode_polyline_e5(
    encoded: str, max_chars: int = _MAX_RAW_POLYLINE_CHARS
) -> list[tuple[int, int]]:
    """Decode a Google encoded polyline into exact integer 1e5 (lat, lng) pairs, or []."""
    if not _is_valid_polyline_chars(encoded, max_chars):
        return []
    n = len(encoded)
    idx = 0
    lat_e5 = 0
    lng_e5 = 0
    points: list[tuple[int, int]] = []

    while idx < n:
        deltas: list[int] = []
        for _ in range(2):
            if idx >= n:
                return []
            result = 0
            shift = 0
            while True:
                if idx >= n or shift >= 35:
                    return []
                chunk = ord(encoded[idx]) - 63
                idx += 1
                result |= (chunk & 0x1F) << shift
                shift += 5
                if chunk < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            deltas.append(delta)
        lat_e5 += deltas[0]
        lng_e5 += deltas[1]
        if abs(lat_e5) > _MAX_LAT_E5 or abs(lng_e5) > _MAX_LNG_E5:
            return []
        points.append((lat_e5, lng_e5))

    if len(points) < 2:
        return []
    return points


def _decode_polyline(
    encoded: str, max_chars: int = _MAX_RAW_POLYLINE_CHARS
) -> list[tuple[float, float]]:
    """Decode a Google encoded polyline into (lat, lng) degree pairs, or []."""
    pts_e5 = _decode_polyline_e5(encoded, max_chars)
    if not pts_e5:
        return []
    return [(lat_e5 / 100000.0, lng_e5 / 100000.0) for lat_e5, lng_e5 in pts_e5]


def _encode_signed_varint(delta: int) -> str:
    """Encode one signed integer coordinate delta in Google polyline varint format."""
    val = ~(delta << 1) if delta < 0 else (delta << 1)
    chars: list[str] = []
    while val >= 0x20:
        chars.append(chr((0x20 | (val & 0x1F)) + 63))
        val >>= 5
    chars.append(chr(val + 63))
    return "".join(chars)


def _encode_polyline_e5(points_e5: list[tuple[int, int]]) -> str:
    """Encode exact integer 1e5 (lat, lng) pairs into a Google encoded polyline."""
    if len(points_e5) < 2:
        return ""
    out: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat_e5, lng_e5 in points_e5:
        if abs(lat_e5) > _MAX_LAT_E5 or abs(lng_e5) > _MAX_LNG_E5:
            return ""
        out.append(_encode_signed_varint(lat_e5 - prev_lat))
        out.append(_encode_signed_varint(lng_e5 - prev_lng))
        prev_lat = lat_e5
        prev_lng = lng_e5
    return "".join(out)


def _encode_polyline(points: list[tuple[float, float]]) -> str:
    """Encode finite (lat, lng) degree waypoints into a Google encoded polyline."""
    if len(points) < 2:
        return ""
    pts_e5: list[tuple[int, int]] = []
    for lat, lng in points:
        if (
            not math.isfinite(lat)
            or not math.isfinite(lng)
            or lat < -90.0
            or lat > 90.0
            or lng < -180.0
            or lng > 180.0
        ):
            return ""
        pts_e5.append((_round_e5(lat), _round_e5(lng)))
    return _encode_polyline_e5(pts_e5)


def _point_segment_dist_sq(
    p: tuple[int, int], a: tuple[int, int], b: tuple[int, int]
) -> float:
    """Return squared perpendicular distance from p to segment a-b in 1e5 coordinates."""
    px = float(p[0])
    py = float(p[1])
    ax = float(a[0])
    ay = float(a[1])
    bx = float(b[0])
    by = float(b[1])
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 0.0:
        ex = px - ax
        ey = py - ay
        return ex * ex + ey * ey
    t = ((px - ax) * dx + (py - ay) * dy) / seg_len_sq
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    rx = px - proj_x
    ry = py - proj_y
    return rx * rx + ry * ry


def _rdp_simplify_e5(
    points_e5: list[tuple[int, int]], tolerance_e5: float
) -> list[tuple[int, int]]:
    """Iterative Ramer-Douglas-Peucker simplification preserving first and last vertices."""
    n = len(points_e5)
    if n <= 2:
        return list(points_e5)
    tol_sq = tolerance_e5 * tolerance_e5
    keep = [False] * n
    keep[0] = True
    keep[n - 1] = True
    ranges: list[tuple[int, int]] = [(0, n - 1)]
    cursor = 0
    while cursor < len(ranges):
        start_idx, end_idx = ranges[cursor]
        cursor += 1
        if end_idx - start_idx <= 1:
            continue
        start_pt = points_e5[start_idx]
        end_pt = points_e5[end_idx]
        max_dist_sq = -1.0
        max_idx = -1
        for idx in range(start_idx + 1, end_idx):
            d_sq = _point_segment_dist_sq(points_e5[idx], start_pt, end_pt)
            if d_sq > max_dist_sq:
                max_dist_sq = d_sq
                max_idx = idx
        if max_idx != -1 and max_dist_sq > tol_sq:
            keep[max_idx] = True
            ranges.append((start_idx, max_idx))
            ranges.append((max_idx, end_idx))
    return [points_e5[idx] for idx in range(n) if keep[idx]]


def _simplify_encoded_polyline(
    encoded: str,
    max_chars: int = 500,
    max_raw_chars: int = _MAX_RAW_POLYLINE_CHARS,
) -> str:
    """Validate, decode, and progressively RDP-simplify an encoded polyline within bounded geometric error."""
    if max_chars < _MIN_POLYLINE_CHARS:
        return ""
    pts_e5 = _decode_polyline_e5(encoded, max_raw_chars)
    if len(pts_e5) < 2:
        return ""
    if len(encoded) <= max_chars:
        return encoded
    for tol_e5 in _RDP_TOLERANCES_E5:
        simplified = _rdp_simplify_e5(pts_e5, tol_e5)
        candidate = _encode_polyline_e5(simplified)
        if _MIN_POLYLINE_CHARS <= len(candidate) <= max_chars:
            return candidate
    # Never fabricate a straight chord when a winding route cannot fit within bounded tolerance.
    return ""
# END SYNCED_POLYLINE_UTILS


class MapsStaticConfigError(RuntimeError):
    """Raised when Maps Static API server configuration is malformed."""


class UnknownMerchantError(ValueError):
    """Raised when a request references a merchant ID absent from the server catalog."""


@dataclass(frozen=True, slots=True)
class MerchantCoords:
    id: str
    lat: float
    lng: float


class OriginCoords(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: StrictFloat | StrictInt
    lng: StrictFloat | StrictInt

    @field_validator("lat")
    @classmethod
    def _validate_lat(cls, value: float | int) -> float | int:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("origin lat must be finite and within [-90, 90]")
        if value < -90 or value > 90:
            raise ValueError("origin lat must be finite and within [-90, 90]")
        return value

    @field_validator("lng")
    @classmethod
    def _validate_lng(cls, value: float | int) -> float | int:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("origin lng must be finite and within [-180, 180]")
        if value < -180 or value > 180:
            raise ValueError("origin lng must be finite and within [-180, 180]")
        return value


class StaticMapUrlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchantIds: list[StrictStr] = Field(min_length=1, max_length=6)
    mode: Literal["nearby", "itinerary"]
    encodedPolylines: list[StrictStr] | None = Field(default=None, max_length=6)
    showOriginPin: StrictBool = False
    origin: OriginCoords | None = None

    @field_validator("merchantIds")
    @classmethod
    def _validate_merchant_ids(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        for mid in value:
            if not _MERCHANT_ID_RE.fullmatch(mid):
                raise ValueError("invalid merchantId format")
            if mid in seen:
                raise ValueError("duplicate merchantId")
            seen.add(mid)
        return value

    @field_validator("encodedPolylines")
    @classmethod
    def _validate_polylines(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        for poly in value:
            if not _POLYLINE_RE.fullmatch(poly):
                raise ValueError("invalid encoded polyline")
        return value

    @model_validator(mode="after")
    def _validate_mode_constraints(self) -> StaticMapUrlRequest:
        if self.mode == "nearby" and self.encodedPolylines:
            raise ValueError("encodedPolylines are only permitted in itinerary mode")
        return self


@functools.lru_cache(maxsize=1)
def _merchants_schema_validator() -> Any:
    schema = json.loads(_MERCHANTS_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    return validator_cls(schema)


def validate_rewards_merchants_catalog(raw: Any) -> dict[str, MerchantCoords]:
    """Validate rewards_merchants.json against schema + referential integrity."""
    if not isinstance(raw, dict):
        raise MapsStaticConfigError("rewards_merchants.json root must be an object")

    errors = sorted(
        _merchants_schema_validator().iter_errors(raw), key=lambda e: list(e.path)
    )
    if errors:
        err = errors[0]
        loc = ".".join(str(p) for p in err.path) or "root"
        raise MapsStaticConfigError(
            f"rewards_merchants.json schema violation at {loc}: {err.message}"
        )

    cities = raw.get("cities") or {}
    merchants = raw.get("merchants") or []
    by_id: dict[str, MerchantCoords] = {}
    for item in merchants:
        mid = str(item["id"])
        city_slug = str(item["city"])
        if mid in by_id:
            raise MapsStaticConfigError(f"duplicate merchant id {mid!r}")
        if city_slug not in cities:
            raise MapsStaticConfigError(
                f"merchant {mid!r} references unknown city {city_slug!r}"
            )
        lat = float(item["lat"])
        lng = float(item["lng"])
        if (
            not math.isfinite(lat)
            or not math.isfinite(lng)
            or lat < -90.0
            or lat > 90.0
            or lng < -180.0
            or lng > 180.0
        ):
            raise MapsStaticConfigError(f"merchant {mid!r} has out-of-range coords")
        by_id[mid] = MerchantCoords(id=mid, lat=lat, lng=lng)
    return by_id


@functools.lru_cache(maxsize=1)
def load_rewards_merchants() -> Mapping[str, MerchantCoords]:
    """Load and schema-validate the server-owned rewards merchant allowlist once."""
    try:
        raw = json.loads(_MERCHANTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MapsStaticConfigError("failed to load rewards_merchants.json") from exc
    return validate_rewards_merchants_catalog(raw)


def _read_api_key() -> str | None:
    raw = os.environ.get("PROXY_MAPS_STATIC_API_KEY")
    if raw is None or raw == "":
        return None
    if not _API_KEY_RE.fullmatch(raw):
        raise MapsStaticConfigError("PROXY_MAPS_STATIC_API_KEY is malformed")
    return raw


def _read_signing_secret_pair() -> tuple[str, bytes] | None:
    raw = os.environ.get("PROXY_MAPS_STATIC_SIGNING_SECRET")
    if raw is None or raw == "":
        return None
    if not _B64URL_RE.fullmatch(raw):
        raise MapsStaticConfigError("PROXY_MAPS_STATIC_SIGNING_SECRET is malformed")
    padded = raw + ("=" * ((4 - len(raw) % 4) % 4))
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise MapsStaticConfigError(
            "PROXY_MAPS_STATIC_SIGNING_SECRET is not valid base64url"
        ) from exc
    if len(decoded) < 8:
        raise MapsStaticConfigError("PROXY_MAPS_STATIC_SIGNING_SECRET is too short")
    return raw, decoded


def _read_validated_credentials() -> tuple[str | None, bytes | None]:
    """Read and cross-validate optional Maps Static API key and signing secret."""
    api_key = _read_api_key()
    signing_pair = _read_signing_secret_pair()
    if signing_pair is None:
        return api_key, None
    signing_raw, signing_bytes = signing_pair
    if api_key is None:
        raise MapsStaticConfigError(
            "PROXY_MAPS_STATIC_SIGNING_SECRET requires PROXY_MAPS_STATIC_API_KEY"
        )
    if hmac.compare_digest(
        api_key.rstrip("=").encode("ascii"),
        signing_raw.rstrip("=").encode("ascii"),
    ):
        raise MapsStaticConfigError(
            "PROXY_MAPS_STATIC_API_KEY and PROXY_MAPS_STATIC_SIGNING_SECRET must be distinct"
        )
    return api_key, signing_bytes


def validate_maps_static_env_config() -> None:
    """Fail closed at startup if optional Maps Static env vars are malformed."""
    _read_validated_credentials()


def _assemble_url(
    params: list[tuple[str, str]],
    signing_secret: bytes | None,
) -> str:
    query = urllib.parse.urlencode(params, safe=":,")
    path_and_query = f"{_STATIC_MAP_PATH}?{query}"
    if signing_secret is not None:
        digest = hmac.new(
            signing_secret,
            path_and_query.encode("ascii"),
            hashlib.sha1,
        ).digest()
        sig = base64.urlsafe_b64encode(digest).decode("ascii")
        return f"{_STATIC_MAP_HOST}{path_and_query}&signature={sig}"
    return f"{_STATIC_MAP_HOST}{path_and_query}"


def build_static_map_url(req: StaticMapUrlRequest) -> str | None:
    """Build a direct Google Static Map URL from server-owned coordinates, or None."""
    catalog = load_rewards_merchants()
    resolved_merchants: list[MerchantCoords] = []
    for mid in req.merchantIds:
        coords = catalog.get(mid)
        if coords is None:
            raise UnknownMerchantError("unknown merchantId")
        resolved_merchants.append(coords)

    api_key, signing_secret = _read_validated_credentials()
    if api_key is None:
        return None

    base_params: list[tuple[str, str]] = [
        ("size", "640x320"),
        ("scale", "2"),
        ("maptype", "roadmap"),
        ("format", "png"),
    ]
    if req.showOriginPin and req.origin is not None:
        o_lat_str = _format_coord_3dp(float(req.origin.lat))
        o_lng_str = _format_coord_3dp(float(req.origin.lng))
        base_params.append(("markers", f"color:0x141413|size:mid|{o_lat_str},{o_lng_str}"))

    for idx, merchant in enumerate(resolved_merchants, start=1):
        base_params.append(
            (
                "markers",
                f"color:0x006A4D|label:{idx}|{merchant.lat:.6f},{merchant.lng:.6f}",
            )
        )

    if req.mode == "itinerary" and req.encodedPolylines:
        path_params = [
            ("path", f"{_STATIC_MAP_PATH_STYLE}|enc:{poly}")
            for poly in req.encodedPolylines
        ]
        url_with_paths = _assemble_url(
            [*base_params, *path_params, ("key", api_key)],
            signing_secret,
        )
        if len(url_with_paths) <= MAX_STATIC_MAP_URL_LEN:
            return url_with_paths

        decoded_legs = [
            _decode_polyline_e5(poly, _MAX_WIRE_POLYLINE_CHARS)
            for poly in req.encodedPolylines
        ]
        if all(len(pts) >= 2 for pts in decoded_legs):
            for tol_e5 in _RDP_TOLERANCES_E5:
                compacted: list[str] = []
                for orig_poly, pts_e5 in zip(
                    req.encodedPolylines, decoded_legs, strict=True
                ):
                    cand = _encode_polyline_e5(_rdp_simplify_e5(pts_e5, tol_e5))
                    if cand and len(cand) < len(orig_poly):
                        compacted.append(cand)
                    else:
                        compacted.append(orig_poly)
                compacted_paths = [
                    ("path", f"{_STATIC_MAP_PATH_STYLE}|enc:{poly}")
                    for poly in compacted
                ]
                candidate_url = _assemble_url(
                    [*base_params, *compacted_paths, ("key", api_key)],
                    signing_secret,
                )
                if len(candidate_url) <= MAX_STATIC_MAP_URL_LEN:
                    return candidate_url

    # Markers-only fallback when polylines are absent, un-decodable when over budget,
    # or still exceed MAX_STATIC_MAP_URL_LEN at the maximum bounded RDP tolerance.
    return _assemble_url([*base_params, ("key", api_key)], signing_secret)
