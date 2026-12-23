"""Unit tests for canonical polyline codec, RDP simplification, and Static Map URL compaction."""
from __future__ import annotations

import base64
import hashlib
import hmac
import math
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from proxy import maps_static_url
from proxy.maps_static_url import (
    MAX_STATIC_MAP_URL_LEN,
    OriginCoords,
    StaticMapUrlRequest,
    build_static_map_url,
)
from proxy.polyline_utils import (
    _RDP_TOLERANCES_E5,
    _decode_polyline_e5,
    _encode_polyline_e5,
    _format_coord_3dp,
    _quantize_coord_3dp,
    _rdp_simplify_e5,
)


def _round_e5(coord: float) -> int:
    scaled = coord * 100000.0
    if scaled >= 0.0:
        return int(math.floor(scaled + 0.5))
    return -int(math.floor(-scaled + 0.5))


def _decode_polyline(encoded: str) -> list[tuple[float, float]]:
    return [
        (lat_e5 / 100000.0, lng_e5 / 100000.0)
        for lat_e5, lng_e5 in _decode_polyline_e5(encoded)
    ]


def _encode_polyline(points: list[tuple[float, float]]) -> str:
    return _encode_polyline_e5([(_round_e5(lat), _round_e5(lng)) for lat, lng in points])

