"""HTTP endpoint, coordinate privacy, polyline cap, HMAC signing, IAP, and log-hygiene tests for /api/maps/static-url."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    DEFAULT_ORIGIN,
    LoopbackTestClient,
    invoke_asgi,
    set_valid_iap_env,
    sync_settings,
)
from iap_helpers import (
    TEST_IAP_HOST,
    TEST_IAP_ORIGIN,
    generate_p256_keypair,
    sign_es256_jwt,
)
from proxy import config, iap, main, maps_static_url, polyline_utils
from proxy.main import app

client = LoopbackTestClient(app)

_ISOLATED_MAPS_CATALOG: dict[str, Any] = {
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
            "id": "pilot-roasters",
            "name": "Cairn Roasters",
            "city": "edinburgh",
            "neighbourhood": "Old Town",
            "address": "14 Victoria Street, Edinburgh",
            "postcode": "EH1 2HG",
            "lat": 55.9486,
            "lng": -3.1932,
            "category": "coffee_and_bakery",
            "offer_title": "coffee and pastries",
            "discount_pct": 15,
            "typical_spend_pence": 1200,
            "fallback_hours_by_day": {
                "weekday": "08:00-17:00",
                "saturday": "09:00-17:00",
                "sunday": "09:30-16:00",
            },
            "indoor": True,
            "short_blurb": "Independent Old Town coffee roastery.",
            "itinerary_slot": "morning",
        },
        {
            "id": "pilot-bookshop",
            "name": "Thistle Bookshop",
            "city": "edinburgh",
            "neighbourhood": "Grassmarket",
            "address": "8 West Bow, Edinburgh",
            "postcode": "EH1 2HH",
            "lat": 55.9481,
            "lng": -3.1945,
            "category": "shops",
            "offer_title": "independent books",
            "discount_pct": 20,
            "typical_spend_pence": 2000,
            "fallback_hours_by_day": {
                "weekday": "10:00-18:00",
                "saturday": "10:00-18:00",
                "sunday": "11:00-17:00",
            },
            "indoor": True,
            "short_blurb": "Independent Scottish bookshop off the Grassmarket.",
            "itinerary_slot": "afternoon",
        },
    ],
}

_MAPS_VALID_HEADERS = {
    "origin": DEFAULT_ORIGIN,
    "content-type": "application/json",
}


def _install_isolated_maps_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any]:
    for var in (
        "PROXY_MAPS_STATIC_API_KEY",
        "PROXY_MAPS_STATIC_SIGNING_SECRET",
        "PROXY_AUTH_TOKEN",
        "PROXY_IAP_AUDIENCE",
        "PROXY_ALLOW_REMOTE",
        "PROXY_STATIC_DIR",
        "PROXY_ALLOWED_HOSTS",
        "PROXY_ALLOWED_ORIGINS",
    ):
        monkeypatch.delenv(var, raising=False)
    catalog_path = tmp_path / "isolated_rewards_merchants.json"
    catalog_path.write_text(json.dumps(_ISOLATED_MAPS_CATALOG), encoding="utf-8")
    monkeypatch.setattr(maps_static_url, "_MERCHANTS_PATH", catalog_path)
    maps_static_url.load_rewards_merchants.cache_clear()
    sync_settings()
    return {
        "merchantIds": ["pilot-roasters", "pilot-bookshop"],
        "mode": "nearby",
        "showOriginPin": False,
        "origin": {"lat": 55.950299, "lng": -3.188388},
    }


def test_maps_static_url_active_catalogue_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Catalogue-independent check against the live shared/rewards_merchants.json."""
    monkeypatch.delenv("PROXY_MAPS_STATIC_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyActiveCatalogKey1234")
    sync_settings()
    maps_static_url.load_rewards_merchants.cache_clear()

    active_catalog = json.loads(maps_static_url._MERCHANTS_PATH.read_text(encoding="utf-8"))
    first_merchant = active_catalog["merchants"][0]
    r_ok = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={"merchantIds": [first_merchant["id"]], "mode": "nearby"},
    )
    assert r_ok.status_code == 200
    assert r_ok.headers["cache-control"] == "no-store"
    url = r_ok.json()["url"]
    assert url.startswith("https://maps.googleapis.com/maps/api/staticmap?")
    assert (
        f"label:1|{first_merchant['lat']:.6f},{first_merchant['lng']:.6f}"
        in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["markers"][0]
    )

    assert (
        client.post(
            "/api/maps/static-url",
            headers=_MAPS_VALID_HEADERS,
            json={"merchantIds": ["nonexistent-partner-xyz"], "mode": "nearby"},
        ).status_code
        == 400
    )


