import math
from collections.abc import Callable
from datetime import date
from typing import Any

# BEGIN GROUP: dates_iso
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
# END GROUP: dates_iso

# BEGIN GROUP: dates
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
# END GROUP: dates

# BEGIN GROUP: core
def _emit_ui_view(payload: dict[str, Any]) -> None:
    """Increment ui_view_state.seq monotonically and attach per-vendor anomaly state on spending views."""
    current = dict(context.state.get("ui_view_state") or {})
    next_seq = int(current.get("seq") or 0) + 1
    updated = dict(payload)
    if updated.get("page") == "spending" and "anomaly_by_vendor" not in updated:
        raw_everyday = context.state.get("everyday_state")
        by_vendor = (
            raw_everyday.get("anomaly_by_vendor")
            if isinstance(raw_everyday, dict)
            else None
        )
        if isinstance(by_vendor, dict) and by_vendor:
            updated["anomaly_by_vendor"] = {
                str(k): str(v)
                for k, v in by_vendor.items()
                if v in ("confirmed", "unrecognised")
            }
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
# END GROUP: core

# BEGIN GROUP: spoke_pivot
_DEFAULT_SPOKE_PASS_LIMIT = 4


def _stage_spoke_transfer(
    target_agent: str,
    label: str,
    *,
    clear_handoff: bool = False,
    pass_limit: int = _DEFAULT_SPOKE_PASS_LIMIT,
    on_stage: Callable[[], None] | None = None,
    action: str = "",
) -> dict[str, str]:
    """Guard pass count, run optional on_stage cleanup, and stage target_agent silently."""
    if int(context.state.get("pass_count") or "0") > pass_limit:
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
# END GROUP: spoke_pivot

# BEGIN GROUP: money_gbp
def _format_gbp(amount_pence: int) -> str:
    """Format integer pence as £X,XXX when whole pounds else £X,XXX.XX."""
    sign = "-" if amount_pence < 0 else ""
    pounds, pence = divmod(abs(amount_pence), 100)
    if pence == 0:
        return f"{sign}£{pounds:,}"
    return f"{sign}£{pounds:,}.{pence:02d}"
# END GROUP: money_gbp

# BEGIN GROUP: money_bps
def _format_bps(rate_bps: int) -> str:
    """Format integer basis points as X.XX%."""
    whole, frac = divmod(abs(rate_bps), 100)
    return f"{whole}.{frac:02d}%"
# END GROUP: money_bps

# BEGIN GROUP: money_half_up
def _half_up(n: int, d: int) -> int:
    """Exact integer half-up division for n >= 0 and d > 0."""
    return (n * 2 + d) // (2 * d)
# END GROUP: money_half_up

# BEGIN GROUP: money_math
def _to_pence(raw: float | int) -> int:
    """Clamp model-supplied pound float to [0, £10M] and convert to integer pence."""
    fx = float(raw or 0.0)
    if not math.isfinite(fx):
        return 0
    clamped = max(0.0, min(fx, 10_000_000.0))
    return int(math.floor(clamped * 100.0 + 0.5))
# END GROUP: money_math
