"""Bidirectional frame relay between the browser and CX Agent Studio (GECX) BidiRunSession.

Responsibilities:
1. Send initial `BidiSessionClientMessage.config` and server-owned seed
   `realtimeInput.variables` on new sessions (skipping variable re-seeding on
   verified resumed sessions), then emit `ServerReady(sessionId=...)`.
2. Relay browser `audio`, `text`, and opt-in `location` frames directly to
   `BidiRunSession` `realtimeInput`: `location` updates quantize coordinates
   directly to 3 decimals (~110 m, exact Decimal half-up) and carry monotonic
   `grant_id` tokens; explicit revocations (`lat=null, lng=null`) always bypass
   rate limiting and propagate idempotently; rejected location frames clear
   upstream `customer_location` before emitting `ServerError` so stale
   coordinates never linger; malformed frames disconnect with `1008` once
   strikes reach `5`.
3. Stream a 10-second `16 kHz` `LINEAR16` silence keepalive so upstream does not
   drop quiet turns, while enforcing speech/transcript/output-only
   `max_idle_seconds` (default `900` seconds) and `max_session_seconds`
   (default `3600` seconds) watchdogs that emit `ServerSessionExpired`.
4. Extract and deduplicate 3-tier `ui_view_state` updates across
   `sessionOutput.payload` (Tier 1 `partial` and Tier 2 final) and
   `sessionOutput.diagnosticInfo.messages[].chunks[].updatedVariables` on
   `turnCompleted=True` (Tier 3 fallback), tracked monotonically via `_max_ui_seq`.
5. Sanitize outbound `ServerText` chunks (Composite v2 vocal tags,
   `[diagnosis context: ...]`, `<untrusted_web_snippet>` blocks), filter
   `ServerSearchSuggestions.citations` strictly to official HTTPS vendor help
   hosts, and drain trailing farewell audio before emitting `ServerEnd`.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import functools
import hashlib
import json
import logging
import math
import re
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from jsonschema.validators import validator_for

from .polyline_utils import _quantize_coord_3dp
from .protocol import (
    MAX_CLIENT_FRAME_BYTES,
    AudioFrame,
    BinaryFrameError,
    BrowserDisconnectError,
    ClientLocation,
    ClientProtocolError,
    ClientStart,
    ClientStop,
    ClientText,
    ServerEnd,
    ServerError,
    ServerGoAway,
    ServerInterrupt,
    ServerMsg,
    ServerReady,
    ServerSearchSuggestions,
    ServerSessionExpired,
    ServerText,
    ServerTranscript,
    ServerTurnComplete,
    ServerTurnDiagnostics,
    ServerUiState,
    parse_client_msg,
    serialize_server_msg,
)

log = logging.getLogger(__name__)

# 100 ms of 16 kHz mono 16-bit little-endian PCM silence (1,600 samples = 3,200 zero bytes).
SILENCE_100MS_16KHZ_BYTES = b"\x00" * 3200
SILENCE_100MS_16KHZ_B64 = base64.b64encode(SILENCE_100MS_16KHZ_BYTES).decode("ascii")

MAX_MALFORMED_CLIENT_FRAMES = 5
MIN_CLIENT_VERSION = 3
OUTDATED_CLIENT_MESSAGE = (
    "A newer version of Cloudbank is available. Reload the page to continue."
)

_SHARED_DIR = Path(__file__).resolve().parents[3] / "shared"
_UI_VIEW_SCHEMA_PATH = _SHARED_DIR / "ui_view_state.schema.json"
_OFFICIAL_HELP_HOSTS_PATH = _SHARED_DIR / "official_help_hosts.json"
_COMPOSITE_TAGS_PATH = _SHARED_DIR / "composite_v2_tags.json"

_LOCATION_ERROR_FIELDS = frozenset({"location", "lat", "lng", "grantId"})
DEFAULT_LOCATION_RATE_LIMIT_MAX = 10
DEFAULT_LOCATION_RATE_LIMIT_WINDOW_SECONDS = 2.0

_BLOCK_TAG_NAMES = ("untrusted_web_snippet", "state_update", "context", "event")
_UNTRUSTED_SNIPPET_STRAY_CLOSE_RE = re.compile(
    r"<\s*/\s*untrusted_web_snippet\s*>",
    re.IGNORECASE,
)
_DIAGNOSIS_START_RE = re.compile(r"\[\s*diagnosis\s+context\s*:", re.IGNORECASE)
_PROSODY_OR_BREAK_TAG_RE = re.compile(
    r"<\s*/?\s*(?:prosody|break)\b[^>]*>",
    re.IGNORECASE,
)
_AGENT_TOKEN_RE = re.compile(r"\{@AGENT:\s*[A-Za-z0-9_]+\}", re.IGNORECASE)
_STREAM_BLOCK_OPEN_RE = re.compile(
    r"<\s*(untrusted_web_snippet|state_update|context|event)\b[^>]*>",
    re.IGNORECASE,
)
_STREAM_BLOCK_CLOSE_RES: dict[str, re.Pattern[str]] = {
    tag: re.compile(rf"<\s*/\s*{tag}\s*>", re.IGNORECASE) for tag in _BLOCK_TAG_NAMES
}
_STREAM_ANGLE_TAG_RE = re.compile(
    r"</?\s*([A-Za-z][A-Za-z-]*(?:\s+[A-Za-z][A-Za-z-]*){0,4})\s*/?>"
)
_STREAM_OVERFLOW_OPEN_RE = re.compile(
    r"<\s*(untrusted_web_snippet|state_update|context|event|prosody|break)\b",
    re.IGNORECASE,
)
_KNOWN_TAG_WORD_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]*)")
_VOCAL_TAG_WORD_RE = re.compile(r"([A-Za-z][A-Za-z-]*)")
_DIAGNOSIS_BRACKET_RE = re.compile(r"[\[\]]")
_MAX_STREAM_PENDING_CHARS = 128
_MAX_STREAM_EXPORT_BYTES = 512
_MIN_REPLAY_PREFIX_CHARS = 4
_MAX_DIAGNOSIS_DEPTH = 1_000_000
_URL_CONTROL_OR_SPACE_RE = re.compile(r"[\x00-\x20\x7f]")
_MAPS_URI_FORBIDDEN_RE = re.compile(r"(?:\.\.|%2[eE]|\\|[<>\s\x00-\x1f\x7f])")


def _location_monotonic() -> float:
    return time.monotonic()


def _pick(mapping: Mapping[str, Any], camel: str, snake: str) -> Any:
    """Return `mapping[camel]` if present and non-None, else `mapping.get(snake)`."""
    val = mapping.get(camel)
    return val if val is not None else mapping.get(snake)


def _has_any(mapping: Mapping[str, Any], *keys: str) -> bool:
    """Return True when at least one key is present in `mapping`."""
    return any(key in mapping for key in keys)


def _unwrap_exception_group(eg: BaseExceptionGroup[Exception]) -> Exception:
    """Select the primary leaf exception from a TaskGroup ExceptionGroup."""
    leaves: list[Exception] = []

    def _collect(group: BaseExceptionGroup[Exception]) -> None:
        for exc in group.exceptions:
            if isinstance(exc, BaseExceptionGroup):
                _collect(exc)
            else:
                leaves.append(exc)

    _collect(eg)
    for exc in leaves:
        if isinstance(exc, BinaryFrameError):
            return exc
    return leaves[0]


@functools.lru_cache(maxsize=1)
def _ui_view_schema() -> dict[str, Any]:
    loaded = json.loads(_UI_VIEW_SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise RuntimeError("ui_view_state.schema.json root must be an object")
    return loaded


@functools.lru_cache(maxsize=1)
def _ui_view_validator() -> Any:
    schema = _ui_view_schema()
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    return validator_cls(schema)


@functools.lru_cache(maxsize=1)
def _official_help_allowlist() -> tuple[frozenset[str], dict[str, tuple[str, ...]]]:
    """Load official HTTPS help hosts strictly from shared/official_help_hosts.json."""
    loaded = json.loads(_OFFICIAL_HELP_HOSTS_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise RuntimeError("official_help_hosts.json root must be an object")

    vendors = loaded.get("vendors")
    if not isinstance(vendors, dict):
        raise RuntimeError("official_help_hosts.json must contain a 'vendors' object")

    hosts: set[str] = set()
    for host_list in vendors.values():
        if not isinstance(host_list, list):
            raise RuntimeError("official_help_hosts.json vendor entries must be lists of hostnames")
        for host in host_list:
            if not isinstance(host, str) or not host.strip():
                raise RuntimeError("official_help_hosts.json contains invalid host entry")
            hosts.add(host.strip().lower())

    path_rules: dict[str, tuple[str, ...]] = {}
    if "path_prefixes" not in loaded:
        raise RuntimeError("official_help_hosts.json must contain a 'path_prefixes' object")
    raw_prefixes = loaded["path_prefixes"]
    if not isinstance(raw_prefixes, dict):
        raise RuntimeError("official_help_hosts.json 'path_prefixes' must be an object")
    for host_key, prefixes in raw_prefixes.items():
        if not isinstance(host_key, str) or not host_key.strip() or not isinstance(prefixes, list):
            raise RuntimeError("official_help_hosts.json 'path_prefixes' entry is invalid")
        valid_p = tuple(p for p in prefixes if isinstance(p, str) and p.startswith("/"))
        if len(valid_p) != len(prefixes) or not valid_p:
            raise RuntimeError(
                f"official_help_hosts.json invalid path_prefixes for {host_key!r}"
            )
        path_rules[host_key.strip().lower()] = valid_p

    if not hosts:
        raise RuntimeError("official_help_hosts.json must define at least one official host")
    if "www.amazon.co.uk" in hosts:
        amazon_prefixes = path_rules.get("www.amazon.co.uk", ())
        if set(amazon_prefixes) != {"/gp/help", "/hz/contact-us"}:
            raise RuntimeError(
                "official_help_hosts.json must restrict 'www.amazon.co.uk' to exact official help path prefixes"
            )
    return frozenset(hosts), path_rules


@functools.lru_cache(maxsize=1)
def _composite_tag_words() -> frozenset[str]:
    """Load Composite v2 vocal/emotion/pause words strictly from shared/composite_v2_tags.json."""
    loaded = json.loads(_COMPOSITE_TAGS_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not isinstance(loaded.get("words"), list):
        raise RuntimeError("composite_v2_tags.json must contain a 'words' list")

    words: set[str] = set()
    for item in loaded["words"]:
        if not isinstance(item, str) or not item.strip():
            raise RuntimeError("composite_v2_tags.json contains invalid word entry")
        for token in item.strip().lower().split():
            words.add(token)
    if not words:
        raise RuntimeError("composite_v2_tags.json 'words' must not be empty")
    return frozenset(words)


def warm_shared_assets() -> None:
    """Validate and cache shared JSON contracts at proxy startup so packaging errors fail fast."""
    _ui_view_validator()
    _official_help_allowlist()
    _composite_tag_words()


def is_allowed_citation_url(raw_url: str) -> bool:
    """Return True strictly for official HTTPS vendor help URLs."""
    if not isinstance(raw_url, str):
        return False
    candidate = raw_url.strip()
    if (
        not candidate
        or len(candidate) > 2048
        or _URL_CONTROL_OR_SPACE_RE.search(candidate) is not None
    ):
        return False

    try:
        parsed = urllib.parse.urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return False

    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if port not in (None, 443):
        return False

    # Require raw netloc hostname without trailing dot
    hostname = parsed.hostname
    if not hostname or hostname.endswith("."):
        return False
    host = hostname.lower()

    allowed_hosts, path_rules = _official_help_allowlist()
    if host not in allowed_hosts:
        return False

    raw_path = parsed.path or "/"
    unquoted_path = urllib.parse.unquote(raw_path)
    if "\\" in unquoted_path:
        return False
    if ".." in raw_path.split("/") or ".." in unquoted_path.split("/"):
        return False

    required_prefixes = path_rules.get(host)
    if required_prefixes is not None:
        return any(
            raw_path == prefix or raw_path.startswith(f"{prefix}/")
            for prefix in required_prefixes
        )
    return True


def _validate_google_maps_url_base(raw_url: str) -> str | None:
    """Validate strict HTTPS Google Maps/Search URL structure and return exact host."""
    if not isinstance(raw_url, str):
        return None
    if len(raw_url) < 24 or len(raw_url) > 512:
        return None
    if _MAPS_URI_FORBIDDEN_RE.search(raw_url) is not None:
        return None

    try:
        parsed = urllib.parse.urlsplit(raw_url)
        port = parsed.port
    except ValueError:
        return None

    if parsed.scheme != "https":
        return None
    if parsed.username is not None or parsed.password is not None or port is not None:
        return None

    hostname = parsed.hostname
    if not hostname or parsed.netloc != hostname or hostname.endswith("."):
        return None

    raw_path = parsed.path or ""
    unquoted_path = urllib.parse.unquote(raw_path)
    if "\\" in unquoted_path:
        return None
    if ".." in raw_path.split("/") or ".." in unquoted_path.split("/"):
        return None
    return hostname


def is_allowed_maps_link_url(raw_url: str) -> bool:
    """Return True strictly for Google Maps deep links matching ui_view_state.schema.json."""
    host = _validate_google_maps_url_base(raw_url)
    if host is None:
        return False
    if host == "maps.google.com":
        return raw_url.startswith(
            ("https://maps.google.com/", "https://maps.google.com?")
        )
    if host == "www.google.com":
        return raw_url == "https://www.google.com/maps" or raw_url.startswith(
            ("https://www.google.com/maps/", "https://www.google.com/maps?")
        )
    if host == "maps.app.goo.gl":
        return raw_url.startswith(
            ("https://maps.app.goo.gl/", "https://maps.app.goo.gl?")
        )
    return False


def is_allowed_maps_attribution_url(raw_url: str) -> bool:
    """Return True strictly for Google Maps/Search attribution links (separate from help citations)."""
    host = _validate_google_maps_url_base(raw_url)
    if host is None:
        return False
    if host == "maps.google.com":
        return raw_url.startswith(
            ("https://maps.google.com/", "https://maps.google.com?")
        )
    if host == "www.google.com":
        return raw_url == "https://www.google.com/maps" or raw_url.startswith(
            (
                "https://www.google.com/maps/",
                "https://www.google.com/maps?",
                "https://www.google.com/search?",
            )
        )
    if host == "maps.app.goo.gl":
        return raw_url.startswith("https://maps.app.goo.gl/")
    return False


def _cap_newlines(raw_breaks: str) -> str:
    """Bound boundary line breaks to at most one paragraph break (`\\n\\n`)."""
    count = raw_breaks.count("\n")
    if count >= 2:
        return "\n\n"
    if count == 1:
        return "\n"
    return ""


def _normalize_prose_whitespace(
    text: str, *, preserve_edge_newlines: bool = False
) -> str:
    """Collapse horizontal whitespace while preserving intentional line and paragraph breaks."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.split("\n")
    out: list[str] = []
    blank_pending = False
    leading_empty = 0
    trailing_empty = 0
    seen_content = False

    for raw_line in raw_lines:
        line = " ".join(raw_line.split())
        if not line:
            if not seen_content:
                leading_empty += 1
            else:
                trailing_empty += 1
                blank_pending = True
            continue
        seen_content = True
        trailing_empty = 0
        if blank_pending:
            out.append("")
            blank_pending = False
        out.append(line)

    if not out:
        if preserve_edge_newlines:
            return _cap_newlines(normalized)
        return ""

    inner = "\n".join(out)
    if not preserve_edge_newlines:
        return inner
    lead = "\n\n" if leading_empty >= 2 else ("\n" if leading_empty == 1 else "")
    trail = "\n\n" if trailing_empty >= 2 else ("\n" if trailing_empty == 1 else "")
    return f"{lead}{inner}{trail}"


