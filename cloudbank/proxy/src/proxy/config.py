"""Startup-frozen runtime settings, host/origin policies, and server-owned persona loading."""
from __future__ import annotations

import copy
import datetime
import functools
import hmac
import ipaddress
import json
import math
import os
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .static_spa import StaticBundle

from .gcip_validators import GCP_PROJECT_ID_RE
from .iap import (
    IapAuthMode,
    IapGcipPolicy,
    parse_gcip_policy_from_env,
    parse_iap_audiences,
)
from .maps_static_url import read_validated_maps_credentials
from .protocol import ClientStart, Persona, TimeOfDay

DEFAULT_BIND_HOST = "127.0.0.1"

_CLOUDBANK_DIR = Path(__file__).resolve().parents[3]
_DEFAULT_CONFIG_PATH = _CLOUDBANK_DIR / "gecx-config.json"
_SHARED_DIR = _CLOUDBANK_DIR / "shared"
_PERSONAS_DIR = _SHARED_DIR / "personas"

_DEFAULT_LOCAL_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
_DEFAULT_LOCAL_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "[::1]",
        "::1",
    }
)

_SAFE_HOST_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.\-]{0,252}\Z")
_SAFE_SLUG_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9\-]{0,120}\Z")

# Explicit ASCII character classes + \A...\Z anchors (never $, \s, or \d).
_FIRST_NAME_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9 '\-]{0,59}\Z")
_DEMO_DATE_RE = re.compile(r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_GCP_LOCATION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_GCP_APP_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")

VALID_PERSONAS: tuple[Persona, ...] = ("chloe", "david", "tom", "sarah")
VALID_TIMES_OF_DAY: frozenset[str] = frozenset({"morning", "afternoon", "evening"})

DEFAULT_DEMO_DATE = "2026-11-24"
DEFAULT_TIME_OF_DAY: TimeOfDay = "afternoon"
MAX_SNAPSHOT_BYTES = 32 * 1024
MAX_UPSTREAM_FRAME_BYTES = 4 * 1024 * 1024

DEFAULT_MAX_SESSIONS = 4
DEFAULT_MAX_SESSIONS_PER_USER = 2
DEFAULT_START_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_IDLE_SECONDS = 900.0
DEFAULT_MAX_SESSION_SECONDS = 3600.0
DEFAULT_KEEPALIVE_SECONDS = 10.0


class VariableValidationError(ValueError):
    """Sanitized validation error for BidiRunSession start parameters."""

    def __init__(
        self,
        field: str,
        reason: str,
        *,
        client_message: str | None = None,
    ) -> None:
        super().__init__(f"invalid {field}: {reason}")
        self.field = field
        self.reason = reason
        self.client_message = client_message or f"invalid {field}"


def _env_positive_float(
    env: Mapping[str, str], name: str, default: float
) -> float:
    raw = env.get(name)
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) and val > 0 else default


def _env_positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return val if val > 0 else default


def extract_host_header_name(raw_host: str) -> str | None:
    """Extract lowercase hostname or bracketed IPv6 literal from a Host header."""
    if not raw_host or "\n" in raw_host or "\r" in raw_host:
        return None
    if raw_host.startswith("["):
        end = raw_host.find("]")
        if end == -1:
            return None
        rest = raw_host[end + 1 :]
        if rest and not (
            rest.startswith(":") and rest[1:].isascii() and rest[1:].isdigit()
        ):
            return None
        return raw_host[: end + 1].lower()
    if ":" in raw_host:
        host_part, _, port_part = raw_host.partition(":")
        if not port_part.isascii() or not port_part.isdigit():
            return None
        return host_part.lower()
    return raw_host.lower()


def is_ip_loopback(host: str) -> bool:
    normalized = host.strip().lower()
    if normalized == "localhost":
        return True
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    try:
        addr = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return False


def is_disallowed_iap_hostname(host: str) -> bool:
    lowered = host.strip().lower()
    return (
        not lowered
        or "*" in lowered
        or is_ip_loopback(lowered)
        or lowered.endswith(".localhost")
        or lowered in ("testserver", "testclient")
    )