_ISOLATED_CATALOG: dict[str, Any] = {
    "catalog_mode": "partner_pilot",
    "cities": {
        "edinburgh": {
            "display_name": "Edinburgh",
            "area_label": "Old Town",
            "center_lat": 55.9502,
            "center_lng": -3.1883,
            "default_for_personas": ["chloe", "david", "tom", "sarah"],
        }
    },
    "merchants": [
        {
            "id": "pilot-stop-1",
            "name": "Stop One",
            "city": "edinburgh",
            "neighbourhood": "Old Town",
            "address": "1 High Street, Edinburgh",
            "postcode": "EH1 1SR",
            "lat": 55.9495,
            "lng": -3.1905,
            "category": "coffee_and_bakery",
            "offer_title": "coffee",
            "discount_pct": 15,
            "typical_spend_pence": 1000,
            "fallback_hours_by_day": {
                "weekday": "08:00-17:00",
                "saturday": "09:00-17:00",
                "sunday": "10:00-16:00",
            },
            "indoor": True,
            "short_blurb": "Stop one.",
            "itinerary_slot": "morning",
        },
        {
            "id": "pilot-stop-2",
            "name": "Stop Two",
            "city": "edinburgh",
            "neighbourhood": "Grassmarket",
            "address": "2 West Bow, Edinburgh",
            "postcode": "EH1 2HH",
            "lat": 55.9481,
            "lng": -3.1945,
            "category": "shops",
            "offer_title": "books",
            "discount_pct": 15,
            "typical_spend_pence": 2000,
            "fallback_hours_by_day": {
                "weekday": "10:00-18:00",
                "saturday": "10:00-18:00",
                "sunday": "11:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Stop two.",
            "itinerary_slot": "afternoon",
        },
    ],
}


def _install_catalog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cat_path = tmp_path / "catalog.json"
    cat_path.write_text(maps_static_url.json.dumps(_ISOLATED_CATALOG), encoding="utf-8")
    monkeypatch.setattr(maps_static_url, "_MERCHANTS_PATH", cat_path)
    maps_static_url.load_rewards_merchants.cache_clear()


def _build_dense_dogleg_route(
    start: tuple[float, float],
    corner: tuple[float, float],
    end: tuple[float, float],
    points_per_arm: int,
) -> list[tuple[float, float]]:
    """Build a dense right-angle/dogleg street route whose corner must survive RDP compaction."""
    pts: list[tuple[float, float]] = []
    for idx in range(points_per_arm):
        frac = idx / (points_per_arm - 1)
        wiggle = 0.00004 * math.sin(idx * 0.5) if 0 < idx < points_per_arm - 1 else 0.0
        lat = start[0] + (corner[0] - start[0]) * frac + wiggle
        lng = start[1] + (corner[1] - start[1]) * frac
        pts.append((round(lat, 5), round(lng, 5)))
    for idx in range(1, points_per_arm):
        frac = idx / (points_per_arm - 1)
        wiggle = 0.00004 * math.cos(idx * 0.5) if 0 < idx < points_per_arm - 1 else 0.0
        lat = corner[0] + (end[0] - corner[0]) * frac
        lng = corner[1] + (end[1] - corner[1]) * frac + wiggle
        pts.append((round(lat, 5), round(lng, 5)))
    return pts


def _min_distance_deg(
    points: list[tuple[float, float]], target: tuple[float, float]
) -> float:
    return min(
        math.hypot(pt[0] - target[0], pt[1] - target[1]) for pt in points
    )


def test_polyline_codec_round_trip_and_malformed_rejection() -> None:
    # Classic Google Encoded Polyline reference points + negative UK coordinates
    pts = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    encoded = _encode_polyline(pts)
    assert encoded == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert _decode_polyline(encoded) == pts

    uk_pts = [(53.48312, -2.23561), (53.48015, -2.24018), (53.47371, -2.24642)]
    uk_enc = _encode_polyline(uk_pts)
    assert _decode_polyline(uk_enc) == uk_pts

    # Rejects empty, single-point, non-ASCII / out-of-range charset, truncated varint, >max_chars, out-of-bounds coords
    for bad in (
        "",
        "?",
        "~~",
        "bad space!",
        "_p~iF~ps|U\n",
        "|" * 60,  # truncated continuation bits
        "_p~iF~ps|U",  # only 1 point
        _encode_polyline([(90.0, 0.0), (90.0, 0.0)]) + "?",  # trailing odd value
    ):
        assert _decode_polyline(bad) == [], bad

    assert _encode_polyline_e5([(9_100_000, 0), (5_000_000, 0)]) == ""
    assert _encode_polyline_e5([(5_348_000, -223_000)]) == ""
    assert _encode_polyline_e5([]) == ""


def test_rdp_simplification_preserves_right_angle_bend_and_never_fabricates_straight_chords() -> None:
    start = (53.48312, -2.23561)
    corner = (53.48312, -2.24210)
    end = (53.47812, -2.24210)
    dense = _build_dense_dogleg_route(start, corner, end, 550)
    raw_encoded = _encode_polyline(dense)
    assert len(raw_encoded) > 1800  # larger than schema wire limit, within 20k raw limit

    pts_e5 = _decode_polyline_e5(raw_encoded)
    simplified = ""
    for tol in _RDP_TOLERANCES_E5:
        cand = _encode_polyline_e5(_rdp_simplify_e5(pts_e5, tol))
        if 2 <= len(cand) <= 450:
            simplified = cand
            break
    assert 2 <= len(simplified) <= 450
    decoded = _decode_polyline(simplified)
    assert len(decoded) >= 3
    assert decoded[0] == start
    assert decoded[-1] == end
    # Corner must remain within ~25 m (0.00025 deg); a straight-chord codec fails this assertion.
    assert _min_distance_deg(decoded, corner) <= 0.00025

    # A real ~156 m street dogleg (141 E5 off the chord) MUST NOT silently collapse to its
    # endpoints-only chord at any bounded RDP tolerance.
    block_dogleg = [(53.0, -2.0), (53.002, -2.0), (53.002, -1.998)]
    block_e5 = _decode_polyline_e5(_encode_polyline(block_dogleg))
    for tol in _RDP_TOLERANCES_E5:
        assert len(_rdp_simplify_e5(block_e5, tol)) == 3


def test_static_map_request_allows_six_polylines_and_compacts_signed_urls_under_8192(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_catalog(monkeypatch, tmp_path)
    api_key = "AIzaSyCompactTestKey12345"
    signing_secret_bytes = b"0123456789abcdef01234567"
    signing_secret_b64 = base64.urlsafe_b64encode(signing_secret_bytes).decode("ascii")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", api_key)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", signing_secret_b64)

    # 7 polylines must fail validation (max_length=6: arrival + up to 5 inter-stop legs)
    with pytest.raises(ValidationError):
        StaticMapUrlRequest(
            merchantIds=["pilot-stop-1", "pilot-stop-2"],
            mode="itinerary",
            encodedPolylines=["_p~iF~ps|U_ulLnnqC"] * 7,
        )

    # 6 dense right-angle dogleg routes (each ~1,500 chars -> raw URL > 10,000 chars) MUST be
    # compacted via bounded RDP so ALL 6 paths survive under 8,192 chars INCLUDING &signature=
    # while retaining every true dogleg corner!
    leg_corners: list[tuple[float, float]] = []
    leg_routes: list[list[tuple[float, float]]] = []
    for idx in range(6):
        s_pt = (round(55.9470 + idx * 0.0005, 5), round(-3.1960 + idx * 0.0004, 5))
        c_pt = (round(55.9470 + idx * 0.0005, 5), round(-3.1910 + idx * 0.0004, 5))
        e_pt = (round(55.9505 + idx * 0.0005, 5), round(-3.1910 + idx * 0.0004, 5))
        leg_corners.append(c_pt)
        leg_routes.append(_build_dense_dogleg_route(s_pt, c_pt, e_pt, 360))
    dense_polys = [_encode_polyline(pts) for pts in leg_routes]
    assert all(1200 <= len(p) <= 1800 for p in dense_polys)

    req = StaticMapUrlRequest(
        merchantIds=["pilot-stop-1", "pilot-stop-2"],
        mode="itinerary",
        encodedPolylines=dense_polys,
        showOriginPin=True,
        origin=OriginCoords(lat=55.95029, lng=-3.18839),
    )
    signed_url = build_static_map_url(
        req,
        api_key="AIzaSyTestStaticKey12345678",
        signing_secret=signing_secret_bytes,
    )
    assert signed_url is not None
    assert len(signed_url) <= MAX_STATIC_MAP_URL_LEN

    # Verify HMAC-SHA1 signature matches the compacted URL verbatim
    unsigned_part, sig_val = signed_url.rsplit("&signature=", 1)
    path_and_query = unsigned_part.removeprefix("https://maps.googleapis.com")
    expected_sig = base64.urlsafe_b64encode(
        hmac.new(signing_secret_bytes, path_and_query.encode("ascii"), hashlib.sha1).digest()
    ).decode("ascii")
    assert sig_val == expected_sig

    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(signed_url).query)
    paths = qs["path"]
    assert len(paths) == 6
    for idx, path_param in enumerate(paths):
        assert path_param.startswith("color:0x0A4D35FF|weight:5|enc:")
        compacted_poly = path_param.removeprefix("color:0x0A4D35FF|weight:5|enc:")
        decoded = _decode_polyline(compacted_poly)
        assert len(decoded) >= 3
        assert decoded[0] == leg_routes[idx][0]
        assert decoded[-1] == leg_routes[idx][-1]
        assert _min_distance_deg(decoded, leg_corners[idx]) <= 0.00025

    # Mixed compressible + irreducible winding leg: a dense zigzag leg whose irreducible bends
    # stay > 700 chars even at max 22 E5 tolerance MUST stay intact alongside 5 compressible legs
    # so all 6 paths survive under 8,192 chars (signed) instead of falling back to markers-only.
    zigzag_pts: list[tuple[float, float]] = []
    for step in range(210):
        z_lat = round(55.9480 + step * 0.00045, 5)
        z_lng = round(-3.1950 + (0.0012 if step % 2 == 1 else 0.0), 5)
        zigzag_pts.append((z_lat, z_lng))
    zigzag_enc = _encode_polyline(zigzag_pts)
    assert 700 < len(zigzag_enc) <= 1800
    zigzag_e5 = _decode_polyline_e5(zigzag_enc)
    assert all(len(_encode_polyline_e5(_rdp_simplify_e5(zigzag_e5, tol))) > 600 for tol in _RDP_TOLERANCES_E5)

    # Truncated varint ("~~") falls back to markers-only even when raw URL fits under 8,192 chars.
    bad_poly_req = StaticMapUrlRequest(
        merchantIds=["pilot-stop-1", "pilot-stop-2"],
        mode="itinerary",
        encodedPolylines=["~~"],
    )
    bad_poly_url = build_static_map_url(
        bad_poly_req,
        api_key="AIzaSyTestStaticKey12345678",
        signing_secret=signing_secret_bytes,
    )
    assert bad_poly_url is not None
    assert "path" not in urllib.parse.parse_qs(urllib.parse.urlsplit(bad_poly_url).query)

    mixed_polys = [zigzag_enc, *dense_polys[:5]]
    mixed_req = StaticMapUrlRequest(
        merchantIds=["pilot-stop-1", "pilot-stop-2"],
        mode="itinerary",
        encodedPolylines=mixed_polys,
        showOriginPin=True,
        origin=OriginCoords(lat=55.95029, lng=-3.18839),
    )
    mixed_url = build_static_map_url(
        mixed_req,
        api_key="AIzaSyTestStaticKey12345678",
        signing_secret=signing_secret_bytes,
    )
    assert mixed_url is not None
    assert len(mixed_url) <= MAX_STATIC_MAP_URL_LEN
    mixed_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(mixed_url).query)
    assert len(mixed_qs["path"]) == 6
    kept_zigzag = mixed_qs["path"][0].removeprefix("color:0x0A4D35FF|weight:5|enc:")
    assert _decode_polyline(kept_zigzag) == zigzag_pts


