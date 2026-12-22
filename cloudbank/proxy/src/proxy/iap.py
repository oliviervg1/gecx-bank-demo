"""Google Cloud Identity-Aware Proxy (IAP) signed header JWT verifier.

Provides defense-in-depth cryptographic verification of the
`x-goog-iap-jwt-assertion` HTTP/WebSocket header when Cloudbank runs behind
Cloud Run Direct IAP (`PROXY_IAP_AUDIENCE`) in either Google Cloud IAM mode
(`PROXY_IAP_AUTH_MODE=iam`, default) or Identity Platform External Identities
mode (`PROXY_IAP_AUTH_MODE=gcip`).

Security invariants enforced here:
- Strict Cloud Run Direct IAP audience syntax
  (`/projects/<NUMBER>/locations/<REGION>/services/<NAME>`).
- Single-header enforcement (missing, duplicate, or comma-coalesced headers fail
  closed) and raw JWT byte/character cap (`<= 8192`) prior to base64 decoding.
- Unverified header `alg` pinned strictly to `"ES256"` with a non-empty `kid`
  before `google.auth.jwt.decode` selects a cryptographic verifier.
- Single-flight public-key cache (`https://www.gstatic.com/iap/verify/public_key`)
  fetched off the event loop via `asyncio.to_thread` + `_TimedRequest`, guarded
  by `asyncio.Lock` with TTL expiry and rate-limited once-on-unknown-`kid`
  key-rotation refresh. Malformed or failed refreshes never overwrite a valid
  cached keyset; cold-start failures with zero usable keys raise
  `IapCertUnavailableError` (`503`).
- Mutual fail-closed isolation between `iam` and `gcip` modes:
  - `iam` mode unconditionally rejects any JWT carrying a `gcip` claim, a
    non-GAIA `identity_source`, or a `securetoken.google.com/` identity prefix.
  - `gcip` mode unconditionally rejects Google IAM assertions and requires a
    valid `gcip` claim, exact case-sensitive `securetoken.google.com/<project>/<tenant>:`
    prefixes, strict boolean `email_verified is True`, allowed `sign_in_provider`,
    and deny-first exact-email / domain allowlist authorization.
- Only `sub` is exposed on `IapPrincipal` so email addresses and raw JWTs are
  never retained in session bindings, error messages, or logs.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from google.auth import exceptions as google_exceptions
from google.auth import jwt as google_jwt
from google.auth.transport.requests import Request
from starlette.types import Scope

from .auth import _TimedRequest

log = logging.getLogger("proxy.iap")

IAP_JWT_HEADER = "x-goog-iap-jwt-assertion"
IAP_JWT_HEADER_BYTES = b"x-goog-iap-jwt-assertion"
IAP_ISSUER = "https://cloud.google.com/iap"
IAP_PUBLIC_KEY_URL = "https://www.gstatic.com/iap/verify/public_key"
GCIP_IDENTITY_PREFIX = "securetoken.google.com/"

MAX_IAP_JWT_LENGTH = 8192
MAX_GCIP_CLAIM_BYTES = 8192
MAX_CERT_RESPONSE_BYTES = 256 * 1024
CERT_FETCH_TIMEOUT_SECONDS = 5
DEFAULT_CLOCK_SKEW_SECONDS = 30
MAX_IAP_TOKEN_LIFETIME_SECONDS = 3600.0
DEFAULT_CERT_CACHE_TTL_SECONDS = 3600.0
DEFAULT_CERT_REFRESH_MIN_INTERVAL_SECONDS = 30.0
DEFAULT_MAX_CERT_STALE_SECONDS = 86400.0

IapAuthMode = Literal["iam", "gcip"]
ALLOWED_GCIP_PROVIDERS: frozenset[str] = frozenset({"password", "google.com"})
GCIP_ENV_VARS: tuple[str, ...] = (
    "PROXY_IAP_GCIP_PROJECT_ID",
    "PROXY_IAP_GCIP_TENANT_ID",
    "PROXY_IAP_ALLOWED_EMAILS",
    "PROXY_IAP_ALLOWED_DOMAINS",
    "PROXY_IAP_DENIED_EMAILS",
    "PROXY_IAP_ALLOWED_PROVIDERS",
)

_IAP_AUDIENCE_RE = re.compile(
    r"\A/projects/[0-9]+/locations/[a-z0-9-]+/services/[a-z0-9-]+\Z"
)
_GCP_PROJECT_ID_RE = re.compile(
    r"\A(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]\Z"
)
_GCIP_TENANT_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_LOCAL_PART_RE = re.compile(
    r"\A[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*\Z"
)
_DOMAIN_RE = re.compile(
    r"\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\Z"
)
MAX_EMAIL_LENGTH = 254
MAX_EMAIL_LOCAL_LENGTH = 64
MAX_DOMAIN_LENGTH = 253


def is_valid_domain(value: str) -> bool:
    """Validate a bounded bare DNS domain name (no wildcards or leading/trailing dots)."""
    if not value or len(value) > MAX_DOMAIN_LENGTH or "*" in value or "@" in value:
        return False
    return bool(_DOMAIN_RE.fullmatch(value))


def is_valid_email(value: str) -> bool:
    """Validate a bounded dot-atom email address (no leading/trailing/consecutive dots)."""
    if not value or len(value) > MAX_EMAIL_LENGTH or "*" in value:
        return False
    if value.count("@") != 1:
        return False
    local, domain = value.split("@", 1)
    if not local or len(local) > MAX_EMAIL_LOCAL_LENGTH:
        return False
    if not _LOCAL_PART_RE.fullmatch(local):
        return False
    return is_valid_domain(domain)


class IapAuthError(Exception):
    """Raised when an IAP assertion header is missing, malformed, or unauthenticated."""


class IapForbiddenError(Exception):
    """Raised when a verified GCIP IAP assertion fails application authorization."""


class IapCertUnavailableError(Exception):
    """Raised when IAP public keys cannot be loaded and no cached keys exist."""


@dataclass(frozen=True, slots=True)
class IapPrincipal:
    """Verified Cloud Run IAP caller identity exposing strictly the subject ID."""

    sub: str


@dataclass(frozen=True, slots=True)
class IapGcipPolicy:
    """Fail-closed Identity Platform (GCIP) authorization policy for IAP JWTs."""

    project_id: str
    tenant_id: str
    allowed_emails: frozenset[str] = frozenset()
    allowed_domains: frozenset[str] = frozenset()
    denied_emails: frozenset[str] = frozenset()
    allowed_providers: frozenset[str] = ALLOWED_GCIP_PROVIDERS

    def __post_init__(self) -> None:
        if not _GCP_PROJECT_ID_RE.fullmatch(self.project_id):
            raise ValueError("Invalid PROXY_IAP_GCIP_PROJECT_ID")
        if not _GCIP_TENANT_ID_RE.fullmatch(self.tenant_id):
            raise ValueError("Invalid PROXY_IAP_GCIP_TENANT_ID")
        if not (self.allowed_emails or self.allowed_domains):
            raise ValueError(
                "GCIP mode requires at least one entry in "
                "PROXY_IAP_ALLOWED_EMAILS or PROXY_IAP_ALLOWED_DOMAINS"
            )
        if not self.allowed_providers or not self.allowed_providers.issubset(
            ALLOWED_GCIP_PROVIDERS
        ):
            raise ValueError(
                "PROXY_IAP_ALLOWED_PROVIDERS must be a non-empty subset of "
                "password,google.com"
            )


CertFetcher = Callable[[], Awaitable[Mapping[str, str]]]


def parse_iap_audiences(raw: str | None) -> tuple[str, ...]:
    """Parse and strictly validate comma-separated Cloud Run IAP audience strings.

    Returns an empty tuple when `raw` is `None` or `""`. Raises `ValueError` if
    `raw` is non-empty (including whitespace-only or empty comma segments) or
    any entry violates `/projects/<NUMBER>/locations/<REGION>/services/<NAME>`.
    """
    if raw is None or raw == "":
        return ()
    parts = raw.split(",")
    validated: list[str] = []
    for part in parts:
        if "\r" in part or "\n" in part:
            raise ValueError("PROXY_IAP_AUDIENCE must not contain control characters")
        candidate = part.strip()
        if not candidate or not _IAP_AUDIENCE_RE.fullmatch(candidate):
            raise ValueError(
                "Invalid PROXY_IAP_AUDIENCE entry; expected "
                "/projects/<PROJECT_NUMBER>/locations/<REGION>/services/<SERVICE_NAME>"
            )
        validated.append(candidate)
    return tuple(dict.fromkeys(validated))


def parse_iap_auth_mode(raw: str | None) -> IapAuthMode:
    """Parse `PROXY_IAP_AUTH_MODE`, defaulting to `"iam"` when unset or empty."""
    if raw is None or raw == "":
        return "iam"
    if "\r" in raw or "\n" in raw:
        raise ValueError("PROXY_IAP_AUTH_MODE must not contain control characters")
    normalized = raw.strip().lower()
    if normalized == "iam":
        return "iam"
    if normalized == "gcip":
        return "gcip"
    raise ValueError("Invalid PROXY_IAP_AUTH_MODE; expected 'iam' or 'gcip'")


def _parse_email_csv(raw: str | None, env_name: str) -> frozenset[str]:
    """Parse a comma-separated list of normalized email addresses."""
    if raw is None or raw == "":
        return frozenset()
    if "\r" in raw or "\n" in raw:
        raise ValueError(f"{env_name} must not contain control characters")
    parsed: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip().lower()
        if not is_valid_email(candidate):
            raise ValueError(f"Invalid email entry in {env_name}")
        parsed.add(candidate)
    return frozenset(parsed)


def _parse_domain_csv(raw: str | None, env_name: str) -> frozenset[str]:
    """Parse a comma-separated list of normalized bare DNS domain names."""
    if raw is None or raw == "":
        return frozenset()
    if "\r" in raw or "\n" in raw:
        raise ValueError(f"{env_name} must not contain control characters")
    parsed: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip().lower()
        if not is_valid_domain(candidate):
            raise ValueError(f"Invalid domain entry in {env_name}")
        parsed.add(candidate)
    return frozenset(parsed)


def _parse_provider_csv(raw: str | None) -> frozenset[str]:
    """Parse allowed Identity Platform sign-in providers.

    Defaults to all supported providers only when the variable is omitted
    (`None`). An explicitly set empty or whitespace-only value fails closed.
    """
    if raw is None:
        return ALLOWED_GCIP_PROVIDERS
    if "\r" in raw or "\n" in raw:
        raise ValueError(
            "PROXY_IAP_ALLOWED_PROVIDERS must not contain control characters"
        )
    if not raw.strip():
        raise ValueError(
            "PROXY_IAP_ALLOWED_PROVIDERS must not be empty when explicitly set"
        )
    parsed: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip().lower()
        if not candidate or candidate not in ALLOWED_GCIP_PROVIDERS:
            raise ValueError(
                "Invalid PROXY_IAP_ALLOWED_PROVIDERS entry; expected 'password' or 'google.com'"
            )
        parsed.add(candidate)
    return frozenset(parsed)


def parse_gcip_policy_from_env(
    environ: Mapping[str, str] | None = None,
) -> tuple[IapAuthMode, IapGcipPolicy | None]:
    """Resolve and strictly validate `(auth_mode, gcip_policy)` from environment.

    In `"iam"` mode, rejects any non-empty GCIP env var to prevent silent
    misconfiguration. In `"gcip"` mode, validates project ID, exact-case tenant
    ID, positive email/domain allowlists, optional email denylist, and allowed
    providers.
    """
    env = os.environ if environ is None else environ
    mode = parse_iap_auth_mode(env.get("PROXY_IAP_AUTH_MODE"))
    if mode == "iam":
        for var_name in GCIP_ENV_VARS:
            raw_val = env.get(var_name)
            if raw_val is not None and raw_val != "":
                raise ValueError(
                    f"{var_name} must not be set when PROXY_IAP_AUTH_MODE=iam"
                )
        return "iam", None

    raw_project = env.get("PROXY_IAP_GCIP_PROJECT_ID", "")
    raw_tenant = env.get("PROXY_IAP_GCIP_TENANT_ID", "")
    if "\r" in raw_project or "\n" in raw_project:
        raise ValueError(
            "PROXY_IAP_GCIP_PROJECT_ID must not contain control characters"
        )
    if "\r" in raw_tenant or "\n" in raw_tenant:
        raise ValueError(
            "PROXY_IAP_GCIP_TENANT_ID must not contain control characters"
        )

    project_id = raw_project.strip()
    tenant_id = raw_tenant.strip()
    allowed_emails = _parse_email_csv(
        env.get("PROXY_IAP_ALLOWED_EMAILS"), "PROXY_IAP_ALLOWED_EMAILS"
    )
    allowed_domains = _parse_domain_csv(
        env.get("PROXY_IAP_ALLOWED_DOMAINS"), "PROXY_IAP_ALLOWED_DOMAINS"
    )
    denied_emails = _parse_email_csv(
        env.get("PROXY_IAP_DENIED_EMAILS"), "PROXY_IAP_DENIED_EMAILS"
    )
    allowed_providers = _parse_provider_csv(env.get("PROXY_IAP_ALLOWED_PROVIDERS"))

    policy = IapGcipPolicy(
        project_id=project_id,
        tenant_id=tenant_id,
        allowed_emails=allowed_emails,
        allowed_domains=allowed_domains,
        denied_emails=denied_emails,
        allowed_providers=allowed_providers,
    )
    return "gcip", policy


def extract_iap_jwt_from_scope(scope: Scope) -> str:
    """Extract a single bounded `x-goog-iap-jwt-assertion` header from an ASGI scope."""
    raw_headers = scope.get("headers") or ()
    matches: list[bytes] = [
        val for key, val in raw_headers if key.lower() == IAP_JWT_HEADER_BYTES
    ]
    if not matches:
        raise IapAuthError("missing IAP assertion header")
    if len(matches) > 1:
        raise IapAuthError("duplicate IAP assertion header")

    raw_bytes = matches[0]
    if not raw_bytes or len(raw_bytes) > MAX_IAP_JWT_LENGTH:
        raise IapAuthError("IAP assertion header absent or exceeds size limit")

    try:
        token = raw_bytes.decode("ascii")
    except UnicodeDecodeError as exc:
        raise IapAuthError("non-ASCII bytes in IAP assertion header") from exc

    if "," in token or "\r" in token or "\n" in token or " " in token or "\t" in token:
        raise IapAuthError("invalid delimiter or whitespace in IAP assertion header")
    return token


def _validate_cert_map(payload: Any) -> dict[str, str]:
    """Validate a mapping of `kid -> PEM` public keys, rejecting empty/malformed maps."""
    if not isinstance(payload, Mapping) or not payload:
        raise IapCertUnavailableError("IAP public key response must be a non-empty JSON object")

    validated: dict[str, str] = {}
    for raw_kid, raw_pem in payload.items():
        if (
            not isinstance(raw_kid, str)
            or not raw_kid.strip()
            or len(raw_kid) > 256
            or not isinstance(raw_pem, str)
            or "-----BEGIN " not in raw_pem
        ):
            raise IapCertUnavailableError("IAP public key map contains malformed entry")
        validated[raw_kid] = raw_pem
    return validated


def _fetch_iap_certs_sync(
    public_key_url: str = IAP_PUBLIC_KEY_URL,
    timeout_seconds: int = CERT_FETCH_TIMEOUT_SECONDS,
) -> dict[str, str]:
    """Fetch IAP ES256 public keys synchronously with an explicit HTTP timeout."""
    timed_request = _TimedRequest(Request(), timeout=timeout_seconds)
    try:
        response = timed_request(url=public_key_url, method="GET")
    except Exception as exc:
        raise IapCertUnavailableError("failed to fetch IAP public keys") from exc

    status = response.status
    if status != 200:
        raise IapCertUnavailableError(f"IAP public key endpoint returned HTTP {status}")

    data = response.data
    if isinstance(data, str):
        raw_bytes = data.encode("utf-8")
    elif isinstance(data, bytes):
        raw_bytes = data
    else:
        raise IapCertUnavailableError("unexpected IAP public key response body type")

    if not raw_bytes or len(raw_bytes) > MAX_CERT_RESPONSE_BYTES:
        raise IapCertUnavailableError("IAP public key payload empty or oversized")

    try:
        decoded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IapCertUnavailableError("malformed JSON from IAP public key endpoint") from exc

    return _validate_cert_map(decoded)


def _validate_timestamp_claim(value: Any, claim_name: str) -> float:
    """Validate a numeric JWT timestamp claim without float conversion overflow."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise IapAuthError(f"invalid {claim_name} claim")
    try:
        as_float = float(value)
    except OverflowError as exc:
        raise IapAuthError(f"overflow in {claim_name} claim") from exc
    if not math.isfinite(as_float):
        raise IapAuthError(f"non-finite {claim_name} claim")
    return as_float


