"""Security, Host/Origin/Peer/Token gates, server-owned personas, session binding, semaphore cap, binary frame, and real-socket tests for main.py."""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import hmac
import http
import json
import logging
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import websockets.asyncio.server
import websockets.datastructures
import websockets.exceptions
import websockets.http11
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import WebSocketRoute
from starlette.types import Message
from starlette.websockets import WebSocketDisconnect

from conftest import DEFAULT_ORIGIN
from iap_helpers import (
    PRODUCTION_INDEX_HTML as _PRODUCTION_INDEX_HTML,
)
from iap_helpers import (
    TEST_IAP_AUDIENCE as _TEST_IAP_AUDIENCE,
)
from iap_helpers import (
    TEST_IAP_HOST as _TEST_IAP_HOST,
)
from iap_helpers import (
    TEST_IAP_ORIGIN as _TEST_IAP_ORIGIN,
)
from iap_helpers import (
    b64url as _b64url,
)
from iap_helpers import (
    generate_p256_keypair as _generate_p256_keypair,
)
from iap_helpers import (
    sign_es256_jwt as _sign_es256_jwt,
)
from proxy import __main__ as cli_entry
from proxy import config, iap, main, maps_static_url, middleware
from proxy.main import app, build_session_variables, validate_persona_snapshot
from proxy.protocol import MAX_CLIENT_FRAME_BYTES, ClientStart

client = TestClient(app)
EVEN_PCM_B64 = base64.b64encode(b"\x01\x00\x02\x00").decode("ascii")


def _recv_error_payload(ws: Any) -> dict[str, Any]:
    payload = json.loads(ws.receive_text())
    assert payload["type"] == "error"
    return payload


def _set_valid_gcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "cloudbank-demo-01")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-4333-8444-555555555555")


def test_health_route_registered_and_openapi_docs_disabled(
    allow_test_hosts: None,
) -> None:
    assert not issubclass(middleware.ProxyTrustedHostMiddleware, TrustedHostMiddleware)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert "/ws/agent" in [
        route.path for route in app.routes if isinstance(route, WebSocketRoute)
    ]

    for disabled_path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(disabled_path).status_code == 404


def test_trusted_host_middleware_accepts_local_ipv6_and_rejects_untrusted_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)
    monkeypatch.delenv("CODESPACE_NAME", raising=False)

    # Default policy (PROXY_ALLOW_TEST_HOSTS unset) allows real loopback hosts and rejects testserver/testclient
    for valid_host in (
        "localhost",
        "localhost:8765",
        "127.0.0.1",
        "127.0.0.1:8080",
        "[::1]",
        "[::1]:8765",
    ):
        resp = client.get("/health", headers={"host": valid_host})
        assert resp.status_code == 200, valid_host

    assert "testserver" not in config.allowed_hosts()
    assert config.is_loopback_host("testclient") is False
    assert client.get("/health", headers={"host": "testserver"}).status_code == 400

    for bad_host in (
        "evil.example",
        "dns-rebind.attacker.example:8765",
        "[::1",
        "[::1]:notaport",
        "localhost:notaport",
    ):
        resp = client.get("/health", headers={"host": bad_host})
        assert resp.status_code == 400, bad_host
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws/agent",
                headers={"host": bad_host, "origin": DEFAULT_ORIGIN},
            ):
                pass

    # Explicit opt-in enables Starlette TestClient hosts (`testserver` / `testclient`)
    monkeypatch.setenv("PROXY_ALLOW_TEST_HOSTS", "1")
    assert "testserver" in config.allowed_hosts()
    assert config.is_loopback_host("testclient") is True
    assert client.get("/health", headers={"host": "testserver"}).status_code == 200

    # Explicit PROXY_ALLOWED_HOSTS override replaces defaults cleanly
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", "custom.internal.example")
    assert (
        client.get("/health", headers={"host": "custom.internal.example:8765"}).status_code
        == 200
    )
    assert client.get("/health", headers={"host": "localhost"}).status_code == 400


@pytest.mark.asyncio
async def test_asgi_websocket_invalid_host_never_emits_http_response_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)

    async def _invoke_ws_scope(
        extensions: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "websocket.connect"})

        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws/agent",
            "raw_path": b"/ws/agent",
            "query_string": b"",
            "headers": [
                (b"host", b"evil.rebind.example:8765"),
                (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            ],
            "client": ("127.0.0.1", 51000),
            "subprotocols": [],
        }
        if extensions is not None:
            scope["extensions"] = extensions

        async def receive() -> Message:
            return await inbox.get()

        async def send(msg: Message) -> None:
            sent.append(dict(msg))

        await app(scope, receive, send)
        return sent

    # 1. With Uvicorn's websocket.http.response extension: emits 400 WS HTTP response
    ext_events = await _invoke_ws_scope({"websocket.http.response": {}})
    assert not any(e["type"].startswith("http.") for e in ext_events)
    assert [e["type"] for e in ext_events] == [
        "websocket.http.response.start",
        "websocket.http.response.body",
    ]
    assert ext_events[0]["status"] == 400
    assert ext_events[1]["body"] == b"Invalid host header"

    # 2. Without extension: emits clean websocket.close (1008), never http.response.start
    no_ext_events = await _invoke_ws_scope(None)
    assert not any(e["type"].startswith("http.") for e in no_ext_events)
    assert no_ext_events == [{"type": "websocket.close", "code": 1008}]


@pytest.mark.asyncio
async def test_loopback_peer_enforcement_and_fail_closed_remote_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for loopback in (
        "127.0.0.1",
        "127.0.0.5",
        "::1",
        "[::1]",
        "::ffff:127.0.0.1",
        "localhost",
    ):
        assert config.is_loopback_host(loopback) is True
    assert config.is_loopback_host("testclient") is False

    for remote in ("192.168.1.25", "10.0.0.8", "203.0.113.5", "0.0.0.0", "", "not-an-ip"):  # noqa: S104
        assert config.is_loopback_host(remote) is False

    async def _run_raw_ws_handshake(
        peer: tuple[str, int] | None,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> list[dict[str, Any]]:
        sent_events: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "websocket.connect"})
        await inbox.put({"type": "websocket.disconnect", "code": 1000})

        headers = [
            (b"host", b"localhost:8765"),
            (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            *(extra_headers or []),
        ]
        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws/agent",
            "raw_path": b"/ws/agent",
            "query_string": b"",
            "headers": headers,
            "client": peer,
            "subprotocols": [],
        }

        async def receive() -> Message:
            return await inbox.get()

        async def send(message: Message) -> None:
            sent_events.append(dict(message))

        await app(scope, receive, send)
        return sent_events

    # 1. Default: remote peer rejected BEFORE websocket.accept
    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    events_rejected = await _run_raw_ws_handshake(("203.0.113.10", 51234))
    assert events_rejected == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    events_none = await _run_raw_ws_handshake(None)
    assert events_none == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    # 2. Fail closed: PROXY_ALLOW_REMOTE=1 WITHOUT PROXY_AUTH_TOKEN is refused at startup and runtime
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
        main.validate_runtime_security_config()
    with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
        with TestClient(app):
            pass
    events_unauthed_remote = await _run_raw_ws_handshake(("203.0.113.10", 51234))
    assert events_unauthed_remote == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    # 3. PROXY_ALLOW_REMOTE=1 WITH non-empty PROXY_AUTH_TOKEN + x-proxy-token succeeds
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-remote-token")
    main.validate_runtime_security_config()
    events_missing_hdr = await _run_raw_ws_handshake(("203.0.113.10", 51234))
    assert events_missing_hdr == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    events_allowed = await _run_raw_ws_handshake(
        ("203.0.113.10", 51234),
        extra_headers=[(b"x-proxy-token", b"s3cr3t-remote-token")],
    )
    assert events_allowed[0]["type"] == "websocket.accept"


def test_optional_proxy_auth_token_header_enforcement(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-local-token")

    # Missing token rejected before accept
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}):
            pass

    # Wrong token or wrong scheme rejected
    for bad_headers in (
        {"origin": DEFAULT_ORIGIN, "authorization": "Bearer wrong-token"},
        {"origin": DEFAULT_ORIGIN, "authorization": "Basic s3cr3t-local-token"},
        {"origin": DEFAULT_ORIGIN, "x-proxy-token": "wrong-token"},
    ):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent", headers=bad_headers):
                pass

    # Valid Authorization: Bearer <token> accepted
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "origin": DEFAULT_ORIGIN,
            "authorization": "Bearer s3cr3t-local-token",
        },
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in _recv_error_payload(ws)["message"]

    # Valid x-proxy-token accepted
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "origin": DEFAULT_ORIGIN,
            "x-proxy-token": "s3cr3t-local-token",
        },
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in _recv_error_payload(ws)["message"]


# -- Strict CSWSH Origin Validation -------------------------------------------


def test_rejects_missing_or_empty_origin() -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_text("probe")
            ws.receive_text()

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent", headers={"origin": ""}) as ws:
            ws.send_text("probe")
            ws.receive_text()


@pytest.mark.parametrize(
    "bad_origin",
    [
        "https://evil.example",
        "http://localhost:5173/",
        "http://localhost:5173?x=1",
        "http://localhost:9999",
        "https://fluffy-space-1234-5173.app.github.dev",
        "https://5173-myworkspace.ws-eu01.gitpod.io",
        "https://5173-cs-123.devpreview.example",
        "https://5173-abc.cluster.cloudworkstations.dev",
    ],
)
def test_rejects_disallowed_and_wildcard_suffix_origins(
    bad_origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)
    monkeypatch.delenv("CODESPACE_NAME", raising=False)
    assert not config.origin_allowed(bad_origin)
    assert not config.origin_allowed("http://localhost:5173\n")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": bad_origin}
        ) as ws:
            ws.send_text("probe")
            ws.receive_text()


def test_proxy_allowed_origins_override_has_zero_fallthrough(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", "https://workbench.internal.example")
    monkeypatch.setenv("CODESPACE_NAME", "my-space")
    monkeypatch.setenv("WEB_HOST", "my-host.devpreview.example")

    with client.websocket_connect(
        "/ws/agent", headers={"origin": "https://workbench.internal.example"}
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in _recv_error_payload(ws)["message"]

    for rejected in (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://my-space-5173.app.github.dev",
        "https://my-host.devpreview.example",
    ):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws/agent", headers={"origin": rejected}
            ) as ws:
                ws.send_text("probe")
                ws.receive_text()


def test_single_workspace_codespace_and_web_host_origins_work_over_loopback(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setenv("CODESPACE_NAME", "team-demo-abc")
    monkeypatch.setenv("WEB_HOST", "5173-workspace.devpreview.example")

    for allowed_origin in (
        "https://team-demo-abc-5173.app.github.dev",
        "https://5173-workspace.devpreview.example",
    ):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": allowed_origin}
        ) as ws:
            ws.send_text("not json")
            assert "malformed" in _recv_error_payload(ws)["message"]

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": "https://attacker-xyz-5173.app.github.dev"}
        ) as ws:
            ws.receive_text()


# -- Server-Owned Persona Fixtures & Start Parameter Validation ---------------


def test_server_owned_personas_derive_first_name_and_deep_copy(
    persona_snapshots: dict[str, dict[str, Any]],
) -> None:
    for pid in ("chloe", "david", "tom", "sarah"):
        built_a = build_session_variables(ClientStart(type="start", persona=pid))
        assert built_a["persona_id"] == pid
        assert built_a["first_name"] == persona_snapshots[pid]["user"]["first_name"]
        assert built_a["demo_date"] == "2026-11-24"
        assert built_a["time_of_day"] == "afternoon"
        assert built_a["customer_snapshot"] == persona_snapshots[pid]

        # Mutating returned snapshot must never mutate cached server fixture
        built_a["customer_snapshot"]["user"]["first_name"] = "Mutated"
        built_b = build_session_variables(
            ClientStart(
                type="start",
                persona=pid,
                timeOfDay="morning",
                demoDate="2026-12-01",
            )
        )
        assert built_b["first_name"] == persona_snapshots[pid]["user"]["first_name"]
        assert built_b["time_of_day"] == "morning"
        assert built_b["demo_date"] == "2026-12-01"