def test_coord_3dp_half_up_vectors_match_static_map_origin_pin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify exact Decimal ROUND_HALF_UP 3dp tie handling for polyline_utils and static map pins."""
    _install_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyTestCoordTieKey123456")
    monkeypatch.delenv("PROXY_MAPS_STATIC_SIGNING_SECRET", raising=False)

    vectors = [
        ("positive_even_half_tie", 53.4805, 53.481, "53.481"),
        ("positive_odd_half_tie", 53.4815, 53.482, "53.482"),
        ("negative_odd_half_tie", -2.0035, -2.004, "-2.004"),
        ("negative_even_half_tie", -2.0025, -2.003, "-2.003"),
        ("raw_below_half_no_double_round", 53.48049, 53.48, "53.480"),
        ("negative_near_zero_no_minus_zero", -0.0004, 0.0, "0.000"),
        ("negative_half_near_zero", -0.0005, -0.001, "-0.001"),
    ]
    for case_id, raw_val, expected_float, expected_str in vectors:
        assert _quantize_coord_3dp(raw_val) == expected_float, case_id
        assert _format_coord_3dp(raw_val) == expected_str, case_id

    # Boundary tie pin check: (53.4805, -2.0035) MUST emit exact half-up '53.481,-2.004'
    tie_req = StaticMapUrlRequest(
        merchantIds=["pilot-stop-1"],
        mode="nearby",
        showOriginPin=True,
        origin=OriginCoords(lat=53.4805, lng=-2.0035),
    )
    tie_url = build_static_map_url(tie_req, api_key="AIzaSyTestCoordTieKey123456")
    assert tie_url is not None
    tie_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(tie_url).query)
    assert tie_qs["markers"][0] == "color:0x141413|size:mid|53.481,-2.004"
