"""Stateless Google Maps Static API URL builder backed by server-owned merchant coordinates.

ToS & security invariants:
- Never fetches, proxies, or caches Google Maps image bytes; returns a direct
  `https://maps.googleapis.com/maps/api/staticmap?...` URL (or `None` when
  `PROXY_MAPS_STATIC_API_KEY` is unset) so the browser loads the image directly
  from Google with the official watermark intact.
- Resolves merchant coordinates strictly from server-owned
  `cloudbank/shared/rewards_merchants.json` (CI validates the full Draft-7
  schema; startup verifies unique IDs, city references, and finite coordinates).
- Rounds optional user `origin` to 3 decimal places (~110 m) and includes it
  ONLY when `showOriginPin` is explicitly `True`.
- Enforces an 8,192-character application cap (including `&signature=...` when
  HMAC-SHA1 URL signing is enabled): when itinerary polylines exceed the cap,
  progressively compacts them across bounded-error Ramer-Douglas-Peucker
  tolerances (up to 22 E5, ~24 m) so all routes keep their street bends, and
  falls back to markers-only (never fabricating straight chords) if any
  polyline cannot decode or polylines still exceed the cap at the maximum tolerance.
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
from pathlib import Path
from typing import Any, Literal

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

from proxy.polyline_utils import (
    _MAX_WIRE_POLYLINE_CHARS,
    _RDP_TOLERANCES_E5,
    _decode_polyline_e5,
    _encode_polyline_e5,
    _format_coord_3dp,
    _rdp_simplify_e5,
)

_CLOUDBANK_DIR = Path(__file__).resolve().parents[3]
_SHARED_DIR = _CLOUDBANK_DIR / "shared"
_MERCHANTS_PATH = _SHARED_DIR / "rewards_merchants.json"

MAX_STATIC_MAP_REQUEST_BYTES = 16 * 1024
MAX_STATIC_MAP_URL_LEN = 8192

_STATIC_MAP_HOST = "https://maps.googleapis.com"
_STATIC_MAP_PATH = "/maps/api/staticmap"
_STATIC_MAP_PATH_STYLE = "color:0x0A4D35FF|weight:5"
_MERCHANT_ID_RE = re.compile(r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_POLYLINE_RE = re.compile(r"\A[?-~]{2,1800}\Z")
_API_KEY_RE = re.compile(r"\A[A-Za-z0-9_-]{8,256}\Z")
_B64URL_RE = re.compile(r"\A[A-Za-z0-9_-]+={0,2}\Z")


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


def validate_rewards_merchants_catalog(raw: Any) -> dict[str, MerchantCoords]:
    """Lightweight startup structural check on rewards_merchants.json (full Draft-7 schema runs in CI)."""
    if not isinstance(raw, dict):
        raise MapsStaticConfigError("rewards_merchants.json root must be an object")

    cities = raw.get("cities")
    merchants = raw.get("merchants")
    if not isinstance(cities, dict) or not cities:
        raise MapsStaticConfigError("rewards_merchants.json must define a non-empty cities object")
    if not isinstance(merchants, list):
        raise MapsStaticConfigError("rewards_merchants.json must define a merchants list")

    by_id: dict[str, MerchantCoords] = {}
    for item in merchants:
        if not isinstance(item, dict):
            raise MapsStaticConfigError("merchant entry must be an object")
        raw_mid = item.get("id")
        raw_city = item.get("city")
        if not isinstance(raw_mid, str) or not _MERCHANT_ID_RE.fullmatch(raw_mid):
            raise MapsStaticConfigError(f"invalid merchant id {raw_mid!r}")
        if raw_mid in by_id:
            raise MapsStaticConfigError(f"duplicate merchant id {raw_mid!r}")
        if not isinstance(raw_city, str) or raw_city not in cities:
            raise MapsStaticConfigError(
                f"merchant {raw_mid!r} references unknown city {raw_city!r}"
            )
        raw_lat = item.get("lat")
        raw_lng = item.get("lng")
        if (
            isinstance(raw_lat, bool)
            or isinstance(raw_lng, bool)
            or not isinstance(raw_lat, (int, float))
            or not isinstance(raw_lng, (int, float))
        ):
            raise MapsStaticConfigError(f"merchant {raw_mid!r} has non-numeric coords")
        lat = float(raw_lat)
        lng = float(raw_lng)
        if (
            not math.isfinite(lat)
            or not math.isfinite(lng)
            or lat < -90.0
            or lat > 90.0
            or lng < -180.0
            or lng > 180.0
        ):
            raise MapsStaticConfigError(f"merchant {raw_mid!r} has out-of-range coords")
        by_id[raw_mid] = MerchantCoords(id=raw_mid, lat=lat, lng=lng)
    return by_id


@functools.lru_cache(maxsize=1)
def load_rewards_merchants() -> Mapping[str, MerchantCoords]:
    """Load and structurally verify the server-owned rewards merchant allowlist once."""
    try:
        raw = json.loads(_MERCHANTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MapsStaticConfigError("failed to load rewards_merchants.json") from exc
    return validate_rewards_merchants_catalog(raw)


def _read_api_key(env: Mapping[str, str]) -> str | None:
    raw = env.get("PROXY_MAPS_STATIC_API_KEY")
    if raw is None or raw == "":
        return None
    if not _API_KEY_RE.fullmatch(raw):
        raise MapsStaticConfigError("PROXY_MAPS_STATIC_API_KEY is malformed")
    return raw


def _read_signing_secret_pair(env: Mapping[str, str]) -> tuple[str, bytes] | None:
    raw = env.get("PROXY_MAPS_STATIC_SIGNING_SECRET")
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


def read_validated_maps_credentials(
    environ: Mapping[str, str] | None = None,
) -> tuple[str | None, bytes | None]:
    """Read and cross-validate optional Maps Static API key and signing secret."""
    env = os.environ if environ is None else environ
    api_key = _read_api_key(env)
    signing_pair = _read_signing_secret_pair(env)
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


def build_static_map_url(
    req: StaticMapUrlRequest,
    *,
    api_key: str | None,
    signing_secret: bytes | None = None,
) -> str | None:
    """Build a direct Google Static Map URL from server-owned coordinates, or None."""
    catalog = load_rewards_merchants()
    resolved_merchants: list[MerchantCoords] = []
    for mid in req.merchantIds:
        coords = catalog.get(mid)
        if coords is None:
            raise UnknownMerchantError("unknown merchantId")
        resolved_merchants.append(coords)

    if api_key is None:
        return None
    resolved_key = api_key
    resolved_secret = signing_secret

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
        decoded_legs = [
            _decode_polyline_e5(poly, _MAX_WIRE_POLYLINE_CHARS)
            for poly in req.encodedPolylines
        ]
        if all(len(pts) >= 2 for pts in decoded_legs):
            path_params = [
                ("path", f"{_STATIC_MAP_PATH_STYLE}|enc:{poly}")
                for poly in req.encodedPolylines
            ]
            url_with_paths = _assemble_url(
                [*base_params, *path_params, ("key", resolved_key)],
                resolved_secret,
            )
            if len(url_with_paths) <= MAX_STATIC_MAP_URL_LEN:
                return url_with_paths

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
                    [*base_params, *compacted_paths, ("key", resolved_key)],
                    resolved_secret,
                )
                if len(candidate_url) <= MAX_STATIC_MAP_URL_LEN:
                    return candidate_url

    # Markers-only fallback when polylines are absent, un-decodable,
    # or still exceed MAX_STATIC_MAP_URL_LEN at the maximum bounded RDP tolerance.
    return _assemble_url([*base_params, ("key", resolved_key)], resolved_secret)