@pytest.mark.parametrize(
    "bad_date",
    [
        "2026-11-24\n",
        "\u0662\u0660\u0662\u0666-\u0661\u0661-\u0662\u0664",
        "2026-02-30",
        "2026-13-01",
        "2026-11-4",
        "1999-12-31",
        "2101-01-01",
    ],
)
def test_rejects_invalid_demo_date_without_leaking_schema_internals(
    bad_date: str,
    allow_test_hosts: None,
) -> None:
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "start",
                    "persona": "chloe",
                    "demoDate": bad_date,
                    "clientVersion": 3,
                }
            )
        )
        err = _recv_error_payload(ws)
    assert err == {"type": "error", "message": "invalid demoDate", "field": "demoDate"}


def test_validate_persona_snapshot_rejects_adversarial_mutations(
    persona_snapshots: dict[str, dict[str, Any]],
) -> None:
    def _mut(fn: Any) -> dict[str, Any]:
        snap = copy.deepcopy(persona_snapshots["chloe"])
        fn(snap)
        return snap

    adversarial_cases: list[Any] = [
        "not-an-object",
        _mut(lambda s: s.update({"injected": True})),
        _mut(lambda s: s["user"].pop("first_name")),
        _mut(lambda s: s["user"].update({"first_name": "Chloe\n"})),
        _mut(lambda s: s["user"].update({"first_name": "<img src=x>"})),
        _mut(lambda s: s["user"].update({"location": "Manchester\x07"})),
        _mut(lambda s: s["user"].update({"email": "chloe@evil.com"})),
        _mut(lambda s: s["user"].update({"age": 12})),
        _mut(lambda s: s["accounts"]["current"].update({"sort_code": "04-00-75\n"})),
        _mut(lambda s: s["accounts"]["current"].update({"balance_pence": 4250.5})),
        _mut(lambda s: s["accounts"]["savings"].update({"goal_name": "x" * 121})),
        _mut(lambda s: s["accounts"]["savings"].update({"aer_bps": -1})),
        _mut(lambda s: s["accounts"]["mortgage"].update({"fixed_until": "2027-02-29"})),
        _mut(lambda s: s["transactions"][0].update({"vendor": "Tesco<script>"})),
    ]

    schema_valid_oversize = _mut(
        lambda s: s.__setitem__(
            "transactions",
            [
                {
                    "id": f"txn-oversize-{i:03d}",
                    "month_offset": 0,
                    "day": 1,
                    "vendor": "M" * 115,
                    "category": "shopping",
                    "amount_pence": 100,
                }
                for i in range(245)
            ],
        )
    )
    assert config.snapshot_validator().is_valid(schema_valid_oversize)
    adversarial_cases.append(schema_valid_oversize)

    for bad_snap in adversarial_cases:
        with pytest.raises(main.VariableValidationError) as exc_info:
            validate_persona_snapshot(bad_snap, persona="chloe")
        assert exc_info.value.field == "customer_snapshot"


# -- Session Binding, Resume, and Bounded TTL Map -----------------------------


def test_session_binding_resume_and_persona_swap_rejection(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    allow_test_hosts: None,
) -> None:
    _set_valid_gcp_env(monkeypatch)
    captured_upstream_frames: list[dict[str, Any]] = []
    injected_upstream_frames: list[str] = []

    class CapturingUpstream:
        async def __aenter__(self) -> CapturingUpstream:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def send(self, raw: str) -> None:
            captured_upstream_frames.append(json.loads(raw))

        def __aiter__(self) -> CapturingUpstream:
            return self

        async def __anext__(self) -> str:
            if injected_upstream_frames:
                return injected_upstream_frames.pop(0)
            raise StopAsyncIteration

        async def close(self) -> None:
            pass

    async def ok_token() -> str:
        return "tok-eu"

    monkeypatch.setattr(main.app.state.token_provider, "get_token", ok_token)
    monkeypatch.setattr(main.websockets, "connect", lambda *_a, **_kw: CapturingUpstream())

    # 1. Malformed sessionId values are rejected before opening upstream
    for hostile in (
        "../../../other-project/sessions/steal",
        "not-a-uuid",
        "3f1c8a2e-9b47-4d6a-8e21-5c7b0d9f4a13\n",
        "{3f1c8a2e-9b47-4d6a-8e21-5c7b0d9f4a13}",
    ):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
        ) as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "start",
                        "persona": "chloe",
                        "sessionId": hostile,
                        "clientVersion": 3,
                    }
                )
            )
            err = _recv_error_payload(ws)
        assert err == {
            "type": "error",
            "message": "invalid sessionId",
            "field": "sessionId",
        }
    assert captured_upstream_frames == []

    # 2. Fresh session seeds server-owned variables, binds sessionId -> chloe, and omits project ID in INFO logs
    with caplog.at_level(logging.INFO, logger="proxy"):
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
            ready = json.loads(ws.receive_text())
    assert "cloudbank-demo-01" not in caplog.text
    sid = ready["sessionId"]
    assert uuid.UUID(sid)
    assert len(captured_upstream_frames) == 2
    assert "config" in captured_upstream_frames[0]
    assert (
        captured_upstream_frames[1]["realtimeInput"]["variables"]["first_name"]
        == "Chloe"
    )
    assert main.app.state.sessions.session_personas[sid] == ("chloe", None)

    # 3. Resuming the bound sessionId with a DIFFERENT persona is rejected cleanly
    captured_upstream_frames.clear()
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps({"type": "start", "persona": "david", "sessionId": sid, "clientVersion": 3})
        )
        swap_err = _recv_error_payload(ws)
    assert swap_err == {
        "type": "error",
        "message": "sessionId bound to a different persona",
        "field": "sessionId",
    }
    assert captured_upstream_frames == []

    # 4. Resuming with the SAME persona skips variable re-seeding and preserves lastUiSeq
    injected_upstream_frames.extend(
        [
            json.dumps(
                {
                    "sessionOutput": {
                        "turnCompleted": True,
                        "diagnosticInfo": {
                            "messages": [
                                {
                                    "chunks": [
                                        {
                                            "updatedVariables": {
                                                "ui_view_state": {
                                                    "seq": 3.0,
                                                    "page": "spending",
                                                }
                                            }
                                        }
                                    ]
                                }
                            ]
                        },
                    }
                }
            ),
            json.dumps(
                {"sessionOutput": {"payload": {"seq": 4, "page": "mortgage"}}}
            ),
        ]
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "start",
                    "persona": "chloe",
                    "sessionId": sid.upper(),
                    "lastUiSeq": 3,
                    "clientVersion": 3,
                }
            )
        )
        resumed_msgs = [
            json.loads(ws.receive_text()),
            json.loads(ws.receive_text()),
            json.loads(ws.receive_text()),
        ]
    assert len(captured_upstream_frames) == 1
    assert "config" in captured_upstream_frames[0]
    assert resumed_msgs[0] == {"type": "ready", "sessionId": sid}
    assert resumed_msgs[1] == {"type": "turn_complete"}
    assert resumed_msgs[2] == {
        "type": "ui_state",
        "tier": 1,
        "state": {"seq": 4, "page": "mortgage"},
    }

    # 5. Post-restart / unknown sessionId mints a fresh server UUID, sets is_resume=False,
    #    seeds customer_snapshot, and resets lastUiSeq so seq=1 is emitted!
    main.app.state.sessions.session_personas.clear()
    main.app.state.sessions.session_persona_timestamps.clear()
    captured_upstream_frames.clear()
    injected_upstream_frames.append(
        json.dumps({"sessionOutput": {"payload": {"seq": 1, "page": "savings"}}})
    )
    stale_browser_sid = sid
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "start",
                    "persona": "chloe",
                    "sessionId": stale_browser_sid,
                    "lastUiSeq": 9,
                    "clientVersion": 3,
                }
            )
        )
        restarted_ready = json.loads(ws.receive_text())
        restarted_ui = json.loads(ws.receive_text())

    fresh_sid = restarted_ready["sessionId"]
    assert uuid.UUID(fresh_sid)
    assert fresh_sid != stale_browser_sid
    assert len(captured_upstream_frames) == 2
    assert captured_upstream_frames[0]["config"]["session"].endswith(f"/sessions/{fresh_sid}")
    seeded_vars = captured_upstream_frames[1]["realtimeInput"]["variables"]
    assert seeded_vars["first_name"] == "Chloe"
    assert "customer_snapshot" in seeded_vars
    assert restarted_ui == {
        "type": "ui_state",
        "tier": 1,
        "state": {"seq": 1, "page": "savings"},
    }


def test_session_persona_lru_cap_bounds_memory_and_protects_active_sessions(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    base_time = 1000.0
    active_victim_sid = str(uuid.uuid4())
    inactive_sid = str(uuid.uuid4())

    main.app.state.sessions.record_session_binding(active_victim_sid, "chloe", now=base_time)
    main.app.state.sessions.mark_session_active(active_victim_sid)
    main.app.state.sessions.record_session_binding(inactive_sid, "chloe", now=base_time + 0.5)

    for _ in range(main.MAX_TRACKED_SESSIONS):
        main.app.state.sessions.record_session_binding(str(uuid.uuid4()), "david", now=base_time + 1.0)

    # Inactive oldest entry is evicted to cap memory, while active session stays protected
    assert len(main.app.state.sessions.session_personas) == main.MAX_TRACKED_SESSIONS
    assert inactive_sid not in main.app.state.sessions.session_personas
    assert active_victim_sid in main.app.state.sessions.session_personas

    # Attacker attempting to hijack active Chloe session as Tom is rejected even after TTL
    with pytest.raises(main.VariableValidationError) as hijack_exc:
        main.app.state.sessions.validate_session_id_and_persona(
            active_victim_sid,
            "tom",
            now=base_time + main.SESSION_BINDING_TTL_SECONDS + 50.0,
        )
    assert hijack_exc.value.client_message == "sessionId bound to a different persona"

    # Evicted or expired inactive UUID never resumes or rebinds: mints fresh UUID with is_resume=False
    main.app.state.sessions.mark_session_inactive(active_victim_sid)
    resolved_evicted, is_resume_evicted = main.app.state.sessions.validate_session_id_and_persona(
        inactive_sid,
        "tom",
        now=base_time + 2.0,
    )
    assert resolved_evicted != inactive_sid
    assert is_resume_evicted is False

    expiring_sid = str(uuid.uuid4())
    main.app.state.sessions.record_session_binding(expiring_sid, "chloe", now=2000.0)
    resolved_expired, is_resume_expired = main.app.state.sessions.validate_session_id_and_persona(
        expiring_sid,
        "tom",
        now=2000.0 + main.SESSION_BINDING_TTL_SECONDS + 1.0,
    )
    assert resolved_expired != expiring_sid
    assert is_resume_expired is False

    # Failed upstream connect must NOT record a binding into _session_personas
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-1"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("upstream unreachable")),
    )
    main.app.state.sessions.session_personas.clear()
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        assert _recv_error_payload(ws)["message"] == "could not reach upstream"
    assert len(main.app.state.sessions.session_personas) == 0


# -- Binary Frames (1003), UTF-8 Byte Cap & Concurrent Semaphore Cap ----------


