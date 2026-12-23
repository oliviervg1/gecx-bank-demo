"""Bidirectional frame relay between the browser and CX Agent Studio (GECX) BidiRunSession.

Responsibilities:
1. Send initial `BidiSessionClientMessage.config` and server-owned seed
   `realtimeInput.variables` on new sessions (skipping variable re-seeding on
   verified resumed sessions), then emit `ServerReady(sessionId=...)`.
2. Relay browser `audio`, `text`, and opt-in `location` frames directly to
   `BidiRunSession` `realtimeInput`: `location` updates quantize coordinates
   directly to 3 decimals (~110 m, exact Decimal half-up) and carry monotonic
   `grant_id` tokens; explicit revocations (`lat=null, lng=null`) propagate
   idempotently; rejected location frames clear upstream `customer_location`
   before emitting `ServerError` so stale coordinates never linger; malformed
   frames disconnect with `1008` once strikes reach `5`.
3. Stream a 10-second `16 kHz` `LINEAR16` silence keepalive so upstream does not
   drop quiet turns, while enforcing speech/transcript/output-only
   `max_idle_seconds` (default `900` seconds) and `max_session_seconds`
   (default `3600` seconds) watchdogs that emit `ServerSessionExpired`.
4. Extract and deduplicate `ui_view_state` updates across
   `sessionOutput.payload` (both partial streaming and non-partial farewell
   frames) and `sessionOutput.diagnosticInfo.messages[].chunks[].updatedVariables`
   on `turnCompleted=True`, tracked monotonically via `_max_ui_seq`.
5. Sanitize outbound `ServerText` chunks per turn (Composite v2 vocal tags,
   `[diagnosis context: ...]`, `<untrusted_web_snippet>` blocks), filter
   `ServerSearchSuggestions.citations` strictly to official HTTPS vendor help
   hosts, and drain trailing farewell audio before emitting `ServerEnd`.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import json
import logging
import math
import re
import time
import urllib.parse
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from jsonschema.validators import validator_for

from .polyline_utils import _quantize_coord_3dp
from .protocol import (
    MAX_CLIENT_FRAME_BYTES,
    BinaryFrameError,
    BrowserDisconnectError,
    ClientAudio,
    ClientLocation,
    ClientProtocolError,
    ClientStart,
    ClientStop,
    ClientText,
    ServerAudio,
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

_SHARED_DIR = Path(__file__).resolve().parents[3] / "shared"
_UI_VIEW_SCHEMA_PATH = _SHARED_DIR / "ui_view_state.schema.json"
_OFFICIAL_HELP_HOSTS_PATH = _SHARED_DIR / "official_help_hosts.json"
_COMPOSITE_TAGS_PATH = _SHARED_DIR / "composite_v2_tags.json"

_BLOCK_TAG_NAMES = ("untrusted_web_snippet", "state_update", "context", "event")
_KNOWN_ANGLE_TAGS = (*_BLOCK_TAG_NAMES, "prosody", "break")
_UNTRUSTED_SNIPPET_STRAY_CLOSE_RE = re.compile(
    r"<\s*/\s*untrusted_web_snippet\s*>",
    re.IGNORECASE,
)
_DIAGNOSIS_START_RE = re.compile(r"\[\s*diagnosis\s+context\s*:", re.IGNORECASE)
_PROSODY_OR_BREAK_TAG_RE = re.compile(
    r"<\s*(?:/\s*)?(?:prosody|break)\b[^>]*>",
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
_ANGLE_PREFIX_RE = re.compile(r"<\s*(?:(/)\s*)?")
_KNOWN_TAG_WORD_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]*)")
_VOCAL_TAG_WORD_RE = re.compile(r"([A-Za-z][A-Za-z-]*)")
_DIAG_HEAD_RE = re.compile(r"\[\s*([A-Za-z]*)")
_DIAG_TAIL_RE = re.compile(r"\s+([A-Za-z]*)")
_AGENT_ID_TAIL_RE = re.compile(r"\s*[A-Za-z0-9_]*\Z")
_REST_WS_RE = re.compile(r"\s*\Z")
_DIAGNOSIS_BRACKET_RE = re.compile(r"[\[\]]")
_MAX_STREAM_PENDING_CHARS = 128
_URL_CONTROL_OR_SPACE_RE = re.compile(r"[\x00-\x20\x7f]")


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
    body = rem[1:].lstrip()
    if not body:
        return True
    if not body.startswith("/"):
        return False
    after_slash = body[1:].lstrip().lower()
    return (
        not after_slash
        or block_tag.startswith(after_slash)
        or (after_slash.startswith(block_tag) and not after_slash[len(block_tag) :].strip())
    )


def _is_incomplete_diagnosis(buf: str, i: int) -> bool:
    """Return True when ``buf[i:]`` can still complete ``[diagnosis context:`` (O(1) on misses)."""
    n = len(buf)
    m1 = _DIAG_HEAD_RE.match(buf, i)
    if m1 is None:
        return False
    w1, pos = m1.group(1).lower(), m1.end()
    if pos >= n:
        return not w1 or "diagnosis".startswith(w1)
    if w1 != "diagnosis" or not buf[pos].isspace():
        return False
    m2 = _DIAG_TAIL_RE.match(buf, pos)
    if m2 is None:
        return False
    w2, pos = m2.group(1).lower(), m2.end()
    if pos >= n:
        return not w2 or "context".startswith(w2)
    return w2 == "context" and _REST_WS_RE.match(buf, pos) is not None


def _is_suppressed_unclosed_pending(pending: str) -> bool:
    """Return True when an unclosed trailing fragment at turn end should drop fail-closed."""
    if not pending:
        return False
    low = pending.lower()
    if low.startswith("{@agent:") or ("diagnosis" in low and _is_incomplete_diagnosis(pending, 0)):
        return True
    if pending.startswith("<"):
        m = _ANGLE_PREFIX_RE.match(pending)
        if m is not None:
            km = _KNOWN_TAG_WORD_RE.match(pending, m.end())
            if km is not None and km.group(1).lower() in _KNOWN_ANGLE_TAGS:
                return True
    return False


class TurnTextSanitizer:
    """Bounded per-turn sanitizer for streaming upstream assistant text.

    Strips `<untrusted_web_snippet>`, `<state_update>`, `<context>`, `<event>`,
    `[diagnosis context: ...]`, `<prosody>`, `<break>`, `{@AGENT: ...}`, and
    Composite v2 vocal angle tags even when split across arbitrary chunk
    boundaries within a turn.
    """

    def __init__(self) -> None:
        self.active_block: str | None = None
        self.diagnosis_depth: int = 0
        self.discard_until: str | None = None
        self.discard_enters_block: str | None = None
        self.pending: str = ""
        self._last_emitted_char: str | None = None

    def reset(self) -> None:
        self.active_block = None
        self.diagnosis_depth = 0
        self.discard_until = None
        self.discard_enters_block = None
        self.pending = ""
        self._last_emitted_char = None

    def _hold_pending(self, tail: str) -> None:
        self.pending = (
            tail
            if len(tail) <= _MAX_STREAM_PENDING_CHARS
            else re.sub(r"\s+", " ", tail)[:_MAX_STREAM_PENDING_CHARS]
        )

    def _hold_or_discard_angle(self, buf: str, i: int, vocab: frozenset[str]) -> bool:
        """Buffer or fail-closed-discard a trailing unclosed ``<...`` tag fragment."""
        n = len(buf)
        m = _ANGLE_PREFIX_RE.match(buf, i)
        if m is None:
            return False
        pos, is_close, rem_len = m.end(), bool(m.group(1)), n - i
        if pos >= n:
            self._hold_pending(buf[i:])
            return True

        # 1. Known block/prosody/break tags (strict \b boundary: [A-Za-z0-9_]).
        km = _KNOWN_TAG_WORD_RE.match(buf, pos)
        if km is None:
            return False
        word, after = km.group(1).lower(), km.end()
        if after >= n:
            if any(t.startswith(word) for t in _KNOWN_ANGLE_TAGS) or any(
                v.startswith(word) for v in vocab
            ):
                self._hold_pending(buf[i:])
                return True
            return False

        if word in _BLOCK_TAG_NAMES:
            if not is_close:
                if rem_len > _MAX_STREAM_PENDING_CHARS:
                    self.discard_until, self.discard_enters_block = ">", word
                else:
                    self._hold_pending(buf[i:])
                return True
            if _REST_WS_RE.match(buf, after) is not None:
                self._hold_pending(buf[i:])
                return True
            return False

        if word in ("prosody", "break"):
            if rem_len > _MAX_STREAM_PENDING_CHARS:
                self.discard_until, self.discard_enters_block = ">", None
            else:
                self._hold_pending(buf[i:])
            return True

        # 2. Composite v2 vocal angle tags (1..5 space-separated words, hyphens allowed).
        vm = _VOCAL_TAG_WORD_RE.match(buf, pos)
        if vm is None:
            return False
        vword = vm.group(1).lower()
        if vm.end() >= n:
            if any(v.startswith(vword) for v in vocab):
                self._hold_pending(buf[i:])
                return True
            return False
        if (
            vword in vocab
            and (buf[vm.end()].isspace() or buf[vm.end()] == "/")
            and rem_len <= _MAX_STREAM_PENDING_CHARS * 2
        ):
            raw_tail = buf[pos:n]
            body = raw_tail.rstrip()
            if body.endswith("/"):
                body = body[:-1].rstrip()
            if re.fullmatch(r"[A-Za-z\s-]+", body):
                parts = body.lower().split()
                if len(parts) <= 5 and all(p in vocab for p in parts[:-1]):
                    last = parts[-1]
                    at_sep = raw_tail[-1].isspace() or raw_tail.rstrip().endswith("/")
                    if (at_sep and last in vocab) or (
                        not at_sep and any(v.startswith(last) for v in vocab)
                    ):
                        if rem_len > _MAX_STREAM_PENDING_CHARS:
                            self.discard_until, self.discard_enters_block = ">", None
                        else:
                            self._hold_pending(buf[i:])
                        return True
        return False

    def _consume_angle(
        self, buf: str, i: int, last_gt: int, vocab: frozenset[str], out: list[str]
    ) -> int:
        if m_block := _STREAM_BLOCK_OPEN_RE.match(buf, i):
            self.active_block = m_block.group(1).lower()
            return m_block.end()
        if m_stray := _UNTRUSTED_SNIPPET_STRAY_CLOSE_RE.match(buf, i):
            out.append(" ")
            self._last_emitted_char = " "
            return m_stray.end()
        if m_pros := _PROSODY_OR_BREAK_TAG_RE.match(buf, i):
            out.append(" ")
            self._last_emitted_char = " "
            return m_pros.end()
        if m_angle := _STREAM_ANGLE_TAG_RE.match(buf, i):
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
        if i > last_gt and self._hold_or_discard_angle(buf, i, vocab):
            return len(buf)
        out.append("<")
        self._last_emitted_char = "<"
        return i + 1

    def feed(self, raw: str, *, preserve_edge_newlines: bool = False) -> str:
        """Process one incoming text chunk and return the sanitized output ready to emit."""
        if not raw:
            return ""
        buf = self.pending + raw
        self.pending = ""
        vocab = _composite_tag_words()
        last_gt = buf.rfind(">")
        last_colon = buf.rfind(":")
        last_rbracket = buf.rfind("]")
        last_rbrace = buf.rfind("}")
        out: list[str] = []
        i, n = 0, len(buf)

        while i < n:
            if self.discard_until is not None:
                end_idx = buf.find(self.discard_until, i)
                if end_idx == -1:
                    break
                enters = self.discard_enters_block
                self.discard_until = None
                self.discard_enters_block = None
                if enters is not None:
                    self.active_block = enters
                else:
                    out.append(" ")
                    self._last_emitted_char = " "
                i = end_idx + 1
                continue

            if self.active_block is not None:
                close_match = _STREAM_BLOCK_CLOSE_RES[self.active_block].search(buf, i)
                if close_match is not None:
                    self.active_block = None
                    out.append(" ")
                    self._last_emitted_char = " "
                    i = close_match.end()
                    continue
                last_lt = buf.rfind("<", i)
                if last_lt != -1 and _is_closing_tag_prefix(buf[last_lt:], self.active_block):
                    self._hold_pending(buf[last_lt:])
                break

            if self.diagnosis_depth > 0:
                bmatch = _DIAGNOSIS_BRACKET_RE.search(buf, i)
                if bmatch is None:
                    break
                if bmatch.group(0) == "[":
                    self.diagnosis_depth += 1
                else:
                    self.diagnosis_depth -= 1
                    if self.diagnosis_depth == 0:
                        out.append(" ")
                        self._last_emitted_char = " "
                i = bmatch.end()
                continue

            ch = buf[i]
            if ch == "<":
                i = self._consume_angle(buf, i, last_gt, vocab, out)
            elif ch == "[":
                if m_diag := _DIAGNOSIS_START_RE.match(buf, i):
                    self.diagnosis_depth = 1
                    i = m_diag.end()
                elif i > last_colon and i > last_rbracket and _is_incomplete_diagnosis(buf, i):
                    self._hold_pending(buf[i:])
                    break
                else:
                    out.append("[")
                    self._last_emitted_char = "["
                    i += 1
            elif ch == "{":
                if m_agent := _AGENT_TOKEN_RE.match(buf, i):
                    out.append(" ")
                    self._last_emitted_char = " "
                    i = m_agent.end()
                elif i > last_rbrace and self._hold_or_discard_agent_token(buf, i):
                    break
                else:
                    out.append("{")
                    self._last_emitted_char = "{"
                    i += 1
            else:
                out.append(ch)
                self._last_emitted_char = ch
                i += 1

        return _normalize_prose_whitespace(
            "".join(out), preserve_edge_newlines=preserve_edge_newlines
        )

    def _hold_or_discard_agent_token(self, buf: str, i: int) -> bool:
        n = len(buf)
        prefix = "{@agent:"
        head = buf[i : min(n, i + len(prefix))].lower()
        if n - i <= len(prefix):
            if prefix.startswith(head):
                self._hold_pending(buf[i:])
                return True
            return False
        if head != prefix or _AGENT_ID_TAIL_RE.match(buf, i + len(prefix)) is None:
            return False
        if n - i > _MAX_STREAM_PENDING_CHARS:
            self.discard_until, self.discard_enters_block = "}", None
        else:
            self._hold_pending(buf[i:])
        return True

    def flush(self, *, preserve_edge_newlines: bool = False) -> str:
        """Flush safe benign pending text at turn end, dropping unclosed suppressed markup."""
        flushed = ""
        if (
            self.active_block is None
            and self.diagnosis_depth == 0
            and self.discard_until is None
            and self.pending
            and not _is_suppressed_unclosed_pending(self.pending)
        ):
            flushed = _normalize_prose_whitespace(
                self.pending, preserve_edge_newlines=preserve_edge_newlines
            )
        self.reset()
        return flushed


def sanitize_server_text(raw: str, *, preserve_edge_newlines: bool = False) -> str:
    """Sanitize outbound assistant text using the same per-turn sanitizer in one-shot mode."""
    if not raw:
        return ""
    sanitizer = TurnTextSanitizer()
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

    ended_cleanly: bool = field(default=False, init=False)
    _max_ui_seq: int = field(default=0, init=False)
    _text_sanitizer: TurnTextSanitizer = field(
        default_factory=TurnTextSanitizer, init=False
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
    _location_cleared: bool = field(default=False, init=False)

    def _stop_siblings(self) -> None:
        self._closing.set()
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current and not task.done():
                task.cancel()

    async def run(self, *, start: ClientStart) -> None:
        now = time.monotonic()
        self._closing = asyncio.Event()
        self._tasks = []
        self._malformed_frame_strikes = 0
        self._session_started_monotonic = now
        self._last_activity_monotonic = now
        self._last_upstream_send_monotonic = now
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
        self._text_sanitizer = TurnTextSanitizer()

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
                self._text_sanitizer.reset()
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
            self._text_sanitizer.reset()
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
                    if exc.field == "location":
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
                    self._text_sanitizer.reset()
                    break
                if isinstance(msg, ClientAudio):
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
        if msg.lat is None and msg.lng is None:
            await self._send_location_clear_idempotent()
            return False

        if msg.lat is None or msg.lng is None or msg.grantId is None:
            await self._send_location_clear_idempotent()
            return await self._record_malformed_client_frame(
                "invalid location", field="location"
            )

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
                self._text_sanitizer.reset()
                with contextlib.suppress(Exception):
                    await self.browser.send_text(serialize_server_msg(ServerEnd()))
            self._stop_siblings()

    def _maybe_emit_ui_state(self, raw_state: Any) -> ServerUiState | None:
        parsed = _normalize_ui_view_state(raw_state)
        if parsed is None:
            return None
        seq_int, cleaned = parsed
        if seq_int <= self._max_ui_seq:
            return None
        self._max_ui_seq = seq_int
        return ServerUiState(state=cleaned)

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
                    audio_msg = ServerAudio(data=audio_b64)
                except ValueError:
                    log.warning("dropping invalid upstream audio frame")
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

            if clean_text:
                if clean_text.strip("\n"):
                    self._turn_in_progress = True
                yield ServerText(text=clean_text, partial=not turn_completed)

            if "payload" in so and so["payload"] is not None:
                ui_msg = self._maybe_emit_ui_state(so["payload"])
                if ui_msg is not None:
                    yield ui_msg

            search_msg = _extract_search_suggestions(so)
            if search_msg is not None:
                yield search_msg

            diag = _pick(so, "diagnosticInfo", "diagnostic_info")
            if turn_completed and isinstance(diag, dict):
                diag_msg, latest_diag_ui, diag_ended = _extract_turn_diagnostics(
                    diag, turn_idx
                )
                if diag_ended:
                    has_end_session = True
                if latest_diag_ui is not None:
                    diag_ui_msg = self._maybe_emit_ui_state(latest_diag_ui)
                    if diag_ui_msg is not None:
                        yield diag_ui_msg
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
                    self._text_sanitizer.reset()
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
            yield ServerInterrupt()

        if _has_any(frame, "goAway", "go_away"):
            yield ServerGoAway(sessionId=self.session_id)

        if has_end_session and not self._end_emitted:
            self.ended_cleanly = True
            if self._turn_in_progress:
                # Hold end-of-session until trailing farewell TTS audio chunks complete.
                self._pending_end_session = True
            else:
                self._pending_end_session = False
                self._end_emitted = True
                self._text_sanitizer.reset()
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