def _resolve_allowed_origins(env: Mapping[str, str]) -> frozenset[str]:
    """Return exact permitted browser Origin values with zero wildcard fallthrough."""
    override = env.get("PROXY_ALLOWED_ORIGINS")
    if override is not None:
        return frozenset(
            item.strip()
            for item in override.split(",")
            if item.strip()
            and "\n" not in item
            and "\r" not in item
            and "*" not in item
        )

    allowed: set[str] = set(_DEFAULT_LOCAL_ORIGINS)
    web_host = env.get("WEB_HOST", "")
    if web_host and _SAFE_HOST_RE.fullmatch(web_host):
        allowed.add(f"https://{web_host}")

    codespace = env.get("CODESPACE_NAME", "")
    cs_domain = env.get(
        "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev"
    )
    if (
        codespace
        and _SAFE_SLUG_RE.fullmatch(codespace)
        and _SAFE_HOST_RE.fullmatch(cs_domain)
    ):
        allowed.add(f"https://{codespace}-5173.{cs_domain}")

    return frozenset(allowed)


def _resolve_allowed_hosts(env: Mapping[str, str]) -> frozenset[str]:
    """Return exact permitted HTTP/WebSocket Host header hostnames."""
    override = env.get("PROXY_ALLOWED_HOSTS")
    if override is not None:
        return frozenset(
            item.strip().lower()
            for item in override.split(",")
            if item.strip()
            and "\n" not in item
            and "\r" not in item
            and "*" not in item
        )

    hosts: set[str] = set(_DEFAULT_LOCAL_HOSTS)
    web_host = env.get("WEB_HOST", "")
    if web_host and _SAFE_HOST_RE.fullmatch(web_host):
        hosts.add(web_host.lower())

    codespace = env.get("CODESPACE_NAME", "")
    cs_domain = env.get(
        "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev"
    )
    if (
        codespace
        and _SAFE_SLUG_RE.fullmatch(codespace)
        and _SAFE_HOST_RE.fullmatch(cs_domain)
    ):
        for port in (5173, 8765, 8080):
            hosts.add(f"{codespace}-{port}.{cs_domain}".lower())

    return frozenset(hosts)


def _validate_iap_origins_and_hosts(
    raw_origins: str | None, raw_hosts: str | None
) -> None:
    """Enforce explicit `https://` non-loopback origins and bare hostnames in IAP mode."""
    if raw_origins is None or not raw_origins.strip():
        raise RuntimeError(
            "PROXY_IAP_AUDIENCE requires an explicit non-empty PROXY_ALLOWED_ORIGINS"
        )
    for raw_part in raw_origins.split(","):
        if "\r" in raw_part or "\n" in raw_part:
            raise RuntimeError(
                "PROXY_ALLOWED_ORIGINS must not contain control characters"
            )
        origin = raw_part.strip()
        if not origin or "*" in origin:
            raise RuntimeError(
                "PROXY_ALLOWED_ORIGINS in IAP mode must not contain empty or wildcard entries"
            )
        parsed = urllib.parse.urlsplit(origin)
        try:
            port = parsed.port
        except ValueError as exc:
            raise RuntimeError(
                f"Invalid port in PROXY_ALLOWED_ORIGINS entry {origin!r}"
            ) from exc
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != ""
            or parsed.query != ""
            or parsed.fragment != ""
            or parsed.hostname is None
            or (port is not None and not (1 <= port <= 65535))
        ):
            raise RuntimeError(
                "PROXY_ALLOWED_ORIGINS in IAP mode must contain exact https:// origins only"
            )
        origin_host = parsed.hostname.lower()
        if is_disallowed_iap_hostname(origin_host) or not _SAFE_HOST_RE.fullmatch(
            origin_host
        ):
            raise RuntimeError(
                f"Disallowed or loopback hostname {origin_host!r} in PROXY_ALLOWED_ORIGINS"
            )

    if raw_hosts is None or not raw_hosts.strip():
        raise RuntimeError(
            "PROXY_IAP_AUDIENCE requires an explicit non-empty PROXY_ALLOWED_HOSTS"
        )
    for raw_host_part in raw_hosts.split(","):
        if "\r" in raw_host_part or "\n" in raw_host_part:
            raise RuntimeError(
                "PROXY_ALLOWED_HOSTS must not contain control characters"
            )
        host = raw_host_part.strip().lower()
        if (
            not host
            or "*" in host
            or "://" in host
            or "/" in host
            or ":" in host
            or is_disallowed_iap_hostname(host)
            or not _SAFE_HOST_RE.fullmatch(host)
        ):
            raise RuntimeError(
                "PROXY_ALLOWED_HOSTS in IAP mode must contain explicit non-loopback bare hostnames"
            )