def test_binary_frames_close_with_1003_and_oversized_utf8_rejected(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    # 1. Binary frame sent before start handshake closes cleanly with 1003 (zero KeyError)
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_bytes(b"\x00\x01\x02\x03")
        err = _recv_error_payload(ws)
        assert "binary" in err["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1003

    # 2. Binary frame sent mid-session after ready also closes cleanly with 1003
    _set_valid_gcp_env(monkeypatch)
    upstream_closed = asyncio.Event()

    class HoldingUpstream:
        async def __aenter__(self) -> HoldingUpstream:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def send(self, _raw: str) -> None:
            pass

        def __aiter__(self) -> HoldingUpstream:
            return self

        async def __anext__(self) -> str:
            await upstream_closed.wait()
            raise StopAsyncIteration

        async def close(self) -> None:
            upstream_closed.set()

    async def ok_token() -> str:
        return "tok-1"

    monkeypatch.setattr(main.app.state.token_provider, "get_token", ok_token)
    monkeypatch.setattr(main.websockets, "connect", lambda *_a, **_kw: HoldingUpstream())

    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_bytes(b"\xff\xfe\xfd\xfc")
        mid_err = _recv_error_payload(ws)
        assert "binary" in mid_err["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1003

    # 3. Multi-byte UTF-8 frame under code-point count but over 1 MiB UTF-8 byte cap is rejected
    multi_byte_oversized = "\U0001f600" * ((MAX_CLIENT_FRAME_BYTES // 4) + 10)
    assert len(multi_byte_oversized) < MAX_CLIENT_FRAME_BYTES
    assert len(multi_byte_oversized.encode("utf-8")) > MAX_CLIENT_FRAME_BYTES
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(multi_byte_oversized)
        assert "too large" in _recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1008


@pytest.mark.asyncio
async def test_concurrent_websocket_upgrades_enforce_semaphore_cap_without_race(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Invalid PROXY_MAX_SESSIONS values fall back safely without crashing
    for invalid_val in ("invalid", "0", "-5"):
        monkeypatch.setenv("PROXY_MAX_SESSIONS", invalid_val)
        assert config.max_concurrent_sessions() == main.DEFAULT_MAX_SESSIONS

    monkeypatch.setenv("PROXY_MAX_SESSIONS", "2")
    monkeypatch.setenv("PROXY_START_TIMEOUT_SECONDS", "5.0")
    main.app.state.sessions.get_semaphore()

    release_holders = asyncio.Event()
    active_inside_run = 0
    peak_inside_run = 0
    two_active = asyncio.Event()

    async def fake_run_session(_ws: Any) -> None:
        nonlocal active_inside_run, peak_inside_run
        active_inside_run += 1
        peak_inside_run = max(peak_inside_run, active_inside_run)
        if active_inside_run == 2:
            two_active.set()
        try:
            await release_holders.wait()
        finally:
            active_inside_run -= 1

    monkeypatch.setattr(main, "_run_session", fake_run_session)

    async def open_asgi_ws() -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "websocket.connect"})

        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws/agent",
            "raw_path": b"/ws/agent",
            "query_string": b"",
            "headers": [
                (b"host", b"localhost:8765"),
                (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            ],
            "client": ("127.0.0.1", 50000),
            "subprotocols": [],
        }

        async def receive() -> Message:
            return await inbox.get()

        async def send(msg: Message) -> None:
            # Yield at websocket.accept to maximize race window across tasks
            await asyncio.sleep(0)
            sent.append(dict(msg))

        await app(scope, receive, send)
        return sent

    tasks = [asyncio.create_task(open_asgi_ws()) for _ in range(6)]
    await asyncio.wait_for(two_active.wait(), timeout=1.0)
    await asyncio.sleep(0.03)
    release_holders.set()
    results = await asyncio.gather(*tasks)

    assert peak_inside_run == 2
    busy_count = sum(
        1
        for events in results
        if any(
            e.get("type") == "websocket.send"
            and "too many active sessions" in str(e.get("text", ""))
            for e in events
        )
    )
    assert busy_count == 4
    assert main.app.state.sessions.active_session_count == 0
    assert not main.app.state.sessions.get_semaphore().locked()


def test_start_frame_timeout_releases_session_slot(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    monkeypatch.delenv("PROXY_START_TIMEOUT_SECONDS", raising=False)
    assert main.DEFAULT_START_TIMEOUT_SECONDS == 10.0
    assert config.start_timeout_seconds() == 10.0
    assert main.DEFAULT_MAX_SESSION_SECONDS == 3600.0
    assert config.max_session_seconds() == 3600.0

    for bad_float in ("not-a-float", "nan", "inf", "-2.5", "0"):
        monkeypatch.setenv("PROXY_MAX_IDLE_SECONDS", bad_float)
        assert config.max_idle_seconds() == main.DEFAULT_MAX_IDLE_SECONDS
        monkeypatch.setenv("PROXY_MAX_SESSION_SECONDS", bad_float)
        assert config.max_session_seconds() == main.DEFAULT_MAX_SESSION_SECONDS
        monkeypatch.setenv("PROXY_KEEPALIVE_SECONDS", bad_float)
        assert config.keepalive_seconds() == main.DEFAULT_KEEPALIVE_SECONDS

    monkeypatch.setenv("PROXY_START_TIMEOUT_SECONDS", "0.05")
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        err = _recv_error_payload(ws)
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1008
    assert "timed out waiting for start frame" in err["message"]
    assert main.app.state.sessions.active_session_count == 0
    assert not main.app.state.sessions.get_semaphore().locked()


# -- GCP Resource Regex Validation, Env Overrides & Real Loopback WS ----------


def test_gcp_resource_env_overrides_and_regex_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # 1. Env overrides succeed without needing gecx-config.json on disk (including domain-scoped IDs)
    missing_cfg = tmp_path / "absent.json"
    monkeypatch.setenv("GECX_CONFIG", str(missing_cfg))
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "example.com:my-bank-proj-01")
    monkeypatch.delenv("CLOUDBANK_LOCATION", raising=False)
    monkeypatch.setenv("CLOUDBANK_APP_ID", "app_abc-123")
    resource, loc = config.load_app_resource()
    assert loc == "eu"
    assert resource == "projects/example.com:my-bank-proj-01/locations/eu/apps/app_abc-123"

    # 2. Config file loading + env partial override
    cfg_file = tmp_path / "gecx-config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "gcp_project_id": "cfg-project-01",
                "location": "us-central1",
                "deployed_app_id": "cfg-app-99",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GECX_CONFIG", str(cfg_file))
    monkeypatch.delenv("CLOUDBANK_GCP_PROJECT_ID", raising=False)
    monkeypatch.delenv("CLOUDBANK_APP_ID", raising=False)
    assert config.load_app_resource() == (
        "projects/cfg-project-01/locations/us-central1/apps/cfg-app-99",
        "us-central1",
    )

    # 3. Placeholders, trailing hyphens, and traversal strings rejected by regex validation
    bad_configs = [
        {"gcp_project_id": "<your-gcp-project-id>", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "UpperCaseProj", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "trailing-hyphen-", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "ab", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "valid-proj-1", "location": "eu/../../evil", "deployed_app_id": "app-1"},
        {"gcp_project_id": "valid-proj-1", "location": "eu", "deployed_app_id": "<your-deployed-app-uuid>"},
        {"gcp_project_id": "valid-proj-1", "location": "eu", "deployed_app_id": "../escape"},
    ]
    for bad in bad_configs:
        cfg_file.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError):
            config.load_app_resource()


def test_real_loopback_websockets_server_handshake_and_sanitized_errors(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-live"))

    real_connect = websockets.connect

    # Run real server on a background thread event loop while TestClient exercises FastAPI
    import threading

    received_headers: dict[str, str] = {}
    upstream_received: list[dict[str, Any]] = []
    port_box: list[int] = []
    port_ready = threading.Event()
    stop_server = threading.Event()

    def _server_thread(mode: str) -> None:
        async def _serve() -> None:
            async def process_request(
                _conn: websockets.asyncio.server.ServerConnection,
                _req: websockets.http11.Request,
            ) -> websockets.http11.Response | None:
                if mode == "reject_403":
                    return websockets.http11.Response(
                        int(http.HTTPStatus.FORBIDDEN),
                        "Forbidden",
                        websockets.datastructures.Headers(),
                        b"internal-iam-policy-secret-detail",
                    )
                return None

            async def ws_handler(
                conn: websockets.asyncio.server.ServerConnection,
            ) -> None:
                if mode == "abnormal_close":
                    await conn.recv()
                    await conn.recv()
                    await conn.close(code=1011, reason="internal-stacktrace-secret-detail")
                    return
                if conn.request is not None:
                    for k, v in conn.request.headers.items():
                        received_headers[k.lower()] = v
                upstream_received.append(json.loads(await conn.recv()))
                upstream_received.append(json.loads(await conn.recv()))
                upstream_received.append(json.loads(await conn.recv()))
                await conn.send(
                    json.dumps(
                        {
                            "sessionOutput": {
                                "text": "Hello Chloe!",
                                "turnCompleted": True,
                                "turnIndex": 1,
                            }
                        }
                    )
                )

            async with websockets.asyncio.server.serve(
                ws_handler,
                "127.0.0.1",
                0,
                process_request=process_request,
            ) as srv:
                port_box.append(srv.sockets[0].getsockname()[1])
                port_ready.set()
                while not stop_server.is_set():
                    await asyncio.sleep(0.02)

        asyncio.run(_serve())

    # Subtest A: Happy-path real TCP WebSocket relay
    t_ok = threading.Thread(target=_server_thread, args=("happy",), daemon=True)
    t_ok.start()
    assert port_ready.wait(timeout=2.0)
    live_port = port_box[-1]
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda _url, **kw: real_connect(f"ws://127.0.0.1:{live_port}/ws", **kw),
    )
    try:
        with client.websocket_connect(
            "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
        ) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
            assert json.loads(ws.receive_text())["type"] == "ready"
            ws.send_text(json.dumps({"type": "text", "text": "Check balance"}))
            reply_text = json.loads(ws.receive_text())
            reply_done = json.loads(ws.receive_text())
        assert reply_text == {"type": "text", "text": "Hello Chloe!", "partial": False}
        assert reply_done == {"type": "turn_complete", "turnIndex": 1}
        assert received_headers["authorization"] == "Bearer tok-live"
        assert received_headers["x-goog-user-project"] == "cloudbank-demo-01"
        assert upstream_received[1]["realtimeInput"]["variables"]["first_name"] == "Chloe"
        assert upstream_received[2] == {"realtimeInput": {"text": "Check balance"}}
    finally:
        stop_server.set()
        t_ok.join(timeout=2.0)

    # Subtest B: Real HTTP 403 InvalidStatus -> sanitized error message (no status/body leak)
    port_box.clear()
    port_ready.clear()
    stop_server.clear()
    t_403 = threading.Thread(target=_server_thread, args=("reject_403",), daemon=True)
    t_403.start()
    assert port_ready.wait(timeout=2.0)
    port_403 = port_box[-1]
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda _url, **kw: real_connect(f"ws://127.0.0.1:{port_403}/ws", **kw),
    )
    try:
        with client.websocket_connect(
            "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
        ) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
            err_403 = _recv_error_payload(ws)
            with pytest.raises(WebSocketDisconnect) as close_exc:
                ws.receive_text()
            assert close_exc.value.code == 1011
        assert err_403 == {"type": "error", "message": "upstream connection rejected"}
        assert "403" not in err_403["message"]
        assert "secret" not in err_403["message"]
    finally:
        stop_server.set()
        t_403.join(timeout=2.0)

    # Subtest C: Real abnormal upstream close (1011 with internal reason) -> sanitized error
    port_box.clear()
    port_ready.clear()
    stop_server.clear()
    t_close = threading.Thread(
        target=_server_thread, args=("abnormal_close",), daemon=True
    )
    t_close.start()
    assert port_ready.wait(timeout=2.0)
    port_close = port_box[-1]
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda _url, **kw: real_connect(f"ws://127.0.0.1:{port_close}/ws", **kw),
    )
    try:
        with client.websocket_connect(
            "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
        ) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
            ready_first = json.loads(ws.receive_text())
            assert ready_first["type"] == "ready"
            err_closed = _recv_error_payload(ws)
            with pytest.raises(WebSocketDisconnect) as close_exc:
                ws.receive_text()
            assert close_exc.value.code == 1011
        assert err_closed == {
            "type": "error",
            "message": "upstream connection closed unexpectedly",
        }
        assert "secret" not in err_closed["message"]
        assert "1011" not in err_closed["message"]
    finally:
        stop_server.set()
        t_close.join(timeout=2.0)


def _async_return(value: str) -> Any:
    async def _fn() -> str:
        return value

    return _fn


def test_config_auth_network_and_farewell_drop_errors_reported_safely(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    valid_start = json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3})

    def missing_cfg() -> tuple[str, str]:
        raise FileNotFoundError("/home/secret/gecx-config.json")

    monkeypatch.setattr(main, "load_app_resource", missing_cfg)
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        msg = _recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011
    assert msg == "server configuration error"
    assert "secret" not in msg

    monkeypatch.setattr(
        main,
        "load_app_resource",
        lambda: ("projects/cloudbank-demo-01/locations/eu/apps/app-1", "eu"),
    )

    async def bad_token() -> str:
        raise RuntimeError("ADC broken")

    monkeypatch.setattr(main.app.state.token_provider, "get_token", bad_token)
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        assert _recv_error_payload(ws)["message"] == "server authentication error"
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011

    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-1"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("connection refused")),
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        assert _recv_error_payload(ws)["message"] == "could not reach upstream"
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011

    # Held ServerEnd still arrives over /ws/agent when upstream drops after farewell audio + endSession
    class FarewellDroppingUpstream:
        def __init__(self) -> None:
            self._frames = [
                json.dumps({"sessionOutput": {"audio": EVEN_PCM_B64}}),
                json.dumps({"endSession": {}}),
            ]

        async def __aenter__(self) -> FarewellDroppingUpstream:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def send(self, _raw: str) -> None:
            pass

        def __aiter__(self) -> FarewellDroppingUpstream:
            return self

        async def __anext__(self) -> str:
            if self._frames:
                return self._frames.pop(0)
            raise websockets.exceptions.ConnectionClosedError(None, None)

        async def close(self) -> None:
            pass

    monkeypatch.setattr(
        main.websockets, "connect", lambda *_a, **_kw: FarewellDroppingUpstream()
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        received = [
            json.loads(ws.receive_text())["type"],
            json.loads(ws.receive_text())["type"],
            json.loads(ws.receive_text())["type"],
        ]
    assert received == ["ready", "audio", "end"]


def test_cli_entrypoint_binds_loopback_8765_and_refuses_unauthenticated_remote_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_HOST", raising=False)
    monkeypatch.delenv("PROXY_PORT", raising=False)
    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)

    with patch("proxy.__main__.uvicorn.run") as mock_run:
        cli_entry.main()

    mock_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    # Non-loopback bind without PROXY_AUTH_TOKEN fails closed before uvicorn.run
    monkeypatch.setenv("PROXY_HOST", "0.0.0.0")  # noqa: S104
    with patch("proxy.__main__.uvicorn.run") as blocked_run:
        with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
            cli_entry.main()
    blocked_run.assert_not_called()

    # Non-loopback bind WITH non-empty PROXY_AUTH_TOKEN succeeds with proxy_headers=False
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-bind-token")
    with patch("proxy.__main__.uvicorn.run") as authed_run:
        cli_entry.main()
    authed_run.assert_called_once_with(
        "proxy.main:app",
        host="0.0.0.0",  # noqa: S104
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    assert cli_entry._parse_port("8080") == 8080
    assert cli_entry._parse_port("invalid") == 8765
    assert cli_entry._parse_port("70000") == 8765


def test_cli_port_fallback_honors_port_only_when_k_service_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_HOST", raising=False)
    monkeypatch.delenv("PROXY_PORT", raising=False)
    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("PROXY_IAP_AUDIENCE", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)

    # 1. Ambient PORT in local shell MUST NOT move the proxy off 8765 when K_SERVICE is unset
    monkeypatch.setenv("PORT", "8080")
    with patch("proxy.__main__.uvicorn.run") as local_run:
        cli_entry.main()
    local_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    # 2. In Cloud Run (K_SERVICE non-empty) with PROXY_PORT unset, PORT is honoured
    monkeypatch.setenv("K_SERVICE", "cloudbank")
    with patch("proxy.__main__.uvicorn.run") as cr_run:
        cli_entry.main()
    cr_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8080,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    # 3. Explicit PROXY_PORT always takes precedence over PORT even when K_SERVICE is set
    monkeypatch.setenv("PROXY_PORT", "9090")
    with patch("proxy.__main__.uvicorn.run") as explicit_run:
        cli_entry.main()
    explicit_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=9090,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )


