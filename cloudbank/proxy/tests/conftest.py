"""Shared pytest fixtures, ASGI helpers, and upstream doubles for Cloudbank proxy tests."""
from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

from iap_helpers import TEST_IAP_AUDIENCE, TEST_IAP_HOST, TEST_IAP_ORIGIN
from proxy import config, main, maps_static_url, relay

SHARED_DIR = Path(__file__).resolve().parents[2] / "shared"
PERSONAS_DIR = SHARED_DIR / "personas"
DEFAULT_ORIGIN = "http://localhost:5173"
TEST_BASE_URL = "http://127.0.0.1:8765"
TEST_CLIENT_ADDR = ("127.0.0.1", 50000)
EVEN_PCM_B64 = base64.b64encode(b"\x01\x00\x02\x00").decode("ascii")


class LoopbackTestClient(TestClient):
    """Starlette TestClient defaulting to real loopback Host and peer for HTTP and WS."""

    def __init__(self, app: Any, **kwargs: Any) -> None:
        kwargs.setdefault("base_url", TEST_BASE_URL)
        kwargs.setdefault("client", TEST_CLIENT_ADDR)
        super().__init__(app, **kwargs)

    def websocket_connect(
        self,
        url: str,
        subprotocols: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> Any:
        if url.startswith("/"):
            url = f"ws://127.0.0.1:8765{url}"
        return super().websocket_connect(url, subprotocols=subprotocols, **kwargs)


class FakeUpstream:
    """Queue-backed in-memory stand-in for a CXAS BidiRunSession WebSocket."""

    def __init__(self) -> None:
        self._to_proxy: asyncio.Queue[str | None] = asyncio.Queue()
        self._from_proxy: asyncio.Queue[str] = asyncio.Queue()
        self.closed = False

    async def send(self, raw: str) -> None:
        await self._from_proxy.put(raw)

    def __aiter__(self) -> FakeUpstream:
        return self

    async def __anext__(self) -> str:
        item = await self._to_proxy.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            await self._to_proxy.put(None)

    async def inject(self, payload: dict[str, Any]) -> None:
        await self._to_proxy.put(json.dumps(payload))

    async def recv_from_proxy(self, timeout: float = 1.0) -> dict[str, Any]:
        raw = await asyncio.wait_for(self._from_proxy.get(), timeout=timeout)
        return json.loads(raw)


class StubUpstream:
    """Reusable async-context-manager upstream double for proxy WebSocket session tests."""

    def __init__(
        self,
        *,
        frames: list[str] | None = None,
        captured: list[dict[str, Any]] | None = None,
        hold_event: asyncio.Event | None = None,
        sleep_on_end: float | None = None,
        raise_on_end: BaseException | None = None,
    ) -> None:
        self._frames = frames if frames is not None else []
        self.captured = captured if captured is not None else []
        self._hold_event = hold_event
        self._sleep_on_end = sleep_on_end
        self._raise_on_end = raise_on_end

    async def __aenter__(self) -> StubUpstream:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def send(self, raw: str) -> None:
        self.captured.append(json.loads(raw))

    def __aiter__(self) -> StubUpstream:
        return self

    async def __anext__(self) -> str:
        if self._frames:
            return self._frames.pop(0)
        if self._hold_event is not None:
            await self._hold_event.wait()
        if self._sleep_on_end is not None:
            await asyncio.sleep(self._sleep_on_end)
        if self._raise_on_end is not None:
            raise self._raise_on_end
        raise StopAsyncIteration

    async def close(self) -> None:
        if self._hold_event is not None:
            self._hold_event.set()


def sync_settings(target_app: Any = main.app) -> config.ProxySettings:
    """Reload startup-frozen ProxySettings and session limits after env mutation in tests."""
    settings = config.ProxySettings.from_env(
        static_dir=target_app.state.static_dir or None
    )
    target_app.state.settings = settings
    target_app.state.sessions.configure_limits(
        max_sessions=settings.max_sessions,
        max_sessions_per_user=settings.max_sessions_per_user,
    )
    return settings


def recv_error_payload(ws: Any) -> dict[str, Any]:
    payload = json.loads(ws.receive_text())
    assert payload["type"] == "error"
    return payload


def set_valid_gcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "cloudbank-demo-01")
    monkeypatch.setenv("CLOUDBANK_LOCATION", "eu")
    monkeypatch.setenv("CLOUDBANK_APP_ID", "11111111-2222-4333-8444-555555555555")