@dataclass(frozen=True, slots=True)
class ProxySettings:
    """Immutable proxy runtime configuration frozen once at application startup."""

    bind_host: str = DEFAULT_BIND_HOST
    remote_peers_allowed: bool = False
    auth_token: str = field(default="", repr=False)
    iap_auth_mode: IapAuthMode = "iam"
    iap_audiences: tuple[str, ...] = ()
    iap_gcip_policy: IapGcipPolicy | None = field(default=None, repr=False)
    allowed_origins: frozenset[str] = frozenset(_DEFAULT_LOCAL_ORIGINS)
    allowed_hosts: frozenset[str] = _DEFAULT_LOCAL_HOSTS
    static_dir: str = ""
    maps_static_api_key: str | None = field(default=None, repr=False)
    maps_static_signing_secret: bytes | None = field(default=None, repr=False)
    max_sessions: int = DEFAULT_MAX_SESSIONS
    max_sessions_per_user: int = DEFAULT_MAX_SESSIONS_PER_USER
    start_timeout_seconds: float = DEFAULT_START_TIMEOUT_SECONDS
    max_idle_seconds: float = DEFAULT_MAX_IDLE_SECONDS
    max_session_seconds: float = DEFAULT_MAX_SESSION_SECONDS
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS
    warm_credentials: bool = True
    _raw_allowed_origins: str | None = None
    _raw_allowed_hosts: str | None = None

    @property
    def has_iap(self) -> bool:
        return bool(self.iap_audiences)

    @property
    def has_token(self) -> bool:
        return bool(self.auth_token)

    def auth_token_valid(self, headers: Mapping[str, str]) -> bool:
        """Verify Bearer or x-proxy-token in constant time when auth_token is configured."""
        if not self.auth_token:
            return True
        auth_header = headers.get("authorization", "")
        if auth_header:
            if not auth_header.lower().startswith("bearer "):
                return False
            candidate = auth_header[7:].strip()
        else:
            candidate = headers.get("x-proxy-token", "").strip()
        if not candidate:
            return False
        return hmac.compare_digest(
            candidate.encode("utf-8"), self.auth_token.encode("utf-8")
        )

    def origin_allowed(self, origin: str | None) -> bool:
        """Require a non-empty Origin header matching an exact allowed origin."""
        if not origin or "\n" in origin or "\r" in origin or "*" in origin:
            return False
        return origin in self.allowed_origins

    def host_allowed(self, raw_host: str) -> bool:
        """Validate a Host header against the frozen allowed hostnames."""
        hostname = extract_host_header_name(raw_host)
        return hostname is not None and hostname in self.allowed_hosts

    def is_peer_allowed(
        self, client_host: str | None, *, require_iap_for_remote: bool = False
    ) -> bool:
        """Enforce loopback-only peers unless remote auth invariants are satisfied."""
        non_loopback_bind = not is_ip_loopback(self.bind_host)
        if non_loopback_bind or self.remote_peers_allowed:
            if self.static_dir and not self.has_iap:
                return False
            if not (self.has_token or self.has_iap):
                return False
        if client_host and is_ip_loopback(client_host):
            return True
        if self.remote_peers_allowed:
            if require_iap_for_remote and not self.has_iap:
                return False
            return True
        return False

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        bind_host: str | None = None,
        static_dir: str | None = None,
    ) -> ProxySettings:
        """Parse environment variables once into an immutable ProxySettings snapshot."""
        env = os.environ if environ is None else environ
        try:
            auth_mode, gcip_policy = parse_gcip_policy_from_env(env)
            iap_audiences = parse_iap_audiences(env.get("PROXY_IAP_AUDIENCE"))
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        api_key, signing_secret = read_validated_maps_credentials(env)

        effective_host = (
            bind_host
            if bind_host is not None
            else (env.get("PROXY_HOST", DEFAULT_BIND_HOST).strip() or DEFAULT_BIND_HOST)
        )
        effective_static_dir = (
            static_dir.strip()
            if static_dir is not None
            else env.get("PROXY_STATIC_DIR", "").strip()
        )
        warm_raw = env.get("PROXY_WARM_CREDENTIALS")
        warm_credentials = (
            True
            if warm_raw is None
            else warm_raw.strip().lower() in ("1", "true", "yes")
        )

        return cls(
            bind_host=effective_host,
            remote_peers_allowed=env.get("PROXY_ALLOW_REMOTE", "").strip().lower()
            in ("1", "true"),
            auth_token=env.get("PROXY_AUTH_TOKEN", "").strip(),
            iap_auth_mode=auth_mode,
            iap_audiences=iap_audiences,
            iap_gcip_policy=gcip_policy,
            allowed_origins=_resolve_allowed_origins(env),
            allowed_hosts=_resolve_allowed_hosts(env),
            static_dir=effective_static_dir,
            maps_static_api_key=api_key,
            maps_static_signing_secret=signing_secret,
            max_sessions=_env_positive_int(
                env, "PROXY_MAX_SESSIONS", DEFAULT_MAX_SESSIONS
            ),
            max_sessions_per_user=_env_positive_int(
                env, "PROXY_MAX_SESSIONS_PER_USER", DEFAULT_MAX_SESSIONS_PER_USER
            ),
            start_timeout_seconds=_env_positive_float(
                env, "PROXY_START_TIMEOUT_SECONDS", DEFAULT_START_TIMEOUT_SECONDS
            ),
            max_idle_seconds=_env_positive_float(
                env, "PROXY_MAX_IDLE_SECONDS", DEFAULT_MAX_IDLE_SECONDS
            ),
            max_session_seconds=_env_positive_float(
                env, "PROXY_MAX_SESSION_SECONDS", DEFAULT_MAX_SESSION_SECONDS
            ),
            keepalive_seconds=_env_positive_float(
                env, "PROXY_KEEPALIVE_SECONDS", DEFAULT_KEEPALIVE_SECONDS
            ),
            warm_credentials=warm_credentials,
            _raw_allowed_origins=env.get("PROXY_ALLOWED_ORIGINS"),
            _raw_allowed_hosts=env.get("PROXY_ALLOWED_HOSTS"),
        )

    def validate_security(self) -> StaticBundle | None:
        """Fail closed if remote, non-loopback, IAP, GCIP, or static SPA invariants fail."""
        from .static_spa import load_static_bundle

        if self.has_iap:
            _validate_iap_origins_and_hosts(
                self._raw_allowed_origins, self._raw_allowed_hosts
            )

        if self.iap_auth_mode == "gcip" and not self.has_iap:
            raise RuntimeError(
                "PROXY_IAP_AUTH_MODE=gcip requires a valid PROXY_IAP_AUDIENCE"
            )

        non_loopback = not is_ip_loopback(self.bind_host)
        bundle: StaticBundle | None = None
        if self.static_dir:
            if (non_loopback or self.remote_peers_allowed) and not self.has_iap:
                raise RuntimeError(
                    "PROXY_STATIC_DIR with non-loopback PROXY_HOST or PROXY_ALLOW_REMOTE=1 "
                    "requires a valid PROXY_IAP_AUDIENCE"
                )
            bundle = load_static_bundle(self.static_dir)

        if non_loopback and not (self.has_token or self.has_iap):
            raise RuntimeError(
                "Refusing to bind non-loopback PROXY_HOST without a non-empty "
                "PROXY_AUTH_TOKEN or valid PROXY_IAP_AUDIENCE"
            )
        if self.remote_peers_allowed and not (self.has_token or self.has_iap):
            raise RuntimeError(
                "PROXY_ALLOW_REMOTE=1 requires a non-empty PROXY_AUTH_TOKEN "
                "or valid PROXY_IAP_AUDIENCE"
            )
        return bundle