def _is_ascii_alnum(ch: str | None) -> bool:
    return bool(ch and ch.isascii() and ch.isalnum())


def _is_closing_tag_prefix(rem: str, block_tag: str) -> bool:
    """Return True if ``rem`` (starting with '<') can still complete ``</block_tag>``."""
    if not rem.startswith("<"):
        return False
    body = rem[1:].lstrip()
    if not body:
        return True
    if not body.startswith("/"):
        return False
    after_slash = body[1:].lstrip().lower()
    if not after_slash:
        return True
    if block_tag.startswith(after_slash):
        return True
    if after_slash.startswith(block_tag) and after_slash[len(block_tag) :].strip() == "":
        return True
    return False


def _skip_spaces(buf: str, pos: int) -> int:
    """Advance ``pos`` past contiguous whitespace without slicing ``buf``."""
    n = len(buf)
    while pos < n and buf[pos].isspace():
        pos += 1
    return pos


def _classify_incomplete_angle(
    buf: str, start: int, vocab: frozenset[str]
) -> str:
    """Classify an unclosed '<...' trailing fragment in O(1) bounded lookahead (no full suffix copy)."""
    n = len(buf)
    if start >= n or buf[start] != "<":
        return "benign"
    pos = _skip_spaces(buf, start + 1)
    if pos >= n:
        return "hold"
    is_close = buf[pos] == "/"
    if is_close:
        pos = _skip_spaces(buf, pos + 1)
        if pos >= n:
            return "hold"

    total_len = n - start
    known_tags = (*_BLOCK_TAG_NAMES, "prosody", "break")

    # 1. Check known block/prosody/break tags first with strict \b boundary ([A-Za-z0-9_]).
    known_match = _KNOWN_TAG_WORD_RE.match(buf, pos)
    if known_match is None:
        return "benign"
    known_word = known_match.group(1).lower()
    after_known = known_match.end()
    if after_known >= n:
        if any(tag.startswith(known_word) for tag in known_tags):
            return "hold"
        if any(v.startswith(known_word) for v in vocab):
            return "hold"
        return "benign"

    # Any character at after_known is outside [A-Za-z0-9_], so it forms a regex \b boundary.
    if not is_close and known_word in _BLOCK_TAG_NAMES:
        return f"overflow:{known_word}" if total_len > _MAX_STREAM_PENDING_CHARS else "hold"
    if is_close and known_word in _BLOCK_TAG_NAMES:
        if _skip_spaces(buf, after_known) >= n:
            return "hold"
        return "benign"
    if known_word in ("prosody", "break"):
        return "overflow:inline" if total_len > _MAX_STREAM_PENDING_CHARS else "hold"

    # 2. Check Composite v2 vocal angle tags with bounded prefix slice.
    vocal_match = _VOCAL_TAG_WORD_RE.match(buf, pos)
    if vocal_match is None:
        return "benign"
    vocal_word = vocal_match.group(1).lower()
    after_vocal = vocal_match.end()
    if after_vocal >= n:
        return "hold" if any(v.startswith(vocal_word) for v in vocab) else "benign"

    if vocal_word in vocab and buf[after_vocal].isspace():
        # Vocal tags hold at most 5 words; inspect bounded slice only.
        if total_len > _MAX_STREAM_PENDING_CHARS * 2:
            return "benign"
        candidate_raw = buf[pos:n]
        candidate_body = candidate_raw.rstrip()
        if candidate_body.endswith("/"):
            candidate_body = candidate_body[:-1].rstrip()
        if re.fullmatch(r"[A-Za-z\s-]+", candidate_body):
            parts = candidate_body.lower().split()
            if len(parts) <= 5 and all(p in vocab for p in parts[:-1]):
                last_part = parts[-1]
                if candidate_raw[-1].isspace() or candidate_raw.rstrip().endswith("/"):
                    if last_part in vocab:
                        return (
                            "overflow:inline"
                            if total_len > _MAX_STREAM_PENDING_CHARS
                            else "hold"
                        )
                elif any(v.startswith(last_part) for v in vocab):
                    return (
                        "overflow:inline"
                        if total_len > _MAX_STREAM_PENDING_CHARS
                        else "hold"
                    )
    return "benign"


