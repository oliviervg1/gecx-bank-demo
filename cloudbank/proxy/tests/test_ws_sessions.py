"""WebSocket session binding, persona seeding, resume, semaphore caps, binary frames, and real-socket tests."""
from __future__ import annotations

import asyncio
import copy
import http
import json
import logging
import threading
import uuid
from typing import Any
from unittest.mock import patch

import pytest
import websockets
import websockets.asyncio.server
import websockets.datastructures
import websockets.exceptions
import websockets.http11
from starlette.websockets import WebSocketDisconnect

from conftest import (
    DEFAULT_ORIGIN,
    EVEN_PCM_B64,
    LoopbackTestClient,
    StubUpstream,
    async_return,
    invoke_asgi,
    recv_error_payload,
    set_valid_gcp_env,
    sync_settings,
)
from proxy import config, main, sessions
from proxy.config import build_session_variables, validate_persona_snapshot
from proxy.main import app
from proxy.protocol import MAX_CLIENT_FRAME_BYTES, ClientStart

client = LoopbackTestClient(app)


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

        built_a["customer_snapshot"]["user"]["first_name"] = "Mutated"
        built_b = build_session_variables(
            ClientStart(type="start", persona=pid, timeOfDay="morning", demoDate="2026-12-01")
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
def test_rejects_invalid_demo_date_without_leaking_schema_internals(bad_date: str) -> None:
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "demoDate": bad_date}))
        err = recv_error_payload(ws)
    assert err == {"type": "error", "message": "invalid demoDate", "field": "demoDate"}


