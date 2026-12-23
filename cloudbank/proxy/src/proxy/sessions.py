"""Per-application session registry encapsulating concurrency limits and resume bindings."""
from __future__ import annotations

import asyncio
import collections
import re
import time
import uuid

from .config import (
    DEFAULT_MAX_SESSIONS,
    DEFAULT_MAX_SESSIONS_PER_USER,
    VariableValidationError,
)
from .protocol import Persona

MAX_TRACKED_SESSIONS = 256
SESSION_BINDING_TTL_SECONDS = 3600.0

_SESSION_ID_RE = re.compile(
    r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


class SessionRegistry:
    """App-scoped registry for WebSocket concurrency caps and verified session resume state."""

    def __init__(
        self,
        *,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        max_sessions_per_user: int = DEFAULT_MAX_SESSIONS_PER_USER,
    ) -> None:
        self._semaphore_limit = max_sessions
        self._max_sessions_per_user = max_sessions_per_user
        self._semaphore = asyncio.Semaphore(self._semaphore_limit)
        self.active_session_count = 0
        self.session_personas: collections.OrderedDict[
            str, tuple[Persona, str | None]
        ] = collections.OrderedDict()
        self.session_persona_timestamps: dict[str, float] = {}
        self.active_session_ids: dict[str, int] = {}
        self.active_user_sessions: dict[str, int] = {}

    def configure_limits(
        self, *, max_sessions: int, max_sessions_per_user: int
    ) -> None:
        """Update concurrency caps at startup when no sessions are active."""
        self._max_sessions_per_user = max_sessions_per_user
        if self.active_session_count == 0 and max_sessions != self._semaphore_limit:
            self._semaphore = asyncio.Semaphore(max_sessions)
            self._semaphore_limit = max_sessions

    def reset(
        self,
        *,
        max_sessions: int | None = None,
        max_sessions_per_user: int | None = None,
    ) -> None:
        """Clear all tracked bindings, active counts, and reset the concurrency semaphore."""
        self.session_personas.clear()
        self.session_persona_timestamps.clear()
        self.active_session_ids.clear()
        self.active_user_sessions.clear()
        self.active_session_count = 0
        if max_sessions_per_user is not None:
            self._max_sessions_per_user = max_sessions_per_user
        if max_sessions is not None:
            self._semaphore_limit = max_sessions
        self._semaphore = asyncio.Semaphore(self._semaphore_limit)

    @property
    def is_at_capacity(self) -> bool:
        return self._semaphore.locked()

    async def try_acquire_slot(self, iap_sub: str | None) -> tuple[bool, str | None]:
        """Acquire global + per-user WebSocket session slots atomically before ws.accept()."""
        if self.is_at_capacity:
            return False, "global"

        sem = self._semaphore

        if (
            iap_sub is not None
            and self.active_user_sessions.get(iap_sub, 0) >= self._max_sessions_per_user
        ):
            return False, "user"

        await sem.acquire()
        if (
            iap_sub is not None
            and self.active_user_sessions.get(iap_sub, 0) >= self._max_sessions_per_user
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