def _classify_incomplete_diagnosis(buf: str, start: int) -> str:
    """Classify an unclosed '[...' trailing fragment for ``[diagnosis context:`` without suffix copies."""
    n = len(buf)
    if start >= n or buf[start] != "[":
        return "benign"
    pos = _skip_spaces(buf, start + 1)
    if pos >= n:
        return "hold"
    head = buf[pos : min(n, pos + 10)].lower()
    if n - pos <= len("diagnosis") and "diagnosis".startswith(head):
        return "hold"
    if not head.startswith("diagnosis"):
        return "benign"
    pos += len("diagnosis")
    if pos >= n or not buf[pos].isspace():
        return "benign"
    pos = _skip_spaces(buf, pos)
    if pos >= n:
        return "hold"
    ctx_head = buf[pos : min(n, pos + 8)].lower()
    if n - pos <= len("context") and "context".startswith(ctx_head):
        return "hold"
    if not ctx_head.startswith("context"):
        return "benign"
    pos += len("context")
    if _skip_spaces(buf, pos) >= n:
        return "hold"
    return "benign"


def _classify_incomplete_agent_token(buf: str, start: int) -> str:
    """Classify an unclosed '{...' trailing fragment for ``{@AGENT: ...}`` without suffix copies."""
    n = len(buf)
    if start >= n or buf[start] != "{":
        return "benign"
    prefix = "{@agent:"
    rem_len = n - start
    head = buf[start : min(n, start + len(prefix))].lower()
    if rem_len <= len(prefix):
        return "hold" if prefix.startswith(head) else "benign"
    if head != prefix:
        return "benign"
    pos = _skip_spaces(buf, start + len(prefix))
    scan_end = min(n, pos + _MAX_STREAM_PENDING_CHARS + 1)
    if not re.fullmatch(r"[A-Za-z0-9_]*", buf[pos:scan_end]):
        return "benign"
    if rem_len > _MAX_STREAM_PENDING_CHARS:
        return "overflow:agent_token"
    return "hold"


def _is_suppressed_unclosed_pending(pending: str) -> bool:
    """Return True when an unclosed trailing fragment at turn end should be dropped fail-closed."""
    if not pending:
        return False
    low = pending.lower()
    if low.startswith("{@agent:"):
        return True
    if _classify_incomplete_diagnosis(pending, 0) == "hold" and "diagnosis" in low:
        return True
    if pending.startswith("<"):
        inner = pending[1:].lstrip()
        if inner.startswith("/"):
            inner = inner[1:].lstrip()
        m = _KNOWN_TAG_WORD_RE.match(inner)
        if m:
            word = m.group(1).lower()
            if word in (*_BLOCK_TAG_NAMES, "prosody", "break"):
                return True
    return False