# -- Cloud Run Direct IAP Verifier, Middleware, Session Binding & Static SPA --


def _set_valid_iap_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROXY_IAP_AUDIENCE", _TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", _TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", _TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)


@pytest.mark.asyncio
async def test_iap_jwt_es256_alg_pinning_header_caps_claims_and_no_ws_accept_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_ec, pem_ec = _generate_p256_keypair()
    priv_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem_rsa = (
        priv_rsa.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )

    async def fake_certs() -> dict[str, str]:
        return {"kid-1": pem_ec, "kid-rsa": pem_rsa}

    verifier = iap.IapVerifier(cert_fetcher=fake_certs)
    monkeypatch.setitem(main.app.state._state, "iap_verifier", verifier)
    _set_valid_iap_env(monkeypatch)
    main.validate_runtime_security_config()

    valid_tok = _sign_es256_jwt(priv_ec)
    principal = await verifier.verify_token(valid_tok, (_TEST_IAP_AUDIENCE,))
    assert principal == iap.IapPrincipal(sub="accounts.google.com:100001")
    assert not hasattr(principal, "email")

    # Build RS256, HS256 (signed with public PEM), and alg=none tokens
    now = int(time.time())
    base_claims = {
        "iss": "https://cloud.google.com/iap",
        "aud": _TEST_IAP_AUDIENCE,
        "sub": "accounts.google.com:100001",
        "email": "alice@example.com",
        "iat": now - 5,
        "exp": now + 300,
    }
    pld_b64 = _b64url(json.dumps(base_claims).encode("utf-8"))

    rs_hdr = _b64url(json.dumps({"alg": "RS256", "kid": "kid-rsa", "typ": "JWT"}).encode())
    rs_sig = priv_rsa.sign(
        f"{rs_hdr}.{pld_b64}".encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    rs256_tok = f"{rs_hdr}.{pld_b64}.{_b64url(rs_sig)}"

    hs_hdr = _b64url(json.dumps({"alg": "HS256", "kid": "kid-1", "typ": "JWT"}).encode())
    hs_sig = hmac.new(
        pem_ec.encode("ascii"), f"{hs_hdr}.{pld_b64}".encode("ascii"), hashlib.sha256
    ).digest()
    hs256_tok = f"{hs_hdr}.{pld_b64}.{_b64url(hs_sig)}"

    none_hdr = _b64url(json.dumps({"alg": "none", "kid": "kid-1", "typ": "JWT"}).encode())
    none_tok = f"{none_hdr}.{pld_b64}."

    oversized_tok = _sign_es256_jwt(
        priv_ec, extra_claims={"pad": "x" * iap.MAX_IAP_JWT_LENGTH}
    )
    assert len(oversized_tok) > iap.MAX_IAP_JWT_LENGTH

    invalid_tokens = [
        rs256_tok,
        hs256_tok,
        none_tok,
        oversized_tok,
        _sign_es256_jwt(priv_ec, alg=None),
        _sign_es256_jwt(priv_ec, kid=""),
        _sign_es256_jwt(priv_ec, kid="__OMIT__"),
        _sign_es256_jwt(priv_ec, aud="/projects/999/locations/eu/services/other"),
        _sign_es256_jwt(priv_ec, aud=[_TEST_IAP_AUDIENCE]),
        _sign_es256_jwt(priv_ec, iss="https://accounts.google.com"),
        _sign_es256_jwt(priv_ec, exp=now - 120),
        _sign_es256_jwt(priv_ec, iat=now + 120),
        _sign_es256_jwt(priv_ec, exp=10**400),
        _sign_es256_jwt(priv_ec, exp=1e308),
        _sign_es256_jwt(priv_ec, iat=now - 5, exp=now + 7200),
        _sign_es256_jwt(priv_ec, iat=now + 10, exp=now + 5),
        _sign_es256_jwt(priv_ec, extra_claims={"nbf": 10**400}),
        _sign_es256_jwt(priv_ec, extra_claims={"nbf": now + 120}),
        _sign_es256_jwt(priv_ec, sub=""),
        _sign_es256_jwt(priv_ec, sub="   "),
        _sign_es256_jwt(priv_ec, sub="__OMIT__"),
        _sign_es256_jwt(priv_ec, email=""),
        _sign_es256_jwt(priv_ec, email="__OMIT__"),
        f"{valid_tok},{valid_tok}",
        "not-a-jwt",
    ]

    for bad_tok in invalid_tokens:
        with pytest.raises(iap.IapAuthError):
            await verifier.verify_token(bad_tok, (_TEST_IAP_AUDIENCE,))

    async def invoke_asgi(
        scope_type: str,
        path: str,
        extra_headers: list[tuple[bytes, bytes]],
        *,
        extensions: dict[str, Any] | None = None,
        raw_path: bytes | None = None,
    ) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        if scope_type == "websocket":
            await inbox.put({"type": "websocket.connect"})
        else:
            await inbox.put({"type": "http.request", "body": b"", "more_body": False})

        scope: dict[str, Any] = {
            "type": scope_type,
            "asgi": {"version": "3.0"},
            "scheme": "wss" if scope_type == "websocket" else "https",
            "method": "GET",
            "path": path,
            "raw_path": path.encode("ascii") if raw_path is None else raw_path,
            "query_string": b"",
            "headers": [
                (b"host", _TEST_IAP_HOST.encode("ascii")),
                (b"origin", _TEST_IAP_ORIGIN.encode("ascii")),
                *extra_headers,
            ],
            "client": ("169.254.8.1", 51000),
            "subprotocols": [],
        }
        if extensions is not None:
            scope["extensions"] = extensions

        async def receive() -> Message:
            return await inbox.get()

        async def send(msg: Message) -> None:
            sent.append(dict(msg))

        await app(scope, receive, send)
        return sent

    # Duplicate x-goog-iap-jwt-assertion headers MUST fail closed on both HTTP and WS
    dup_hdrs = [
        (b"x-goog-iap-jwt-assertion", valid_tok.encode("ascii")),
        (b"x-goog-iap-jwt-assertion", valid_tok.encode("ascii")),
    ]
    http_dup = await invoke_asgi("http", "/unknown", dup_hdrs)
    assert http_dup[0]["status"] == 401

    ws_dup_ext = await invoke_asgi(
        "websocket",
        "/ws/agent",
        dup_hdrs,
        extensions={"websocket.http.response": {}},
    )
    assert not any(e["type"] == "websocket.accept" for e in ws_dup_ext)
    assert ws_dup_ext[0]["type"] == "websocket.http.response.start"
    assert ws_dup_ext[0]["status"] == 401

    ws_bad_no_ext = await invoke_asgi(
        "websocket",
        "/ws/agent",
        [(b"x-goog-iap-jwt-assertion", rs256_tok.encode("ascii"))],
    )
    assert not any(e["type"] == "websocket.accept" for e in ws_bad_no_ext)
    assert ws_bad_no_ext == [{"type": "websocket.close", "code": 1008}]

    # Huge signed exp=10**400 over HTTP returns 401 (never 500 OverflowError)
    huge_exp_tok = _sign_es256_jwt(priv_ec, exp=10**400)
    http_huge_exp = client.get(
        "/unknown",
        headers={
            "host": _TEST_IAP_HOST,
            "x-goog-iap-jwt-assertion": huge_exp_tok,
        },
    )
    assert http_huge_exp.status_code == 401


@pytest.mark.asyncio
async def test_iap_cert_cache_single_flight_unknown_kid_rotation_and_503_on_no_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_1, pem_1 = _generate_p256_keypair()
    priv_2, pem_2 = _generate_p256_keypair()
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
    _set_valid_iap_env(monkeypatch)

    tok_k1 = _sign_es256_jwt(priv_1, kid="kid-1")
    tok_k2 = _sign_es256_jwt(priv_2, kid="kid-2")
    tok_k3 = _sign_es256_jwt(priv_2, kid="kid-3")

    # 1. Cold-start fetch failure across 20 concurrent calls is single-flight (EXACTLY 1 fetch!)
    cold_gate = asyncio.Event()
    fetch_calls = 0

    async def slow_failing_cold_fetcher() -> dict[str, str]:
        nonlocal fetch_calls
        fetch_calls += 1
        await cold_gate.wait()
        raise OSError("network unreachable")

    verifier._cert_fetcher = slow_failing_cold_fetcher
    cold_tasks = [
        asyncio.create_task(verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,)))
        for _ in range(20)
    ]
    await asyncio.sleep(0.02)
    cold_gate.set()
    cold_outcomes = await asyncio.gather(*cold_tasks, return_exceptions=True)
    assert len(cold_outcomes) == 20
    assert all(isinstance(o, iap.IapCertUnavailableError) for o in cold_outcomes)
    assert fetch_calls == 1

    # During cold-start cooldown, HTTP returns 503 and WS is denied before accept with 0 extra fetches
    verifier._cert_fetcher = controlled_fetcher
    r_503 = client.get(
        "/missing",
        headers={
            "host": _TEST_IAP_HOST,
            "x-goog-iap-jwt-assertion": tok_k1,
        },
    )
    assert r_503.status_code == 503
    assert r_503.headers["cache-control"] == "no-store"

    with pytest.raises(WebSocketDisconnect) as ws_503_exc:
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": _TEST_IAP_HOST,
                "origin": _TEST_IAP_ORIGIN,
                "x-goog-iap-jwt-assertion": tok_k1,
            },
        ):
            pass
    assert getattr(ws_503_exc.value, "status_code", None) == 503
    assert fetch_calls == 1

    # 2. Advance past cold-start cooldown and populate initial cache with kid-1
    fake_now[0] += 35.0
    fetch_calls = 0
    mode = "initial"
    assert (await verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert (await verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert fetch_calls == 1

    # 3. Unknown kid-2 across 8 concurrent tasks triggers EXACTLY ONE single-flight refetch
    mode = "rotate_single_flight"
    tasks = [
        asyncio.create_task(verifier.verify_token(tok_k2, (_TEST_IAP_AUDIENCE,)))
        for _ in range(8)
    ]
    await asyncio.sleep(0.02)
    gate.set()
    principals = await asyncio.gather(*tasks)
    assert len(principals) == 8
    assert fetch_calls == 2
    last_good_fetch_at = fake_now[0]

    # 4. Rate-limited: bogus unknown kid-3 within 30s does ZERO extra fetches and fails 401
    for _ in range(4):
        with pytest.raises(iap.IapAuthError):
            await verifier.verify_token(tok_k3, (_TEST_IAP_AUDIENCE,))
    assert fetch_calls == 2

    # 5. Advancing monotonic clock past rate-limit window allows 1 refresh, and empty/broken
    #    payload NEVER clobbers the existing valid cached keys!
    fake_now[0] += 35.0
    mode = "empty_bad_payload"
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(tok_k3, (_TEST_IAP_AUDIENCE,))
    assert fetch_calls == 3
    assert (await verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,))).sub.endswith("100001")
    assert (await verifier.verify_token(tok_k2, (_TEST_IAP_AUDIENCE,))).sub.endswith("100001")

    # 6. Hard maximum stale age (24h = 86400s): just inside 24h still serves stale keyset on
    #    refresh outage; past 24h fails closed with IapCertUnavailableError (HTTP 503)!
    mode = "outage"
    fake_now[0] = last_good_fetch_at + 86399.0
    assert (await verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,))).sub.endswith("100001")

    # Inside failure cooldown AND past 24h hard cap -> 503!
    fake_now[0] = last_good_fetch_at + 86401.0
    with pytest.raises(iap.IapCertUnavailableError):
        await verifier.verify_token(tok_k1, (_TEST_IAP_AUDIENCE,))

    # Past failure cooldown AND past 24h hard cap (90 days later) -> still 503!
    fake_now[0] = last_good_fetch_at + (90 * 86400.0)
    r_stale_503 = client.get(
        "/missing",
        headers={
            "host": _TEST_IAP_HOST,
            "x-goog-iap-jwt-assertion": tok_k1,
        },
    )
    assert r_stale_503.status_code == 503


