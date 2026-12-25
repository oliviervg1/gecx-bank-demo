import math
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

_PLATFORM_CURRENT_DATE_KEY = "current_date"


def _parse_iso_date_strict(
    raw: str,
    *,
    min_year: int | None = None,
    max_year: int | None = None,
) -> date | None:
    """Parse strict YYYY-MM-DD calendar date with optional inclusive year bounds."""
    text = raw.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    y_s, m_s, d_s = text[:4], text[5:7], text[8:10]
    if not (y_s.isdigit() and m_s.isdigit() and d_s.isdigit()):
        return None
    year, month, day = int(y_s), int(m_s), int(d_s)
    if min_year is not None and year < min_year:
        return None
    if max_year is not None and year > max_year:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


_DEFAULT_DEMO_DATE = "2026-11-24"
_DEFAULT_DEMO_YMD = (2026, 11, 24)
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _parse_demo_date() -> tuple[int, int, int]:
    """Parse and validate YYYY-MM-DD as a real calendar date in 2000..2100."""
    raw = (
        str(context.state.get("demo_date") or "").strip()
        or str(context.state.get(_PLATFORM_CURRENT_DATE_KEY) or "").strip()
        or _DEFAULT_DEMO_DATE
    )
    parsed = _parse_iso_date_strict(raw, min_year=2000, max_year=2100)
    if parsed is not None:
        return parsed.year, parsed.month, parsed.day
    return _DEFAULT_DEMO_YMD


def _emit_ui_view(payload: dict[str, Any]) -> None:
    """Increment ui_view_state.seq monotonically and store the updated view state."""
    current = dict(context.state.get("ui_view_state") or {})
    next_seq = int(current.get("seq") or 0) + 1
    updated = dict(payload)
    updated["seq"] = next_seq
    context.state["ui_view_state"] = updated


def _capabilities_message() -> str:
    """Return the shared four-product capabilities summary."""
    return (
        "I can help with everyday banking and spending, your savings pot and goal "
        "projections, your mortgage payments and renewal options, or local partner "
        "rewards and walking plans. Which area would you like to explore?"
    )


def _farewell_response() -> dict[str, str]:
    """Latch session completion, clear handoff state, and return the closing line."""
    first_name = str(context.state.get("first_name") or "").strip()
    context.state["unclear_count"] = "0"
    context.state["handoff_context"] = {}
    context.state["escalation_reason"] = "CALL_COMPLETED"
    context.state["call_complete"] = "true"
    suffix = f", {first_name}" if first_name else ""
    return {
        "agent_action": f"You're very welcome{suffix}. Have a great rest of your day, and goodbye."
    }


def _shared_navigation_response(intent: str) -> dict[str, str]:
    """Handle NAVIGATE_HOME, NAVIGATE_PROFILE, or CAPABILITIES consistently across hub and spokes."""
    context.state["unclear_count"] = "0"
    if intent == "NAVIGATE_HOME":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "home"})
        return {
            "agent_action": "I've opened your Home summary on screen. What would you like to check next?"
        }
    if intent == "NAVIGATE_PROFILE":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "profile"})
        return {
            "agent_action": "I've opened your Profile page, where your personal details and card controls live. Let me know what else you'd like to look at."
        }
    return {"agent_action": _capabilities_message()}


def _increment_unclear(strike_one_prompt: str) -> dict[str, str] | None:
    """Advance two-strike unclear counter; return Strike 1 prompt or None on Strike 2."""
    strikes = int(context.state.get("unclear_count") or "0")
    if strikes == 0:
        context.state["unclear_count"] = "1"
        return {"agent_action": strike_one_prompt}
    context.state["unclear_count"] = "0"
    context.state["handoff_context"] = {}
    return None


def _unclear_reset_home_response() -> dict[str, str]:
    """Navigate to Home and restate capabilities on Strike 2 without ending the session."""
    _emit_ui_view({"page": "home"})
    return {
        "agent_action": f"I've opened your Home summary on screen. {_capabilities_message()}"
    }


_DEFAULT_SPOKE_PASS_LIMIT = 4

_SPOKE_TARGETS: dict[str, tuple[str, str]] = {
    "EVERYDAY_BANKING": ("everyday_banking_agent", "everyday banking and spending"),
    "SAVINGS": ("savings_agent", "savings projections"),
    "MORTGAGES": ("mortgage_agent", "mortgage options"),
    "REWARDS": ("rewards_agent", "local partner rewards"),
}


def _stage_spoke_transfer(
    target_agent: str,
    label: str,
    *,
    clear_handoff: bool = False,
    on_stage: Callable[[], None] | None = None,
    action: str = "",
) -> dict[str, str]:
    """Guard pass count, run optional on_stage cleanup, and stage target_agent silently."""
    if int(context.state.get("pass_count") or "0") > _DEFAULT_SPOKE_PASS_LIMIT:
        return {
            "agent_action": f"Sure, tell me what you'd like to check on your {label}."
        }
    if on_stage is not None:
        on_stage()
    context.state["unclear_count"] = "0"
    if clear_handoff:
        context.state["handoff_context"] = {}
    context.state["target_agent"] = target_agent
    return {"agent_action": action or f"Customer wants to explore {label}."}


def _dispatch_spoke_switch(
    switch_intent: str,
    *,
    allowed_targets: tuple[str, ...],
    unclear_fn: Callable[[], dict[str, str]],
    on_farewell: Callable[[], None] | None = None,
    on_navigate: Callable[[], None] | None = None,
    on_stage: Callable[[], None] | None = None,
    clear_handoff_on_all: bool = False,
) -> dict[str, str]:
    """Handle standard spoke FAREWELL, local navigation, capabilities, and cross-spoke pivots."""
    if switch_intent == "FAREWELL":
        if on_farewell is not None:
            on_farewell()
        return _farewell_response()

    if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE", "CAPABILITIES"):
        if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE") and on_navigate is not None:
            on_navigate()
        return _shared_navigation_response(switch_intent)

    if switch_intent in allowed_targets and switch_intent in _SPOKE_TARGETS:
        target, label = _SPOKE_TARGETS[switch_intent]
        return _stage_spoke_transfer(
            target,
            label,
            clear_handoff=(clear_handoff_on_all or switch_intent == "REWARDS"),
            on_stage=on_stage,
        )

    return unclear_fn()


def _format_gbp(amount_pence: int) -> str:
    """Format integer pence as £X,XXX when whole pounds else £X,XXX.XX."""
    sign = "-" if amount_pence < 0 else ""
    pounds, pence = divmod(abs(amount_pence), 100)
    if pence == 0:
        return f"{sign}£{pounds:,}"
    return f"{sign}£{pounds:,}.{pence:02d}"


def _format_bps(rate_bps: int) -> str:
    """Format integer basis points as X.XX%."""
    whole, frac = divmod(abs(rate_bps), 100)
    return f"{whole}.{frac:02d}%"


def _half_up(n: int, d: int) -> int:
    """Exact integer half-up division for n >= 0 and d > 0."""
    return (n * 2 + d) // (2 * d)


def _to_pence(raw: float | int) -> int:
    """Clamp model-supplied pound amount to [0, £10M] and round half-up to integer pence."""
    fx = float(raw or 0.0)
    if not math.isfinite(fx) or fx <= 0.0:
        return 0
    clamped = min(fx, 10_000_000.0)
    return int((Decimal(str(clamped)) * 100).to_integral_value(rounding=ROUND_HALF_UP))
