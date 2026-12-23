"""Shared pytest fixtures for Cloudbank BidiRunSession proxy tests."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from proxy import config, main, maps_static_url, relay

SHARED_DIR = Path(__file__).resolve().parents[2] / "shared"
PERSONAS_DIR = SHARED_DIR / "personas"
DEFAULT_ORIGIN = "http://localhost:5173"
TEST_BASE_URL = "http://127.0.0.1:8765"
TEST_CLIENT_ADDR = ("127.0.0.1", 50000)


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
    """In-memory stand-in for a CX Agent Studio (GECX) BidiRunSession WebSocket."""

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