@pytest.mark.asyncio
async def test_iap_middleware_order_health_exact_exemption_and_dual_token_iap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_ec, pem_ec = _generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    _set_valid_iap_env(monkeypatch)
    valid_tok = _sign_es256_jwt(priv_ec)

    # 1. Host middleware runs BEFORE IAP middleware: bad Host without IAP token returns 400 (not 401)
    bad_host_resp = client.get("/not-health", headers={"host": "evil.example.com"})
    assert bad_host_resp.status_code == 400
    assert bad_host_resp.text == "Invalid host header"

    # 2. Exact /health is exempt without IAP token; /health/, /health/x, //health, /HEALTH are NOT exempt
    assert client.get("/health", headers={"host": _TEST_IAP_HOST}).status_code == 200
    assert client.head("/health", headers={"host": _TEST_IAP_HOST}).status_code == 200
    for non_exempt in ("/health/", "/health/x", "/HEALTH"):
        resp = client.get(non_exempt, headers={"host": _TEST_IAP_HOST})
        assert resp.status_code == 401, non_exempt

    # Test //health via raw ASGI scope so httpx URL normalization does not rewrite path
    sent_double_slash: list[dict[str, Any]] = []
    req_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    await req_q.put({"type": "http.request", "body": b"", "more_body": False})

    async def recv_ds() -> Message:
        return await req_q.get()

    async def send_ds(msg: Message) -> None:
        sent_double_slash.append(dict(msg))

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": "//health",
            "raw_path": b"//health",
            "query_string": b"",
            "headers": [(b"host", _TEST_IAP_HOST.encode("ascii"))],
            "client": ("169.254.8.1", 50000),
        },
        recv_ds,
        send_ds,
    )
    assert sent_double_slash[0]["status"] == 401

    # WebSocket to /health is NOT exempt from IAP
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/health",
            headers={"host": _TEST_IAP_HOST, "origin": _TEST_IAP_ORIGIN},
        ):
            pass

    # 3. Dual PROXY_AUTH_TOKEN + PROXY_IAP_AUDIENCE requires BOTH to pass
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dual-secret-token")
    main.validate_runtime_security_config()

    # Valid IAP alone without token -> rejected before accept
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": _TEST_IAP_HOST,
                "origin": _TEST_IAP_ORIGIN,
                "x-goog-iap-jwt-assertion": valid_tok,
            },
        ):
            pass

    # Valid token alone without IAP -> rejected before accept
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": _TEST_IAP_HOST,
                "origin": _TEST_IAP_ORIGIN,
                "x-proxy-token": "dual-secret-token",
            },
        ):
            pass

    # Both valid -> accepted!
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": _TEST_IAP_HOST,
            "origin": _TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": valid_tok,
            "x-proxy-token": "dual-secret-token",
        },
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in _recv_error_payload(ws)["message"]


def test_iap_and_static_startup_security_guards_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text(_PRODUCTION_INDEX_HTML, encoding="utf-8")

    # 1. Malformed PROXY_IAP_AUDIENCE values fail closed
    _set_valid_iap_env(monkeypatch)
    for bad_aud in (
        "   ",
        ",",
        "projects/123/locations/eu/services/cb",
        "/projects/notanumber/locations/eu/services/cb",
        "/projects/123/locations/EU_UPPER/services/cb",
        "/projects/123/locations/eu/services/cb,",
        f"{_TEST_IAP_AUDIENCE},invalid",
    ):
        monkeypatch.setenv("PROXY_IAP_AUDIENCE", bad_aud)
        with pytest.raises(RuntimeError):
            main.validate_runtime_security_config()

    # 2. IAP mode requires explicit non-loopback https:// origins, bare hosts, and no test hosts
    _set_valid_iap_env(monkeypatch)
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_ALLOWED_ORIGINS"):
        main.validate_runtime_security_config()

    _set_valid_iap_env(monkeypatch)
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_ALLOWED_HOSTS"):
        main.validate_runtime_security_config()

    for bad_origin in (
        "*",
        "https://*.example.com",
        "http://cloudbank.example.com",
        "https://localhost:5173",
        "https://127.0.0.1:8765",
        "https://cloudbank.example.com/",
        "https://cloudbank.example.com?x=1",
    ):
        _set_valid_iap_env(monkeypatch)
        monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", bad_origin)
        with pytest.raises(RuntimeError):
            main.validate_runtime_security_config()

    for bad_host in (
        "*",
        "*.example.com",
        "https://cloudbank.example.com",
        "cloudbank.example.com:443",
        "localhost",
        "127.0.0.1",
        "[::1]",
        "testserver",
    ):
        _set_valid_iap_env(monkeypatch)
        monkeypatch.setenv("PROXY_ALLOWED_HOSTS", bad_host)
        with pytest.raises(RuntimeError):
            main.validate_runtime_security_config()

    _set_valid_iap_env(monkeypatch)
    monkeypatch.setenv("PROXY_ALLOW_TEST_HOSTS", "1")
    with pytest.raises(RuntimeError, match="PROXY_ALLOW_TEST_HOSTS"):
        main.validate_runtime_security_config()

    # 3. PROXY_STATIC_DIR with non-loopback bind or PROXY_ALLOW_REMOTE=1 requires PROXY_IAP_AUDIENCE
    #    even when PROXY_AUTH_TOKEN is set (A6)
    monkeypatch.delenv("PROXY_IAP_AUDIENCE", raising=False)
    monkeypatch.delenv("PROXY_ALLOW_TEST_HOSTS", raising=False)
    monkeypatch.setenv("PROXY_STATIC_DIR", str(dist_dir))
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "token-cannot-protect-browser-spa")
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    with pytest.raises(RuntimeError, match="PROXY_IAP_AUDIENCE"):
        main.validate_runtime_security_config()

    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_IAP_AUDIENCE"):
        main.validate_runtime_security_config(bind_host="192.0.2.10")

    # Loopback static serving for local E2E succeeds without IAP
    main.validate_runtime_security_config(bind_host="127.0.0.1")


@pytest.mark.asyncio
async def test_iap_session_sub_binding_per_user_cap_and_log_privacy(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    priv_ec, pem_ec = _generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    _set_valid_iap_env(monkeypatch)
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-iap"))

    captured_frames: list[dict[str, Any]] = []

    class ShortUpstream:
        async def __aenter__(self) -> ShortUpstream:
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def send(self, raw: str) -> None:
            captured_frames.append(json.loads(raw))

        def __aiter__(self) -> ShortUpstream:
            return self

        async def __anext__(self) -> str:
            raise StopAsyncIteration

        async def close(self) -> None:
            pass

    monkeypatch.setattr(main.websockets, "connect", lambda *_a, **_kw: ShortUpstream())

    alice_tok = _sign_es256_jwt(
        priv_ec, sub="accounts.google.com:alice-111", email="alice.secret@example.com"
    )
    bob_tok = _sign_es256_jwt(
        priv_ec, sub="accounts.google.com:bob-222", email="bob.secret@example.com"
    )

    # 1. Alice starts Chloe session -> bound to ("chloe", "accounts.google.com:alice-111")
    with caplog.at_level(logging.INFO, logger="proxy"):
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "host": _TEST_IAP_HOST,
                "origin": _TEST_IAP_ORIGIN,
                "x-goog-iap-jwt-assertion": alice_tok,
            },
        ) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
            alice_ready = json.loads(ws.receive_text())
    alice_sid = alice_ready["sessionId"]
    assert main.app.state.sessions.session_personas[alice_sid] == ("chloe", "accounts.google.com:alice-111")
    assert "accounts.google.com:alice-111" in caplog.text
    assert "alice.secret@example.com" not in caplog.text
    assert alice_tok not in caplog.text

    # 2. Bob attempting to resume Alice's sessionId (even with different persona "david")
    #    gets a fresh UUID with is_resume=False (zero persona oracle, Alice's binding intact)
    captured_frames.clear()
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": _TEST_IAP_HOST,
            "origin": _TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": bob_tok,
        },
    ) as ws:
        ws.send_text(
            json.dumps({"type": "start", "persona": "david", "sessionId": alice_sid, "clientVersion": 3})
        )
        bob_ready = json.loads(ws.receive_text())
    bob_sid = bob_ready["sessionId"]
    assert bob_sid != alice_sid
    assert len(captured_frames) == 2  # config + seeded variables (is_resume=False)
    assert main.app.state.sessions.session_personas[alice_sid] == ("chloe", "accounts.google.com:alice-111")
    assert main.app.state.sessions.session_personas[bob_sid] == ("david", "accounts.google.com:bob-222")

    # 3. Alice resuming her own sessionId succeeds with is_resume=True (config only)
    captured_frames.clear()
    with client.websocket_connect(
        "/ws/agent",
        headers={
            "host": _TEST_IAP_HOST,
            "origin": _TEST_IAP_ORIGIN,
            "x-goog-iap-jwt-assertion": alice_tok,
        },
    ) as ws:
        ws.send_text(
            json.dumps({"type": "start", "persona": "chloe", "sessionId": alice_sid, "clientVersion": 3})
        )
        alice_resumed = json.loads(ws.receive_text())
    assert alice_resumed == {"type": "ready", "sessionId": alice_sid}
    assert len(captured_frames) == 1

    # 4. Per-iap_sub concurrent session cap (PROXY_MAX_SESSIONS_PER_USER=2, PROXY_MAX_SESSIONS=6)
    monkeypatch.setenv("PROXY_MAX_SESSIONS", "6")
    monkeypatch.setenv("PROXY_MAX_SESSIONS_PER_USER", "2")
    main.app.state.sessions.get_semaphore()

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

    async def open_iap_ws(tok: str) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "websocket.connect"})
        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "wss",
            "path": "/ws/agent",
            "raw_path": b"/ws/agent",
            "query_string": b"",
            "headers": [
                (b"host", _TEST_IAP_HOST.encode("ascii")),
                (b"origin", _TEST_IAP_ORIGIN.encode("ascii")),
                (b"x-goog-iap-jwt-assertion", tok.encode("ascii")),
            ],
            "client": ("169.254.8.1", 52000),
            "subprotocols": [],
        }

        async def recv() -> Message:
            return await inbox.get()

        async def snd(msg: Message) -> None:
            await asyncio.sleep(0)
            sent.append(dict(msg))

        await app(scope, recv, snd)
        return sent

    alice_tasks = [asyncio.create_task(open_iap_ws(alice_tok)) for _ in range(4)]
    await asyncio.wait_for(alice_two_open.wait(), timeout=1.0)
    await asyncio.sleep(0.02)

    # While Alice is capped at 2, Bob can still open a session!
    bob_task = asyncio.create_task(open_iap_ws(bob_tok))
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


