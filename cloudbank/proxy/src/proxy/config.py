"""Runtime configuration, host/origin policies, and server-owned persona loading."""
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
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .static_spa import StaticBundle

from jsonschema.validators import validator_for

from .iap import parse_gcip_policy_from_env, parse_iap_audiences
from .maps_static_url import validate_maps_static_env_config
from .protocol import ClientStart, Persona, TimeOfDay

DEFAULT_BIND_HOST = "127.0.0.1"

_CLOUDBANK_DIR = Path(__file__).resolve().parents[3]
_DEFAULT_CONFIG_PATH = _CLOUDBANK_DIR / "gecx-config.json"
_SHARED_DIR = _CLOUDBANK_DIR / "shared"
_SNAPSHOT_SCHEMA_PATH = _SHARED_DIR / "customer_snapshot.schema.json"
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
_GCP_PROJECT_RE = re.compile(
    r"\A(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]\Z"
)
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


def _env_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) and val > 0 else default


def _env_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return val if val > 0 else default


def max_concurrent_sessions() -> int:
    return _env_positive_int("PROXY_MAX_SESSIONS", DEFAULT_MAX_SESSIONS)


def max_sessions_per_user() -> int:
    return _env_positive_int(
        "PROXY_MAX_SESSIONS_PER_USER", DEFAULT_MAX_SESSIONS_PER_USER
    )


def start_timeout_seconds() -> float:
    return _env_positive_float(
        "PROXY_START_TIMEOUT_SECONDS", DEFAULT_START_TIMEOUT_SECONDS
    )


def max_idle_seconds() -> float:
    return _env_positive_float("PROXY_MAX_IDLE_SECONDS", DEFAULT_MAX_IDLE_SECONDS)


def max_session_seconds() -> float:
    return _env_positive_float(
        "PROXY_MAX_SESSION_SECONDS", DEFAULT_MAX_SESSION_SECONDS
    )


def keepalive_seconds() -> float:
    return _env_positive_float("PROXY_KEEPALIVE_SECONDS", DEFAULT_KEEPALIVE_SECONDS)


def allow_test_hosts() -> bool:
    """Explicit opt-in for Starlette TestClient hosts (`testserver`/`testclient`)."""
    return os.environ.get("PROXY_ALLOW_TEST_HOSTS", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def should_warm_credentials() -> bool:
    """Return True unless PROXY_WARM_CREDENTIALS explicitly disables startup ADC warm-up."""
    explicit = os.environ.get("PROXY_WARM_CREDENTIALS")
    if explicit is not None:
        return explicit.strip().lower() in ("1", "true", "yes")
    return True


def remote_peers_allowed() -> bool:
    return os.environ.get("PROXY_ALLOW_REMOTE", "").strip().lower() in ("1", "true")


def configured_auth_token() -> str:
    return os.environ.get("PROXY_AUTH_TOKEN", "").strip()


def has_valid_iap_config() -> bool:
    raw = os.environ.get("PROXY_IAP_AUDIENCE")
    if raw is None or raw == "":
        return False
    try:
        parse_gcip_policy_from_env()
        return bool(parse_iap_audiences(raw))
    except ValueError:
        return False


def auth_token_valid(headers: Mapping[str, str]) -> bool:
    expected = configured_auth_token()
    if not expected:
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
        candidate.encode("utf-8"), expected.encode("utf-8")
    )


def allowed_origins() -> frozenset[str]:
    """Return exact permitted browser Origin values with zero wildcard fallthrough."""
    override = os.environ.get("PROXY_ALLOWED_ORIGINS")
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
    web_host = os.environ.get("WEB_HOST", "")
    if web_host and _SAFE_HOST_RE.fullmatch(web_host):
        allowed.add(f"https://{web_host}")

    codespace = os.environ.get("CODESPACE_NAME", "")
    cs_domain = os.environ.get(
        "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev"
    )
    if (
        codespace
        and _SAFE_SLUG_RE.fullmatch(codespace)
        and _SAFE_HOST_RE.fullmatch(cs_domain)
    ):
        allowed.add(f"https://{codespace}-5173.{cs_domain}")

    return frozenset(allowed)


def origin_allowed(origin: str | None) -> bool:
    """Require a non-empty Origin header matching an exact allowed origin."""
    if not origin or "\n" in origin or "\r" in origin or "*" in origin:
        return False
    return origin in allowed_origins()