def test_maps_static_url_unconfigured_and_coordinate_building(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)

    r_null = client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body)
    assert r_null.status_code == 200
    assert r_null.json() == {"url": None}
    assert r_null.headers["cache-control"] == "no-store"
    assert r_null.headers["x-content-type-options"] == "nosniff"

    r_unknown = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={"merchantIds": ["not-in-pilot"], "mode": "nearby"},
    )
    assert r_unknown.status_code == 400 and r_unknown.headers["cache-control"] == "no-store"

    test_api_key = "AIzaSyTestOnlyMapsKey123456"
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    sync_settings()

    r_no_origin = client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body)
    assert r_no_origin.status_code == 200
    url_no_origin = r_no_origin.json()["url"]
    qs_no_origin = urllib.parse.parse_qs(urllib.parse.urlsplit(url_no_origin).query)
    assert qs_no_origin["key"] == [test_api_key]
    assert qs_no_origin["size"] == ["640x320"] and qs_no_origin["scale"] == ["2"]
    assert len(qs_no_origin["markers"]) == 2
    assert "55.950" not in url_no_origin
    assert "label:1|55.948600,-3.193200" in qs_no_origin["markers"][0]
    assert "label:2|55.948100,-3.194500" in qs_no_origin["markers"][1]

    r_with_origin = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={**valid_body, "showOriginPin": True},
    )
    assert r_with_origin.status_code == 200
    qs_origin = urllib.parse.parse_qs(urllib.parse.urlsplit(r_with_origin.json()["url"]).query)
    assert len(qs_origin["markers"]) == 3
    assert qs_origin["markers"][0] == "color:0x141413|size:mid|55.950,-3.188"
    assert "55.950299" not in r_with_origin.json()["url"]


def test_maps_static_url_itinerary_polylines_and_length_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyTestPolyMapsKey123456"
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    sync_settings()

    pipe_poly = polyline_utils._encode_polyline_e5([(5595000, -318800), (5594521, -318321)])
    assert "|" in pipe_poly and "\\" in pipe_poly
    r_itin = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={
            "merchantIds": ["pilot-roasters", "pilot-bookshop"],
            "mode": "itinerary",
            "encodedPolylines": [pipe_poly],
        },
    )
    assert r_itin.status_code == 200
    itin_url = r_itin.json()["url"]
    assert len(itin_url) <= maps_static_url.MAX_STATIC_MAP_URL_LEN
    qs_itin = urllib.parse.parse_qs(urllib.parse.urlsplit(itin_url).query)
    assert qs_itin["path"] == [f"color:0x0A4D35FF|weight:5|enc:{pipe_poly}"]
    assert qs_itin["key"] == [test_api_key]

    r_truncated = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={
            "merchantIds": ["pilot-roasters", "pilot-bookshop"],
            "mode": "itinerary",
            "encodedPolylines": ["~~"],
        },
    )
    assert r_truncated.status_code == 200
    qs_trunc = urllib.parse.parse_qs(urllib.parse.urlsplit(r_truncated.json()["url"]).query)
    assert "path" not in qs_trunc and len(qs_trunc["markers"]) == 2

    huge_poly = polyline_utils._encode_polyline_e5(
        [(5595000 + i * 25, -318800 + (500 if i % 2 else -500)) for i in range(340)]
    )
    assert 1500 <= len(huge_poly) <= 1800
    r_oversize_poly = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={
            "merchantIds": ["pilot-roasters", "pilot-bookshop"],
            "mode": "itinerary",
            "encodedPolylines": [huge_poly] * 5,
        },
    )
    assert r_oversize_poly.status_code == 200
    fallback_url = r_oversize_poly.json()["url"]
    assert len(fallback_url) <= maps_static_url.MAX_STATIC_MAP_URL_LEN
    qs_fb = urllib.parse.parse_qs(urllib.parse.urlsplit(fallback_url).query)
    assert "path" not in qs_fb and len(qs_fb["markers"]) == 2


