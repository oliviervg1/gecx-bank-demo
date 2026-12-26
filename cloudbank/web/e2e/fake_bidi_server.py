# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Deterministic loopback FakeBidiUpstream + live FastAPI proxy launcher for Playwright E2E.

Starts a local WebSocket stand-in for CX Agent Studio BidiRunSession on an
ephemeral loopback port and launches the production FastAPI proxy via Uvicorn
on `127.0.0.1` (`CLOUDBANK_E2E_PROXY_PORT`, default `8765`) with zero GCP
credentials required.

Rewards turns are executed directly by the real compiled `assist_rewards` tool
backed by the real `google_maps` toolset fake using pure-stdlib shims, sharing
one unified per-session state dict and single monotonic `ui_view_state.seq`
counter with the simulated banking turns.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import signal
import struct
import time
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import uvicorn
import websockets
from websockets.asyncio.server import ServerConnection

_E2E_PROXY_PORT = int(os.environ.get("CLOUDBANK_E2E_PROXY_PORT") or "8765")
_E2E_WEB_PORT = int(os.environ.get("CLOUDBANK_E2E_WEB_PORT") or "4173")

os.environ.setdefault("CLOUDBANK_GCP_PROJECT_ID", "cloudbank-e2e-test")
os.environ.setdefault("CLOUDBANK_LOCATION", "eu")
os.environ.setdefault("CLOUDBANK_APP_ID", "00000000-0000-4000-8000-000000000001")
os.environ.setdefault(
    "PROXY_ALLOWED_ORIGINS",
    ",".join(
        dict.fromkeys(
            [
                f"http://127.0.0.1:{_E2E_WEB_PORT}",
                f"http://localhost:{_E2E_WEB_PORT}",
                f"http://127.0.0.1:{_E2E_PROXY_PORT}",
                f"http://localhost:{_E2E_PROXY_PORT}",
                "http://127.0.0.1:4173",
                "http://localhost:4173",
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                "http://127.0.0.1:8765",
                "http://localhost:8765",
            ]
        )
    ),
)
os.environ.setdefault(
    "PROXY_ALLOWED_HOSTS",
    ",".join(
        dict.fromkeys(
            [
                f"127.0.0.1:{_E2E_PROXY_PORT}",
                f"localhost:{_E2E_PROXY_PORT}",
                "127.0.0.1:8765",
                "localhost:8765",
                "127.0.0.1",
                "localhost",
            ]
        )
    ),
)
os.environ.setdefault("PROXY_WARM_CREDENTIALS", "0")
os.environ.setdefault("PROXY_MAX_SESSIONS", "16")
os.environ.setdefault("PROXY_KEEPALIVE_SECONDS", "60")

from proxy import main as proxy_main  # noqa: E402

_CLOUDBANK_ROOT = Path(__file__).resolve().parents[2]
_BUNDLE_DIR = _CLOUDBANK_ROOT / "cxas_app" / "Cloudbank"
_ASSIST_REWARDS_CODE_PATH = (
    _BUNDLE_DIR / "tools" / "assist_rewards" / "python_function" / "python_code.py"
)
_GOOGLE_MAPS_FAKE_PATH = (
    _BUNDLE_DIR / "toolsets" / "google_maps" / "tool_fake_config" / "code_block" / "python_code.py"
)
_DETERMINISTIC_CURRENT_DATE = "2026-12-21"


@dataclass
class _FakeTool:
    name: str
    description: str = ""


class _FakeCallbackContext:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = state if state is not None else {}


class _FakeToolContext:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = state if state is not None else {}


class _OfflineTokenProvider:
    async def get_token(self) -> str:
        return "e2e-loopback-bearer-token"