def set_valid_iap_env(
    monkeypatch: pytest.MonkeyPatch, target_app: Any = main.app
) -> None:
    monkeypatch.setenv("PROXY_IAP_AUDIENCE", TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    sync_settings(target_app)


def async_return(value: str) -> Any:
    async def _fn() -> str:
        return value

    return _fn


async def invoke_asgi(
    asgi_app: Any,
    scope_type: str,
    path: str,
    *,
    method: str = "GET",
    headers: list[tuple[bytes, bytes]] | None = None,
    client_addr: tuple[str, int] | None = ("127.0.0.1", 51000),
    scheme: str | None = None,
    extensions: dict[str, Any] | None = None,
    raw_path: bytes | None = None,
    body_chunks: Sequence[bytes] | None = None,
    ws_disconnect_after_connect: bool = False,
    yield_on_send: bool = False,
) -> list[dict[str, Any]]:
    """Invoke an ASGI HTTP or WebSocket scope directly and return all emitted events."""
    sent: list[dict[str, Any]] = []
    inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    if scope_type == "websocket":
        await inbox.put({"type": "websocket.connect"})
        if ws_disconnect_after_connect:
            await inbox.put({"type": "websocket.disconnect", "code": 1000})
    else:
        chunks = list(body_chunks) if body_chunks else [b""]
        for idx, chunk in enumerate(chunks):
            await inbox.put(
                {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": idx < len(chunks) - 1,
                }
            )
        await inbox.put({"type": "http.disconnect"})

    scope: dict[str, Any] = {
        "type": scope_type,
        "asgi": {"version": "3.0"},
        "scheme": scheme or ("ws" if scope_type == "websocket" else "http"),
        "path": path,
        "raw_path": path.encode("ascii") if raw_path is None else raw_path,
        "query_string": b"",
        "headers": list(headers or []),
        "client": client_addr,
    }
    if scope_type == "http":
        scope["http_version"] = "1.1"
        scope["method"] = method
    else:
        scope["subprotocols"] = []
    if extensions is not None:
        scope["extensions"] = extensions

    async def receive() -> Message:
        return await asyncio.wait_for(inbox.get(), timeout=1.0)

    async def send(msg: Message) -> None:
        if yield_on_send:
            await asyncio.sleep(0)
        sent.append(dict(msg))

    await asgi_app(scope, receive, send)
    return sent


@pytest.fixture
def fake_upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture(autouse=True)
def _isolated_proxy_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep start-frame waits fast and isolate in-memory session state per test."""
    monkeypatch.setenv("PROXY_START_TIMEOUT_SECONDS", "0.08")
    monkeypatch.setenv("PROXY_WARM_CREDENTIALS", "0")
    monkeypatch.delenv("PROXY_MAPS_STATIC_API_KEY", raising=False)
    monkeypatch.delenv("PROXY_MAPS_STATIC_SIGNING_SECRET", raising=False)
    main.app.state.settings = config.ProxySettings.from_env()
    main.app.state.sessions.reset()
    main.app.state.sessions.configure_limits(
        max_sessions=main.app.state.settings.max_sessions,
        max_sessions_per_user=main.app.state.settings.max_sessions_per_user,
    )
    main.app.state.iap_verifier.clear_cache()
    maps_static_url.load_rewards_merchants.cache_clear()
    relay._ui_view_schema.cache_clear()
    relay._ui_view_validator.cache_clear()
    relay._official_help_allowlist.cache_clear()
    relay._composite_tag_words.cache_clear()
    yield
    main.app.state.sessions.reset()
    main.app.state.iap_verifier.clear_cache()
    maps_static_url.load_rewards_merchants.cache_clear()
    relay._ui_view_schema.cache_clear()
    relay._ui_view_validator.cache_clear()
    relay._official_help_allowlist.cache_clear()
    relay._composite_tag_words.cache_clear()


@pytest.fixture(scope="session")
def persona_snapshots() -> dict[str, dict[str, Any]]:
    return {
        pid: json.loads((PERSONAS_DIR / f"{pid}.json").read_text(encoding="utf-8"))
        for pid in ("chloe", "david", "tom", "sarah")
    }