class StreamingTextSanitizer:
    """Stateful, bounded per-turn sanitizer for streaming upstream assistant text.

    Strips `<untrusted_web_snippet>`, `<state_update>`, `<context>`, `<event>`,
    `[diagnosis context: ...]`, `<prosody>`, `<break>`, `{@AGENT: ...}`, and
    Composite v2 vocal angle tags even when split across arbitrary chunk or
    same-session `goAway` resume boundaries.
    """

    def __init__(self, initial_state: Mapping[str, Any] | None = None) -> None:
        self.active_block: str | None = None
        self.diagnosis_depth: int = 0
        self.suppress_to_turn_end: bool = False
        self.overflow_tag_kind: str | None = None
        self.pending: str = ""
        self._last_emitted_char: str | None = None
        self._consumed_len: int = 0
        self._consumed_sha256: Any = hashlib.sha256()
        self._turn_baseline: dict[str, Any] | None = None
        if initial_state:
            self.import_state(initial_state)

    def reset(self) -> None:
        self.active_block = None
        self.diagnosis_depth = 0
        self.suppress_to_turn_end = False
        self.overflow_tag_kind = None
        self.pending = ""
        self._last_emitted_char = None
        self._consumed_len = 0
        self._consumed_sha256 = hashlib.sha256()
        self._turn_baseline = None

    def has_active_state(self) -> bool:
        return bool(
            self.suppress_to_turn_end
            or self.active_block is not None
            or self.diagnosis_depth > 0
            or self.overflow_tag_kind is not None
            or self.pending
        )

    def export_state(self) -> dict[str, Any] | None:
        """Export bounded continuation state (guaranteed <= 512 UTF-8 bytes) for GoAway resume."""
        if not self.has_active_state():
            return None
        state: dict[str, Any] = {}
        if self.suppress_to_turn_end:
            state["s"] = True
            return state
        if self.active_block is not None:
            state["b"] = self.active_block
        if self.diagnosis_depth > 0:
            if self.diagnosis_depth > _MAX_DIAGNOSIS_DEPTH:
                return {"s": True}
            state["d"] = self.diagnosis_depth
        if self.overflow_tag_kind is not None:
            state["o"] = self.overflow_tag_kind
        if self.pending:
            state["p"] = self.pending
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) <= _MAX_STREAM_EXPORT_BYTES:
            return state

        # Fail closed on UTF-8 byte overflow: promote recognized openers to overflow_tag_kind.
        if self.pending:
            vocab = _composite_tag_words()
            cls = _classify_incomplete_angle(self.pending, 0, vocab)
            if cls.startswith("overflow:"):
                state["o"] = cls.split(":", 1)[1]
            elif self.pending.startswith("<"):
                m = _STREAM_OVERFLOW_OPEN_RE.match(self.pending)
                if m:
                    word = m.group(1).lower()
                    state["o"] = word if word in _BLOCK_TAG_NAMES else "inline"
            elif self.pending.lower().startswith("{@agent:"):
                state["o"] = "agent_token"
            elif _classify_incomplete_diagnosis(self.pending, 0) == "hold":
                return {"s": True}
            state.pop("p", None)
        return state if state else None

    def _apply_parser_baseline(self, state: Mapping[str, Any] | None) -> None:
        """Reset parser state to blank (fresh turn) or to the bounded imported resumed baseline."""
        self.active_block = None
        self.diagnosis_depth = 0
        self.suppress_to_turn_end = False
        self.overflow_tag_kind = None
        self.pending = ""
        self._last_emitted_char = None
        if not state:
            return
        if state.get("s") is True:
            self.suppress_to_turn_end = True
            return
        b = state.get("b")
        if isinstance(b, str) and b in _BLOCK_TAG_NAMES:
            self.active_block = b
        d = state.get("d")
        if isinstance(d, int) and not isinstance(d, bool) and d > 0:
            if d > _MAX_DIAGNOSIS_DEPTH:
                self.suppress_to_turn_end = True
            else:
                self.diagnosis_depth = d
        o = state.get("o")
        if isinstance(o, str) and o in (*_BLOCK_TAG_NAMES, "inline", "agent_token"):
            self.overflow_tag_kind = o
        p = state.get("p")
        if isinstance(p, str) and len(p) <= _MAX_STREAM_PENDING_CHARS:
            self.pending = p

    def import_state(self, state: Mapping[str, Any]) -> None:
        """Restore bounded continuation state on verified same-session resume."""
        self.reset()
        self._apply_parser_baseline(state)
        if self.has_active_state():
            # Preserve the bounded imported baseline for the lifetime of this resumed turn so
            # verified cumulative replays re-parse from the resumed parser state (never blank).
            self._turn_baseline = self.export_state()

    def _is_cumulative_replay(self, raw: str) -> bool:
        """Verify whether `raw` replays/extends the exact full consumed raw turn via rolling SHA-256."""
        if self._consumed_len == 0:
            return False
        if self._turn_baseline is None:
            if self._consumed_len < _MIN_REPLAY_PREFIX_CHARS:
                return False
            if len(raw) <= self._consumed_len:
                return False
        else:
            if len(raw) < self._consumed_len:
                return False
        candidate_hash = hashlib.sha256(
            raw[: self._consumed_len].encode("utf-8")
        ).digest()
        return candidate_hash == self._consumed_sha256.digest()

    def _compact_pending(self, rem: str) -> str:
        """Keep whitespace-padded pending fragments compact under _MAX_STREAM_PENDING_CHARS."""
        if len(rem) <= _MAX_STREAM_PENDING_CHARS:
            return rem
        return re.sub(r"\s+", " ", rem)[:_MAX_STREAM_PENDING_CHARS]

    def _consume_overflow(self, buf: str, i: int, out: list[str]) -> int:
        closer = "}" if self.overflow_tag_kind == "agent_token" else ">"
        end_idx = buf.find(closer, i)
        if end_idx == -1:
            return len(buf)
        kind = self.overflow_tag_kind
        self.overflow_tag_kind = None
        if kind in _BLOCK_TAG_NAMES:
            self.active_block = kind
        else:
            out.append(" ")
            self._last_emitted_char = " "
        return end_idx + 1

    def _consume_active_block(
        self, buf: str, i: int, block_tag: str, out: list[str]
    ) -> int:
        close_re = _STREAM_BLOCK_CLOSE_RES[block_tag]
        close_match = close_re.search(buf, i)
        if close_match is not None:
            self.active_block = None
            out.append(" ")
            self._last_emitted_char = " "
            return close_match.end()
        last_lt = buf.rfind("<", i)
        if last_lt != -1:
            tail = buf[last_lt:]
            if _is_closing_tag_prefix(tail, block_tag):
                self.pending = self._compact_pending(tail)
        return len(buf)

    def _consume_diagnosis(self, buf: str, i: int, out: list[str]) -> int:
        match = _DIAGNOSIS_BRACKET_RE.search(buf, i)
        if match is None:
            return len(buf)
        ch = match.group(0)
        if ch == "[":
            self.diagnosis_depth += 1
            if self.diagnosis_depth > _MAX_DIAGNOSIS_DEPTH:
                self.suppress_to_turn_end = True
                return len(buf)
        else:
            self.diagnosis_depth -= 1
            if self.diagnosis_depth == 0:
                out.append(" ")
                self._last_emitted_char = " "
        return match.end()

    def _consume_angle(
        self,
        buf: str,
        i: int,
        last_gt: int,
        vocab: frozenset[str],
        out: list[str],
    ) -> int:
        m_block = _STREAM_BLOCK_OPEN_RE.match(buf, i)
        if m_block is not None:
            self.active_block = m_block.group(1).lower()
            return m_block.end()

        m_stray = _UNTRUSTED_SNIPPET_STRAY_CLOSE_RE.match(buf, i)
        if m_stray is not None:
            out.append(" ")
            self._last_emitted_char = " "
            return m_stray.end()

        m_pros = _PROSODY_OR_BREAK_TAG_RE.match(buf, i)
        if m_pros is not None:
            out.append(" ")
            self._last_emitted_char = " "
            return m_pros.end()

        m_angle = _STREAM_ANGLE_TAG_RE.match(buf, i)
        if m_angle is not None:
            end_pos = m_angle.end()
            next_ch = buf[end_pos] if end_pos < len(buf) else None
            words = m_angle.group(1).strip().lower().split()
            if (
                words
                and all(w in vocab for w in words)
                and not _is_ascii_alnum(self._last_emitted_char)
                and not _is_ascii_alnum(next_ch)
            ):
                out.append(" ")
                self._last_emitted_char = " "
                return end_pos
            out.append("<")
            self._last_emitted_char = "<"
            return i + 1

        if i > last_gt:
            cls = _classify_incomplete_angle(buf, i, vocab)
            if cls == "hold":
                self.pending = self._compact_pending(buf[i:])
                return len(buf)
            if cls.startswith("overflow:"):
                self.overflow_tag_kind = cls.split(":", 1)[1]
                return len(buf)

        out.append("<")
        self._last_emitted_char = "<"
        return i + 1

    def _consume_bracket(
        self,
        buf: str,
        i: int,
        last_colon: int,
        last_rbracket: int,
        out: list[str],
    ) -> int:
        m_diag = _DIAGNOSIS_START_RE.match(buf, i)
        if m_diag is not None:
            self.diagnosis_depth = 1
            return m_diag.end()
        if i > last_colon and i > last_rbracket:
            if _classify_incomplete_diagnosis(buf, i) == "hold":
                self.pending = self._compact_pending(buf[i:])
                return len(buf)
        out.append("[")
        self._last_emitted_char = "["
        return i + 1

    def _consume_brace(
        self, buf: str, i: int, last_rbrace: int, out: list[str]
    ) -> int:
        m_agent = _AGENT_TOKEN_RE.match(buf, i)
        if m_agent is not None:
            out.append(" ")
            self._last_emitted_char = " "
            return m_agent.end()
        if i > last_rbrace:
            cls = _classify_incomplete_agent_token(buf, i)
            if cls == "hold":
                self.pending = self._compact_pending(buf[i:])
                return len(buf)
            if cls == "overflow:agent_token":
                self.overflow_tag_kind = "agent_token"
                return len(buf)
        out.append("{")
        self._last_emitted_char = "{"
        return i + 1

    def feed(self, raw: str, *, preserve_edge_newlines: bool = False) -> str:
        """Process one incoming text chunk and return the sanitized output ready to emit."""
        if not raw:
            return ""

        if self._is_cumulative_replay(raw):
            # Verified full-prefix cumulative replay (or identical retransmission on resumed turn):
            # restore this turn's starting baseline (blank for fresh turn, bounded imported state
            # for resumed turn) and re-parse so active suppression is faithfully re-entered.
            self._apply_parser_baseline(self._turn_baseline)
            self._consumed_sha256 = hashlib.sha256(raw.encode("utf-8"))
            self._consumed_len = len(raw)
        else:
            self._consumed_sha256.update(raw.encode("utf-8"))
            self._consumed_len += len(raw)

        if self.suppress_to_turn_end:
            return ""

        buf = self.pending + raw
        self.pending = ""
        vocab = _composite_tag_words()
        last_gt = buf.rfind(">")
        last_colon = buf.rfind(":")
        last_rbracket = buf.rfind("]")
        last_rbrace = buf.rfind("}")
        out: list[str] = []
        i = 0
        n = len(buf)

        while i < n:
            if self.suppress_to_turn_end:
                break
            if self.overflow_tag_kind is not None:
                i = self._consume_overflow(buf, i, out)
                continue
            if self.active_block is not None:
                i = self._consume_active_block(buf, i, self.active_block, out)
                continue
            if self.diagnosis_depth > 0:
                i = self._consume_diagnosis(buf, i, out)
                continue

            ch = buf[i]
            if ch == "<":
                i = self._consume_angle(buf, i, last_gt, vocab, out)
            elif ch == "[":
                i = self._consume_bracket(buf, i, last_colon, last_rbracket, out)
            elif ch == "{":
                i = self._consume_brace(buf, i, last_rbrace, out)
            else:
                out.append(ch)
                self._last_emitted_char = ch
                i += 1

        return _normalize_prose_whitespace(
            "".join(out), preserve_edge_newlines=preserve_edge_newlines
        )

    def flush(self, *, preserve_edge_newlines: bool = False) -> str:
        """Flush safe benign pending text at turn end, dropping unclosed suppressed markup fail-closed."""
        flushed = ""
        if (
            not self.suppress_to_turn_end
            and self.active_block is None
            and self.diagnosis_depth == 0
            and self.overflow_tag_kind is None
            and self.pending
            and not _is_suppressed_unclosed_pending(self.pending)
        ):
            flushed = _normalize_prose_whitespace(
                self.pending, preserve_edge_newlines=preserve_edge_newlines
            )
        self.reset()
        return flushed