def test_maps_static_url_hmac_signing_and_config_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyTestSignMapsKey123456"
    raw_secret_bytes = b"0123456789abcdef01234567"
    signing_secret_b64 = base64.urlsafe_b64encode(raw_secret_bytes).decode("ascii")

    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", signing_secret_b64)
    sync_settings()
    config.validate_runtime_security_config()

    r_signed = client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body)
    assert r_signed.status_code == 200
    signed_url = r_signed.json()["url"]
    assert signing_secret_b64 not in signed_url
    unsigned_part, sig_val = signed_url.rsplit("&signature=", 1)
    path_and_query = unsigned_part.removeprefix("https://maps.googleapis.com")
    expected_sig = base64.urlsafe_b64encode(
        hmac.new(raw_secret_bytes, path_and_query.encode("ascii"), hashlib.sha1).digest()
    ).decode("ascii")
    assert sig_val == expected_sig

    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "bad&key=inject")
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        config.validate_runtime_security_config()

    monkeypatch.delenv("PROXY_MAPS_STATIC_API_KEY", raising=False)
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        config.validate_runtime_security_config()

    duplicate_val = signing_secret_b64.rstrip("=")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", duplicate_val)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", duplicate_val)
    with pytest.raises(maps_static_url.MapsStaticConfigError) as dup_exc:
        config.validate_runtime_security_config()
    assert duplicate_val not in str(dup_exc.value)

    monkeypatch.setattr(
        main,
        "build_static_map_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            maps_static_url.MapsStaticConfigError("broken config")
        ),
    )
    r_dup = client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body)
    assert r_dup.status_code == 500 and duplicate_val not in r_dup.text