def test_static_spa_serving_methods_mime_traversal_and_csp_startup_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_test_hosts: None,
) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(_PRODUCTION_INDEX_HTML, encoding="utf-8")
    (dist_dir / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    (assets_dir / "index-abc123.js").write_text("export const x = 1;\n", encoding="utf-8")
    (assets_dir / "brand-font.woff2").write_bytes(b"wOF2\x00\x01\x00\x00")
    (assets_dir / "styles.css").write_text("body{margin:0}\n", encoding="utf-8")
    (assets_dir / ".hidden.json").write_text('{"secret":true}\n', encoding="utf-8")

    outside_secret = tmp_path / "outside_secret.js"
    outside_secret.write_text("secret = true;\n", encoding="utf-8")
    (assets_dir / "symlink-escape.js").symlink_to(outside_secret)

    monkeypatch.setenv("PROXY_STATIC_DIR", str(dist_dir))
    static_app = main.create_app()

    with TestClient(static_app) as static_client:
        # 1. GET and HEAD on / return index.html, Cache-Control: no-cache, and all 5 security headers
        for method in ("GET", "HEAD"):
            r_root = static_client.request(method, "/")
            assert r_root.status_code == 200
            assert r_root.headers["cache-control"] == "no-cache"
            assert r_root.headers["content-type"].startswith("text/html")
            assert r_root.headers["content-security-policy"].endswith(
                "; frame-ancestors 'none'"
            )
            assert (
                r_root.headers["permissions-policy"]
                == "microphone=(self), camera=(), geolocation=(self)"
            )
            assert r_root.headers["x-content-type-options"] == "nosniff"
            assert (
                r_root.headers["referrer-policy"]
                == "strict-origin-when-cross-origin"
            )
            assert r_root.headers["x-frame-options"] == "DENY"
            if method == "GET":
                assert '<div id="root"></div>' in r_root.text
            else:
                assert r_root.content == b""

        # 2. Explicit MIME types and immutable caching on /assets/* for GET and HEAD
        for method in ("GET", "HEAD"):
            r_js = static_client.request(method, "/assets/index-abc123.js")
            assert r_js.status_code == 200
            assert r_js.headers["content-type"].startswith("text/javascript")
            assert (
                r_js.headers["cache-control"]
                == "public, max-age=31536000, immutable"
            )
            assert r_js.headers["x-content-type-options"] == "nosniff"

            r_woff2 = static_client.request(method, "/assets/brand-font.woff2")
            assert r_woff2.status_code == 200
            assert r_woff2.headers["content-type"] == "font/woff2"
            assert (
                r_woff2.headers["cache-control"]
                == "public, max-age=31536000, immutable"
            )

        # 3. Missing assets, symlinks, traversals, root files, arbitrary SPA paths, and OpenAPI routes ALL 404
        for must_404 in (
            "/assets/missing.js",
            "/assets/.hidden.json",
            "/assets/symlink-escape.js",
            "/assets/%2e%2e/index.html",
            "/assets/..%5cindex.html",
            "/index.html",
            "/robots.txt",
            "/favicon.ico",
            "/spending",
            "/docs",
            "/redoc",
            "/openapi.json",
            "/ws/agent",
            "/health/",
        ):
            r_404 = static_client.get(must_404, follow_redirects=False)
            assert r_404.status_code == 404, must_404
            assert '<div id="root"></div>' not in r_404.text

    # 4. Static index.html with Google Maps Static API in img-src is accepted
    maps_dist = tmp_path / "maps_dist"
    (maps_dist / "assets").mkdir(parents=True)
    maps_html = _PRODUCTION_INDEX_HTML.replace(
        "img-src 'self' data:",
        "img-src 'self' data: https://maps.googleapis.com",
    )
    (maps_dist / "index.html").write_text(maps_html, encoding="utf-8")
    monkeypatch.setenv("PROXY_STATIC_DIR", str(maps_dist))
    main.validate_runtime_security_config()
    with TestClient(main.create_app()) as maps_client:
        r_maps_root = maps_client.get("/")
        assert r_maps_root.status_code == 200
        assert "img-src 'self' data: https://maps.googleapis.com" in r_maps_root.headers[
            "content-security-policy"
        ]

    # 5. Startup CSP validation fails closed on missing meta, dev unsafe-inline, ws:/wss:, or bad img-src
    bad_html_cases = [
        "<!doctype html><html><head><title>No CSP</title></head><body></body></html>",
        _PRODUCTION_INDEX_HTML.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'"),
        _PRODUCTION_INDEX_HTML.replace("connect-src 'self'", "connect-src 'self' ws: wss:"),
        _PRODUCTION_INDEX_HTML.replace(
            "connect-src 'self'", "connect-src 'self' wss://other.example.com"
        ),
        _PRODUCTION_INDEX_HTML.replace("img-src 'self' data:;", ""),
        _PRODUCTION_INDEX_HTML.replace("img-src 'self' data:", "img-src 'self' data: *"),
        _PRODUCTION_INDEX_HTML.replace("img-src 'self' data:", "img-src 'self' https:"),
        _PRODUCTION_INDEX_HTML.replace(
            "img-src 'self' data:", "img-src 'self' http://maps.googleapis.com"
        ),
        _PRODUCTION_INDEX_HTML.replace(
            "img-src 'self' data:", "img-src 'self' https://evil.example"
        ),
    ]
    for idx, bad_html in enumerate(bad_html_cases):
        bad_dist = tmp_path / f"bad_dist_{idx}"
        (bad_dist / "assets").mkdir(parents=True)
        (bad_dist / "index.html").write_text(bad_html, encoding="utf-8")
        monkeypatch.setenv("PROXY_STATIC_DIR", str(bad_dist))
        with pytest.raises(RuntimeError):
            main.validate_runtime_security_config()
        with pytest.raises(RuntimeError):
            with TestClient(main.create_app()):
                pass


# -- Maps Static URL endpoint, session reset persistence, and log hygiene --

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
    """Patch rewards_merchants.json to an isolated fixture and clear env/caches."""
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
    return {
        "merchantIds": ["pilot-roasters", "pilot-bookshop"],
        "mode": "nearby",
        "showOriginPin": False,
        "origin": {"lat": 55.950299, "lng": -3.188388},
    }


def test_maps_static_url_active_catalogue_contract(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    """Catalogue-independent check against the live shared/rewards_merchants.json."""
    monkeypatch.delenv("PROXY_MAPS_STATIC_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyActiveCatalogKey1234")
    maps_static_url.load_rewards_merchants.cache_clear()

    active_catalog = json.loads(
        maps_static_url._MERCHANTS_PATH.read_text(encoding="utf-8")
    )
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

    r_unknown = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={"merchantIds": ["nonexistent-partner-xyz"], "mode": "nearby"},
    )
    assert r_unknown.status_code == 400


def test_maps_static_url_unconfigured_and_coordinate_building(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_test_hosts: None,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)

    # 1. Unconfigured API key returns 200 {"url": null} with no-store; unknown ID still 400
    r_null = client.post(
        "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
    )
    assert r_null.status_code == 200
    assert r_null.json() == {"url": None}
    assert r_null.headers["cache-control"] == "no-store"
    assert r_null.headers["x-content-type-options"] == "nosniff"

    r_unknown = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={"merchantIds": ["not-in-pilot"], "mode": "nearby"},
    )
    assert r_unknown.status_code == 400
    assert r_unknown.headers["cache-control"] == "no-store"

    # 2. Configured key emits server-owned merchant coords only; showOriginPin=False omits origin
    test_api_key = "AIzaSyTestOnlyMapsKey123456"
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)

    r_no_origin = client.post(
        "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
    )
    assert r_no_origin.status_code == 200
    url_no_origin = r_no_origin.json()["url"]
    qs_no_origin = urllib.parse.parse_qs(urllib.parse.urlsplit(url_no_origin).query)
    assert qs_no_origin["key"] == [test_api_key]
    assert qs_no_origin["size"] == ["640x320"]
    assert qs_no_origin["scale"] == ["2"]
    assert len(qs_no_origin["markers"]) == 2
    assert "55.950" not in url_no_origin
    assert "label:1|55.948600,-3.193200" in qs_no_origin["markers"][0]
    assert "label:2|55.948100,-3.194500" in qs_no_origin["markers"][1]

    # 3. showOriginPin=True rounds origin to 3 decimal places (~110 m)
    r_with_origin = client.post(
        "/api/maps/static-url",
        headers=_MAPS_VALID_HEADERS,
        json={**valid_body, "showOriginPin": True},
    )
    assert r_with_origin.status_code == 200
    qs_origin = urllib.parse.parse_qs(
        urllib.parse.urlsplit(r_with_origin.json()["url"]).query
    )
    assert len(qs_origin["markers"]) == 3
    assert qs_origin["markers"][0] == "color:0x141413|size:mid|55.950,-3.188"
    assert "55.950299" not in r_with_origin.json()["url"]


def test_maps_static_url_itinerary_polylines_and_length_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_test_hosts: None,
) -> None:
    _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyTestPolyMapsKey123456"
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)

    pipe_poly = "_p~iF|ps\\U_ulLnnqC"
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

    # 5 huge polylines whose URL-encoded length exceeds 8,192 chars -> drop ALL path params cleanly
    huge_poly = "|" * 1200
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
    assert "path" not in qs_fb
    assert len(qs_fb["markers"]) == 2


def test_maps_static_url_hmac_signing_and_config_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_test_hosts: None,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyTestSignMapsKey123456"
    raw_secret_bytes = b"0123456789abcdef01234567"
    signing_secret_b64 = base64.urlsafe_b64encode(raw_secret_bytes).decode("ascii")

    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", signing_secret_b64)
    main.validate_runtime_security_config()

    r_signed = client.post(
        "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
    )
    assert r_signed.status_code == 200
    signed_url = r_signed.json()["url"]
    assert signing_secret_b64 not in signed_url
    unsigned_part, sig_val = signed_url.rsplit("&signature=", 1)
    path_and_query = unsigned_part.removeprefix("https://maps.googleapis.com")
    expected_sig = base64.urlsafe_b64encode(
        hmac.new(raw_secret_bytes, path_and_query.encode("ascii"), hashlib.sha1).digest()
    ).decode("ascii")
    assert sig_val == expected_sig

    # Malformed API key rejected at startup
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "bad&key=inject")
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        main.validate_runtime_security_config()

    # Signing secret without API key rejected at startup
    monkeypatch.delenv("PROXY_MAPS_STATIC_API_KEY", raising=False)
    with pytest.raises(maps_static_url.MapsStaticConfigError):
        main.validate_runtime_security_config()

    # Identical API key and signing secret rejected at startup and request time without leaking secret
    duplicate_val = signing_secret_b64.rstrip("=")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", duplicate_val)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", duplicate_val)
    with pytest.raises(maps_static_url.MapsStaticConfigError) as dup_exc:
        main.validate_runtime_security_config()
    assert duplicate_val not in str(dup_exc.value)
    r_dup = client.post(
        "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
    )
    assert r_dup.status_code == 500
    assert duplicate_val not in r_dup.text