def sanitize_server_text(raw: str, *, preserve_edge_newlines: bool = False) -> str:
    """Sanitize outbound assistant text using the same stateful sanitizer in one-shot mode."""
    if not raw:
        return ""
    sanitizer = StreamingTextSanitizer()
    part1 = sanitizer.feed(raw, preserve_edge_newlines=preserve_edge_newlines)
    part2 = sanitizer.flush(preserve_edge_newlines=preserve_edge_newlines)
    if part1 and part2:
        sep = "" if part1.endswith("\n") or part2.startswith("\n") else " "
        return _normalize_prose_whitespace(
            f"{part1}{sep}{part2}", preserve_edge_newlines=preserve_edge_newlines
        )
    return part1 or part2


def _frame_has_meaningful_activity(frame: Mapping[str, Any]) -> bool:
    """Return True only for real speech recognition transcripts or model outputs."""
    rr = _pick(frame, "recognitionResult", "recognition_result")
    if isinstance(rr, dict):
        transcript = rr.get("transcript", "")
        if isinstance(transcript, str) and bool(transcript.strip()):
            return True

    so = _pick(frame, "sessionOutput", "session_output")
    if isinstance(so, dict):
        text_val = so.get("text")
        if isinstance(text_val, str) and bool(text_val.strip()):
            return True
        audio_val = so.get("audio")
        if isinstance(audio_val, str) and bool(audio_val):
            return True
        if so.get("payload") is not None:
            return True
        if bool(_pick(so, "turnCompleted", "turn_completed")):
            return True

    return False