def validate_runtime_security_config(
    *, bind_host: str | None = None, static_dir: str | None = None
) -> StaticBundle | None:
    """Build and validate ProxySettings from the current environment."""
    return ProxySettings.from_env(
        bind_host=bind_host, static_dir=static_dir
    ).validate_security()


def _config_path() -> Path:
    raw = os.environ.get("GECX_CONFIG")
    if raw:
        return Path(raw)
    cwd_rel = Path("../gecx-config.json")
    return cwd_rel if cwd_rel.exists() else _DEFAULT_CONFIG_PATH


def load_app_resource() -> tuple[str, str]:
    """Resolve and regex-validate GCP project, location, and app ID."""
    env_project = os.environ.get("CLOUDBANK_GCP_PROJECT_ID", "").strip()
    env_location = os.environ.get("CLOUDBANK_LOCATION", "").strip()
    env_app_id = os.environ.get("CLOUDBANK_APP_ID", "").strip()

    cfg: dict[str, Any] = {}
    if not (env_project and env_location and env_app_id):
        cfg_path = _config_path()
        if cfg_path.exists() or not (env_project and env_app_id):
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("gecx-config.json root must be an object")
            cfg = loaded

    project_id = env_project or str(cfg.get("gcp_project_id") or "").strip()
    location = env_location or str(cfg.get("location") or "").strip() or (
        "eu" if (env_project and env_app_id) else ""
    )
    app_id = env_app_id or str(cfg.get("deployed_app_id") or "").strip()

    if not GCP_PROJECT_ID_RE.fullmatch(project_id):
        raise ValueError("invalid gcp_project_id")
    if not _GCP_LOCATION_RE.fullmatch(location):
        raise ValueError("invalid location")
    if not _GCP_APP_ID_RE.fullmatch(app_id):
        raise ValueError("invalid deployed_app_id")

    return f"projects/{project_id}/locations/{location}/apps/{app_id}", location


