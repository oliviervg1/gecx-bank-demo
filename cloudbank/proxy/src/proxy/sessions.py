"""Per-application session registry encapsulating concurrency limits and resume bindings."""
from __future__ import annotations

import asyncio
import collections
import re
import time
import uuid
from typing import Any

from .config import (
    VariableValidationError,
    max_concurrent_sessions,
    max_sessions_per_user,
)
from .protocol import Persona

MAX_TRACKED_SESSIONS = 256
SESSION_BINDING_TTL_SECONDS = 3600.0

_SESSION_ID_RE = re.compile(
    r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


class SessionRegistry:
    """App-scoped registry for WebSocket concurrency caps and verified session resume state."""

    def __init__(self) -> None:
        self._semaphore_limit = max_concurrent_sessions()
        self._semaphore = asyncio.Semaphore(self._semaphore_limit)
        self.active_session_count = 0
        self.session_personas: collections.OrderedDict[
            str, tuple[Persona, str | None]
        ] = collections.OrderedDict()
        self.session_persona_timestamps: dict[str, float] = {}
        # Bounded per-session streaming sanitizer state (<= 512 UTF-8 bytes), pruned with bindings.
        self.session_sanitizer_states: dict[str, dict[str, Any]] = {}
        # Active per-session attachment tokens so an older overlapping leg never overwrites a newer leg.
        self.session_attachments: dict[str, object] = {}
        self.active_session_ids: dict[str, int] = {}
        self.active_user_sessions: dict[str, int] = {}

    def reset(self) -> None:
        """Clear all tracked bindings, active counts, and refresh the concurrency semaphore."""
        self.session_personas.clear()
        self.session_persona_timestamps.clear()
        self.session_sanitizer_states.clear()
        self.session_attachments.clear()
        self.active_session_ids.clear()
        self.active_user_sessions.clear()
        self.active_session_count = 0
        self.get_semaphore()

    def get_semaphore(self) -> asyncio.Semaphore:
        desired = max_concurrent_sessions()
        if self.active_session_count == 0 and desired != self._semaphore_limit:
            self._semaphore = asyncio.Semaphore(desired)
            self._semaphore_limit = desired
        return self._semaphore

    async def try_acquire_slot(self, iap_sub: str | None) -> tuple[bool, str | None]:
        """Acquire global + per-user WebSocket session slots atomically before ws.accept()."""
        sem = self.get_semaphore()
        if sem.locked():
            return False, "global"

        per_user_cap = max_sessions_per_user()
        if (
            iap_sub is not None
            and self.active_user_sessions.get(iap_sub, 0) >= per_user_cap
        ):
            return False, "user"

        await sem.acquire()
        if (
            iap_sub is not None
            and self.active_user_sessions.get(iap_sub, 0) >= max_sessions_per_user()
        ):
            sem.release()
            return False, "user"

        self.active_session_count += 1
        if iap_sub is not None:
            self.active_user_sessions[iap_sub] = (
                self.active_user_sessions.get(iap_sub, 0) + 1
            )
        return True, None

    def release_slot(self, iap_sub: str | None) -> None:
        """Release a previously acquired global + per-user session slot."""
        if iap_sub is not None:
            rem_user = self.active_user_sessions.get(iap_sub, 0) - 1
            if rem_user <= 0:
                self.active_user_sessions.pop(iap_sub, None)
            else:
                self.active_user_sessions[iap_sub] = rem_user
        self.active_session_count = max(0, self.active_session_count - 1)
        self._semaphore.release()

    def _mint_fresh_session_id(self) -> str:
        candidate = str(uuid.uuid4())
        while candidate in self.session_personas or candidate in self.active_session_ids:
            candidate = str(uuid.uuid4())
        return candidate

    def prune_expired_bindings(self, now: float) -> None:
        cutoff = now - SESSION_BINDING_TTL_SECONDS
        expired = [
            sid
            for sid, ts in self.session_persona_timestamps.items()
            if ts < cutoff and sid not in self.active_session_ids
        ]
        for sid in expired:
            self.session_personas.pop(sid, None)
            self.session_persona_timestamps.pop(sid, None)
            self.session_sanitizer_states.pop(sid, None)
            self.session_attachments.pop(sid, None)

    def validate_session_id_and_persona(
        self,
        requested_session_id: str | None,
        persona: Persona,
        *,
        iap_sub: str | None = None,
        now: float | None = None,
    ) -> tuple[str, bool]:
        """Validate optional resumed sessionId and enforce `(persona, iap_sub)` ownership."""
        current = time.monotonic() if now is None else now
        self.prune_expired_bindings(current)

        if requested_session_id is None:
            return self._mint_fresh_session_id(), False

        if not _SESSION_ID_RE.fullmatch(requested_session_id):
            raise VariableValidationError(
                "sessionId",
                "must be a canonical UUID",
                client_message="invalid sessionId",
            )

        canonical = requested_session_id.lower()
        bound = self.session_personas.get(canonical)
        if bound is None:
            return self._mint_fresh_session_id(), False

        bound_persona, bound_sub = bound
        if bound_sub != iap_sub:
            return self._mint_fresh_session_id(), False

        if bound_persona != persona:
            raise VariableValidationError(
                "sessionId",
                f"already bound to {bound_persona}",
                client_message="sessionId bound to a different persona",
            )

        self.session_personas.move_to_end(canonical)
        self.session_persona_timestamps[canonical] = current
        return canonical, True

    def record_session_binding(
        self,
        session_id: str,
        persona: Persona,
        *,
        iap_sub: str | None = None,
        now: float | None = None,
    ) -> None:
        """Bind a verified session ID to (persona, iap_sub) with LRU eviction of idle entries."""
        current = time.monotonic() if now is None else now
        self.prune_expired_bindings(current)
        self.session_personas[session_id] = (persona, iap_sub)
        self.session_personas.move_to_end(session_id)
        self.session_persona_timestamps[session_id] = current

        while len(self.session_personas) > MAX_TRACKED_SESSIONS:
            evict_sid = next(
                (
                    sid
                    for sid in self.session_personas
                    if sid != session_id and sid not in self.active_session_ids
                ),
                None,
            )
            if evict_sid is None:
                break
            self.session_personas.pop(evict_sid, None)
            self.session_persona_timestamps.pop(evict_sid, None)
            self.session_sanitizer_states.pop(evict_sid, None)
            self.session_attachments.pop(evict_sid, None)

    def mark_session_active(self, session_id: str) -> None:
        self.active_session_ids[session_id] = (
            self.active_session_ids.get(session_id, 0) + 1
        )

    def mark_session_inactive(self, session_id: str) -> None:
        remaining = self.active_session_ids.get(session_id, 0) - 1
        if remaining <= 0:
            self.active_session_ids.pop(session_id, None)
        else:
            self.active_session_ids[session_id] = remaining
        if session_id in self.session_personas:
            self.session_persona_timestamps[session_id] = time.monotonic()

    def attach_leg(
        self,
        session_id: str,
        persona: Persona,
        *,
        iap_sub: str | None,
        is_resume: bool,
    ) -> tuple[object, dict[str, Any] | None]:
        """Register an active upstream leg and return its attachment token + resume sanitizer state."""
        self.record_session_binding(session_id, persona, iap_sub=iap_sub)
        self.mark_session_active(session_id)
        attachment_token = object()
        self.session_attachments[session_id] = attachment_token
        initial_sanitizer_state = (
            self.session_sanitizer_states.get(session_id) if is_resume else None
        )
        if not is_resume:
            self.session_sanitizer_states.pop(session_id, None)
        return attachment_token, initial_sanitizer_state

    def update_sanitizer_state(
        self,
        session_id: str,
        attachment_token: object,
        state: dict[str, Any] | None,
    ) -> None:
        """Persist streaming sanitizer state only if this leg still owns the session attachment."""
        if self.session_attachments.get(session_id) is not attachment_token:
            return
        if state is None:
            self.session_sanitizer_states.pop(session_id, None)
        elif session_id in self.session_personas:
            self.session_sanitizer_states[session_id] = state

    def detach_leg(
        self,
        session_id: str,
        attachment_token: object,
        *,
        terminal_close: bool,
    ) -> None:
        """Release an active leg cleanly without clobbering a newer overlapping attachment."""
        if self.session_attachments.get(session_id) is attachment_token:
            if terminal_close:
                self.session_sanitizer_states.pop(session_id, None)
            self.session_attachments.pop(session_id, None)
        self.mark_session_inactive(session_id)