def _coerce_exact_int(val: Any) -> int | None:
    """Coerce an int or integral finite float (from protobuf Struct) to exact int."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float) and math.isfinite(val) and val.is_integer():
        return int(val)
    return None


_COERCE_INVALID = object()


def _resolve_schema_node(
    schema_node: Mapping[str, Any], defs: Mapping[str, Any]
) -> Mapping[str, Any]:
    ref = schema_node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/definitions/"):
        target = defs.get(ref.removeprefix("#/definitions/"))
        if isinstance(target, Mapping):
            return target
    return schema_node


def _coerce_schema_numbers(
    value: Any, schema_node: Mapping[str, Any], defs: Mapping[str, Any]
) -> Any:
    """Coerce protobuf Struct integral floats to int strictly where schema specifies integer."""
    node = _resolve_schema_node(schema_node, defs)
    schema_type = node.get("type")

    if schema_type == "integer":
        coerced = _coerce_exact_int(value)
        return _COERCE_INVALID if coerced is None else coerced

    if schema_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _COERCE_INVALID
        try:
            fval = float(value)
        except OverflowError:
            return _COERCE_INVALID
        if not math.isfinite(fval):
            return _COERCE_INVALID
        return fval

    if schema_type == "object":
        if not isinstance(value, dict):
            return _COERCE_INVALID
        props = node.get("properties")
        addl = node.get("additionalProperties")
        out: dict[str, Any] = {}
        for k, v in value.items():
            if isinstance(props, Mapping) and k in props and isinstance(props[k], Mapping):
                coerced_v = _coerce_schema_numbers(v, props[k], defs)
            elif isinstance(addl, Mapping):
                coerced_v = _coerce_schema_numbers(v, addl, defs)
            else:
                coerced_v = v
            if coerced_v is _COERCE_INVALID:
                return _COERCE_INVALID
            out[k] = coerced_v
        return out

    if schema_type == "array":
        if not isinstance(value, list):
            return _COERCE_INVALID
        item_schema = node.get("items")
        if not isinstance(item_schema, Mapping):
            return value
        out_list: list[Any] = []
        for elem in value:
            coerced_e = _coerce_schema_numbers(elem, item_schema, defs)
            if coerced_e is _COERCE_INVALID:
                return _COERCE_INVALID
            out_list.append(coerced_e)
        return out_list

    return value


def _validate_rewards_urls(payload: Mapping[str, Any]) -> bool:
    """Apply strict URL host/path checks beyond JSON Schema regexes."""
    items = payload.get("rewards_items")
    if isinstance(items, Mapping):
        for entry in items.values():
            if isinstance(entry, Mapping) and "maps_uri" in entry:
                uri = entry["maps_uri"]
                if not isinstance(uri, str) or not is_allowed_maps_link_url(uri):
                    return False

    sources = payload.get("maps_sources")
    if sources is not None:
        if not isinstance(sources, list):
            return False
        for item in sources:
            if not isinstance(item, Mapping):
                return False
            uri = item.get("uri")
            if not isinstance(uri, str) or not is_allowed_maps_attribution_url(uri):
                return False
    return True


def _normalize_ui_view_state(raw: Any) -> tuple[int, dict[str, Any]] | None:
    """Coerce protobuf Struct floats on ui_view_state and validate against schema."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, dict):
        return None

    schema = _ui_view_schema()
    raw_defs = schema.get("definitions")
    defs: Mapping[str, Any] = raw_defs if isinstance(raw_defs, Mapping) else {}
    cleaned = _coerce_schema_numbers(raw, schema, defs)
    if cleaned is _COERCE_INVALID or not isinstance(cleaned, dict):
        return None

    seq_val = cleaned.get("seq")
    if not isinstance(seq_val, int) or isinstance(seq_val, bool) or seq_val < 1:
        return None

    if not _validate_rewards_urls(cleaned):
        return None

    if not _ui_view_validator().is_valid(cleaned):
        log.warning("dropping schema-invalid ui_view_state payload")
        return None
    return seq_val, cleaned


class BrowserSocket(Protocol):
    async def receive_text(self) -> str: ...
    async def send_text(self, raw: str) -> None: ...
    async def close(self, code: int = 1000) -> None: ...


class UpstreamSocket(Protocol):
    async def send(self, raw: str) -> None: ...
    def __aiter__(self) -> AsyncIterator[str]: ...
    async def close(self) -> None: ...