def _decode_gcip_claim(raw_gcip: Any) -> Mapping[str, Any]:
    """Decode the IAP `gcip` claim from either a JSON object or JSON-object string."""
    if isinstance(raw_gcip, Mapping):
        if not raw_gcip:
            raise IapAuthError("empty GCIP claim object")
        return raw_gcip
    if isinstance(raw_gcip, str):
        try:
            raw_bytes = raw_gcip.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise IapAuthError("invalid encoding in GCIP claim string") from exc
        if not raw_bytes or len(raw_bytes) > MAX_GCIP_CLAIM_BYTES:
            raise IapAuthError("GCIP claim string empty or oversized")
        try:
            decoded = json.loads(raw_gcip)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise IapAuthError("malformed JSON in GCIP claim string") from exc
        if not isinstance(decoded, dict) or not decoded:
            raise IapAuthError("GCIP claim string must decode to a non-empty JSON object")
        return decoded
    raise IapAuthError("invalid GCIP claim type")


def _validate_iam_mode_claims(
    payload: Mapping[str, Any],
    sub: str,
    email: str,
) -> None:
    """Reject Identity Platform (GCIP) assertions when running in Cloud IAM mode."""
    if "gcip" in payload:
        raise IapAuthError("GCIP claim is not permitted in iam auth mode")

    if "identity_source" in payload:
        identity_source = payload["identity_source"]
        if (
            not isinstance(identity_source, str)
            or identity_source.strip().lower() not in ("", "gaia")
        ):
            raise IapAuthError("unsupported identity_source in iam auth mode")

    if sub.lower().startswith(GCIP_IDENTITY_PREFIX) or email.lower().startswith(
        GCIP_IDENTITY_PREFIX
    ):
        raise IapAuthError("GCIP identity prefix is not permitted in iam auth mode")