def test_validate_persona_snapshot_rejects_adversarial_mutations(
    persona_snapshots: dict[str, dict[str, Any]],
) -> None:
    def _mut(fn: Any) -> dict[str, Any]:
        snap = copy.deepcopy(persona_snapshots["chloe"])
        fn(snap)
        return snap

    oversize_snapshot = _mut(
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
    adversarial_cases: list[Any] = [
        "not-an-object",
        _mut(lambda s: s["user"].pop("first_name")),
        _mut(lambda s: s["user"].update({"first_name": "Chloe\n"})),
        _mut(lambda s: s["user"].update({"first_name": "<img src=x>"})),
        _mut(lambda s: s["accounts"].pop("current")),
        _mut(lambda s: s["accounts"].pop("savings")),
        _mut(lambda s: s.update({"transactions": "not-a-list"})),
        _mut(lambda s: s["accounts"]["mortgage"].update({"fixed_until": "2027-02-29"})),
        _mut(lambda s: s["accounts"]["current"].update({"balance_pence": float("nan")})),
        oversize_snapshot,
    ]
    for bad_snap in adversarial_cases:
        with pytest.raises(config.VariableValidationError) as exc_info:
            validate_persona_snapshot(bad_snap, persona="chloe")
        assert exc_info.value.field == "customer_snapshot"


def test_session_binding_resume_and_persona_swap_rejection(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    set_valid_gcp_env(monkeypatch)
    captured_upstream_frames: list[dict[str, Any]] = []
    injected_upstream_frames: list[str] = []

    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-eu"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: StubUpstream(
            frames=injected_upstream_frames, captured=captured_upstream_frames
        ),
    )

    for hostile in (
        "../../../other-project/sessions/steal",
        "not-a-uuid",
        "3f1c8a2e-9b47-4d6a-8e21-5c7b0d9f4a13\n",
        "{3f1c8a2e-9b47-4d6a-8e21-5c7b0d9f4a13}",
    ):
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe", "sessionId": hostile}))
            err = recv_error_payload(ws)
        assert err == {"type": "error", "message": "invalid sessionId", "field": "sessionId"}
    assert captured_upstream_frames == []

    with caplog.at_level(logging.INFO, logger="proxy"):
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
            ready = json.loads(ws.receive_text())
    assert "cloudbank-demo-01" not in caplog.text
    sid = ready["sessionId"]
    assert uuid.UUID(sid)
    assert len(captured_upstream_frames) == 2
    assert "config" in captured_upstream_frames[0]
    assert captured_upstream_frames[1]["realtimeInput"]["variables"]["first_name"] == "Chloe"
    assert main.app.state.sessions.session_personas[sid] == ("chloe", None)

    captured_upstream_frames.clear()
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "david", "sessionId": sid}))
        swap_err = recv_error_payload(ws)
    assert swap_err == {
        "type": "error",
        "message": "sessionId bound to a different persona",
        "field": "sessionId",
    }
    assert captured_upstream_frames == []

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
                                                "ui_view_state": {"seq": 3.0, "page": "spending"}
                                            }
                                        }
                                    ]
                                }
                            ]
                        },
                    }
                }
            ),
            json.dumps({"sessionOutput": {"payload": {"seq": 4, "page": "mortgage"}}}),
        ]
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps({"type": "start", "persona": "chloe", "sessionId": sid.upper(), "lastUiSeq": 3})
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
    assert resumed_msgs[2] == {"type": "ui_state", "state": {"seq": 4, "page": "mortgage"}}

    main.app.state.sessions.session_personas.clear()
    main.app.state.sessions.session_persona_timestamps.clear()
    captured_upstream_frames.clear()
    injected_upstream_frames.append(
        json.dumps({"sessionOutput": {"payload": {"seq": 1, "page": "savings"}}})
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(
            json.dumps({"type": "start", "persona": "chloe", "sessionId": sid, "lastUiSeq": 9})
        )
        restarted_ready = json.loads(ws.receive_text())
        restarted_ui = json.loads(ws.receive_text())

    fresh_sid = restarted_ready["sessionId"]
    assert uuid.UUID(fresh_sid) and fresh_sid != sid
    assert len(captured_upstream_frames) == 2
    assert captured_upstream_frames[0]["config"]["session"].endswith(f"/sessions/{fresh_sid}")
    seeded_vars = captured_upstream_frames[1]["realtimeInput"]["variables"]
    assert seeded_vars["first_name"] == "Chloe" and "customer_snapshot" in seeded_vars
    assert restarted_ui == {"type": "ui_state", "state": {"seq": 1, "page": "savings"}}


def test_session_persona_lru_cap_bounds_memory_and_protects_active_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_time = 1000.0
    active_victim_sid = str(uuid.uuid4())
    inactive_sid = str(uuid.uuid4())

    main.app.state.sessions.record_session_binding(active_victim_sid, "chloe", now=base_time)
    main.app.state.sessions.mark_session_active(active_victim_sid)
    main.app.state.sessions.record_session_binding(inactive_sid, "chloe", now=base_time + 0.5)

    for _ in range(sessions.MAX_TRACKED_SESSIONS):
        main.app.state.sessions.record_session_binding(str(uuid.uuid4()), "david", now=base_time + 1.0)

    assert len(main.app.state.sessions.session_personas) == sessions.MAX_TRACKED_SESSIONS
    assert inactive_sid not in main.app.state.sessions.session_personas
    assert active_victim_sid in main.app.state.sessions.session_personas

    with pytest.raises(config.VariableValidationError) as hijack_exc:
        main.app.state.sessions.validate_session_id_and_persona(
            active_victim_sid,
            "tom",
            now=base_time + sessions.SESSION_BINDING_TTL_SECONDS + 50.0,
        )
    assert hijack_exc.value.client_message == "sessionId bound to a different persona"

    main.app.state.sessions.mark_session_inactive(active_victim_sid)
    resolved_evicted, is_resume_evicted = main.app.state.sessions.validate_session_id_and_persona(
        inactive_sid, "tom", now=base_time + 2.0
    )
    assert resolved_evicted != inactive_sid and is_resume_evicted is False

    expiring_sid = str(uuid.uuid4())
    main.app.state.sessions.record_session_binding(expiring_sid, "chloe", now=2000.0)
    resolved_expired, is_resume_expired = main.app.state.sessions.validate_session_id_and_persona(
        expiring_sid, "tom", now=2000.0 + sessions.SESSION_BINDING_TTL_SECONDS + 1.0
    )
    assert resolved_expired != expiring_sid and is_resume_expired is False

    set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-1"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("upstream unreachable")),
    )
    main.app.state.sessions.session_personas.clear()
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
        assert recv_error_payload(ws)["message"] == "could not reach upstream"
    assert len(main.app.state.sessions.session_personas) == 0


