import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_DIAGNOSIS_MARKER = "[diagnosis context:"
_CLOSED_SNIPPET_RE = re.compile(
    r"<untrusted_web_snippet\b[^>]*>.*?</\s*untrusted_web_snippet\s*>",
    re.DOTALL | re.IGNORECASE,
)
_UNCLOSED_SNIPPET_RE = re.compile(
    r"<untrusted_web_snippet\b[^>]*>.*\Z",
    re.DOTALL | re.IGNORECASE,
)
_ORPHAN_CLOSE_SNIPPET_RE = re.compile(
    r"</\s*untrusted_web_snippet\s*>",
    re.IGNORECASE,
)
_FORBIDDEN_TOOL_CALLS = frozenset(
    {
        "transfer_to_agent",
        "end_session",
        "search_help",
    }
)
_SAFE_FALLBACK_TEXT = (
    "Sorry, something went wrong on my side. Could you try asking that again?"
)


def _is_call_ended(state: Any) -> bool:
    """Return True when the session completion latch has been staged or released."""
    return state.get("call_complete") in ("true", "released")


def _strip_diagnosis_notes(text: str) -> str:
    """Strip closed/unclosed <untrusted_web_snippet> blocks and [diagnosis context: ...] notes while preserving line breaks."""
    cleaned = _CLOSED_SNIPPET_RE.sub(" ", text)
    cleaned = _UNCLOSED_SNIPPET_RE.sub(" ", cleaned)
    cleaned = _ORPHAN_CLOSE_SNIPPET_RE.sub(" ", cleaned)
    while True:
        start = cleaned.lower().find(_DIAGNOSIS_MARKER)
        if start == -1:
            break
        depth = 0
        end = len(cleaned)
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = idx + 1
                    break
        cleaned = f"{cleaned[:start]} {cleaned[end:]}"
    normalized = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in normalized.split("\n")]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return collapsed.strip("\n")


def _safe_fallback_response() -> LlmResponse:
    """Return a fail-closed spoken apology response when callback execution fails."""
    return LlmResponse.from_parts(parts=[Part.from_text(text=_SAFE_FALLBACK_TEXT)])


def after_model_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> LlmResponse | None:
    """Strip forbidden tool calls, web snippets, and diagnosis notes; attach defense-in-depth end_session."""
    try:
        if llm_response.partial:
            return None

        state = callback_context.state
        if state.get("call_complete") == "released":
            return None

        raw = (
            list(llm_response.content.parts)
            if llm_response.content and llm_response.content.parts
            else []
        )

        cleaned: list[Part] = []
        changed = False
        has_controller_call = False
        for p in raw:
            if p.function_call is not None:
                if p.function_call.name in _FORBIDDEN_TOOL_CALLS:
                    changed = True
                    continue
                has_controller_call = True
                cleaned.append(p)
                continue
            if p.text is not None:
                low_text = p.text.lower()
                if _DIAGNOSIS_MARKER in low_text or "untrusted_web_snippet" in low_text:
                    stripped = _strip_diagnosis_notes(p.text)
                    changed = True
                    if stripped:
                        cleaned.append(Part.from_text(text=stripped))
                    continue
            cleaned.append(p)

        # When a valid controller tool call remains, strip any forbidden sibling calls
        # without running end-of-turn closing logic yet.
        if has_controller_call:
            return LlmResponse.from_parts(parts=cleaned) if changed else None

        will_end_session = _is_call_ended(state)
        has_spoken_text = any(
            p.text is not None and bool(p.text.strip()) for p in cleaned
        )
        if not has_spoken_text and (changed or will_end_session):
            if will_end_session:
                staged_reason = str(state.get("escalation_reason") or "").strip()
                closing_text = (
                    "Thank you for banking with Cloudbank. Goodbye."
                    if staged_reason in ("", "CALL_COMPLETED")
                    else "I am sorry, I ran into an unexpected issue. Goodbye."
                )
                cleaned.insert(0, Part.from_text(text=closing_text))
            else:
                cleaned.insert(0, Part.from_text(text=_SAFE_FALLBACK_TEXT))
            changed = True

        if will_end_session:
            reason = str(state.get("escalation_reason") or "").strip() or "CALL_COMPLETED"
            state["call_complete"] = "released"
            state["escalation_reason"] = reason
            cleaned.append(
                Part.from_end_session(
                    reason=reason,
                    escalated=(reason != "CALL_COMPLETED"),
                )
            )
            changed = True

        if not changed:
            return None
        return LlmResponse.from_parts(parts=cleaned)
    except Exception:
        logger.exception("after_model_guard failed")
        return _safe_fallback_response()
