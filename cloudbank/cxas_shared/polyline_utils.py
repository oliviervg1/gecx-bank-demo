# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Canonical pure-Python Google Encoded Polyline codec and iterative RDP simplifier.

Synced verbatim via ``cloudbank/scripts/sync_shared.py`` into both
``assist_rewards/python_function/python_code.py`` and
``cloudbank/proxy/src/proxy/maps_static_url.py``.
"""

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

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