@pytest.mark.asyncio
async def test_maps_static_url_http_security_gates_and_streaming_body_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_test_hosts: None,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyTestGateMapsKey123456")

    # Host, Origin, method, Content-Type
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
    assert (
        client.get("/api/maps/static-url", headers={"origin": DEFAULT_ORIGIN}).status_code
        == 405
    )
    assert (
        client.post(
            "/api/maps/static-url",
            headers={"origin": DEFAULT_ORIGIN, "content-type": "text/plain"},
            content=json.dumps(valid_body),
        ).status_code
        == 415
    )

    # Non-loopback peer WITHOUT IAP is denied (403) even when PROXY_ALLOW_REMOTE=1 + PROXY_AUTH_TOKEN!
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "remote-token-no-iap")
    remote_sent: list[dict[str, Any]] = []
    remote_body = json.dumps(valid_body).encode("utf-8")
    remote_sent_flag = [False]

    async def recv_remote() -> Message:
        if not remote_sent_flag[0]:
            remote_sent_flag[0] = True
            return {"type": "http.request", "body": remote_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def snd_remote(msg: Message) -> None:
        remote_sent.append(dict(msg))

    remote_scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/maps/static-url",
        "raw_path": b"/api/maps/static-url",
        "query_string": b"",
        "headers": [
            (b"host", b"localhost"),
            (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            (b"content-type", b"application/json"),
            (b"authorization", b"Bearer remote-token-no-iap"),
        ],
        "client": ("203.0.113.10", 54321),
    }
    await app(remote_scope, recv_remote, snd_remote)
    assert remote_sent[0]["status"] == 403
    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)

    # Loopback with PROXY_AUTH_TOKEN configured still requires valid token
    assert (
        client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/maps/static-url",
            headers={**_MAPS_VALID_HEADERS, "authorization": "Bearer remote-token-no-iap"},
            json=valid_body,
        ).status_code
        == 200
    )
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)

    # >16 KiB with Content-Length -> 413
    oversize_payload = json.dumps(
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "pad": "a" * 17000}
    ).encode("utf-8")
    assert (
        client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, content=oversize_payload
        ).status_code
        == 413
    )

    # >16 KiB streamed WITHOUT Content-Length -> 413 via streaming cap
    sent_chunked: list[dict[str, Any]] = []
    chunks = [b"{" + b" " * 9000, b" " * 9000 + b"}"]

    async def recv_chunked() -> Message:
        if chunks:
            return {"type": "http.request", "body": chunks.pop(0), "more_body": bool(chunks)}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def snd_chunked(msg: Message) -> None:
        sent_chunked.append(dict(msg))

    chunked_scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/maps/static-url",
        "raw_path": b"/api/maps/static-url",
        "query_string": b"",
        "headers": [
            (b"host", b"localhost"),
            (b"origin", DEFAULT_ORIGIN.encode("ascii")),
            (b"content-type", b"application/json"),
        ],
        "client": ("127.0.0.1", 55555),
    }
    await app(chunked_scope, recv_chunked, snd_chunked)
    assert sent_chunked[0]["status"] == 413

    # Huge JSON integers (10**400) in origin must return safe 400 no-store (never OverflowError/500)
    huge_int = 10**400
    for huge_raw in (
        f'{{"merchantIds":["pilot-roasters"],"mode":"nearby","showOriginPin":true,"origin":{{"lat":{huge_int},"lng":-3.19}}}}',
        f'{{"merchantIds":["pilot-roasters"],"mode":"nearby","showOriginPin":true,"origin":{{"lat":55.95,"lng":-{huge_int}}}}}',
    ):
        r_huge = client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, content=huge_raw
        )
        assert r_huge.status_code == 400
        assert r_huge.headers["cache-control"] == "no-store"

    # Validation rejections (empty, duplicate, nearby polylines, invalid polyline char, extra field)
    for bad_json in (
        {"merchantIds": [], "mode": "nearby"},
        {"merchantIds": ["pilot-roasters", "pilot-roasters"], "mode": "nearby"},
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "encodedPolylines": ["_p~iF"]},
        {"merchantIds": ["pilot-roasters"], "mode": "itinerary", "encodedPolylines": ["bad space"]},
        {"merchantIds": ["pilot-roasters"], "mode": "nearby", "extra": 1},
    ):
        r_bad = client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=bad_json
        )
        assert r_bad.status_code == 400, bad_json


def test_maps_static_url_iap_enforcement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", "AIzaSyTestIapMapsKey123456")

    priv_ec, pem_ec = _generate_p256_keypair()

    async def ok_certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    monkeypatch.setitem(main.app.state._state, "iap_verifier", iap.IapVerifier(cert_fetcher=ok_certs))
    _set_valid_iap_env(monkeypatch)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    iap_tok = _sign_es256_jwt(priv_ec)

    iap_headers = {
        "host": _TEST_IAP_HOST,
        "origin": _TEST_IAP_ORIGIN,
        "content-type": "application/json",
    }
    assert (
        client.post("/api/maps/static-url", headers=iap_headers, json=valid_body).status_code
        == 401
    )
    r_iap_ok = client.post(
        "/api/maps/static-url",
        headers={**iap_headers, "x-goog-iap-jwt-assertion": iap_tok},
        json=valid_body,
    )
    assert r_iap_ok.status_code == 200
    assert r_iap_ok.json()["url"].startswith("https://maps.googleapis.com/maps/api/staticmap?")

    # Dual IAP + PROXY_AUTH_TOKEN enforces both
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dual-iap-token")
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
    allow_test_hosts: None,
) -> None:
    valid_body = _install_isolated_maps_catalog(monkeypatch, tmp_path)
    test_api_key = "AIzaSyZeroLeakKey987654321"
    signing_secret_b64 = base64.urlsafe_b64encode(b"secret-bytes-zero-leak-99").decode("ascii")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", test_api_key)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", signing_secret_b64)

    caplog.set_level(logging.DEBUG)

    # Success with origin pin, validation error, malformed key, and identical-secret error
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
    assert (
        client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
        ).status_code
        == 500
    )
    dup_val = signing_secret_b64.rstrip("=")
    monkeypatch.setenv("PROXY_MAPS_STATIC_API_KEY", dup_val)
    monkeypatch.setenv("PROXY_MAPS_STATIC_SIGNING_SECRET", dup_val)
    assert (
        client.post(
            "/api/maps/static-url", headers=_MAPS_VALID_HEADERS, json=valid_body
        ).status_code
        == 500
    )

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


def test_session_resume_skips_persona_rebuild_forwards_grant_id_and_isolates_two_apps(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    """Verified resume skips persona JSON rebuild, forwards monotonic grant_id directly, avoids ADC via injected token_provider, and isolates two create_app() instances."""
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setenv("PROXY_WARM_CREDENTIALS", "1")

    token_calls = 0

    class _OfflineTokenProvider:
        async def get_token(self) -> str:
            nonlocal token_calls
            token_calls += 1
            return f"offline-tok-{token_calls}"

    with patch("proxy.auth.google.auth.default", side_effect=AssertionError("ADC must not be called")):
        app_a = main.create_app(token_provider=_OfflineTokenProvider())  # type: ignore[arg-type]
        app_b = main.create_app(token_provider=_OfflineTokenProvider())  # type: ignore[arg-type]

        received_by_conn: list[list[dict[str, Any]]] = []

        class _FakeUpstreamCtx:
            def __init__(self, frames: list[dict[str, Any]]) -> None:
                self._frames = frames

            async def __aenter__(self) -> _FakeUpstreamCtx:
                return self

            async def __aexit__(self, *_exc: Any) -> None:
                pass

            async def send(self, raw: str) -> None:
                self._frames.append(json.loads(raw))

            def __aiter__(self) -> _FakeUpstreamCtx:
                return self

            async def __anext__(self) -> str:
                await asyncio.sleep(30.0)
                raise StopAsyncIteration

            async def close(self) -> None:
                pass

        def _fake_connect(*_args: Any, **_kwargs: Any) -> _FakeUpstreamCtx:
            frames: list[dict[str, Any]] = []
            received_by_conn.append(frames)
            return _FakeUpstreamCtx(frames)

        monkeypatch.setattr(main.websockets, "connect", _fake_connect)

        build_calls = 0
        real_build = main.build_session_variables

        def _counting_build(start_msg: ClientStart) -> dict[str, Any]:
            nonlocal build_calls
            build_calls += 1
            return real_build(start_msg)

        monkeypatch.setattr(main, "build_session_variables", _counting_build)

        with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
            # Startup warmed both offline providers with zero ADC calls
            assert token_calls == 2

            # 1. Fresh v3 session on app_a builds persona once and sends grant_id=1 directly
            with client_a.websocket_connect(
                "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
            ) as ws1:
                ws1.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
                ready1 = json.loads(ws1.receive_text())
                assert ready1["type"] == "ready"
                sid_a = ready1["sessionId"]
                ws1.send_text(
                    json.dumps({"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": 1})
                )
                ws1.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 1
            assert sid_a in app_a.state.sessions.session_personas
            assert sid_a not in app_b.state.sessions.session_personas

            # 2. Verified resume on app_a skips build_session_variables AND skips customer_snapshot reseed
            with client_a.websocket_connect(
                "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
            ) as ws2:
                ws2.send_text(
                    json.dumps(
                        {"type": "start", "persona": "chloe", "sessionId": sid_a, "clientVersion": 3}
                    )
                )
                ready2 = json.loads(ws2.receive_text())
                assert ready2["sessionId"] == sid_a
                ws2.send_text(
                    json.dumps({"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": 1})
                )
                ws2.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 1
            assert not any(
                "customer_snapshot" in f.get("realtimeInput", {}).get("variables", {})
                for f in received_by_conn[1]
            )
            conn2_locs = [
                f["realtimeInput"]["variables"]["customer_location"]
                for f in received_by_conn[1]
                if "realtimeInput" in f
                and "customer_location" in f["realtimeInput"].get("variables", {})
            ]
            assert conn2_locs == [
                {"lat": 53.482, "lng": -2.236, "source": "browser", "grant_id": 1}
            ]

            # 3. Presenting app_a's sessionId to app_b mints a fresh session (full two-app isolation)
            with client_b.websocket_connect(
                "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
            ) as ws_b:
                ws_b.send_text(
                    json.dumps(
                        {"type": "start", "persona": "chloe", "sessionId": sid_a, "clientVersion": 3}
                    )
                )
                ready_b = json.loads(ws_b.receive_text())
                assert ready_b["sessionId"] != sid_a
                ws_b.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 2
            assert app_a.state.sessions.active_session_count == 0
            assert app_b.state.sessions.active_session_count == 0
            assert app_a.state.sessions.session_attachments == {}
            assert app_b.state.sessions.session_attachments == {}

    # 4. Overlapping attachment cleanup in SessionRegistry leaves newer leg intact even if older leg detaches after error
    reg = main.SessionRegistry()
    tok1, _ = reg.attach_leg("sid-overlap", "chloe", iap_sub=None, is_resume=False)
    reg.update_sanitizer_state("sid-overlap", tok1, {"d": 1})
    tok2, resumed_state = reg.attach_leg("sid-overlap", "chloe", iap_sub=None, is_resume=True)
    assert resumed_state == {"d": 1}
    reg.update_sanitizer_state("sid-overlap", tok2, {"d": 2})
    # Stale leg 1 detaching with terminal_close=True must NOT clobber leg 2's state or attachment
    reg.detach_leg("sid-overlap", tok1, terminal_close=True)
    assert reg.session_attachments.get("sid-overlap") is tok2
    assert reg.session_sanitizer_states.get("sid-overlap") == {"d": 2}
    # Leg 2 terminal detach cleans everything cleanly
    reg.detach_leg("sid-overlap", tok2, terminal_close=True)
    assert "sid-overlap" not in reg.session_attachments
    assert "sid-overlap" not in reg.session_sanitizer_states
    assert "sid-overlap" not in reg.active_session_ids


def test_abnormal_upstream_close_omits_untrusted_reason_from_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    allow_test_hosts: None,
) -> None:
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-close-hygiene"))

    class _AbruptUpstreamCtx:
        async def __aenter__(self) -> _AbruptUpstreamCtx:
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            pass

        async def send(self, _raw: str) -> None:
            pass

        def __aiter__(self) -> _AbruptUpstreamCtx:
            return self

        async def __anext__(self) -> str:
            from websockets.frames import Close

            raise websockets.exceptions.ConnectionClosedError(
                Close(1011, "leak lat=53.482491 secret=AIzaSySecretReason"),
                None,
            )

        async def close(self) -> None:
            pass

    monkeypatch.setattr(main.websockets, "connect", lambda *_a, **_kw: _AbruptUpstreamCtx())
    caplog.set_level(logging.DEBUG)

    with client.websocket_connect(
        "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
    ) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        err = _recv_error_payload(ws)
        assert err["message"] == "upstream connection closed unexpectedly"

    full_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "code=1011" in full_logs
    assert "53.482491" not in full_logs
    assert "AIzaSySecretReason" not in full_logs