def _load_real_google_maps_fake() -> Callable[[str, dict[str, Any]], dict[str, Any] | None]:
    """Load the bundle's real google_maps toolFakeConfig code block using pure stdlib."""
    source = _GOOGLE_MAPS_FAKE_PATH.read_text(encoding="utf-8")
    code = compile(source, str(_GOOGLE_MAPS_FAKE_PATH), "exec")
    namespace: dict[str, Any] = {
        "__name__": "e2e_google_maps_fake",
        "CallbackContext": _FakeCallbackContext,
        "Tool": _FakeTool,
    }
    exec(code, namespace)  # noqa: S102
    fake_fn = namespace["fake_tool_call"]

    def _invoke(op_name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        tool_meta = _FakeTool(name=f"google_maps_{op_name}", description="Google Maps MCP")
        return fake_fn(tool_meta, payload, _FakeCallbackContext())

    _smoke_check_maps_fake(_invoke)
    return _invoke


def _unwrap_mcp_text_output(resp: Any) -> dict[str, Any]:
    if isinstance(resp, dict):
        items = resp.get("text_output")
        if isinstance(items, list) and items and isinstance(items[0], dict):
            return items[0]
        return resp
    return {}


def _smoke_check_maps_fake(
    invoke_maps: Callable[[str, dict[str, Any]], dict[str, Any] | None],
) -> None:
    """Verify all three google_maps fake operations return valid offline responses at startup."""
    place = _unwrap_mcp_text_output(
        invoke_maps("search_places", {"textQuery": "Siop Shop Manchester"})
    )
    if not place.get("places"):
        raise RuntimeError("google_maps fake smoke check failed: search_places returned no places")

    route = _unwrap_mcp_text_output(
        invoke_maps(
            "compute_routes",
            {
                "origin": {"latLng": {"latitude": 53.4824, "longitude": -2.2356}},
                "destination": {"latLng": {"latitude": 53.4845, "longitude": -2.2340}},
                "travelMode": "WALK",
                "includePolyline": True,
            },
        )
    )
    routes = route.get("routes")
    if not isinstance(routes, list) or not routes or not routes[0].get("encodedPolyline"):
        raise RuntimeError("google_maps fake smoke check failed: compute_routes missing polyline")

    weather = _unwrap_mcp_text_output(
        invoke_maps(
            "lookup_weather",
            {
                "location": {"address": "Manchester, UK"},
                "capabilities": ["WEATHER"],
            },
        )
    )
    if not isinstance(weather.get("weather"), dict):
        raise RuntimeError("google_maps fake smoke check failed: lookup_weather returned no weather")


class _RealRewardsRunner:
    """Executes the real compiled assist_rewards tool against per-session state."""

    def __init__(self) -> None:
        invoke_maps = _load_real_google_maps_fake()
        self._tool_ctx = _FakeToolContext()

        def _make_async_op(op_name: str) -> Callable[[dict[str, Any]], Callable[[], Any]]:
            def _launch(inp: dict[str, Any]) -> Callable[[], Any]:
                result = invoke_maps(op_name, inp)
                return lambda: result

            return _launch

        tools_ns = types.SimpleNamespace(
            google_maps_search_places=lambda inp: invoke_maps("search_places", inp),
            google_maps_compute_routes=lambda inp: invoke_maps("compute_routes", inp),
            google_maps_lookup_weather=lambda inp: invoke_maps("lookup_weather", inp),
        )
        async_tools_ns = types.SimpleNamespace(
            google_maps_search_places=_make_async_op("search_places"),
            google_maps_compute_routes=_make_async_op("compute_routes"),
            google_maps_lookup_weather=_make_async_op("lookup_weather"),
        )
        source = _ASSIST_REWARDS_CODE_PATH.read_text(encoding="utf-8")
        code = compile(source, str(_ASSIST_REWARDS_CODE_PATH), "exec")
        namespace: dict[str, Any] = {
            "__name__": "e2e_assist_rewards",
            "context": self._tool_ctx,
            "tools": tools_ns,
            "async_tools": async_tools_ns,
        }
        exec(code, namespace)  # noqa: S102
        self._assist_rewards = namespace["assist_rewards"]

    def invoke(self, state: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self._tool_ctx.state = state
        try:
            return dict(self._assist_rewards(**kwargs))
        finally:
            self._tool_ctx.state = {}


_REWARDS_RUNNER = _RealRewardsRunner()


def _format_gbp_exact_2dp(amount_pence: int) -> str:
    """Format integer pence as £X,XXX.XX matching UI formatGBPFromPence."""
    pounds, pence = divmod(abs(amount_pence), 100)
    sign = "-" if amount_pence < 0 else ""
    return f"{sign}£{pounds:,}.{pence:02d}"


def _load_chloe_figures() -> dict[str, Any]:
    """Derive E2E spoken figures directly from canonical shared/personas/chloe.json."""
    chloe_path = _CLOUDBANK_ROOT / "shared" / "personas" / "chloe.json"
    snapshot = json.loads(chloe_path.read_text(encoding="utf-8"))
    current_balance = int(snapshot["accounts"]["current"]["balance_pence"])
    month_txns = [
        tx
        for tx in snapshot["transactions"]
        if int(tx["month_offset"]) == 0 and int(tx["amount_pence"]) > 0
    ]
    subs_txns = [tx for tx in month_txns if tx.get("is_subscription") is True]
    netflix_tx = next(
        (tx for tx in subs_txns if str(tx["vendor"]).lower() == "netflix"),
        {"amount_pence": 4500},
    )
    return {
        "current_balance_str": _format_gbp_exact_2dp(current_balance),
        "nov_total_str": _format_gbp_exact_2dp(
            sum(int(tx["amount_pence"]) for tx in month_txns)
        ),
        "nov_txn_count": len(month_txns),
        "subs_total_str": _format_gbp_exact_2dp(
            sum(int(tx["amount_pence"]) for tx in subs_txns)
        ),
        "subs_count": len(subs_txns),
        "netflix_str": _format_gbp_exact_2dp(int(netflix_tx["amount_pence"])),
    }


_CHLOE_FIGURES = _load_chloe_figures()


# Declarative prompt-to-arguments map for the scripted Playwright E2E Rewards turns.
_REWARDS_PROMPT_ARGS: dict[str, dict[str, str]] = {
    "what local rewards are available?": {
        "query_type": "nearby_offers",
        "categories": "",
        "location_override": "",
        "day_preference": "",
        "travel_mode": "",
    },
    "yes, i am in manchester.": {
        "query_type": "nearby_offers",
        "location_confirmed": "yes",
        "location_override": "",
        "categories": "",
    },
    "independent shops and cafes, please.": {
        "query_type": "nearby_offers",
        "categories": "coffee_and_bakery,shops",
    },
    "turn them into a walking itinerary.": {
        "query_type": "weekend_itinerary",
        "categories": "",
        "location_override": "",
        "day_preference": "",
        "day_parts": "",
        "travel_mode": "walking",
    },
    "what about dinner?": {
        "query_type": "add_itinerary_stop",
        "day_parts": "dinner",
    },
    "build a walking itinerary for restaurants in london for lunch and dinner.": {
        "query_type": "weekend_itinerary",
        "categories": "dining",
        "location_override": "London",
        "day_preference": "",
        "day_parts": "lunch,dinner",
        "travel_mode": "walking",
    },
    "build a walking itinerary for cafes & bakeries and independent shops in bristol.": {
        "query_type": "weekend_itinerary",
        "categories": "coffee_and_bakery,shops",
        "location_override": "Bristol",
        "day_preference": "",
        "day_parts": "",
        "travel_mode": "walking",
    },
}


def _agent_diagnostic(
    agent_name: str, updated_ui: dict[str, Any] | None = None
) -> dict[str, Any]:
    chunks: list[dict[str, Any]] = [
        {"agentTransfer": {"targetAgent": agent_name, "displayName": agent_name}}
    ]
    if updated_ui is not None:
        chunks.append({"updatedVariables": {"ui_view_state": updated_ui}})
    return {"messages": [{"chunks": chunks}]}


async def _send_output(
    conn: ServerConnection,
    turn_idx: int,
    *,
    turn_completed: bool,
    **fields: Any,
) -> None:
    await conn.send(
        json.dumps(
            {
                "sessionOutput": {
                    "turnIndex": turn_idx,
                    "turnCompleted": turn_completed,
                    **fields,
                }
            }
        )
    )


def _build_24khz_tone_b64(duration_ms: int = 80) -> str:
    """Generate a short 24 kHz 16-bit mono LINEAR16 tone for real Web Audio playback."""
    sample_rate = 24000
    num_samples = (sample_rate * duration_ms) // 1000
    samples = [
        int(1800 * math.sin(2.0 * math.pi * 440.0 * idx / sample_rate))
        for idx in range(num_samples)
    ]
    pcm_bytes = struct.pack(f"<{num_samples}h", *samples)
    return base64.b64encode(pcm_bytes).decode("ascii")


_SPEECH_AUDIO_B64 = _build_24khz_tone_b64(80)
_LONG_SPEECH_AUDIO_B64 = _build_24khz_tone_b64(2500)
_STREAM_AUDIO_CHUNK_B64 = _build_24khz_tone_b64(1500)


class FakeBidiUpstream:
    """Deterministic loopback BidiRunSession server backing Playwright browser tests."""

    def __init__(self) -> None:
        self._session_states: dict[str, dict[str, Any]] = {}
        self._session_turns: dict[str, int] = {}
        self._seeded_sessions: set[str] = set()

    def _get_state(self, session_id: str) -> dict[str, Any]:
        return self._session_states.setdefault(
            session_id, {"current_date": _DETERMINISTIC_CURRENT_DATE}
        )

    def _current_seq(self, session_id: str) -> int:
        ui = self._get_state(session_id).get("ui_view_state")
        if isinstance(ui, dict):
            raw_seq = ui.get("seq")
            if isinstance(raw_seq, (int, float)) and not isinstance(raw_seq, bool):
                return int(raw_seq)
        return 0

    def _emit_simulated_ui(
        self, session_id: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        state = self._get_state(session_id)
        seq = self._current_seq(session_id) + 1
        payload = {"seq": seq, **fields}
        state["ui_view_state"] = payload
        return payload

    def _next_turn(self, session_id: str) -> int:
        nxt = self._session_turns.get(session_id, 0) + 1
        self._session_turns[session_id] = nxt
        return nxt

    async def handle(self, conn: ServerConnection) -> None:
        session_id = "unknown"
        last_audio_at = 0.0
        voice_turn_armed = True
        pending_voice_task: asyncio.Task[None] | None = None
        pending_stream_task: asyncio.Task[None] | None = None
        pending_stream_turn_idx: int | None = None

        async def _delayed_voice_reply(sid: str) -> None:
            await asyncio.sleep(0.55)
            await _cancel_pending_stream(notify_interrupt=True)
            await self._reply_to_voice_utterance(conn, sid)

        async def _cancel_pending_stream(*, notify_interrupt: bool) -> None:
            nonlocal pending_stream_task, pending_stream_turn_idx
            task = pending_stream_task
            turn_idx = pending_stream_turn_idx
            pending_stream_task = None
            pending_stream_turn_idx = None
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                if notify_interrupt and turn_idx is not None:
                    await conn.send(json.dumps({"interruptionSignal": {"bargeIn": True}}))
                    await _send_output(conn, turn_idx, turn_completed=True)

        async def _finish_long_spoken_summary(turn_idx: int) -> None:
            nonlocal pending_stream_task, pending_stream_turn_idx
            await asyncio.sleep(0.45)
            await _send_output(
                conn,
                turn_idx,
                turn_completed=False,
                text=(
                    "And here is a lengthy second sentence detailing every remaining "
                    "transaction and offer."
                ),
                audio=_STREAM_AUDIO_CHUNK_B64,
            )
            # Keep streaming bounded audio chunks until cancelled by a follow-up turn
            # or socket close so axe-core accessibility scans never race playback drain.
            for _ in range(18):
                await asyncio.sleep(1.0)
                await _send_output(
                    conn,
                    turn_idx,
                    turn_completed=False,
                    audio=_STREAM_AUDIO_CHUNK_B64,
                )
            await _send_output(conn, turn_idx, turn_completed=True)
            pending_stream_task = None
            pending_stream_turn_idx = None

        try:
            async for raw in conn:
                if not isinstance(raw, str):
                    continue
                frame: dict[str, Any] = json.loads(raw)

                cfg = frame.get("config")
                if isinstance(cfg, dict):
                    session_path = str(cfg.get("session") or "")
                    session_id = session_path.rsplit("/", 1)[-1] or "unknown"
                    continue

                rt = frame.get("realtimeInput")
                if not isinstance(rt, dict):
                    continue

                variables = rt.get("variables")
                if isinstance(variables, dict):
                    state = self._get_state(session_id)
                    if set(variables.keys()) == {"customer_location"}:
                        loc_val = variables.get("customer_location")
                        state["customer_location"] = (
                            loc_val if isinstance(loc_val, dict) else {}
                        )
                        continue
                    if session_id in self._seeded_sessions:
                        raise RuntimeError(
                            f"Resumed session {session_id} unexpectedly re-seeded variables"
                        )
                    snapshot = variables.get("customer_snapshot")
                    if not isinstance(snapshot, dict) or "accounts" not in snapshot:
                        raise RuntimeError("Missing server-seeded customer_snapshot")
                    state.update(variables)
                    state["current_date"] = _DETERMINISTIC_CURRENT_DATE
                    self._seeded_sessions.add(session_id)
                    continue

                text = rt.get("text")
                if isinstance(text, str) and text.strip():
                    if pending_voice_task is not None and not pending_voice_task.done():
                        pending_voice_task.cancel()
                    await _cancel_pending_stream(notify_interrupt=True)
                    prompt = text.strip()
                    if "long spoken summary" in prompt.lower():
                        turn_idx = self._next_turn(session_id)
                        await _send_output(
                            conn,
                            turn_idx,
                            turn_completed=False,
                            text=(
                                "Here is the first part of a detailed summary across your "
                                "accounts, savings pots, and local partner rewards."
                            ),
                            audio=_LONG_SPEECH_AUDIO_B64,
                        )
                        pending_stream_turn_idx = turn_idx
                        pending_stream_task = asyncio.create_task(
                            _finish_long_spoken_summary(turn_idx)
                        )
                        continue
                    should_close = await self._reply_to_text(conn, session_id, prompt)
                    if should_close:
                        await conn.close()
                        return
                    continue

                audio_b64 = rt.get("audio")
                if isinstance(audio_b64, str) and audio_b64:
                    now = time.monotonic()
                    if last_audio_at > 0.0 and (now - last_audio_at) > 0.45:
                        voice_turn_armed = True
                    last_audio_at = now
                    if voice_turn_armed and (
                        pending_voice_task is None or pending_voice_task.done()
                    ):
                        voice_turn_armed = False
                        pending_voice_task = asyncio.create_task(
                            _delayed_voice_reply(session_id)
                        )
        except websockets.exceptions.ConnectionClosed:
            return
        finally:
            if pending_voice_task is not None and not pending_voice_task.done():
                pending_voice_task.cancel()
            await _cancel_pending_stream(notify_interrupt=False)

    async def _reply_to_voice_utterance(
        self, conn: ServerConnection, session_id: str
    ) -> None:
        turn_idx = self._next_turn(session_id)
        bal = _CHLOE_FIGURES["current_balance_str"]
        await conn.send(
            json.dumps(
                {
                    "recognitionResult": {
                        "transcript": "What is my current account balance?",
                        "isFinal": True,
                    }
                }
            )
        )
        await _send_output(conn, turn_idx, turn_completed=False, audio=_SPEECH_AUDIO_B64)
        await _send_output(
            conn,
            turn_idx,
            turn_completed=True,
            text=f"<warm> <positive> Your current account balance is {bal}.",
        )

    async def _reply_to_text(
        self, conn: ServerConnection, session_id: str, prompt: str
    ) -> bool:
        lower = prompt.lower()
        turn_idx = self._next_turn(session_id)
        state = self._get_state(session_id)

        if "trigger goaway" in lower:
            ui_payload = self._emit_simulated_ui(
                session_id,
                {"page": "savings", "extra_monthly_pence": 4500},
            )
            await _send_output(conn, turn_idx, turn_completed=False, payload=ui_payload)
            await _send_output(
                conn,
                turn_idx,
                turn_completed=True,
                text="Adding £45 a month reaches your savings target sooner.",
            )
            await conn.send(json.dumps({"goAway": {}}))
            return True

        if "confirm resumed" in lower:
            prev_seq = self._current_seq(session_id)
            prev_ui = state.get("ui_view_state")
            if prev_seq < 1 or not isinstance(prev_ui, dict) or prev_ui.get("page") != "savings":
                await _send_output(
                    conn,
                    turn_idx,
                    turn_completed=True,
                    text="Resume state mismatch: expected persisted pre-GoAway Savings session.",
                )
                return False

            # Emit the stale pre-GoAway seq FIRST so the proxy's resumed lastUiSeq cursor
            # is actively exercised to drop it BEFORE the newer Mortgage payload advances seq.
            await _send_output(
                conn,
                turn_idx,
                turn_completed=False,
                payload={"seq": prev_seq, "page": "savings", "extra_monthly_pence": 4500},
            )
            ui_payload = self._emit_simulated_ui(
                session_id,
                {"page": "mortgage", "subview": "rates"},
            )
            await _send_output(conn, turn_idx, turn_completed=False, payload=ui_payload)
            await _send_output(
                conn,
                turn_idx,
                turn_completed=True,
                text="Here are your fixed-rate renewal options.",
                diagnosticInfo=_agent_diagnostic(
                    "mortgage_agent",
                    {
                        "seq": float(prev_seq),
                        "page": "savings",
                        "extra_monthly_pence": 4500.0,
                    },
                ),
            )
            return False

        # Delegate scripted Rewards turns to the real compiled assist_rewards tool + google_maps fake.
        rewards_args = _REWARDS_PROMPT_ARGS.get(lower)
        if rewards_args is not None:
            prev_seq = self._current_seq(session_id)
            result = _REWARDS_RUNNER.invoke(state, **rewards_args)
            reply_text = str(result.get("agent_action") or "").strip()
            new_ui = state.get("ui_view_state")
            if isinstance(new_ui, dict) and self._current_seq(session_id) > prev_seq:
                await _send_output(conn, turn_idx, turn_completed=False, payload=new_ui)
            await _send_output(
                conn,
                turn_idx,
                turn_completed=True,
                text=reply_text,
                diagnosticInfo=_agent_diagnostic("rewards_agent"),
            )
            return False

        if "subscription" in lower or "netflix" in lower:
            subs_count = _CHLOE_FIGURES["subs_count"]
            subs_total = _CHLOE_FIGURES["subs_total_str"]
            netflix_amt = _CHLOE_FIGURES["netflix_str"]
            ui_payload = self._emit_simulated_ui(
                session_id,
                {
                    "page": "spending",
                    "view": "subscriptions",
                    "period": "this_month",
                    "highlight_vendor": "Netflix",
                },
            )
            await _send_output(conn, turn_idx, turn_completed=False, payload=ui_payload)
            await asyncio.sleep(0.02)
            await _send_output(
                conn,
                turn_idx,
                turn_completed=True,
                text=(
                    f"<warm> <positive> You have {subs_count} recurring charges this "
                    f"month totalling {subs_total}, including Netflix at {netflix_amt}. "
                    "To cancel Netflix, open Account settings on help.netflix.com and "
                    "select Cancel Membership."
                ),
                googleSearchSuggestions={
                    "htmls": [
                        (
                            '<div><a href="https://www.google.com/search?q=cancel+netflix+uk">'
                            "Cancel Netflix subscription UK</a></div>"
                        )
                    ],
                    "webSearchQueries": ["cancel netflix subscription uk"],
                },
                citations={
                    "citedChunks": [
                        {
                            "uri": "https://help.netflix.com/en/node/407",
                            "title": "How to cancel Netflix",
                        }
                    ]
                },
                diagnosticInfo=_agent_diagnostic(
                    "everyday_banking_agent",
                    {
                        "seq": float(ui_payload["seq"]),
                        "page": "spending",
                        "view": "subscriptions",
                        "period": "this_month",
                        "highlight_vendor": "Netflix",
                    },
                ),
            )
            return False

        ui_payload = self._emit_simulated_ui(
            session_id,
            {"page": "spending", "view": "overview", "period": "this_month"},
        )
        nov_tot = _CHLOE_FIGURES["nov_total_str"]
        nov_cnt = _CHLOE_FIGURES["nov_txn_count"]
        await _send_output(
            conn,
            turn_idx,
            turn_completed=False,
            payload=ui_payload,
            audio=_SPEECH_AUDIO_B64,
        )
        await _send_output(
            conn,
            turn_idx,
            turn_completed=True,
            text=f"Your November spending totals {nov_tot} across {nov_cnt} transactions.",
        )
        return False


async def _serve() -> None:
    fake_upstream = FakeBidiUpstream()
    real_ws_connect = websockets.connect

    async with websockets.serve(
        fake_upstream.handle,
        host="127.0.0.1",
        port=0,
        max_size=4 * 1024 * 1024,
    ) as upstream_server:
        sockets = list(upstream_server.sockets)
        upstream_port = int(sockets[0].getsockname()[1])
        loopback_uri = f"ws://127.0.0.1:{upstream_port}/ws/bidi"

        def _redirected_connect(uri: str, *args: Any, **kwargs: Any) -> Any:
            target = loopback_uri if uri.startswith("wss://ces.googleapis.com/") else uri
            return real_ws_connect(target, *args, **kwargs)

        proxy_main.websockets.connect = _redirected_connect  # type: ignore[assignment]
        proxy_app = proxy_main.create_app(
            token_provider=_OfflineTokenProvider(),  # type: ignore[arg-type]
        )

        config = uvicorn.Config(
            proxy_app,
            host="127.0.0.1",
            port=_E2E_PROXY_PORT,
            ws_max_size=1_048_576,
            log_level="warning",
        )
        server = uvicorn.Server(config)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, server.handle_exit, sig, None)

        await server.serve()


def main() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
