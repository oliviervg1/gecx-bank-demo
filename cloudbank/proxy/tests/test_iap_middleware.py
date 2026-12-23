"""Cloud Run Direct IAP verifier, cert cache, ASGI middleware ordering, startup guards, and sub-binding tests."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from starlette.websockets import WebSocketDisconnect

from conftest import (
    LoopbackTestClient,
    StubUpstream,
    async_return,
    invoke_asgi,
    recv_error_payload,
    set_valid_gcp_env,
    set_valid_iap_env,
    sync_settings,
)
from iap_helpers import (
    PRODUCTION_INDEX_HTML,
    TEST_IAP_AUDIENCE,
    TEST_IAP_HOST,
    TEST_IAP_ORIGIN,
    b64url,
    generate_p256_keypair,
    sign_es256_jwt,
)
from proxy import config, iap, main
from proxy.main import app

client = LoopbackTestClient(app)


@pytest.mark.asyncio
async def test_iap_jwt_es256_alg_pinning_header_caps_claims_and_no_ws_accept_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_ec, pem_ec = generate_p256_keypair()
    priv_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem_rsa = (
        priv_rsa.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )

    async def fake_certs() -> dict[str, str]:
        return {"kid-1": pem_ec, "kid-rsa": pem_rsa}

    verifier = iap.IapVerifier(cert_fetcher=fake_certs)
    monkeypatch.setitem(main.app.state._state, "iap_verifier", verifier)
    set_valid_iap_env(monkeypatch)
    config.validate_runtime_security_config()

    valid_tok = sign_es256_jwt(priv_ec)
    principal = await verifier.verify_token(valid_tok, (TEST_IAP_AUDIENCE,))
    assert principal == iap.IapPrincipal(sub="accounts.google.com:100001")
    assert not hasattr(principal, "email")

    now = int(time.time())
    base_claims = {
        "iss": "https://cloud.google.com/iap",
        "aud": TEST_IAP_AUDIENCE,
        "sub": "accounts.google.com:100001",
        "email": "alice@example.com",
        "iat": now - 5,
        "exp": now + 300,
    }
    pld_b64 = b64url(json.dumps(base_claims).encode("utf-8"))

    rs_hdr = b64url(json.dumps({"alg": "RS256", "kid": "kid-rsa", "typ": "JWT"}).encode())
    rs_sig = priv_rsa.sign(f"{rs_hdr}.{pld_b64}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    rs256_tok = f"{rs_hdr}.{pld_b64}.{b64url(rs_sig)}"

    hs_hdr = b64url(json.dumps({"alg": "HS256", "kid": "kid-1", "typ": "JWT"}).encode())
    hs_sig = hmac.new(pem_ec.encode("ascii"), f"{hs_hdr}.{pld_b64}".encode("ascii"), hashlib.sha256).digest()
    hs256_tok = f"{hs_hdr}.{pld_b64}.{b64url(hs_sig)}"

    none_hdr = b64url(json.dumps({"alg": "none", "kid": "kid-1", "typ": "JWT"}).encode())
    none_tok = f"{none_hdr}.{pld_b64}."

    oversized_tok = sign_es256_jwt(priv_ec, extra_claims={"pad": "x" * iap.MAX_IAP_JWT_LENGTH})
    assert len(oversized_tok) > iap.MAX_IAP_JWT_LENGTH

    invalid_tokens = [
        rs256_tok,
        hs256_tok,
        none_tok,
        oversized_tok,
        sign_es256_jwt(priv_ec, alg=None),
        sign_es256_jwt(priv_ec, kid=""),
        sign_es256_jwt(priv_ec, kid="__OMIT__"),
        sign_es256_jwt(priv_ec, aud="/projects/999/locations/eu/services/other"),
        sign_es256_jwt(priv_ec, aud=[TEST_IAP_AUDIENCE]),
        sign_es256_jwt(priv_ec, iss="https://accounts.google.com"),
        sign_es256_jwt(priv_ec, exp=now - 120),
        sign_es256_jwt(priv_ec, iat=now + 120),
        sign_es256_jwt(priv_ec, exp=10**400),
        sign_es256_jwt(priv_ec, exp=1e308),
        sign_es256_jwt(priv_ec, iat=now - 5, exp=now + 7200),
        sign_es256_jwt(priv_ec, iat=now + 10, exp=now + 5),
        sign_es256_jwt(priv_ec, extra_claims={"nbf": 10**400}),
        sign_es256_jwt(priv_ec, extra_claims={"nbf": now + 120}),
        sign_es256_jwt(priv_ec, sub=""),
        sign_es256_jwt(priv_ec, sub="   "),
        sign_es256_jwt(priv_ec, sub="__OMIT__"),
        sign_es256_jwt(priv_ec, email=""),
        sign_es256_jwt(priv_ec, email="__OMIT__"),
        f"{valid_tok},{valid_tok}",
        "not-a-jwt",
    ]
    for bad_tok in invalid_tokens:
        with pytest.raises(iap.IapAuthError):
            await verifier.verify_token(bad_tok, (TEST_IAP_AUDIENCE,))

    iap_base_headers = [
        (b"host", TEST_IAP_HOST.encode("ascii")),
        (b"origin", TEST_IAP_ORIGIN.encode("ascii")),
    ]
    dup_hdrs = [
        *iap_base_headers,
        (b"x-goog-iap-jwt-assertion", valid_tok.encode("ascii")),
        (b"x-goog-iap-jwt-assertion", valid_tok.encode("ascii")),
    ]

    http_dup = await invoke_asgi(
        app, "http", "/unknown", headers=dup_hdrs, scheme="https", client_addr=("169.254.8.1", 51000)
    )
    assert http_dup[0]["status"] == 401

    ws_dup_ext = await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=dup_hdrs,
        scheme="wss",
        client_addr=("169.254.8.1", 51000),
        extensions={"websocket.http.response": {}},
    )
    assert not any(e["type"] == "websocket.accept" for e in ws_dup_ext)
    assert ws_dup_ext[0]["type"] == "websocket.http.response.start"
    assert ws_dup_ext[0]["status"] == 401

    ws_bad_no_ext = await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=[*iap_base_headers, (b"x-goog-iap-jwt-assertion", rs256_tok.encode("ascii"))],
        scheme="wss",
        client_addr=("169.254.8.1", 51000),
    )
    assert not any(e["type"] == "websocket.accept" for e in ws_bad_no_ext)
    assert ws_bad_no_ext == [{"type": "websocket.close", "code": 1008}]

    huge_exp_tok = sign_es256_jwt(priv_ec, exp=10**400)
    assert (
        client.get(
            "/unknown",
            headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": huge_exp_tok},
        ).status_code
        == 401
    )


@pytest.mark.asyncio
async def test_iap_cert_cache_single_flight_unknown_kid_rotation_and_503_on_no_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_1, pem_1 = generate_p256_keypair()
    priv_2, pem_2 = generate_p256_keypair()
    fake_now = [1000.0]
    fetch_calls = 0
    mode = "fail_cold"
    gate = asyncio.Event()

    async def controlled_fetcher() -> dict[str, str]:
        nonlocal fetch_calls
        fetch_calls += 1
        if mode == "fail_cold":
            raise OSError("network unreachable")
        if mode == "initial":
            return {"kid-1": pem_1}
        if mode == "rotate_single_flight":
            await gate.wait()
            return {"kid-1": pem_1, "kid-2": pem_2}
        if mode == "empty_bad_payload":
            return {}
        raise OSError("refresh outage")

    verifier = iap.IapVerifier(
        cert_fetcher=controlled_fetcher,
        cache_ttl_seconds=3600.0,
        min_refresh_interval_seconds=30.0,
        max_stale_seconds=86400.0,
        monotonic_clock=lambda: fake_now[0],
    )
    monkeypatch.setitem(main.app.state._state, "iap_verifier", verifier)
    set_valid_iap_env(monkeypatch)

    tok_k1 = sign_es256_jwt(priv_1, kid="kid-1")
    tok_k2 = sign_es256_jwt(priv_2, kid="kid-2")
    tok_k3 = sign_es256_jwt(priv_2, kid="kid-3")

    cold_gate = asyncio.Event()
    fetch_calls = 0

    async def slow_failing_cold_fetcher() -> dict[str, str]:
        nonlocal fetch_calls
        fetch_calls += 1
        await cold_gate.wait()
        raise OSError("network unreachable")

    verifier._cert_fetcher = slow_failing_cold_fetcher
    cold_tasks = [
        asyncio.create_task(verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,)))
        for _ in range(20)
    ]
    await asyncio.sleep(0.02)
    cold_gate.set()
    cold_outcomes = await asyncio.gather(*cold_tasks, return_exceptions=True)
    assert len(cold_outcomes) == 20
    assert all(isinstance(o, iap.IapCertUnavailableError) for o in cold_outcomes)
    assert fetch_calls == 1

    verifier._cert_fetcher = controlled_fetcher
    r_503 = client.get(
        "/missing", headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_k1}
    )
    assert r_503.status_code == 503 and r_503.headers["cache-control"] == "no-store"

    with pytest.raises(WebSocketDisconnect) as ws_503_exc:
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": TEST_IAP_HOST,
                "origin": TEST_IAP_ORIGIN,
                "x-goog-iap-jwt-assertion": tok_k1,
            },
        ):
            pass
    assert getattr(ws_503_exc.value, "status_code", None) == 503
    assert fetch_calls == 1

    fake_now[0] += 35.0
    fetch_calls = 0
    mode = "initial"
    assert (await verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert (await verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert fetch_calls == 1

    mode = "rotate_single_flight"
    tasks = [
        asyncio.create_task(verifier.verify_token(tok_k2, (TEST_IAP_AUDIENCE,)))
        for _ in range(8)
    ]
    await asyncio.sleep(0.02)
    gate.set()
    principals = await asyncio.gather(*tasks)
    assert len(principals) == 8 and fetch_calls == 2
    last_good_fetch_at = fake_now[0]

    for _ in range(4):
        with pytest.raises(iap.IapAuthError):
            await verifier.verify_token(tok_k3, (TEST_IAP_AUDIENCE,))
    assert fetch_calls == 2

    fake_now[0] += 35.0
    mode = "empty_bad_payload"
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(tok_k3, (TEST_IAP_AUDIENCE,))
    assert fetch_calls == 3
    assert (await verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert (await verifier.verify_token(tok_k2, (TEST_IAP_AUDIENCE,))).sub.endswith("100001")

    mode = "outage"
    fake_now[0] = last_good_fetch_at + 86399.0
    assert (await verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,))).sub.endswith("100001")

    fake_now[0] = last_good_fetch_at + 86401.0
    with pytest.raises(iap.IapCertUnavailableError):
        await verifier.verify_token(tok_k1, (TEST_IAP_AUDIENCE,))

    fake_now[0] = last_good_fetch_at + (90 * 86400.0)
    assert (
        client.get(
            "/missing", headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_k1}
        ).status_code
        == 503
    )


@pytest.mark.asyncio
async def test_iap_middleware_order_health_exact_exemption_and_dual_token_iap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_ec, pem_ec = generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    set_valid_iap_env(monkeypatch)
    valid_tok = sign_es256_jwt(priv_ec)

    bad_host_resp = client.get("/not-health", headers={"host": "evil.example.com"})
    assert bad_host_resp.status_code == 400 and bad_host_resp.text == "Invalid host header"

    assert client.get("/health", headers={"host": TEST_IAP_HOST}).status_code == 200
    assert client.head("/health", headers={"host": TEST_IAP_HOST}).status_code == 200
    for non_exempt in ("/health/", "/health/x", "/HEALTH"):
        assert client.get(non_exempt, headers={"host": TEST_IAP_HOST}).status_code == 401

    sent_double_slash = await invoke_asgi(
        app,
        "http",
        "//health",
        raw_path=b"//health",
        scheme="https",
        headers=[(b"host", TEST_IAP_HOST.encode("ascii"))],
        client_addr=("169.254.8.1", 50000),
    )
    assert sent_double_slash[0]["status"] == 401

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/health", headers={"host": TEST_IAP_HOST, "origin": TEST_IAP_ORIGIN}
        ):
            pass

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dual-secret-token")
    sync_settings()
    config.validate_runtime_security_config()

    for partial_hdrs in (
        {"host": TEST_IAP_HOST, "origin": TEST_IAP_ORIGIN, "x-goog-iap-jwt-assertion": valid_tok},
        {"host": TEST_IAP_HOST, "origin": TEST_IAP_ORIGIN, "x-proxy-token": "dual-secret-token"},
    ):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent", headers=partial_hdrs):
                pass

    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": TEST_IAP_HOST,
            "origin": TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": valid_tok,
            "x-proxy-token": "dual-secret-token",
        },
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in recv_error_payload(ws)["message"]


def test_iap_and_static_startup_security_guards_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text(PRODUCTION_INDEX_HTML, encoding="utf-8")

    set_valid_iap_env(monkeypatch)
    for bad_aud in (
        "   ",
        ",",
        "projects/123/locations/eu/services/cb",
        "/projects/notanumber/locations/eu/services/cb",
        "/projects/123/locations/EU_UPPER/services/cb",
        "/projects/123/locations/eu/services/cb,",
        f"{TEST_IAP_AUDIENCE},invalid",
    ):
        monkeypatch.setenv("PROXY_IAP_AUDIENCE", bad_aud)
        with pytest.raises(RuntimeError):
            config.validate_runtime_security_config()

    set_valid_iap_env(monkeypatch)
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_ALLOWED_ORIGINS"):
        config.validate_runtime_security_config()

    set_valid_iap_env(monkeypatch)
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_ALLOWED_HOSTS"):
        config.validate_runtime_security_config()

    for bad_origin in (
        "*",
        "https://*.example.com",
        "http://cloudbank.example.com",
        "https://localhost:5173",
        "https://127.0.0.1:8765",
        "https://cloudbank.example.com/",
        "https://cloudbank.example.com?x=1",
    ):
        set_valid_iap_env(monkeypatch)
        monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", bad_origin)
        with pytest.raises(RuntimeError):
            config.validate_runtime_security_config()

    for bad_host in (
        "*",
        "*.example.com",
        "https://cloudbank.example.com",
        "cloudbank.example.com:443",
        "localhost",
        "127.0.0.1",
        "[::1]",
        "testserver",
        "testclient",
    ):
        set_valid_iap_env(monkeypatch)
        monkeypatch.setenv("PROXY_ALLOWED_HOSTS", bad_host)
        with pytest.raises(RuntimeError):
            config.validate_runtime_security_config()

    monkeypatch.delenv("PROXY_IAP_AUDIENCE", raising=False)
    monkeypatch.setenv("PROXY_STATIC_DIR", str(dist_dir))
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "token-cannot-protect-browser-spa")
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    with pytest.raises(RuntimeError, match="PROXY_IAP_AUDIENCE"):
        config.validate_runtime_security_config()

    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_IAP_AUDIENCE"):
        config.validate_runtime_security_config(bind_host="192.0.2.10")

    config.validate_runtime_security_config(bind_host="127.0.0.1")


@pytest.mark.asyncio
async def test_iap_session_sub_binding_per_user_cap_and_log_privacy(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    priv_ec, pem_ec = generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    set_valid_iap_env(monkeypatch)
    set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-iap"))

    captured_frames: list[dict[str, Any]] = []
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: StubUpstream(captured=captured_frames),
    )

    alice_tok = sign_es256_jwt(
        priv_ec, sub="accounts.google.com:alice-111", email="alice.secret@example.com"
    )
    bob_tok = sign_es256_jwt(
        priv_ec, sub="accounts.google.com:bob-222", email="bob.secret@example.com"
    )

    with caplog.at_level(logging.INFO, logger="proxy"):
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": TEST_IAP_HOST,
                "origin": TEST_IAP_ORIGIN,
                "x-goog-iap-jwt-assertion": alice_tok,
            },
        ) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
            alice_sid = json.loads(ws.receive_text())["sessionId"]

    assert main.app.state.sessions.session_personas[alice_sid] == ("chloe", "accounts.google.com:alice-111")
    assert "accounts.google.com:alice-111" in caplog.text
    assert "alice.secret@example.com" not in caplog.text
    assert alice_tok not in caplog.text

    captured_frames.clear()
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": TEST_IAP_HOST,
            "origin": TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": bob_tok,
        },
    ) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "david", "sessionId": alice_sid}))
        bob_sid = json.loads(ws.receive_text())["sessionId"]
    assert bob_sid != alice_sid and len(captured_frames) == 2
    assert main.app.state.sessions.session_personas[alice_sid] == ("chloe", "accounts.google.com:alice-111")
    assert main.app.state.sessions.session_personas[bob_sid] == ("david", "accounts.google.com:bob-222")

    captured_frames.clear()
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": TEST_IAP_HOST,
            "origin": TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": alice_tok,
        },
    ) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "sessionId": alice_sid}))
        assert json.loads(ws.receive_text()) == {"type": "ready", "sessionId": alice_sid}
    assert len(captured_frames) == 1

    monkeypatch.setenv("PROXY_MAX_SESSIONS", "6")
    monkeypatch.setenv("PROXY_MAX_SESSIONS_PER_USER", "2")
    sync_settings()

    release = asyncio.Event()
    alice_two_open = asyncio.Event()
    active_for_alice = 0

    async def hold_session(_ws: Any, *, iap_sub: str | None = None) -> None:
        nonlocal active_for_alice
        if iap_sub == "accounts.google.com:alice-111":
            active_for_alice += 1
            if active_for_alice == 2:
                alice_two_open.set()
        try:
            await release.wait()
        finally:
            if iap_sub == "accounts.google.com:alice-111":
                active_for_alice -= 1

    monkeypatch.setattr(main, "_run_session", hold_session)

    def _open_iap_ws(tok: str) -> asyncio.Task[list[dict[str, Any]]]:
        return asyncio.create_task(
            invoke_asgi(
                app,
                "websocket",
                "/ws/agent",
                scheme="wss",
                headers=[
                    (b"host", TEST_IAP_HOST.encode("ascii")),
                    (b"origin", TEST_IAP_ORIGIN.encode("ascii")),
                    (b"x-goog-iap-jwt-assertion", tok.encode("ascii")),
                ],
                client_addr=("169.254.8.1", 52000),
                yield_on_send=True,
            )
        )

    alice_tasks = [_open_iap_ws(alice_tok) for _ in range(4)]
    await asyncio.wait_for(alice_two_open.wait(), timeout=1.0)
    await asyncio.sleep(0.02)

    bob_task = _open_iap_ws(bob_tok)
    await asyncio.sleep(0.02)
    release.set()

    alice_results = await asyncio.gather(*alice_tasks)
    bob_result = await bob_task

    alice_busy = sum(
        1
        for evs in alice_results
        if any(
            e.get("type") == "websocket.send"
            and "too many active sessions" in str(e.get("text", ""))
            for e in evs
        )
    )
    assert alice_busy == 2
    assert bob_result == [{"type": "websocket.accept", "subprotocol": None, "headers": []}]
    assert main.app.state.sessions.active_user_sessions == {}