def test_binary_frames_close_with_1003_and_oversized_utf8_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_bytes(b"\x00\x01\x02\x03")
        assert "binary" in recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1003

    set_valid_gcp_env(monkeypatch)
    upstream_closed = asyncio.Event()
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-1"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: StubUpstream(hold_event=upstream_closed),
    )

    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_bytes(b"\xff\xfe\xfd\xfc")
        assert "binary" in recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1003

    multi_byte_oversized = "\U0001f600" * ((MAX_CLIENT_FRAME_BYTES // 4) + 10)
    assert len(multi_byte_oversized) < MAX_CLIENT_FRAME_BYTES
    assert len(multi_byte_oversized.encode("utf-8")) > MAX_CLIENT_FRAME_BYTES
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(multi_byte_oversized)
        assert "too large" in recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1008


@pytest.mark.asyncio
async def test_concurrent_websocket_upgrades_enforce_semaphore_cap_without_race(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for invalid_val in ("invalid", "0", "-5"):
        monkeypatch.setenv("PROXY_MAX_SESSIONS", invalid_val)
        assert config.ProxySettings.from_env().max_sessions == config.DEFAULT_MAX_SESSIONS

    monkeypatch.setenv("PROXY_MAX_SESSIONS", "2")
    monkeypatch.setenv("PROXY_START_TIMEOUT_SECONDS", "5.0")
    sync_settings()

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
    ws_headers = [(b"host", b"localhost:8765"), (b"origin", DEFAULT_ORIGIN.encode("ascii"))]

    tasks = [
        asyncio.create_task(
            invoke_asgi(app, "websocket", "/ws/agent", headers=ws_headers, yield_on_send=True)
        )
        for _ in range(6)
    ]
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
    assert not main.app.state.sessions.is_at_capacity


def test_start_frame_timeout_releases_session_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_START_TIMEOUT_SECONDS", raising=False)
    defaults = config.ProxySettings.from_env()
    assert config.DEFAULT_START_TIMEOUT_SECONDS == 10.0
    assert defaults.start_timeout_seconds == 10.0
    assert config.DEFAULT_MAX_SESSION_SECONDS == 3600.0
    assert defaults.max_session_seconds == 3600.0

    for bad_float in ("not-a-float", "nan", "inf", "-2.5", "0"):
        monkeypatch.setenv("PROXY_MAX_IDLE_SECONDS", bad_float)
        monkeypatch.setenv("PROXY_MAX_SESSION_SECONDS", bad_float)
        monkeypatch.setenv("PROXY_KEEPALIVE_SECONDS", bad_float)
        parsed = config.ProxySettings.from_env()
        assert parsed.max_idle_seconds == config.DEFAULT_MAX_IDLE_SECONDS
        assert parsed.max_session_seconds == config.DEFAULT_MAX_SESSION_SECONDS
        assert parsed.keepalive_seconds == config.DEFAULT_KEEPALIVE_SECONDS

    monkeypatch.setenv("PROXY_START_TIMEOUT_SECONDS", "0.05")
    sync_settings()
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        err = recv_error_payload(ws)
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1008
    assert "timed out waiting for start frame" in err["message"]
    assert main.app.state.sessions.active_session_count == 0
    assert not main.app.state.sessions.is_at_capacity


def test_real_loopback_websockets_server_handshake_and_sanitized_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-live"))
    real_connect = websockets.connect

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

            async def ws_handler(conn: websockets.asyncio.server.ServerConnection) -> None:
                if mode == "abnormal_close":
                    await conn.recv()
                    await conn.recv()
                    await conn.close(code=1011, reason="internal-stacktrace-secret-detail")
                    return
                if conn.request is not None:
                    for k, v in conn.request.headers.items():
                        received_headers[k.lower()] = v
                for _ in range(3):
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
                ws_handler, "127.0.0.1", 0, process_request=process_request
            ) as srv:
                port_box.append(srv.sockets[0].getsockname()[1])
                port_ready.set()
                while not stop_server.is_set():
                    await asyncio.sleep(0.02)

        asyncio.run(_serve())

    def _run_mode(mode: str) -> tuple[threading.Thread, int]:
        port_box.clear()
        port_ready.clear()
        stop_server.clear()
        t = threading.Thread(target=_server_thread, args=(mode,), daemon=True)
        t.start()
        assert port_ready.wait(timeout=2.0)
        port = port_box[-1]
        monkeypatch.setattr(
            main.websockets,
            "connect",
            lambda _url, **kw: real_connect(f"ws://127.0.0.1:{port}/ws", **kw),
        )
        return t, port

    t_ok, _ = _run_mode("happy")
    try:
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
            assert json.loads(ws.receive_text())["type"] == "ready"
            ws.send_text(json.dumps({"type": "text", "text": "Check balance"}))
            assert json.loads(ws.receive_text()) == {"type": "text", "text": "Hello Chloe!", "partial": False}
            assert json.loads(ws.receive_text()) == {"type": "turn_complete", "turnIndex": 1}
        assert received_headers["authorization"] == "Bearer tok-live"
        assert received_headers["x-goog-user-project"] == "cloudbank-demo-01"
        assert upstream_received[1]["realtimeInput"]["variables"]["first_name"] == "Chloe"
        assert upstream_received[2] == {"realtimeInput": {"text": "Check balance"}}
    finally:
        stop_server.set()
        t_ok.join(timeout=2.0)

    t_403, _ = _run_mode("reject_403")
    try:
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
            err_403 = recv_error_payload(ws)
            with pytest.raises(WebSocketDisconnect) as close_exc:
                ws.receive_text()
            assert close_exc.value.code == 1011
        assert err_403 == {"type": "error", "message": "upstream connection rejected"}
        assert "403" not in err_403["message"] and "secret" not in err_403["message"]
    finally:
        stop_server.set()
        t_403.join(timeout=2.0)

    t_close, _ = _run_mode("abnormal_close")
    try:
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
            ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
            assert json.loads(ws.receive_text())["type"] == "ready"
            err_closed = recv_error_payload(ws)
            with pytest.raises(WebSocketDisconnect) as close_exc:
                ws.receive_text()
            assert close_exc.value.code == 1011
        assert err_closed == {"type": "error", "message": "upstream connection closed unexpectedly"}
        assert "secret" not in err_closed["message"] and "1011" not in err_closed["message"]
    finally:
        stop_server.set()
        t_close.join(timeout=2.0)


def test_config_auth_network_and_farewell_drop_errors_reported_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_start = json.dumps({"type": "start", "persona": "chloe"})

    def missing_cfg() -> tuple[str, str]:
        raise FileNotFoundError("/home/secret/gecx-config.json")

    monkeypatch.setattr(main, "load_app_resource", missing_cfg)
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        msg = recv_error_payload(ws)["message"]
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011
    assert msg == "server configuration error" and "secret" not in msg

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
        assert recv_error_payload(ws)["message"] == "server authentication error"
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011

    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-1"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("connection refused")),
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        assert recv_error_payload(ws)["message"] == "could not reach upstream"
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1011

    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: StubUpstream(
            frames=[
                json.dumps({"sessionOutput": {"audio": EVEN_PCM_B64}}),
                json.dumps({"endSession": {}}),
            ],
            raise_on_end=websockets.exceptions.ConnectionClosedError(None, None),
        ),
    )
    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(valid_start)
        received = [json.loads(ws.receive_text())["type"] for _ in range(3)]
    assert received == ["ready", "audio", "end"]


def test_session_resume_skips_persona_rebuild_forwards_grant_id_and_isolates_two_apps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verified resume skips persona rebuild, forwards grant_id, avoids ADC, and isolates two apps."""
    set_valid_gcp_env(monkeypatch)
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

        def _fake_connect(*_args: Any, **_kwargs: Any) -> StubUpstream:
            frames: list[dict[str, Any]] = []
            received_by_conn.append(frames)
            return StubUpstream(captured=frames, sleep_on_end=30.0)

        monkeypatch.setattr(main.websockets, "connect", _fake_connect)

        build_calls = 0
        real_build = config.build_session_variables

        def _counting_build(start_msg: ClientStart) -> dict[str, Any]:
            nonlocal build_calls
            build_calls += 1
            return real_build(start_msg)

        monkeypatch.setattr(main, "build_session_variables", _counting_build)

        with LoopbackTestClient(app_a) as client_a, LoopbackTestClient(app_b) as client_b:
            assert token_calls == 2

            with client_a.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws1:
                ws1.send_text(json.dumps({"type": "start", "persona": "chloe"}))
                ready1 = json.loads(ws1.receive_text())
                assert ready1["type"] == "ready"
                sid_a = ready1["sessionId"]
                ws1.send_text(json.dumps({"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": 1}))
                ws1.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 1
            assert sid_a in app_a.state.sessions.session_personas
            assert sid_a not in app_b.state.sessions.session_personas

            with client_a.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws2:
                ws2.send_text(json.dumps({"type": "start", "persona": "chloe", "sessionId": sid_a}))
                assert json.loads(ws2.receive_text())["sessionId"] == sid_a
                ws2.send_text(json.dumps({"type": "location", "lat": 53.4824, "lng": -2.2356, "grantId": 1}))
                ws2.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 1
            assert not any(
                "customer_snapshot" in f.get("realtimeInput", {}).get("variables", {})
                for f in received_by_conn[1]
            )
            conn2_locs = [
                f["realtimeInput"]["variables"]["customer_location"]
                for f in received_by_conn[1]
                if "realtimeInput" in f and "customer_location" in f["realtimeInput"].get("variables", {})
            ]
            assert conn2_locs == [{"lat": 53.482, "lng": -2.236, "source": "browser", "grant_id": 1}]

            with client_b.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws_b:
                ws_b.send_text(json.dumps({"type": "start", "persona": "chloe", "sessionId": sid_a}))
                assert json.loads(ws_b.receive_text())["sessionId"] != sid_a
                ws_b.send_text(json.dumps({"type": "stop"}))

            assert build_calls == 2
            assert app_a.state.sessions.active_session_count == 0
            assert app_b.state.sessions.active_session_count == 0
            assert app_a.state.sessions.active_session_ids == {}
            assert app_b.state.sessions.active_session_ids == {}


def test_abnormal_upstream_close_omits_untrusted_reason_from_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from websockets.frames import Close

    set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-close-hygiene"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: StubUpstream(
            raise_on_end=websockets.exceptions.ConnectionClosedError(
                Close(1011, "leak lat=53.482491 secret=AIzaSySecretReason"), None
            )
        ),
    )
    caplog.set_level(logging.DEBUG)

    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        assert recv_error_payload(ws)["message"] == "upstream connection closed unexpectedly"

    full_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "code=1011" in full_logs
    assert "53.482491" not in full_logs
    assert "AIzaSySecretReason" not in full_logs


def test_ws_start_rejects_retired_client_version_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retired clientVersion is rejected as a malformed start frame (extra='forbid') before upstream opens."""
    set_valid_gcp_env(monkeypatch)
    monkeypatch.setattr(main.app.state.token_provider, "get_token", async_return("tok-extra-gate"))
    monkeypatch.setattr(
        main.websockets,
        "connect",
        lambda *_a, **_kw: pytest.fail("upstream must never open"),
    )

    with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "start", "persona": "chloe", "clientVersion": 3}))
        assert recv_error_payload(ws)["message"] == "malformed start frame"
        with pytest.raises(WebSocketDisconnect) as close_exc:
            ws.receive_text()
        assert close_exc.value.code == 1008
