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

Starts a local WebSocket stand-in for CX Agent Studio (GECX) BidiRunSession on an
ephemeral loopback port and launches the production FastAPI proxy (`proxy.main:app`)
via Uvicorn on `127.0.0.1` (`CLOUDBANK_E2E_PROXY_PORT`, default `8765`) with zero
GCP credentials required.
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


def _format_gbp_exact_2dp(amount_pence: int) -> str:
    """Format integer pence as £X,XXX.XX matching UI formatGBPFromPence."""
    pounds, pence = divmod(abs(amount_pence), 100)
    sign = "-" if amount_pence < 0 else ""
    return f"{sign}£{pounds:,}.{pence:02d}"


def _load_chloe_figures() -> dict[str, Any]:
    """Derive E2E spoken figures directly from canonical shared/personas/chloe.json."""
    chloe_path = Path(__file__).resolve().parents[2] / "shared" / "personas" / "chloe.json"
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


def _load_rewards_catalog() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[2] / "shared" / "rewards_merchants.json"
    return json.loads(path.read_text(encoding="utf-8"))


_REWARDS_CATALOG = _load_rewards_catalog()


def _quantize_3dp(coord: float) -> float:
    """Round a coordinate half-up to 3dp without -0.0."""
    from decimal import ROUND_HALF_UP, Decimal

    val = float(Decimal(str(float(coord))).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
    return 0.0 if val == 0.0 else val


def _format_offer_phrase(merchant: dict[str, Any]) -> str:
    """Format all 5 reward variants cleanly for E2E assistant prose."""
    rtype = str(merchant.get("reward_type") or "percentage_off")
    title = str(merchant["offer_title"])
    if rtype == "percentage_off":
        return f"{int(merchant['discount_pct'])}% off {title}"
    if rtype == "cashback":
        return f"{int(merchant['discount_pct'])}% cashback on {title}"
    if rtype == "fixed_off":
        disc_p = int(merchant["discount_pence"])
        disc = f"£{disc_p // 100}" if disc_p % 100 == 0 else _format_gbp_exact_2dp(disc_p)
        min_p = int(merchant.get("min_spend_pence") or 0)
        if min_p > 0:
            min_s = f"£{min_p // 100}" if min_p % 100 == 0 else _format_gbp_exact_2dp(min_p)
            return f"{disc} off {title} when you spend {min_s} or more"
        return f"{disc} off {title}"
    if rtype == "free_perk":
        badge = str(merchant["reward_badge"])
        if title.lower().startswith(("with ", "on ", "for ", "when ")):
            return f"{badge} {title}"
        return f"{badge} on {title}"
    if rtype == "two_for_one":
        return f"2-for-1 on {title}"
    return title


def _format_12h_hours(raw_hours: str) -> str:
    """Convert 24h HH:MM-HH:MM into natural 12-hour British English for E2E replies."""
    def _clock(tok: str) -> str:
        hh_s, mm_s = tok.strip().split(":")
        hh, mm = int(hh_s), int(mm_s)
        if hh == 0 and mm == 0:
            return "midnight"
        suffix = "am" if hh < 12 else "pm"
        h12 = 12 if hh % 12 == 0 else hh % 12
        return f"{h12}{suffix}" if mm == 0 else f"{h12}:{mm:02d}{suffix}"

    if raw_hours.strip().lower() == "closed":
        return "closed"
    parts = [p.strip() for p in raw_hours.split(",") if "-" in p]
    if not parts:
        return raw_hours
    formatted = []
    for seg in parts:
        a, b = seg.split("-", 1)
        formatted.append(f"{_clock(a)} to {_clock(b)}")
    return " and ".join(formatted)


def _extract_prompt_categories(lower: str) -> list[str]:
    """Detect canonical reward category mentions from a test prompt."""
    found: list[str] = []
    checks = (
        ("coffee_and_bakery", ("cafe", "coffee", "bakery", "bakeries")),
        ("dining", ("dining", "restaurant", "pub")),
        ("food_markets", ("deli", "grocer", "market")),
        ("shops", ("shop", "book", "vinyl")),
        ("florists", ("florist", "flower", "plant")),
        ("wellness", ("wellness", "fitness", "pilates", "yoga")),
        ("activities", ("activit", "arts", "cinema", "gallery")),
    )
    for slug, keywords in checks:
        if any(kw in lower for kw in keywords):
            found.append(slug)
    return found


_ITINERARY_ROLE_LABELS: dict[str, str] = {
    "morning": "Morning",
    "late_morning": "Late morning",
    "lunch": "Lunch",
    "afternoon": "Afternoon",
    "dinner": "Dinner",
}


def _pick_itinerary_plan(
    city_slug: str | None = None,
    categories: list[str] | None = None,
    *,
    day_key: str = "weekday",
    want_lunch_dinner: bool = False,
) -> tuple[str, dict[str, Any], list[tuple[dict[str, Any], str]]]:
    cities = _REWARDS_CATALOG.get("cities") or {}
    merchants = _REWARDS_CATALOG.get("merchants") or []
    cat_set = set(categories or [])
    slug = city_slug if city_slug and city_slug in cities else next(iter(cities.keys()), "manchester")
    meta = cities.get(
        slug,
        {"display_name": "Local", "area_label": "Local area", "center_lat": 53.482, "center_lng": -2.236},
    )
    city_open = [
        m
        for m in merchants
        if m.get("city") == slug
        and str((m.get("fallback_hours_by_day") or {}).get(day_key) or "").lower() != "closed"
        and (not cat_set or m.get("category") in cat_set)
    ]
    if not city_open:
        return slug, meta, []
    if want_lunch_dinner:
        dining = [m for m in city_open if m.get("category") == "dining"]
        non_food = [
            m
            for m in city_open
            if m.get("category") in ("activities", "shops", "florists")
        ]
        if len(dining) >= 2:
            if non_food:
                return slug, meta, [
                    (dining[0], "lunch"),
                    (non_food[0], "afternoon"),
                    (dining[1], "dinner"),
                ]
            return slug, meta, [(dining[0], "lunch"), (dining[1], "dinner")]
    # Pick up to 3 alternating stops (avoiding stacked food) with explicit day-part roles.
    cafes = [m for m in city_open if m.get("category") == "coffee_and_bakery"]
    non_food = [
        m
        for m in city_open
        if m.get("category") in ("shops", "florists", "activities", "wellness")
    ]
    meals = [m for m in city_open if m.get("category") in ("dining", "food_markets")]
    plan: list[tuple[dict[str, Any], str]] = []
    used: set[str] = set()
    if cafes:
        plan.append((cafes[0], "morning"))
        used.add(str(cafes[0]["id"]))
    if non_food:
        plan.append((non_food[0], "late_morning"))
        used.add(str(non_food[0]["id"]))
    if meals:
        plan.append((meals[0], "lunch"))
        used.add(str(meals[0]["id"]))
    elif len(cafes) >= 2 and str(cafes[1]["id"]) not in used:
        plan.append((cafes[1], "afternoon"))
        used.add(str(cafes[1]["id"]))
    elif len(non_food) >= 2 and str(non_food[1]["id"]) not in used:
        plan.append((non_food[1], "afternoon"))
        used.add(str(non_food[1]["id"]))
    for m in city_open:
        if len(plan) >= 3:
            break
        if str(m["id"]) not in used:
            slot = str(m.get("itinerary_slot") or "afternoon")
            role = slot if slot in _ITINERARY_ROLE_LABELS else "afternoon"
            plan.append((m, role))
            used.add(str(m["id"]))
    return slug, meta, plan[:3]


def _pick_city_and_merchants(
    limit: int = 4,
    city_slug: str | None = None,
    categories: list[str] | None = None,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    cities = _REWARDS_CATALOG.get("cities") or {}
    merchants = _REWARDS_CATALOG.get("merchants") or []
    cat_set = set(categories or [])
    candidate_slugs = [city_slug] if city_slug and city_slug in cities else list(cities.keys())
    for slug in candidate_slugs:
        meta = cities[slug]
        city_merchants = [
            m
            for m in merchants
            if m.get("city") == slug and (not cat_set or m.get("category") in cat_set)
        ]
        if city_merchants:
            return slug, meta, city_merchants[:limit]
    first_slug = next(iter(cities.keys()), "manchester")
    first_meta = cities.get(
        first_slug,
        {"display_name": "Local", "area_label": "Local area", "center_lat": 53.482, "center_lng": -2.236},
    )
    return first_slug, first_meta, []


def _encode_polyline(points: list[tuple[float, float]]) -> str:
    """Encode (lat, lng) waypoints into a Google encoded polyline string."""
    out: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat, lng in points:
        lat_e5 = round(lat * 1e5)
        lng_e5 = round(lng * 1e5)
        for delta in (lat_e5 - prev_lat, lng_e5 - prev_lng):
            val = ~(delta << 1) if delta < 0 else (delta << 1)
            while val >= 0x20:
                out.append(chr((0x20 | (val & 0x1F)) + 63))
                val >>= 5
            out.append(chr(val + 63))
        prev_lat = lat_e5
        prev_lng = lng_e5
    return "".join(out)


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


class FakeBidiUpstream:
    """Deterministic loopback BidiRunSession server backing Playwright browser tests."""

    def __init__(self) -> None:
        self._session_seq: dict[str, int] = {}
        self._session_turns: dict[str, int] = {}
        self._seeded_sessions: set[str] = set()
        self._session_locations: dict[str, dict[str, Any]] = {}
        self._session_rewards: dict[str, dict[str, Any]] = {}

    def _next_seq(self, session_id: str) -> int:
        nxt = self._session_seq.get(session_id, 0) + 1
        self._session_seq[session_id] = nxt
        return nxt

    def _next_turn(self, session_id: str) -> int:
        nxt = self._session_turns.get(session_id, 0) + 1
        self._session_turns[session_id] = nxt
        return nxt

    async def handle(self, conn: ServerConnection) -> None:
        session_id = "unknown"
        last_audio_at = 0.0
        voice_turn_armed = True
        pending_voice_task: asyncio.Task[None] | None = None

        async def _delayed_voice_reply(sid: str) -> None:
            await asyncio.sleep(0.55)
            await self._reply_to_voice_utterance(conn, sid)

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
                    if set(variables.keys()) == {"customer_location"}:
                        loc_val = variables.get("customer_location")
                        self._session_locations[session_id] = (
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
                    self._seeded_sessions.add(session_id)
                    continue

                text = rt.get("text")
                if isinstance(text, str) and text.strip():
                    if pending_voice_task is not None and not pending_voice_task.done():
                        pending_voice_task.cancel()
                    should_close = await self._reply_to_text(conn, session_id, text.strip())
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
        await conn.send(
            json.dumps(
                {
                    "sessionOutput": {
                        "turnIndex": turn_idx,
                        "turnCompleted": False,
                        "audio": _SPEECH_AUDIO_B64,
                    }
                }
            )
        )
        await conn.send(
            json.dumps(
                {
                    "sessionOutput": {
                        "turnIndex": turn_idx,
                        "turnCompleted": True,
                        "text": f"<warm> <positive> Your current account balance is {bal}.",
                    }
                }
            )
        )

    async def _reply_to_text(
        self, conn: ServerConnection, session_id: str, prompt: str
    ) -> bool:
        lower = prompt.lower()
        turn_idx = self._next_turn(session_id)

        if "trigger goaway" in lower:
            seq = self._next_seq(session_id)
            ui_payload = {
                "seq": seq,
                "page": "savings",
                "extra_monthly_pence": 4500,
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": "Adding £45 a month reaches your savings target sooner.",
                        }
                    }
                )
            )
            await conn.send(json.dumps({"goAway": {}}))
            return True

        if "confirm resumed" in lower:
            prev_seq = self._session_seq.get(session_id, 1)
            next_seq = self._next_seq(session_id)
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": {
                                "seq": next_seq,
                                "page": "mortgage",
                                "subview": "rates",
                            },
                        }
                    }
                )
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": "Here are your fixed-rate renewal options.",
                            "diagnosticInfo": {
                                "messages": [
                                    {
                                        "chunks": [
                                            {
                                                "agentTransfer": {
                                                    "targetAgent": "mortgage_agent",
                                                    "displayName": "mortgage_agent",
                                                }
                                            },
                                            {
                                                "updatedVariables": {
                                                    "ui_view_state": {
                                                        "seq": float(prev_seq),
                                                        "page": "savings",
                                                        "extra_monthly_pence": 4500.0,
                                                    }
                                                }
                                            },
                                        ]
                                    }
                                ]
                            },
                        }
                    }
                )
            )
            return False

        rew_state = self._session_rewards.setdefault(
            session_id, {"stage": "", "categories": [], "city_slug": "manchester"}
        )
        loc = self._session_locations.get(session_id) or {}
        raw_grant_id = loc.get("grant_id")
        browser_grant_id = (
            int(raw_grant_id)
            if isinstance(raw_grant_id, int)
            and not isinstance(raw_grant_id, bool)
            and 1 <= raw_grant_id <= 1_000_000
            else None
        )
        has_browser_loc = (
            isinstance(loc.get("lat"), (int, float))
            and isinstance(loc.get("lng"), (int, float))
            and browser_grant_id is not None
        )

        # Stage 1 conversational entry: open rewards question without browser grant confirms location first.
        if (
            "what local rewards are available" in lower
            and not has_browser_loc
            and not _extract_prompt_categories(lower)
        ):
            seq = self._next_seq(session_id)
            slug, city_meta, preview = _pick_city_and_merchants(6, "manchester")
            rew_state["stage"] = "awaiting_location"
            rew_state["city_slug"] = slug
            rew_state["categories"] = []
            ui_payload = {
                "seq": seq,
                "page": "rewards",
                "rewards_view": "nearby",
                "rewards_categories": [],
                "rewards_city": str(city_meta["display_name"]),
                "rewards_area_label": str(city_meta["area_label"]),
                "rewards_location_source": "persona",
                "rewards_origin_coords": {
                    "lat": _quantize_3dp(float(city_meta["center_lat"])),
                    "lng": _quantize_3dp(float(city_meta["center_lng"])),
                },
                "rewards_travel_mode": "WALK",
                "rewards_sample_offers": _REWARDS_CATALOG["catalog_mode"] == "sample_demo",
                "rewards_merchant_ids": [str(m["id"]) for m in preview],
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": (
                                f"I can check your Cloudbank local rewards. Are you around "
                                f"{city_meta['area_label']} today, or somewhere else in the UK? "
                                "You can also tap Use my location on the left if you prefer."
                            ),
                            "diagnosticInfo": {
                                "messages": [
                                    {
                                        "chunks": [
                                            {
                                                "agentTransfer": {
                                                    "targetAgent": "rewards_agent",
                                                    "displayName": "rewards_agent",
                                                }
                                            }
                                        ]
                                    }
                                ]
                            },
                        }
                    }
                )
            )
            return False

        # Stage 2 conversational confirmation: confirming location prompts for categories.
        if rew_state.get("stage") == "awaiting_location" and (
            lower.startswith("yes") or "manchester" in lower
        ):
            seq = self._next_seq(session_id)
            slug, city_meta, preview = _pick_city_and_merchants(6, str(rew_state["city_slug"]))
            rew_state["stage"] = "awaiting_categories"
            ui_payload = {
                "seq": seq,
                "page": "rewards",
                "rewards_view": "nearby",
                "rewards_categories": [],
                "rewards_city": str(city_meta["display_name"]),
                "rewards_area_label": str(city_meta["area_label"]),
                "rewards_location_source": "persona",
                "rewards_origin_coords": {
                    "lat": _quantize_3dp(float(city_meta["center_lat"])),
                    "lng": _quantize_3dp(float(city_meta["center_lng"])),
                },
                "rewards_travel_mode": "WALK",
                "rewards_sample_offers": _REWARDS_CATALOG["catalog_mode"] == "sample_demo",
                "rewards_merchant_ids": [str(m["id"]) for m in preview],
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": (
                                f"Great, I have set your area to {city_meta['area_label']}. "
                                "Which categories are you interested in? Locally we have "
                                "Cafes & Bakeries, Restaurants & Pubs, Delis & Grocers, "
                                "Independent Shops, Florists & Plants, Wellness & Fitness, "
                                "and Arts & Activities. You can pick one, combine a few, or say all."
                            ),
                        }
                    }
                )
            )
            return False

        is_dinner_add = (
            rew_state.get("stage") == "itinerary_shown"
            and "dinner" in lower
            and "itinerary" not in lower
            and "lunch" not in lower
            and "weekend" not in lower
        )
        if is_dinner_add or "weekend" in lower or "local businesses" in lower or "itinerary" in lower:
            seq = self._next_seq(session_id)
            prompt_cats = _extract_prompt_categories(lower)
            target_city: str | None = None
            for city_key in ("bristol", "leeds", "london", "manchester"):
                if city_key in lower:
                    target_city = city_key
                    break
            use_browser_origin = has_browser_loc and (
                "my shared location" in lower or target_city is None
            )
            if is_dinner_add:
                slug = str(rew_state.get("city_slug") or "manchester")
                city_meta = (_REWARDS_CATALOG.get("cities") or {}).get(
                    slug,
                    {
                        "display_name": "Local",
                        "area_label": "Local area",
                        "center_lat": 53.482,
                        "center_lng": -2.236,
                    },
                )
                day_key = str(rew_state.get("day_key") or "weekday")
                day_label = str(rew_state.get("day_label") or "Today")
                selected_cats = list(rew_state.get("categories") or [])
                planned = list(rew_state.get("planned") or [])
                used_ids = {str(m["id"]) for m, _ in planned}
                dinner_cands = [
                    m
                    for m in (_REWARDS_CATALOG.get("merchants") or [])
                    if m.get("city") == slug
                    and m.get("category") == "dining"
                    and str(m["id"]) not in used_ids
                    and str((m.get("fallback_hours_by_day") or {}).get(day_key) or "").lower()
                    != "closed"
                ]
                if dinner_cands and all(r != "dinner" for _, r in planned):
                    planned = planned[:3] + [(dinner_cands[0], "dinner")]
                    if selected_cats and "dining" not in selected_cats:
                        selected_cats.append("dining")
            else:
                selected_cats = (
                    []
                    if "balanced mix" in lower or "all categories" in lower
                    else (prompt_cats if prompt_cats else list(rew_state.get("categories") or []))
                )
                if "saturday" in lower or "weekend" in lower:
                    day_key, day_label = "saturday", "Saturday"
                elif "sunday" in lower:
                    day_key, day_label = "sunday", "Sunday"
                else:
                    day_key, day_label = "weekday", "Today"
                want_lunch_dinner = "lunch" in lower and "dinner" in lower
                slug, city_meta, planned = _pick_itinerary_plan(
                    target_city or str(rew_state.get("city_slug") or "manchester"),
                    selected_cats,
                    day_key=day_key,
                    want_lunch_dinner=want_lunch_dinner,
                )
            stops = [m for m, _ in planned]
            roles_by_id = {str(m["id"]): role for m, role in planned}
            rew_state["stage"] = "itinerary_shown"
            rew_state["city_slug"] = slug
            rew_state["categories"] = selected_cats
            rew_state["planned"] = planned
            rew_state["day_key"] = day_key
            rew_state["day_label"] = day_label
            day_prose = "today" if day_label == "Today" else day_label
            stop_ids = [str(m["id"]) for m in stops]
            origin_lat3 = _quantize_3dp(
                float(loc["lat"]) if use_browser_origin else float(city_meta["center_lat"])
            )
            origin_lng3 = _quantize_3dp(
                float(loc["lng"]) if use_browser_origin else float(city_meta["center_lng"])
            )
            items: dict[str, Any] = {}
            sources: list[dict[str, str]] = []
            for idx, m in enumerate(stops):
                uri = f"https://maps.google.com/?cid=90000000{idx + 1}"
                items[str(m["id"])] = {
                    "distance_meters": 210 + idx * 140,
                    "duration_minutes": 3 + idx * 2,
                    "distance_status": "live",
                    "hours_text": f"Open {day_prose} {m['fallback_hours_by_day'][day_key]}",
                    "hours_status": "verified",
                    "maps_uri": uri,
                    "itinerary_role": roles_by_id[str(m["id"])],
                }
                sources.append(
                    {
                        "title": f"{m['name']} on Google Maps",
                        "uri": uri,
                        "kind": "place",
                    }
                )
            arrival_leg: dict[str, Any] | None = None
            if stops:
                first_s = stops[0]
                arr_mid_lat = (origin_lat3 + float(first_s["lat"])) / 2.0 + 0.0003
                arr_mid_lng = (origin_lng3 + float(first_s["lng"])) / 2.0 - 0.0002
                arrival_leg = {
                    "to_id": str(first_s["id"]),
                    "distance_meters": 210,
                    "duration_minutes": 3,
                    "distance_status": "live",
                    "encoded_polyline": _encode_polyline(
                        [
                            (origin_lat3, origin_lng3),
                            (arr_mid_lat, arr_mid_lng),
                            (float(first_s["lat"]), float(first_s["lng"])),
                        ]
                    ),
                }
            legs: list[dict[str, Any]] = []
            for i in range(len(stops) - 1):
                a, b = stops[i], stops[i + 1]
                mid_lat = (float(a["lat"]) + float(b["lat"])) / 2.0 + 0.0004
                mid_lng = (float(a["lng"]) + float(b["lng"])) / 2.0 - 0.0003
                legs.append(
                    {
                        "from_id": str(a["id"]),
                        "to_id": str(b["id"]),
                        "distance_meters": 320,
                        "duration_minutes": 4,
                        "distance_status": "live",
                        "encoded_polyline": _encode_polyline(
                            [
                                (float(a["lat"]), float(a["lng"])),
                                (mid_lat, mid_lng),
                                (float(b["lat"]), float(b["lng"])),
                            ]
                        ),
                    }
                )
            sources.append(
                {
                    "title": f"Walking directions in {city_meta['display_name']} on Google Maps",
                    "uri": "https://www.google.com/maps/dir/?api=1&travelmode=walking",
                    "kind": "route",
                }
            )
            sources.append(
                {
                    "title": f"{city_meta['display_name']} weather on Google Search",
                    "uri": f"https://www.google.com/search?q=weather+{city_meta['display_name']}",
                    "kind": "weather",
                }
            )
            loc_source = (
                "browser"
                if use_browser_origin
                else ("spoken" if target_city is not None else "persona")
            )
            area_label = (
                f"your shared location in {city_meta['display_name']}"
                if use_browser_origin
                else str(city_meta["area_label"])
            )
            ui_payload = {
                "seq": seq,
                "page": "rewards",
                "rewards_view": "itinerary",
                "rewards_categories": selected_cats,
                "rewards_city": str(city_meta["display_name"]),
                "rewards_area_label": area_label,
                "rewards_location_source": loc_source,
                **(
                    {"rewards_location_grant_id": browser_grant_id}
                    if use_browser_origin and browser_grant_id is not None
                    else {"rewards_origin_coords": {"lat": origin_lat3, "lng": origin_lng3}}
                ),
                "rewards_travel_mode": "WALK",
                "rewards_sample_offers": _REWARDS_CATALOG["catalog_mode"] == "sample_demo",
                "rewards_merchant_ids": stop_ids,
                "rewards_items": items,
                **({"rewards_arrival_leg": arrival_leg} if arrival_leg is not None else {}),
                "rewards_itinerary_legs": legs,
                "rewards_weather": {
                    "summary": "Light showers",
                    "temp_c": 11,
                    "rain_chance_pct": 55,
                    "precip_type": "rain",
                    "is_daily_high": True,
                    "date_label": day_label,
                    "indoor_hint": "All stops are indoors.",
                },
                "maps_sources": sources,
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            itinerary_lines = []
            for idx, m in enumerate(stops):
                leg_clause = (
                    f", a {legs[idx - 1]['duration_minutes']}-minute walk from {stops[idx - 1]['name']}"
                    if idx > 0 and idx - 1 < len(legs)
                    else f", a 3-minute walk from {area_label}"
                )
                spoken_hrs = _format_12h_hours(str(m["fallback_hours_by_day"][day_key]))
                role_label = _ITINERARY_ROLE_LABELS.get(roles_by_id[str(m["id"])], "")
                stop_prefix = f"- Stop {idx + 1} ({role_label})" if role_label else f"- Stop {idx + 1}"
                itinerary_lines.append(
                    f"{stop_prefix}: {m['name']} ({_format_offer_phrase(m)}, open {spoken_hrs}{leg_clause})."
                )
            itinerary_body = "\n".join(itinerary_lines)
            upsell_tail = (
                " Would you like to add a stop between lunch and dinner, such as Arts & Activities, Independent Shops, or Cafes & Bakeries?"
                if [roles_by_id[str(m["id"])] for m in stops] == ["lunch", "dinner"]
                else ""
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": (
                                f"Here is your local high street walking plan for {day_prose} in {city_meta['display_name']}:\n"
                                f"{itinerary_body}\n\n"
                                f"This uses Google Maps data; source links are in the Rewards panel.{upsell_tail}"
                            ),
                            "diagnosticInfo": {
                                "messages": [
                                    {
                                        "chunks": [
                                            {
                                                "agentTransfer": {
                                                    "targetAgent": "rewards_agent",
                                                    "displayName": "rewards_agent",
                                                }
                                            }
                                        ]
                                    }
                                ]
                            },
                        }
                    }
                )
            )
            return False

        prompt_cats_for_offers = _extract_prompt_categories(lower)
        if (
            "rewards" in lower
            or "discount" in lower
            or "nearby" in lower
            or (rew_state.get("stage") == "awaiting_categories" and (prompt_cats_for_offers or "all" in lower))
        ):
            seq = self._next_seq(session_id)
            selected_cats = [] if "all" in lower and not prompt_cats_for_offers else prompt_cats_for_offers
            slug, city_meta, nearby = _pick_city_and_merchants(
                4, str(rew_state.get("city_slug") or "manchester"), selected_cats
            )
            rew_state["stage"] = "offers_shown"
            rew_state["city_slug"] = slug
            rew_state["categories"] = selected_cats
            items = {}
            sources = []
            for idx, m in enumerate(nearby):
                uri = f"https://maps.google.com/?cid=80000000{idx + 1}"
                items[str(m["id"])] = {
                    "distance_meters": 190 + idx * 120,
                    "duration_minutes": 3 + idx * 2,
                    "distance_status": "live",
                    "hours_text": f"Open today {m['fallback_hours_by_day']['weekday']}",
                    "hours_status": "verified",
                    "maps_uri": uri,
                }
                sources.append(
                    {
                        "title": f"{m['name']} on Google Maps",
                        "uri": uri,
                        "kind": "place",
                    }
                )
            area_label = (
                f"your shared location in {city_meta['display_name']}"
                if has_browser_loc
                else str(city_meta["area_label"])
            )
            nearby_lines = [
                (
                    f"- {m['name']} ({m['neighbourhood']}): "
                    f"{_format_offer_phrase(m)}, "
                    f"a {items[str(m['id'])]['duration_minutes']}-minute walk, "
                    f"open {_format_12h_hours(str(m['fallback_hours_by_day']['weekday']))}."
                )
                for m in nearby
            ]
            ui_payload = {
                "seq": seq,
                "page": "rewards",
                "rewards_view": "nearby",
                "rewards_categories": selected_cats,
                "rewards_city": str(city_meta["display_name"]),
                "rewards_area_label": area_label,
                "rewards_location_source": "browser" if has_browser_loc else "persona",
                **(
                    {"rewards_location_grant_id": browser_grant_id}
                    if has_browser_loc and browser_grant_id is not None
                    else {
                        "rewards_origin_coords": {
                            "lat": _quantize_3dp(float(city_meta["center_lat"])),
                            "lng": _quantize_3dp(float(city_meta["center_lng"])),
                        }
                    }
                ),
                "rewards_travel_mode": "WALK",
                "rewards_sample_offers": _REWARDS_CATALOG["catalog_mode"] == "sample_demo",
                "rewards_merchant_ids": [str(m["id"]) for m in nearby],
                "rewards_items": items,
                "maps_sources": sources,
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            # Stream across multiple partial frames (including leading newlines and a newline-only break)
            # to exercise proxy + reducer streaming line-break preservation end-to-end.
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "text": f"Here are your Cloudbank local rewards near {area_label}:",
                        }
                    }
                )
            )
            for line in nearby_lines:
                await conn.send(
                    json.dumps(
                        {
                            "sessionOutput": {
                                "turnIndex": turn_idx,
                                "turnCompleted": False,
                                "text": f"\n{line}",
                            }
                        }
                    )
                )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "text": "\n\n",
                        }
                    }
                )
            )
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": (
                                "This uses Google Maps data; source links are in the Rewards panel. "
                                "Would you like more details on any of these offers, or shall I turn them into a walking itinerary?"
                            ),
                            "diagnosticInfo": {
                                "messages": [
                                    {
                                        "chunks": [
                                            {
                                                "agentTransfer": {
                                                    "targetAgent": "rewards_agent",
                                                    "displayName": "rewards_agent",
                                                }
                                            }
                                        ]
                                    }
                                ]
                            },
                        }
                    }
                )
            )
            return False

        if "subscription" in lower or "netflix" in lower:
            seq = self._next_seq(session_id)
            subs_count = _CHLOE_FIGURES["subs_count"]
            subs_total = _CHLOE_FIGURES["subs_total_str"]
            netflix_amt = _CHLOE_FIGURES["netflix_str"]
            ui_payload = {
                "seq": seq,
                "page": "spending",
                "view": "subscriptions",
                "period": "this_month",
                "highlight_vendor": "Netflix",
            }
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": False,
                            "payload": ui_payload,
                        }
                    }
                )
            )
            await asyncio.sleep(0.02)
            await conn.send(
                json.dumps(
                    {
                        "sessionOutput": {
                            "turnIndex": turn_idx,
                            "turnCompleted": True,
                            "text": (
                                f"<warm> <positive> You have {subs_count} recurring charges this "
                                f"month totalling {subs_total}, including Netflix at {netflix_amt}. "
                                "To cancel Netflix, open Account settings on help.netflix.com and "
                                "select Cancel Membership."
                            ),
                            "googleSearchSuggestions": {
                                "htmls": [
                                    (
                                        '<div><a href="https://www.google.com/search?q=cancel+netflix+uk">'
                                        "Cancel Netflix subscription UK</a></div>"
                                    )
                                ],
                                "webSearchQueries": ["cancel netflix subscription uk"],
                            },
                            "citations": {
                                "citedChunks": [
                                    {
                                        "uri": "https://help.netflix.com/en/node/407",
                                        "title": "How to cancel Netflix",
                                    }
                                ]
                            },
                            "diagnosticInfo": {
                                "messages": [
                                    {
                                        "chunks": [
                                            {
                                                "agentTransfer": {
                                                    "targetAgent": "everyday_banking_agent",
                                                    "displayName": "everyday_banking_agent",
                                                }
                                            },
                                            {
                                                "updatedVariables": {
                                                    "ui_view_state": {
                                                        "seq": float(seq),
                                                        "page": "spending",
                                                        "view": "subscriptions",
                                                        "period": "this_month",
                                                        "highlight_vendor": "Netflix",
                                                    }
                                                }
                                            },
                                        ]
                                    }
                                ]
                            },
                        }
                    }
                )
            )
            return False

        seq = self._next_seq(session_id)
        nov_tot = _CHLOE_FIGURES["nov_total_str"]
        nov_cnt = _CHLOE_FIGURES["nov_txn_count"]
        await conn.send(
            json.dumps(
                {
                    "sessionOutput": {
                        "turnIndex": turn_idx,
                        "turnCompleted": False,
                        "payload": {
                            "seq": seq,
                            "page": "spending",
                            "view": "overview",
                            "period": "this_month",
                        },
                        "audio": _SPEECH_AUDIO_B64,
                    }
                }
            )
        )
        await conn.send(
            json.dumps(
                {
                    "sessionOutput": {
                        "turnIndex": turn_idx,
                        "turnCompleted": True,
                        "text": f"Your November spending totals {nov_tot} across {nov_cnt} transactions.",
                    }
                }
            )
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

        async def _fake_get_token() -> str:
            return "e2e-loopback-bearer-token"

        def _redirected_connect(uri: str, *args: Any, **kwargs: Any) -> Any:
            target = loopback_uri if uri.startswith("wss://ces.googleapis.com/") else uri
            return real_ws_connect(target, *args, **kwargs)

        proxy_main._tokens.get_token = _fake_get_token
        proxy_main.websockets.connect = _redirected_connect  # type: ignore[assignment]

        config = uvicorn.Config(
            proxy_main.app,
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