def _validate_gcip_mode_claims(
    payload: Mapping[str, Any],
    sub: str,
    email: str,
    policy: IapGcipPolicy,
) -> None:
    """Enforce strict tenant, provider, email verification, and allowlist rules."""
    if "identity_source" in payload:
        identity_source = payload["identity_source"]
        if (
            not isinstance(identity_source, str)
            or identity_source.strip().lower() != "gcip"
        ):
            raise IapAuthError("unsupported identity_source in gcip auth mode")

    if "gcip" not in payload:
        raise IapAuthError("missing GCIP claim in gcip auth mode")

    if not sub.startswith(GCIP_IDENTITY_PREFIX) or not email.startswith(
        GCIP_IDENTITY_PREFIX
    ):
        raise IapAuthError("non-GCIP identity prefix in gcip auth mode")

    gcip = _decode_gcip_claim(payload["gcip"])

    # Compare the case-sensitive `securetoken.google.com/<project>/<tenant>:`
    # prefix exactly before normalizing only the email portion after `:`.
    expected_prefix = (
        f"{GCIP_IDENTITY_PREFIX}{policy.project_id}/{policy.tenant_id}:"
    )
    if not sub.startswith(expected_prefix):
        raise IapForbiddenError("GCIP subject prefix does not match configured tenant")
    uid_suffix = sub[len(expected_prefix) :]
    if not uid_suffix.strip():
        raise IapAuthError("GCIP subject missing user identifier suffix")

    if "sub" in gcip:
        gcip_sub = gcip["sub"]
        if not isinstance(gcip_sub, str) or gcip_sub != uid_suffix:
            raise IapForbiddenError("GCIP claim subject does not match IAP subject")

    if not email.startswith(expected_prefix):
        raise IapForbiddenError("GCIP email prefix does not match configured tenant")
    raw_email = email[len(expected_prefix) :].strip()
    if not is_valid_email(raw_email):
        raise IapAuthError("malformed email in GCIP assertion")

    firebase = gcip.get("firebase")
    if not isinstance(firebase, Mapping):
        raise IapAuthError("missing or invalid firebase object in GCIP claim")

    token_tenant = firebase.get("tenant")
    if not isinstance(token_tenant, str) or token_tenant != policy.tenant_id:
        raise IapForbiddenError("GCIP firebase tenant does not match configured tenant")

    provider = firebase.get("sign_in_provider")
    if not isinstance(provider, str) or provider not in policy.allowed_providers:
        raise IapForbiddenError("GCIP sign-in provider is not permitted")

    if gcip.get("email_verified") is not True:
        raise IapForbiddenError("GCIP email address is not verified")

    gcip_email = gcip.get("email")
    if not isinstance(gcip_email, str) or not is_valid_email(gcip_email.strip()):
        raise IapAuthError("missing or malformed email in GCIP claim")

    normalized_email = raw_email.lower()
    if gcip_email.strip().lower() != normalized_email:
        raise IapForbiddenError("GCIP claim email does not match IAP email")

    if normalized_email in policy.denied_emails:
        raise IapForbiddenError("caller is explicitly denied")

    email_domain = normalized_email.rsplit("@", 1)[1]
    if (
        normalized_email not in policy.allowed_emails
        and email_domain not in policy.allowed_domains
    ):
        raise IapForbiddenError("caller is not authorized by email or domain allowlist")