@pytest.mark.asyncio
async def test_maps_static_url_http_security_gates_and_streaming_body_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyTestGateMapsKey123456")
    sync_settings()

    assert (
        client.post(
            "/api/maps/static-url",
            headers={**_MAPS_VALID_HEADERS, "host": "evil.example"},
            json=valid_body,
        ).status_code
        == 400
    )
    assert client.post("/api/maps/static-url", json=valid_body).status_code == 403
    assert (
        client.post(
            "/api/maps/static-url",
            headers={**_MAPS_VALID_HEADERS, "origin": "https://evil.example"},
            json=valid_body,
        ).status_code
        == 403
    )
    assert client.get("/api/maps/static-url", headers={"origin": DEFAULT_ORIGIN}).status_code == 405
    assert (
        client.post(
            "/api/maps/static-url",
            headers={"origin": DEFAULT_ORIGIN, "content-type": "text/plain"},
            content=json.dumps(valid_body),
        ).status_code
        == 415
    )

    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "remote-token-no-iap")
    sync_settings()
    remote_events = await invoke_asgi(
        app,
        "http",
        "/api/maps/static-url",
        method="POST",
        headers=[
            (b"host", b"localhost"),
            (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            (b"content-type", b"application/json"),
            (b"authorization", b"Bearer remote-token-no-iap"),
        ],
        client_addr=("203.0.113.10", 54321),
        body_chunks=[json.dumps(valid_body).encode("utf-8")],
    )
    assert remote_events[0]["status"] == 403

    assert client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body).status_code == 401
    assert (
        client.post(
            "/api/maps/static-url",
            headers={**_MAPS_VALID_HEADERS, "authorization": "Bearer remote-token-no-iap"},
            json=valid_body,
        ).status_code
        == 200
    )
    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    sync_settings()

    oversize_payload = json.dumps(
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "pad": "a" * 17000}
    ).encode("utf-8")
    assert (
        client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, content=oversize_payload).status_code
        == 413
    )

    chunked_events = await invoke_asgi(
        app,
        "http",
        "/api/maps/static-url",
        method="POST",
        headers=[
            (b"host", b"localhost"),
            (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            (b"content-type", b"application/json"),
        ],
        client_addr=("127.0.0.1", 55555),
        body_chunks=[b"{" + b" " * 9000, b" " * 9000 + b"}"],
    )
    assert chunked_events[0]["status"] == 413

    huge_int = 10**400
    for huge_raw in (
        f'{{"merchantIds":["pilot-roasters"],"mode":"nearby","showOriginPin":true,"origin":{{"lat":{huge_int},"lng":-3.19}}}}',
        f'{{"merchantIds":["pilot-roasters"],"mode":"nearby","showOriginPin":true,"origin":{{"lat":55.95,"lng":-{huge_int}}}}}',
    ):
        r_huge = client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, content=huge_raw)
        assert r_huge.status_code == 400 and r_huge.headers["cache-control"] == "no-store"

    for bad_json in (
        {"merchantIds": [], "mode": "nearby"},
        {"merchantIds": ["pilot-roasters", "pilot-roasters"], "mode": "nearby"},
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "encodedPolylines": ["_p~iF"]},
        {"merchantIds": ["pilot-roasters"], "mode": "itinerary", "encodedPolylines": ["bad space"]},
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "extra": 1},
    ):
        assert client.post("/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=bad_json).status_code == 400


def test_maps_static_url_iap_enforcement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyTestIapMapsKey123456")

    priv_ec, pem_ec = generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    set_valid_iap_env(monkeypatch)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    iap_tok = sign_es256_jwt(priv_ec)

    iap_headers = {
        "host": TEST_IAP_HOST,
        "origin": TEST_IAP_ORIGIN,
        "content-type": "application/json",
    }
    assert client.post("/api/maps/static-url", headers=iap_headers, json=valid_body).status_code == 401
    r_iap_ok = client.post(
        "/api/maps/static-url",
        headers={**iap_headers, "x-goog-iap-jwt-assertion": iap_tok},
        json=valid_body,
    )
    assert r_iap_ok.status_code == 200
    assert r_iap_ok.json()["url"].startswith("https://maps.googleapis.com/maps/api/staticmap?")

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dual-iap-token")
    sync_settings()
    assert (
        client.post(
            "/api/maps/static-url",
            headers={**iap_headers, "x-goog-iap-jwt-assertion": iap_tok},
            json=valid_body,
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/maps/static-url",
            headers={
                **iap_headers,
                "x-goog-iap-jwt-assertion": iap_tok,
                "authorization": "Bearer dual-iap-token",
            },
            json=valid_body,
        ).status_code
        == 200
    )


def test_maps_static_url_zero_secret_and_coordinate_logging(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyZeroLeakKey987654321"
    signing_secret_b64 = base64.urlsafe_b64encode(b"secret-bytes-zero-leak-99").decode("ascii")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", signing_secret_b64)
    sync_settings()
    caplog.set_level(logging.DEBUG)

    assert (
        client.post(
            "/api/maps/static-url",
            headers=_MAPS_VALID_HEADERS,
            json={**valid_body, "showOriginPin": True},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/maps/static-url",
            headers=_MAPS_VALID_HEADERS,
            json={"merchantIds": ["unknown-id"], "mode": "nearby", "origin": valid_body["origin"]},
        ).status_code
        == 400
    )
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "bad&leak=secret999")
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        config.ProxySettings.from_env()
    dup_val = signing_secret_b64.rstrip("=")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", dup_val)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", dup_val)
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        config.ProxySettings.from_env()

    full_logs = "\n".join(record.getMessage() for record in caplog.records)
    for sensitive in (
        test_api_key,
        signing_secret_b64,
        dup_val,
        "bad&leak=secret999",
        "55.950299",
        "-3.188388",
        "55.950,-3.188",
        "maps.googleapis.com/maps/api/staticmap",
    ):
        assert sensitive not in full_logs