@dataclass
class Relay:
    browser: BrowserSocket
    upstream: UpstreamSocket
    app_resource: str
    session_id: str
    persona_variables: dict[str, Any] | None = None
    is_resume: bool | None = None
    keepalive_interval_seconds: float = 10.0
    max_idle_seconds: float = 900.0
    max_session_seconds: float = 3600.0
    location_rate_limit_max: int = DEFAULT_LOCATION_RATE_LIMIT_MAX
    location_rate_limit_window_seconds: float = DEFAULT_LOCATION_RATE_LIMIT_WINDOW_SECONDS
    initial_sanitizer_state: Mapping[str, Any] | None = None
    on_sanitizer_state_change: Callable[[dict[str, Any] | None], None] | None = None

    ended_cleanly: bool = field(default=False, init=False)
    terminal_close: bool = field(default=False, init=False)
    _max_ui_seq: int = field(default=0, init=False)
    _text_sanitizer: StreamingTextSanitizer = field(
        default_factory=StreamingTextSanitizer, init=False
    )
    _malformed_frame_strikes: int = field(default=0, init=False)
    _turn_in_progress: bool = field(default=False, init=False)
    _pending_end_session: bool = field(default=False, init=False)
    _end_emitted: bool = field(default=False, init=False)
    _closing: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    _tasks: list[asyncio.Task[None]] = field(default_factory=list, init=False)
    _session_started_monotonic: float = field(default_factory=time.monotonic, init=False)
    _last_activity_monotonic: float = field(default_factory=time.monotonic, init=False)
    _last_upstream_send_monotonic: float = field(
        default_factory=time.monotonic, init=False
    )
    _location_grant_timestamps: collections.deque[float] = field(
        default_factory=collections.deque, init=False
    )
    _location_cleared: bool = field(default=False, init=False)

    def _stop_siblings(self) -> None:
        self._closing.set()
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current and not task.done():
                task.cancel()

    async def run(self, *, start: ClientStart) -> None:
        if start.clientVersion is None or start.clientVersion < MIN_CLIENT_VERSION:
            self.ended_cleanly = True
            await self.browser.send_text(
                serialize_server_msg(
                    ServerSessionExpired(message=OUTDATED_CLIENT_MESSAGE)
                )
            )
            await self.browser.close(code=1008)
            await self.upstream.close()
            return

        now = time.monotonic()
        self._closing = asyncio.Event()
        self._tasks = []
        self._malformed_frame_strikes = 0
        self._session_started_monotonic = now
        self._last_activity_monotonic = now
        self._last_upstream_send_monotonic = now
        self._location_grant_timestamps = collections.deque()
        self._location_cleared = False

        resuming = (
            self.is_resume
            if self.is_resume is not None
            else (
                bool(start.sessionId)
                and start.sessionId.lower() == self.session_id.lower()
            )
        )
        self._max_ui_seq = (start.lastUiSeq or 0) if resuming else 0
        self._text_sanitizer = StreamingTextSanitizer(
            initial_state=self.initial_sanitizer_state if resuming else None
        )

        await self._send_initial_config()
        if not resuming and self.persona_variables is not None:
            await self._send_upstream(
                {"realtimeInput": {"variables": self.persona_variables}}
            )
        log.info(
            "relay starting for persona=%s session=%s resume=%s",
            start.persona,
            self.session_id,
            resuming,
        )
        await self.browser.send_text(
            serialize_server_msg(ServerReady(sessionId=self.session_id))
        )

        # CPython <= 3.12 leaves cancelling() == 1 on the task owning a TaskGroup
        # when a child fails after __aexit__ starts awaiting completion (not on
        # 3.13); awaiting the child task forwards cancellation cleanly, and
        # finally closes upstream even if pumps were cancelled before their first step.
        group_task = asyncio.create_task(self._run_pumps())
        try:
            await group_task
        except BaseExceptionGroup as eg:
            if isinstance(eg, ExceptionGroup):
                raise _unwrap_exception_group(eg) from None
            raise
        finally:
            await self.upstream.close()

    async def _run_pumps(self) -> None:
        async with asyncio.TaskGroup() as tg:
            self._tasks.append(tg.create_task(self._pump_upstream_to_browser()))
            self._tasks.append(tg.create_task(self._pump_browser_to_upstream()))
            self._tasks.append(tg.create_task(self._keepalive_loop()))
            self._tasks.append(tg.create_task(self._idle_watchdog_loop()))

    async def _send_upstream(self, payload: dict[str, Any]) -> None:
        await self.upstream.send(json.dumps(payload))
        self._last_upstream_send_monotonic = time.monotonic()

    async def _send_initial_config(self) -> None:
        config = {
            "config": {
                "session": f"{self.app_resource}/sessions/{self.session_id}",
                "inputAudioConfig": {
                    "audioEncoding": "LINEAR16",
                    "sampleRateHertz": 16000,
                },
                "outputAudioConfig": {
                    "audioEncoding": "LINEAR16",
                    "sampleRateHertz": 24000,
                },
            }
        }
        await self._send_upstream(config)

    async def _keepalive_loop(self) -> None:
        """Send 100ms 16 kHz LINEAR16 silence every keepalive_interval_seconds when quiet."""
        while not self._closing.is_set():
            try:
                async with asyncio.timeout(self.keepalive_interval_seconds):
                    await self._closing.wait()
                    return
            except TimeoutError:
                elapsed = time.monotonic() - self._last_upstream_send_monotonic
                if elapsed >= self.keepalive_interval_seconds * 0.9:
                    await self._send_upstream(
                        {"realtimeInput": {"audio": SILENCE_100MS_16KHZ_B64}}
                    )

    async def _idle_watchdog_loop(self) -> None:
        """Close sessions cleanly with ServerSessionExpired on idle or max lifetime."""
        while not self._closing.is_set():
            now = time.monotonic()
            idle_remaining = self.max_idle_seconds - (
                now - self._last_activity_monotonic
            )
            lifetime_remaining = self.max_session_seconds - (
                now - self._session_started_monotonic
            )
            if idle_remaining <= 0 or lifetime_remaining <= 0:
                self.ended_cleanly = True
                self.terminal_close = True
                self._text_sanitizer.reset()
                self._notify_sanitizer_state()
                expiry_message = (
                    "Session paused due to inactivity"
                    if idle_remaining <= 0
                    else "Session maximum duration reached"
                )
                await self.browser.send_text(
                    serialize_server_msg(ServerSessionExpired(message=expiry_message))
                )
                await self.browser.close()
                await self.upstream.close()
                self._stop_siblings()
                return
            try:
                async with asyncio.timeout(min(idle_remaining, lifetime_remaining)):
                    await self._closing.wait()
                    return
            except TimeoutError:
                continue

    async def _record_malformed_client_frame(
        self,
        client_message: str,
        *,
        field: str | None = None,
    ) -> bool:
        """Emit a non-closing ServerError and return True once strikes reach 5."""
        self._malformed_frame_strikes += 1
        log.warning(
            "dropping invalid client frame (strike %d/%d): %s",
            self._malformed_frame_strikes,
            MAX_MALFORMED_CLIENT_FRAMES,
            client_message,
        )
        await self.browser.send_text(
            serialize_server_msg(ServerError(message=client_message, field=field))
        )
        if self._malformed_frame_strikes >= MAX_MALFORMED_CLIENT_FRAMES:
            self.ended_cleanly = True
            self.terminal_close = True
            self._text_sanitizer.reset()
            self._notify_sanitizer_state()
            await self.browser.close(code=1008)
            return True
        return False

    async def _pump_browser_to_upstream(self) -> None:
        try:
            while not self._closing.is_set():
                try:
                    raw = await self.browser.receive_text()
                except BrowserDisconnectError:
                    self.ended_cleanly = True
                    break
                if len(raw.encode("utf-8")) > MAX_CLIENT_FRAME_BYTES:
                    if await self._record_malformed_client_frame("frame too large"):
                        break
                    continue
                try:
                    msg = parse_client_msg(raw)
                except ClientProtocolError as exc:
                    if exc.field in _LOCATION_ERROR_FIELDS:
                        await self._send_location_clear_idempotent()
                    if await self._record_malformed_client_frame(
                        exc.client_message, field=exc.field
                    ):
                        break
                    continue
                except ValueError:
                    if await self._record_malformed_client_frame(
                        "malformed client message"
                    ):
                        break
                    continue
                if isinstance(msg, ClientStop):
                    self.ended_cleanly = True
                    self.terminal_close = True
                    self._text_sanitizer.reset()
                    self._notify_sanitizer_state()
                    break
                if isinstance(msg, AudioFrame):
                    await self._send_upstream({"realtimeInput": {"audio": msg.data}})
                elif isinstance(msg, ClientText):
                    self._last_activity_monotonic = time.monotonic()
                    await self._send_upstream({"realtimeInput": {"text": msg.text}})
                elif isinstance(msg, ClientLocation):
                    if await self._handle_client_location(msg):
                        break
                elif isinstance(msg, ClientStart):
                    pass
        finally:
            await self.upstream.close()
            self._stop_siblings()

    async def _send_location_clear_idempotent(self) -> None:
        """Clear upstream customer_location immediately unless already cleared on this leg."""
        if self._location_cleared:
            return
        self._location_cleared = True
        await self._send_upstream(
            {"realtimeInput": {"variables": {"customer_location": {}}}}
        )

    async def _handle_client_location(self, msg: ClientLocation) -> bool:
        """Forward 3dp-quantized browser location or fail-closed/idempotent revocation upstream."""
        # Revocation ALWAYS runs before any rate-limit check and never increments strikes.
        if msg.lat is None and msg.lng is None:
            await self._send_location_clear_idempotent()
            return False

        if msg.lat is None or msg.lng is None or msg.grantId is None:
            await self._send_location_clear_idempotent()
            return await self._record_malformed_client_frame(
                "invalid location", field="location"
            )

        now = _location_monotonic()
        cutoff = now - self.location_rate_limit_window_seconds
        while self._location_grant_timestamps and self._location_grant_timestamps[0] <= cutoff:
            self._location_grant_timestamps.popleft()

        if len(self._location_grant_timestamps) >= self.location_rate_limit_max:
            await self._send_location_clear_idempotent()
            return await self._record_malformed_client_frame(
                "too many location updates", field="location"
            )

        self._location_grant_timestamps.append(now)
        self._location_cleared = False
        rounded_lat = _quantize_coord_3dp(float(msg.lat))
        rounded_lng = _quantize_coord_3dp(float(msg.lng))
        await self._send_upstream(
            {
                "realtimeInput": {
                    "variables": {
                        "customer_location": {
                            "lat": rounded_lat,
                            "lng": rounded_lng,
                            "source": "browser",
                            "grant_id": int(msg.grantId),
                        }
                    }
                }
            }
        )
        return False

    async def _pump_upstream_to_browser(self) -> None:
        try:
            async for raw in self.upstream:
                try:
                    frame: dict[str, Any] = json.loads(raw)
                except json.JSONDecodeError:
                    log.warning("dropping non-JSON upstream frame")
                    continue

                if _frame_has_meaningful_activity(frame):
                    self._last_activity_monotonic = time.monotonic()

                for out_msg in self._translate_upstream(frame):
                    await self.browser.send_text(serialize_server_msg(out_msg))
        finally:
            if self._pending_end_session and not self._end_emitted:
                self._pending_end_session = False
                self._end_emitted = True
                self.ended_cleanly = True
                self.terminal_close = True
                self._text_sanitizer.reset()
                self._notify_sanitizer_state()
                with contextlib.suppress(Exception):
                    await self.browser.send_text(serialize_server_msg(ServerEnd()))
            self._stop_siblings()

    def _maybe_emit_ui_state(
        self, raw_state: Any, tier: Literal[1, 2, 3]
    ) -> ServerUiState | None:
        parsed = _normalize_ui_view_state(raw_state)
        if parsed is None:
            return None
        seq_int, cleaned = parsed
        if seq_int <= self._max_ui_seq:
            return None
        self._max_ui_seq = seq_int
        return ServerUiState(state=cleaned, tier=tier)

    def _notify_sanitizer_state(self) -> None:
        if self.on_sanitizer_state_change is not None:
            self.on_sanitizer_state_change(self._text_sanitizer.export_state())

    def _translate_upstream(self, frame: dict[str, Any]) -> Iterator[ServerMsg]:
        so = _pick(frame, "sessionOutput", "session_output")
        has_end_session = _has_any(frame, "endSession", "end_session")

        if isinstance(so, dict):
            turn_completed = bool(_pick(so, "turnCompleted", "turn_completed"))
            raw_turn_idx = _pick(so, "turnIndex", "turn_index")
            turn_idx = (
                int(raw_turn_idx)
                if isinstance(raw_turn_idx, (int, float))
                and not isinstance(raw_turn_idx, bool)
                else None
            )

            audio_b64 = so.get("audio")
            if isinstance(audio_b64, str) and audio_b64:
                try:
                    audio_msg = AudioFrame.model_validate(
                        {"type": "audio", "data": audio_b64},
                        context={"direction": "server"},
                    )
                except ValueError:
                    log.warning("dropping invalid base64 upstream audio frame")
                else:
                    self._turn_in_progress = True
                    yield audio_msg

            text_val = so.get("text")
            clean_text = ""
            if isinstance(text_val, str) and text_val:
                clean_text = self._text_sanitizer.feed(
                    text_val, preserve_edge_newlines=True
                )
            if turn_completed:
                flushed = self._text_sanitizer.flush(preserve_edge_newlines=True)
                if clean_text and flushed:
                    sep = "" if clean_text.endswith("\n") or flushed.startswith("\n") else " "
                    clean_text = _normalize_prose_whitespace(
                        f"{clean_text}{sep}{flushed}",
                        preserve_edge_newlines=True,
                    )
                elif flushed:
                    clean_text = flushed
                clean_text = clean_text.rstrip("\n")
            self._notify_sanitizer_state()

            if clean_text:
                if clean_text.strip("\n"):
                    self._turn_in_progress = True
                yield ServerText(text=clean_text, partial=not turn_completed)

            if "payload" in so and so["payload"] is not None:
                tier: Literal[1, 2] = 2 if turn_completed else 1
                ui_msg = self._maybe_emit_ui_state(so["payload"], tier=tier)
                if ui_msg is not None:
                    yield ui_msg

            search_msg = _extract_search_suggestions(so)
            if search_msg is not None:
                yield search_msg

            diag = _pick(so, "diagnosticInfo", "diagnostic_info")
            if turn_completed and isinstance(diag, dict):
                diag_msg, latest_tier3_ui, diag_ended = _extract_turn_diagnostics(
                    diag, turn_idx
                )
                if diag_ended:
                    has_end_session = True
                if latest_tier3_ui is not None:
                    tier3_msg = self._maybe_emit_ui_state(latest_tier3_ui, tier=3)
                    if tier3_msg is not None:
                        yield tier3_msg
                if diag_msg is not None:
                    yield diag_msg

            if _has_any(so, "endSession", "end_session"):
                has_end_session = True

            if turn_completed:
                self._turn_in_progress = False
                yield ServerTurnComplete(turnIndex=turn_idx)
                if self._pending_end_session and not self._end_emitted:
                    self._pending_end_session = False
                    self._end_emitted = True
                    self.ended_cleanly = True
                    self.terminal_close = True
                    self._text_sanitizer.reset()
                    self._notify_sanitizer_state()
                    yield ServerEnd()

        rr = _pick(frame, "recognitionResult", "recognition_result")
        if isinstance(rr, dict):
            transcript = rr.get("transcript", "")
            if isinstance(transcript, str) and transcript:
                is_final = bool(_pick(rr, "isFinal", "is_final"))
                yield ServerTranscript(text=transcript, isFinal=is_final)

        if _has_any(frame, "interruptionSignal", "interruption_signal"):
            self._turn_in_progress = False
            self._text_sanitizer.reset()
            self._notify_sanitizer_state()
            yield ServerInterrupt()

        if _has_any(frame, "goAway", "go_away"):
            self._notify_sanitizer_state()
            yield ServerGoAway(sessionId=self.session_id)

        if has_end_session and not self._end_emitted:
            self.ended_cleanly = True
            if self._turn_in_progress:
                # Hold end-of-session until trailing farewell TTS audio chunks complete.
                self._pending_end_session = True
            else:
                self._pending_end_session = False
                self._end_emitted = True
                self.terminal_close = True
                self._text_sanitizer.reset()
                self._notify_sanitizer_state()
                yield ServerEnd()