def _parse_strict_iso_date(raw: str, field_name: str) -> datetime.date:
    if not _DEMO_DATE_RE.fullmatch(raw):
        raise VariableValidationError(field_name, "must be YYYY-MM-DD")
    year, month, day = int(raw[0:4]), int(raw[5:7]), int(raw[8:10])
    if not (2000 <= year <= 2100):
        raise VariableValidationError(field_name, "year out of range 2000..2100")
    try:
        return datetime.date(year, month, day)
    except ValueError as exc:
        raise VariableValidationError(field_name, "invalid calendar date") from exc


def validate_persona_snapshot(snapshot: Any, *, persona: str) -> dict[str, Any]:
    """Lightweight startup structural check on server-owned persona JSON (full Draft-7 schema runs in CI)."""
    if not isinstance(snapshot, dict):
        raise VariableValidationError("customer_snapshot", "must be an object")

    try:
        encoded = json.dumps(snapshot, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise VariableValidationError(
            "customer_snapshot", "contains non-finite or non-JSON values"
        ) from exc

    if len(encoded.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise VariableValidationError(
            "customer_snapshot", f"exceeds {MAX_SNAPSHOT_BYTES} byte limit"
        )

    user = snapshot.get("user")
    first_name = user.get("first_name") if isinstance(user, dict) else None
    if not isinstance(first_name, str) or not _FIRST_NAME_RE.fullmatch(first_name):
        raise VariableValidationError(
            "customer_snapshot",
            f"persona {persona} user.first_name failed strict ASCII name validation",
        )

    accounts = snapshot.get("accounts")
    if (
        not isinstance(accounts, dict)
        or not isinstance(accounts.get("current"), dict)
        or not isinstance(accounts.get("savings"), dict)
    ):
        raise VariableValidationError(
            "customer_snapshot", "missing required accounts.current or accounts.savings"
        )

    if not isinstance(snapshot.get("transactions"), list):
        raise VariableValidationError(
            "customer_snapshot", "missing required transactions list"
        )

    mortgage = accounts.get("mortgage")
    if isinstance(mortgage, dict) and "fixed_until" in mortgage:
        try:
            _parse_strict_iso_date(str(mortgage["fixed_until"]), "customer_snapshot")
        except VariableValidationError as exc:
            raise VariableValidationError(
                "customer_snapshot",
                f"invalid accounts.mortgage.fixed_until: {exc.reason}",
            ) from exc

    return snapshot


@functools.lru_cache(maxsize=len(VALID_PERSONAS))
def load_persona_snapshot(persona: Persona) -> dict[str, Any]:
    """Load and structurally verify the canonical server-owned persona snapshot."""
    if persona not in VALID_PERSONAS:
        raise VariableValidationError("persona", "must be a known persona id")
    fixture_path = _PERSONAS_DIR / f"{persona}.json"
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    return validate_persona_snapshot(raw, persona=persona)


def validate_start_params(start: ClientStart) -> tuple[str, str]:
    """Validate ClientStart persona, demoDate, and timeOfDay without cloning persona JSON."""
    if start.persona not in VALID_PERSONAS:
        raise VariableValidationError("persona", "must be a known persona id")

    demo_date = DEFAULT_DEMO_DATE
    if start.demoDate is not None:
        _parse_strict_iso_date(start.demoDate, "demoDate")
        demo_date = start.demoDate

    time_of_day: str = (
        start.timeOfDay if start.timeOfDay is not None else DEFAULT_TIME_OF_DAY
    )
    if time_of_day not in VALID_TIMES_OF_DAY:
        raise VariableValidationError(
            "timeOfDay", "must be morning, afternoon, or evening"
        )
    return demo_date, time_of_day


def build_session_variables(start: ClientStart) -> dict[str, Any]:
    """Construct BidiRunSession variables from server-owned persona fixtures."""
    demo_date, time_of_day = validate_start_params(start)
    snapshot = copy.deepcopy(load_persona_snapshot(start.persona))
    first_name = str(snapshot["user"]["first_name"])
    return {
        "persona_id": start.persona,
        "first_name": first_name,
        "demo_date": demo_date,
        "time_of_day": time_of_day,
        "customer_snapshot": snapshot,
    }