class IapVerifier:
    """Single-flight cached ES256 verifier for Cloud Run Direct IAP assertions."""

    def __init__(
        self,
        *,
        cert_fetcher: CertFetcher | None = None,
        cache_ttl_seconds: float = DEFAULT_CERT_CACHE_TTL_SECONDS,
        min_refresh_interval_seconds: float = DEFAULT_CERT_REFRESH_MIN_INTERVAL_SECONDS,
        max_stale_seconds: float = DEFAULT_MAX_CERT_STALE_SECONDS,
        clock_skew_seconds: int = DEFAULT_CLOCK_SKEW_SECONDS,
        monotonic_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._cert_fetcher: CertFetcher = cert_fetcher or (
            lambda: asyncio.to_thread(_fetch_iap_certs_sync)
        )
        self._cache_ttl_seconds = cache_ttl_seconds
        self._min_refresh_interval_seconds = min_refresh_interval_seconds
        self._max_stale_seconds = max_stale_seconds
        self._clock_skew_seconds = clock_skew_seconds
        self._monotonic = monotonic_clock
        self._wall_clock = wall_clock

        self._lock = asyncio.Lock()
        self._certs: dict[str, str] = {}
        self._fetched_at: float | None = None
        self._last_unknown_kid_refresh_at: float | None = None
        self._last_failed_refresh_at: float | None = None

    def clear_cache(self) -> None:
        """Reset cached keys and rate-limit timestamps (intended for test isolation)."""
        self._certs = {}
        self._fetched_at = None
        self._last_unknown_kid_refresh_at = None
        self._last_failed_refresh_at = None

    def _has_usable_stale_certs(self, now: float) -> bool:
        return (
            bool(self._certs)
            and self._fetched_at is not None
            and (now - self._fetched_at) <= self._max_stale_seconds
        )

    async def _get_certs_for_kid(self, kid: str) -> Mapping[str, str]:
        now = self._monotonic()
        if (
            self._certs
            and self._fetched_at is not None
            and (now - self._fetched_at) < self._cache_ttl_seconds
            and kid in self._certs
        ):
            return self._certs

        async with self._lock:
            now = self._monotonic()
            cache_fresh = (
                bool(self._certs)
                and self._fetched_at is not None
                and (now - self._fetched_at) < self._cache_ttl_seconds
            )
            if cache_fresh and kid in self._certs:
                return self._certs

            if cache_fresh:
                # Unknown `kid` while cache is fresh: allow at most one single-flight
                # key-rotation refresh per `min_refresh_interval_seconds`.
                if (
                    self._last_unknown_kid_refresh_at is not None
                    and (now - self._last_unknown_kid_refresh_at)
                    < self._min_refresh_interval_seconds
                ):
                    return self._certs
                self._last_unknown_kid_refresh_at = now
            elif (
                self._last_failed_refresh_at is not None
                and (now - self._last_failed_refresh_at)
                < self._min_refresh_interval_seconds
            ):
                # Cold-start or expired-TTL refresh failed recently: fail fast when no
                # usable keys remain within `max_stale_seconds` so concurrent callers
                # never queue serial upstream timeouts under the lock.
                if self._has_usable_stale_certs(now):
                    return self._certs
                raise IapCertUnavailableError(
                    "IAP public keys unavailable during refresh cooldown"
                )

            try:
                raw_fetched = await self._cert_fetcher()
                validated = _validate_cert_map(raw_fetched)
            except Exception as exc:
                failed_at = self._monotonic()
                self._last_failed_refresh_at = failed_at
                if self._has_usable_stale_certs(failed_at):
                    log.warning(
                        "retaining cached IAP public keys after refresh failure: %s",
                        type(exc).__name__,
                    )
                    return self._certs
                if isinstance(exc, IapCertUnavailableError):
                    raise
                raise IapCertUnavailableError("unable to load IAP public keys") from exc

            refreshed_at = self._monotonic()
            self._certs = validated
            self._fetched_at = refreshed_at
            self._last_failed_refresh_at = None
            return self._certs

    async def verify_token(
        self,
        raw_token: str,
        allowed_audiences: Sequence[str],
        *,
        auth_mode: IapAuthMode = "iam",
        gcip_policy: IapGcipPolicy | None = None,
    ) -> IapPrincipal:
        """Cryptographically verify an IAP ES256 JWT and enforce mode isolation."""
        if auth_mode == "iam" and gcip_policy is not None:
            raise IapAuthError("GCIP policy must not be provided in iam auth mode")
        if auth_mode == "gcip" and gcip_policy is None:
            raise IapAuthError("GCIP policy is required in gcip auth mode")
        if not allowed_audiences:
            raise IapAuthError("no IAP audiences configured")
        if (
            not isinstance(raw_token, str)
            or not raw_token
            or len(raw_token) > MAX_IAP_JWT_LENGTH
            or "\r" in raw_token
            or "\n" in raw_token
            or " " in raw_token
            or "\t" in raw_token
            or "," in raw_token
        ):
            raise IapAuthError("malformed or oversized IAP JWT")

        try:
            header = google_jwt.decode_header(raw_token)
        except Exception as exc:
            raise IapAuthError("unable to decode JWT header") from exc

        if not isinstance(header, Mapping):
            raise IapAuthError("JWT header must be a JSON object")
        if header.get("alg") != "ES256":
            raise IapAuthError("JWT alg must be ES256")

        kid = header.get("kid")
        if not isinstance(kid, str) or not kid.strip() or len(kid) > 256:
            raise IapAuthError("JWT header missing valid kid")

        certs = await self._get_certs_for_kid(kid)
        pem = certs.get(kid)
        if pem is None:
            raise IapAuthError("unknown IAP signing key id")

        try:
            payload = google_jwt.decode(
                raw_token,
                certs={kid: pem},
                verify=True,
                audience=list(allowed_audiences),
                clock_skew_in_seconds=self._clock_skew_seconds,
            )
        except (
            google_exceptions.GoogleAuthError,
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
        ) as exc:
            raise IapAuthError("IAP JWT cryptographic or claim verification failed") from exc

        if not isinstance(payload, Mapping):
            raise IapAuthError("JWT payload must be a JSON object")

        iat_val = _validate_timestamp_claim(payload.get("iat"), "iat")
        exp_val = _validate_timestamp_claim(payload.get("exp"), "exp")
        lifetime = exp_val - iat_val
        if lifetime < 0 or lifetime > MAX_IAP_TOKEN_LIFETIME_SECONDS:
            raise IapAuthError("IAP JWT lifetime out of permitted bounds")

        if "nbf" in payload:
            nbf_val = _validate_timestamp_claim(payload["nbf"], "nbf")
            if self._wall_clock() + self._clock_skew_seconds < nbf_val:
                raise IapAuthError("IAP JWT not yet valid (nbf)")

        if payload.get("iss") != IAP_ISSUER:
            raise IapAuthError("invalid IAP JWT issuer")

        aud = payload.get("aud")
        if not isinstance(aud, str) or aud not in allowed_audiences:
            raise IapAuthError("invalid IAP JWT audience")

        sub = payload.get("sub")
        if (
            not isinstance(sub, str)
            or not sub.strip()
            or len(sub) > 256
            or not sub.isprintable()
        ):
            raise IapAuthError("missing or invalid IAP JWT sub")

        email = payload.get("email")
        if (
            not isinstance(email, str)
            or not email.strip()
            or len(email) > 320
            or not email.isprintable()
        ):
            raise IapAuthError("missing or invalid IAP JWT email")

        normalized_sub = sub.strip()
        normalized_email = email.strip()

        if auth_mode == "iam":
            _validate_iam_mode_claims(payload, normalized_sub, normalized_email)
        else:
            if gcip_policy is None:
                raise IapAuthError("GCIP policy is required in gcip auth mode")
            _validate_gcip_mode_claims(
                payload, normalized_sub, normalized_email, gcip_policy
            )

        return IapPrincipal(sub=normalized_sub)