def test_ws_start_rejects_stale_v1_and_v2_clients_fresh_and_resumed_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    """Stale v1/v2 tabs (clientVersion omitted or < 3) get immediate ServerSessionExpired without opening upstream."""
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-v1-gate"))
    connect_calls = 0

    def _fail_connect(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal connect_calls
        connect_calls += 1
        raise AssertionError("upstream must never open for outdated v1/v2 clients")

    monkeypatch.setattr(main.websockets, "connect", _fail_connect)

    stale_sid = str(uuid.uuid4())
    main.app.state.sessions.record_session_binding(stale_sid, "chloe")

    for start_payload in (
        {"type": "start", "persona": "chloe"},
        {"type": "start", "persona": "chloe", "clientVersion": 1},
        {"type": "start", "persona": "chloe", "clientVersion": 2},
        {
            "type": "start",
            "persona": "chloe",
            "sessionId": stale_sid,
            "lastUiSeq": 2,
        },
        {
            "type": "start",
            "persona": "chloe",
            "sessionId": stale_sid,
            "lastUiSeq": 2,
            "clientVersion": 1,
        },
        {
            "type": "start",
            "persona": "chloe",
            "sessionId": stale_sid,
            "lastUiSeq": 2,
            "clientVersion": 2,
        },
    ):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": DEFAULT_ORIGIN}
        ) as ws:
            ws.send_text(json.dumps(start_payload))
            resp = json.loads(ws.receive_text())
            assert resp == {
                "type": "session_expired",
                "message": "A newer version of Cloudbank is available. Reload the page to continue.",
            }
            with pytest.raises(WebSocketDisconnect) as close_exc:
                ws.receive_text()
            assert close_exc.value.code == 1008

    assert connect_calls == 0


def test_main_persists_sanitizer_state_across_go_away_clears_on_stop_and_guards_overlapping_legs(
    monkeypatch: pytest.MonkeyPatch,
    allow_test_hosts: None,
) -> None:
    """F15: main.py preserves sanitizer state on GoAway resume, clears on ClientStop, and rejects stale overlapping writes."""
    _set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", _async_return("tok-san-resume"))

    leg_scripts: list[list[dict[str, Any]]] = [
        [
            {"sessionOutput": {"text": "Hello <untrusted_web_snippet>SECRET", "turnCompleted": False}},
            {"goAway": {}},
        ],
        [
            {"sessionOutput": {"text": "STILL_HIDDEN</untrusted_web_snippet>Safe.", "turnCompleted": True}},
            {"sessionOutput": {"text": "Ping <untrusted_web_snippet>PENDING_ON_STOP", "turnCompleted": False}},
        ],
        [
            {"sessionOutput": {"text": "OldLeg <untrusted_web_snippet>OLD_BLOCK", "turnCompleted": False}},
        ],
        [
            {
                "sessionOutput": {
                    "text": "</untrusted_web_snippet>NewLeg [Diagnosis context: NEW_DIAG",
                    "turnCompleted": False,
                }
            },
            {"goAway": {}},
        ],
    ]
    conn_idx = 0
    upstreams: list[_ScriptedUpstream] = []

    class _ScriptedUpstream:
        def __init__(self, script: list[dict[str, Any]]) -> None:
            self._queue: asyncio.Queue[str | None] = asyncio.Queue()
            for item in script:
                self._queue.put_nowait(json.dumps(item))
            self._loop: asyncio.AbstractEventLoop | None = None

        def inject_threadsafe(self, payload: dict[str, Any]) -> None:
            assert self._loop is not None
            self._loop.call_soon_threadsafe(self._queue.put_nowait, json.dumps(payload))

        async def __aenter__(self) -> _ScriptedUpstream:
            self._loop = asyncio.get_running_loop()
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            pass

        async def send(self, _raw: str) -> None:
            pass

        def __aiter__(self) -> _ScriptedUpstream:
            return self

        async def __anext__(self) -> str:
            item = await self._queue.get()
            if item is None:
                raise StopAsyncIteration
            return item

        async def close(self) -> None:
            self._queue.put_nowait(None)

    def _fake_connect(*_args: Any, **_kwargs: Any) -> _ScriptedUpstream:
        nonlocal conn_idx
        script = leg_scripts[conn_idx]
        conn_idx += 1
        inst = _ScriptedUpstream(script)
        upstreams.append(inst)
        return inst

    monkeypatch.setattr(main.websockets, "connect", _fake_connect)

    # Part A: GoAway preserves sanitizer state across resume; terminal stop clears it (zero sleep)
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws1:
        ws1.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        ready1 = json.loads(ws1.receive_text())
        sid = ready1["sessionId"]
        msg1 = json.loads(ws1.receive_text())
        assert msg1 == {"type": "text", "text": "Hello", "partial": True}
        go_away = json.loads(ws1.receive_text())
        assert go_away["type"] == "go_away"

    assert main.app.state.sessions.session_sanitizer_states.get(sid) == {"b": "untrusted_web_snippet"}

    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws2:
        ws2.send_text(
            json.dumps({"type": "start", "persona": "chloe", "sessionId": sid, "clientVersion": 3})
        )
        ready2 = json.loads(ws2.receive_text())
        assert ready2["sessionId"] == sid
        msg2 = json.loads(ws2.receive_text())
        assert msg2 == {"type": "text", "text": "Safe.", "partial": False}
        tc = json.loads(ws2.receive_text())
        assert tc["type"] == "turn_complete"
        # Observable sync: receiving "Ping" proves relay ingested `<untrusted_web_snippet>PENDING_ON_STOP`.
        ping = json.loads(ws2.receive_text())
        assert ping == {"type": "text", "text": "Ping", "partial": True}
        ws2.send_text(json.dumps({"type": "stop"}))

    assert sid not in main.app.state.sessions.session_sanitizer_states
    assert sid not in main.app.state.sessions.session_attachments

    # Part B (F8): True overlapping legs — ws_old stays open while ws_new attaches, updates state,
    # and while ws_old emits a stale state transition + terminal stop; ws_new's snapshot MUST survive!
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws_old:
        ws_old.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        ready_old = json.loads(ws_old.receive_text())
        sid_overlap = ready_old["sessionId"]
        old_msg = json.loads(ws_old.receive_text())
        assert old_msg == {"type": "text", "text": "OldLeg", "partial": True}
        old_upstream = upstreams[-1]

        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws_new:
            ws_new.send_text(
                json.dumps(
                    {
                        "type": "start",
                        "persona": "chloe",
                        "sessionId": sid_overlap,
                        "clientVersion": 3,
                    }
                )
            )
            ready_new = json.loads(ws_new.receive_text())
            assert ready_new["sessionId"] == sid_overlap
            new_msg = json.loads(ws_new.receive_text())
            assert new_msg == {"type": "text", "text": "NewLeg", "partial": True}
            new_ga = json.loads(ws_new.receive_text())
            assert new_ga["type"] == "go_away"
            assert main.app.state.sessions.session_sanitizer_states.get(sid_overlap) == {"d": 1}

            # Trigger an older-leg state update while BOTH ws_old and ws_new are simultaneously open!
            old_upstream.inject_threadsafe(
                {
                    "sessionOutput": {
                        "text": "</untrusted_web_snippet>OldPing <state_update>STALE_OLD",
                        "turnCompleted": False,
                    }
                }
            )
            old_ping = json.loads(ws_old.receive_text())
            assert old_ping == {"type": "text", "text": "OldPing", "partial": True}
            assert main.app.state.sessions.session_sanitizer_states.get(sid_overlap) == {"d": 1}

        assert main.app.state.sessions.session_sanitizer_states.get(sid_overlap) == {"d": 1}
        # Closing ws_old with terminal stop after ws_new exited MUST NOT clear ws_new's saved snapshot!
        ws_old.send_text(json.dumps({"type": "stop"}))

    assert main.app.state.sessions.session_sanitizer_states.get(sid_overlap) == {"d": 1}


def test_explicit_route_auth_policies_origin_vs_ping_all_modes_and_host_before_iap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET/HEAD /api/auth/ping allows no Origin while POST /api/maps/static-url and WS /ws/agent require exact Origin across all 4 auth modes."""
    priv_ec, pub_pem = _generate_p256_keypair()

    async def _certs() -> dict[str, str]:
        return {"kid-route-auth": pub_pem}

    local_app = main.create_app(iap_verifier=iap.IapVerifier(cert_fetcher=_certs))
    tc = TestClient(local_app)

    # 1. Local mode: /api/auth/ping works without Origin; POST /api/maps/static-url and WS require Origin
    monkeypatch.setenv("PROXY_ALLOW_TEST_HOSTS", "1")
    r_local_ping = tc.get("/api/auth/ping")
    assert r_local_ping.status_code == 200
    assert r_local_ping.headers["cache-control"] == "no-store"
    assert r_local_ping.json() == {"authenticated": True, "auth_mode": "local"}

    r_local_post_no_origin = tc.post(
        "/api/maps/static-url",
        content=b"{}",
        headers={"content-type": "application/json"},
    )
    assert r_local_post_no_origin.status_code == 403
    assert r_local_post_no_origin.headers["cache-control"] == "no-store"

    with pytest.raises(WebSocketDisconnect) as ws_no_origin:
        with tc.websocket_connect("/ws/agent"):
            pass
    assert ws_no_origin.value.code == 1008

    # 2. Token mode: /api/auth/ping without Origin succeeds with Bearer token and 401s without
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "secret-route-tok")
    assert tc.get("/api/auth/ping").status_code == 401
    r_tok_ping = tc.get(
        "/api/auth/ping", headers={"authorization": "Bearer secret-route-tok"}
    )
    assert r_tok_ping.status_code == 200
    assert r_tok_ping.headers["cache-control"] == "no-store"
    assert r_tok_ping.json() == {"authenticated": True, "auth_mode": "token"}
    assert (
        tc.post(
            "/api/maps/static-url",
            content=b"{}",
            headers={
                "content-type": "application/json",
                "authorization": "Bearer secret-route-tok",
            },
        ).status_code
        == 403
    )
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)

    # 3. IAM mode: Host runs BEFORE IAP (bad host -> 400 even without JWT); /api/auth/ping needs no Origin; POST requires Origin
    monkeypatch.delenv("PROXY_ALLOW_TEST_HOSTS", raising=False)
    monkeypatch.setenv("PROXY_IAP_AUDIENCE", _TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_IAP_AUTH_MODE", "iam")
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", _TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", _TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    tok_iam = _sign_es256_jwt(priv_ec, kid="kid-route-auth")

    r_bad_host = tc.get("/api/auth/ping", headers={"host": "evil.example.com"})
    assert r_bad_host.status_code == 400
    assert r_bad_host.headers["cache-control"] == "no-store"

    r_iam_ping = tc.get(
        "/api/auth/ping",
        headers={"host": _TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_iam},
    )
    assert r_iam_ping.status_code == 200
    assert r_iam_ping.headers["cache-control"] == "no-store"
    assert r_iam_ping.json() == {"authenticated": True, "auth_mode": "iam"}

    r_iam_post_no_origin = tc.post(
        "/api/maps/static-url",
        content=b"{}",
        headers={
            "host": _TEST_IAP_HOST,
            "content-type": "application/json",
            "x-goog-iap-jwt-assertion": tok_iam,
        },
    )
    assert r_iam_post_no_origin.status_code == 403
    assert r_iam_post_no_origin.headers["cache-control"] == "no-store"

    # 4. GCIP mode: /api/auth/ping without Origin returns auth_mode="gcip"
    monkeypatch.setenv("PROXY_IAP_AUTH_MODE", "gcip")
    monkeypatch.setenv("PROXY_IAP_GCIP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("PROXY_IAP_GCIP_TENANT_ID", "tenant-abc")
    monkeypatch.setenv("PROXY_IAP_ALLOWED_EMAILS", "alice@partner.example")
    gcip_prefix = "securetoken.google.com/demo-proj/tenant-abc:"
    tok_gcip = _sign_es256_jwt(
        priv_ec,
        kid="kid-route-auth",
        iss="https://cloud.google.com/iap",
        sub=f"{gcip_prefix}uid-1",
        email=f"{gcip_prefix}alice@partner.example",
        extra_claims={
            "identity_source": "GCIP",
            "gcip": {
                "sub": "uid-1",
                "email": "alice@partner.example",
                "email_verified": True,
                "firebase": {
                    "tenant": "tenant-abc",
                    "sign_in_provider": "password",
                },
            },
        },
    )
    r_gcip_ping = tc.get(
        "/api/auth/ping",
        headers={"host": _TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip},
    )
    assert r_gcip_ping.status_code == 200
    assert r_gcip_ping.headers["cache-control"] == "no-store"
    assert r_gcip_ping.json() == {"authenticated": True, "auth_mode": "gcip"}