def _filter_citation_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """Validate that a citation dict carries only official HTTPS help URLs."""
    uri_val = item.get("uri")
    url_val = item.get("url")
    if uri_val is None and url_val is None:
        return None
    if uri_val is not None and not (
        isinstance(uri_val, str) and is_allowed_citation_url(uri_val)
    ):
        return None
    if url_val is not None and not (
        isinstance(url_val, str) and is_allowed_citation_url(url_val)
    ):
        return None
    return item


def _extract_search_suggestions(so: dict[str, Any]) -> ServerSearchSuggestions | None:
    gss = _pick(so, "googleSearchSuggestions", "google_search_suggestions")
    cit = so.get("citations")

    htmls: list[str] = []
    queries: list[str] = []
    citations: list[dict[str, Any]] = []

    if isinstance(gss, dict):
        for h in gss.get("htmls") or []:
            if isinstance(h, str) and h.strip():
                htmls.append(h)
        raw_queries = _pick(gss, "webSearchQueries", "web_search_queries") or []
        for q in raw_queries:
            if isinstance(q, str) and q.strip():
                queries.append(q)

    if isinstance(cit, dict):
        chunks = _pick(cit, "citedChunks", "cited_chunks") or []
        for item in chunks:
            if isinstance(item, dict):
                safe = _filter_citation_item(item)
                if safe is not None:
                    citations.append(safe)
        inline = _pick(cit, "inlineCitations", "inline_citations") or []
        for item in inline:
            if isinstance(item, dict):
                safe = _filter_citation_item(item)
                if safe is not None:
                    citations.append(safe)

    if not htmls and not queries and not citations:
        return None
    return ServerSearchSuggestions(
        htmls=htmls,
        webSearchQueries=queries,
        citations=citations,
    )


def _extract_turn_diagnostics(
    diag: dict[str, Any],
    turn_index: int | None,
) -> tuple[ServerTurnDiagnostics | None, Any, bool]:
    transfers: list[dict[str, Any]] = []
    latest_ui_view: Any = None
    saw_end_session = False

    for message in diag.get("messages") or []:
        if not isinstance(message, dict):
            continue
        for chunk in message.get("chunks") or []:
            if not isinstance(chunk, dict):
                continue
            xfer = _pick(chunk, "agentTransfer", "agent_transfer")
            if isinstance(xfer, dict):
                safe_xfer = {
                    k: v
                    for k, v in xfer.items()
                    if k in ("targetAgent", "target_agent", "displayName", "display_name")
                    and isinstance(v, str)
                }
                if safe_xfer:
                    transfers.append(safe_xfer)
            tc = _pick(chunk, "toolCall", "tool_call")
            if isinstance(tc, dict):
                tc_name = str(
                    _pick(tc, "displayName", "display_name")
                    or tc.get("tool")
                    or ""
                )
                if tc_name == "end_session" or tc_name.endswith("/tools/end_session"):
                    saw_end_session = True
            uv = _pick(chunk, "updatedVariables", "updated_variables")
            if isinstance(uv, dict):
                if "ui_view_state" in uv:
                    latest_ui_view = uv["ui_view_state"]
                if uv.get("call_complete") == "released":
                    saw_end_session = True

    if not transfers:
        return None, latest_ui_view, saw_end_session

    return (
        ServerTurnDiagnostics(
            turnIndex=turn_index,
            agentTransfers=transfers,
        ),
        latest_ui_view,
        saw_end_session,
    )