def allowed_hosts() -> frozenset[str]:
    """Return exact permitted HTTP/WebSocket Host header hostnames."""
    override = os.environ.get("PROXY_ALLOWED_HOSTS")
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
    if allow_test_hosts():
        hosts.add("testserver")

    web_host = os.environ.get("WEB_HOST", "")
    if web_host and _SAFE_HOST_RE.fullmatch(web_host):
        hosts.add(web_host.lower())

    codespace = os.environ.get("CODESPACE_NAME", "")
    cs_domain = os.environ.get(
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


def is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower()
    if normalized == "testclient":
        return allow_test_hosts()
    return is_ip_loopback(normalized)


def validate_iap_origins_and_hosts() -> None:
    """Enforce explicit `https://` non-loopback origins and bare hostnames in IAP mode."""
    if os.environ.get("PROXY_ALLOW_TEST_HOSTS", "").strip():
        raise RuntimeError(
            "PROXY_ALLOW_TEST_HOSTS must not be set when PROXY_IAP_AUDIENCE is configured"
        )

    raw_origins = os.environ.get("PROXY_ALLOWED_ORIGINS")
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

    raw_hosts = os.environ.get("PROXY_ALLOWED_HOSTS")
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


def validate_runtime_security_config(
    *, bind_host: str | None = None, static_dir: str | None = None
) -> StaticBundle | None:
    """Fail closed if remote/non-loopback/IAP/GCIP/static security invariants are violated."""
    from .static_spa import load_static_bundle

    try:
        auth_mode, _gcip_policy = parse_gcip_policy_from_env()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc

    has_token = bool(configured_auth_token())
    raw_iap = os.environ.get("PROXY_IAP_AUDIENCE")
    has_iap = False
    if raw_iap is not None and raw_iap != "":
        try:
            iap_audiences = parse_iap_audiences(raw_iap)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        has_iap = bool(iap_audiences)
        validate_iap_origins_and_hosts()

    if auth_mode == "gcip" and not has_iap:
        raise RuntimeError(
            "PROXY_IAP_AUTH_MODE=gcip requires a valid PROXY_IAP_AUDIENCE"
        )

    effective_host = (
        bind_host
        if bind_host is not None
        else (os.environ.get("PROXY_HOST", DEFAULT_BIND_HOST).strip() or DEFAULT_BIND_HOST)
    )
    non_loopback = not is_ip_loopback(effective_host)
    remote_allowed = remote_peers_allowed()

    raw_static_dir = (
        static_dir.strip()
        if static_dir is not None
        else os.environ.get("PROXY_STATIC_DIR", "").strip()
    )
    bundle: StaticBundle | None = None
    if raw_static_dir:
        if (non_loopback or remote_allowed) and not has_iap:
            raise RuntimeError(
                "PROXY_STATIC_DIR with non-loopback PROXY_HOST or PROXY_ALLOW_REMOTE=1 "
                "requires a valid PROXY_IAP_AUDIENCE"
            )
        bundle = load_static_bundle(raw_static_dir)

    if non_loopback and not (has_token or has_iap):
        raise RuntimeError(
            "Refusing to bind non-loopback PROXY_HOST without a non-empty "
            "PROXY_AUTH_TOKEN or valid PROXY_IAP_AUDIENCE"
        )
    if remote_allowed and not (has_token or has_iap):
        raise RuntimeError(
            "PROXY_ALLOW_REMOTE=1 requires a non-empty PROXY_AUTH_TOKEN "
            "or valid PROXY_IAP_AUDIENCE"
        )
    validate_maps_static_env_config()
    return bundle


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

    if not _GCP_PROJECT_RE.fullmatch(project_id):
        raise ValueError("invalid gcp_project_id")
    if not _GCP_LOCATION_RE.fullmatch(location):
        raise ValueError("invalid location")
    if not _GCP_APP_ID_RE.fullmatch(app_id):
        raise ValueError("invalid deployed_app_id")

    return f"projects/{project_id}/locations/{location}/apps/{app_id}", location


@functools.lru_cache(maxsize=1)
def snapshot_validator() -> Any:
    schema = json.loads(_SNAPSHOT_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    return validator_cls(schema)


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
    """Validate a persona snapshot dictionary against size, JSON Schema, and dates."""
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

    errors = sorted(
        snapshot_validator().iter_errors(snapshot), key=lambda e: list(e.path)
    )
    if errors:
        err = errors[0]
        loc = ".".join(str(p) for p in err.path) or "root"
        raise VariableValidationError(
            "customer_snapshot", f"schema violation at {loc}: {err.message}"
        )

    user = snapshot.get("user")
    first_name = user.get("first_name") if isinstance(user, dict) else None
    if not isinstance(first_name, str) or not _FIRST_NAME_RE.fullmatch(first_name):
        raise VariableValidationError(
            "customer_snapshot",
            f"persona {persona} user.first_name failed strict ASCII name validation",
        )

    mortgage = (snapshot.get("accounts") or {}).get("mortgage")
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
    """Load and schema-validate the canonical server-owned persona snapshot."""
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
