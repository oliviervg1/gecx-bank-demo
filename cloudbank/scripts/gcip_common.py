#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Shared GCIP validation, private file I/O, redaction, and Cloud Run env-YAML rendering.

Provides the single authoritative implementation of email, domain, provider,
tenant ID, hostname, and login-page URI validation shared by
``manage_gcip_users.py``, ``deploy_cloud_run.py``, and ``deploy_gcip_iap.py``
(matching ``cloudbank/proxy/src/proxy/gcip_validators.py``). Enforces owner-only
(``0600``/``0400``), regular, non-symlink file descriptors for private inputs and
blocks private files located inside the Cloud Run build context directory.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import parse_qs, quote, urlparse

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

_PROXY_SRC_DIR = str(Path(__file__).resolve().parents[1] / "proxy" / "src")
if _PROXY_SRC_DIR not in sys.path:
    sys.path.insert(0, _PROXY_SRC_DIR)

from gecx_workspace import (  # noqa: E402
    confirm_action,
    validate_dedicated_service_account,
)
from proxy.gcip_validators import (  # noqa: E402
    ALLOWED_GCIP_PROVIDERS,
    is_valid_domain,
    is_valid_email,
)
from proxy.gcip_validators import (  # noqa: E402
    GCIP_TENANT_ID_RE as _TENANT_ID_RE,
)
from proxy.gcip_validators import (  # noqa: E402
    GCP_PROJECT_ID_RE as _GCP_PROJECT_ID_RE,
)

DEFAULT_GCIP_PROVIDERS: tuple[str, ...] = ("password", "google.com")

_NUMERIC_ID_RE = re.compile(r"\A[0-9]+\Z")
_REGION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_SERVICE_NAME_RE = re.compile(r"\A[a-z](?:[a-z0-9-]{0,47}[a-z0-9])?\Z")
_SECRET_NAME_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")
_OAUTH_CLIENT_ID_RE = re.compile(r"\A[A-Za-z0-9._-]+\Z")
_UID_RE = re.compile(r"\A[A-Za-z0-9._:-]{1,128}\Z")
_FIREBASE_API_KEY_RE = re.compile(r"\A[A-Za-z0-9_-]{20,128}\Z")
_SYNTHETIC_CI_RE = re.compile(
    r"(?i)(?:\Aci-|-ci\Z|-ci-|-ci\.|\.invalid\Z|citenant|placeholder)"
)

_EMAIL_IN_TEXT_RE = re.compile(r"(?i)[A-Za-z0-9._%'+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_OOB_CODE_RE = re.compile(r"(?i)(oobCode=)[^\s&\"'\\\]\)]+")
_OOB_LINK_RE = re.compile(r'(?i)("?oobLink"?\s*[:=]\s*"?)[^\s"\']+')
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")


class GcipCliError(RuntimeError):
    """Raised on operator validation, safety, or API errors with redacted text."""


def mask_email(email: str) -> str:
    """Return a non-identifying masked email representation (never exposing domain)."""
    local, sep, _domain = email.strip().partition("@")
    if not sep or not local:
        return "***"
    return f"{local[0]}***@***"


def redact_sensitive(
    text: str,
    sensitive_values: Iterable[str] = (),
) -> str:
    """Scrub secrets, emails, bearer tokens, and OOB codes from arbitrary text."""
    scrubbed = text
    for raw in sensitive_values:
        if not raw:
            continue
        scrubbed = scrubbed.replace(raw, "[REDACTED]")
        encoded = quote(raw, safe="")
        if encoded != raw:
            scrubbed = scrubbed.replace(encoded, "[REDACTED]")
    scrubbed = _BEARER_RE.sub("Bearer [REDACTED]", scrubbed)
    scrubbed = _OOB_CODE_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _OOB_LINK_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _EMAIL_IN_TEXT_RE.sub("[REDACTED_EMAIL]", scrubbed)
    return scrubbed


def validate_project_id(project: str) -> str:
    """Validate a GCP project ID."""
    if not _GCP_PROJECT_ID_RE.fullmatch(project):
        raise GcipCliError(f"Invalid GCP project ID: '{project}'")
    return project


def validate_project_number(project_number: str) -> str:
    """Validate a numeric GCP project number."""
    if not _NUMERIC_ID_RE.fullmatch(project_number):
        raise GcipCliError(f"Invalid numeric GCP project number: '{project_number}'")
    return project_number


def validate_region(region: str) -> str:
    """Validate a GCP region identifier."""
    if not _REGION_RE.fullmatch(region):
        raise GcipCliError(f"Invalid Cloud Run region: '{region}'")
    return region


def validate_service_name(service: str) -> str:
    """Validate a Cloud Run service name."""
    if not _SERVICE_NAME_RE.fullmatch(service):
        raise GcipCliError(f"Invalid Cloud Run service name: '{service}'")
    return service


def validate_tenant_id(tenant_id: str) -> str:
    """Validate a case-preserving Identity Platform tenant ID."""
    if not _TENANT_ID_RE.fullmatch(tenant_id):
        raise GcipCliError(f"Invalid Identity Platform tenant ID: '{tenant_id}'")
    return tenant_id


def validate_secret_name(secret_name: str) -> str:
    """Validate a Secret Manager secret name."""
    if not _SECRET_NAME_RE.fullmatch(secret_name):
        raise GcipCliError(f"Invalid Secret Manager secret name: '{secret_name}'")
    return secret_name


def validate_distinct_secret_names(named_secrets: Sequence[tuple[str, str]]) -> None:
    """Validate every non-empty secret name and enforce pairwise distinctness across flags."""
    seen: dict[str, str] = {}
    for flag, raw_name in named_secrets:
        name = raw_name.strip()
        if not name:
            continue
        validate_secret_name(name)
        prior_flag = seen.get(name)
        if prior_flag is not None:
            raise GcipCliError(f"{prior_flag} and {flag} must be distinct secrets")
        seen[name] = flag


def reject_synthetic_ci_identifier(value: str, *, label: str) -> str:
    """Reject synthetic CI placeholders matching ``cloudbank/auth_ui`` deploy guards."""
    if _SYNTHETIC_CI_RE.search(value.strip()):
        raise GcipCliError(
            f"Refusing synthetic CI placeholder for {label} (auth_ui deploy builds reject CI identifiers)"
        )
    return value


def validate_firebase_web_api_key(api_key: str, *, label: str = "--web-api-key") -> str:
    """Validate a real Firebase public Web API key (matching ``auth_ui`` 20-128 char rule)."""
    candidate = api_key.strip()
    if (
        not candidate
        or not _FIREBASE_API_KEY_RE.fullmatch(candidate)
        or _SYNTHETIC_CI_RE.search(candidate)
    ):
        raise GcipCliError(
            f"Invalid {label}: expected a real Firebase Web API key "
            "(20-128 URL-safe characters without spaces or placeholders)"
        )
    return candidate


def validate_oauth_client_id(client_id: str) -> str:
    """Validate an OAuth 2.0 client ID."""
    if not _OAUTH_CLIENT_ID_RE.fullmatch(client_id):
        raise GcipCliError("Invalid --client-id")
    return client_id


def validate_uid(uid: str) -> str:
    """Validate an Identity Platform user UID."""
    if not _UID_RE.fullmatch(uid):
        raise GcipCliError(f"Invalid --uid: '{uid}'")
    return uid


def validate_service_account(sa_email: str, *, label: str = "--service-account") -> str:
    """Validate a dedicated non-default Cloud Run service account email."""
    return validate_dedicated_service_account(
        sa_email,
        require_iam_domain=False,
        label=label,
        error_cls=GcipCliError,
    )


def require_confirmation(
    action: str,
    *,
    assume_yes: bool,
    stdin_stream: TextIO | None = None,
    prompt: str | None = None,
) -> None:
    """Require explicit ``--yes`` or interactive TTY confirmation before mutations."""
    confirm_action(
        action,
        assume_yes=assume_yes,
        stdin_stream=stdin_stream,
        prompt=prompt,
        error_cls=GcipCliError,
    )


def reject_forbidden_argv_flags(
    argv: Sequence[str],
    forbidden_flags: frozenset[str],
    guidance: str,
) -> None:
    """Fail fast with a value-free error if any forbidden private CLI flag appears in ``argv``."""
    for token in argv:
        flag = token.split("=", 1)[0]
        if flag in forbidden_flags:
            raise GcipCliError(f"Refusing forbidden CLI flag '{flag}': {guidance}")


def run_subprocess(
    cmd: Sequence[str],
    *,
    cwd: Path | None = None,
    env_overrides: Mapping[str, str] | None = None,
    base_env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
    capture: bool = False,
    stdout_to_stderr: bool = False,
    sensitive_values: Sequence[str] = (),
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Execute a subprocess without a shell, enforcing non-interactive gcloud and redaction."""
    if sensitive_values and not capture:
        raise ValueError(
            "run_subprocess requires capture=True whenever sensitive_values are provided"
        )
    env = dict(base_env if base_env is not None else os.environ)
    env["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    if env_overrides:
        env.update(env_overrides)
    try:
        run_kwargs: dict[str, Any] = {
            "cwd": str(cwd) if cwd is not None else None,
            "env": env,
            "input": stdin_text,
            "text": True,
            "check": False,
        }
        if capture:
            run_kwargs["capture_output"] = True
        elif stdout_to_stderr:
            run_kwargs["stdout"] = sys.stderr
        proc = subprocess.run(list(cmd), **run_kwargs)
    except FileNotFoundError:
        raise GcipCliError(f"Required executable not found on PATH: '{cmd[0]}'") from None

    if check and proc.returncode != 0:
        detail = (
            redact_sensitive(proc.stderr.strip(), sensitive_values)
            if capture and proc.stderr and proc.stderr.strip()
            else ""
        )
        rendered = redact_sensitive(" ".join(cmd[:4]), sensitive_values)
        suffix = f": {detail}" if detail else ""
        raise GcipCliError(
            f"Command '{rendered} ...' failed with exit code {proc.returncode}{suffix}"
        )
    return proc


def resolve_project_number_gcloud(
    project: str,
    *,
    check_env_hint: bool = False,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve the authoritative numeric GCP project number via ``gcloud projects describe``."""
    validate_project_id(project)
    proc = run_subprocess(
        ["gcloud", "projects", "describe", project, "--format=value(projectNumber)", "--quiet"],
        base_env=env,
        capture=True,
    )
    project_number = validate_project_number(proc.stdout.strip())
    if check_env_hint:
        source_env = env if env is not None else os.environ
        hint = source_env.get("CLOUDBANK_GCP_PROJECT_NUMBER", "").strip()
        if hint and hint != project_number:
            raise GcipCliError(
                f"CLOUDBANK_GCP_PROJECT_NUMBER ('{hint}') does not match authoritative "
                f"project number ('{project_number}') for project '{project}'"
            )
    return project_number


def validate_bare_host(host: str) -> str:
    """Validate a bare non-loopback hostname suitable for Identity Platform config."""
    normalized = host.strip().lower()
    if (
        not normalized
        or normalized in ("localhost", "127.0.0.1", "::1", "testserver", "testclient")
        or normalized.endswith(".localhost")
        or normalized.endswith(".invalid")
        or normalized.startswith("127.")
        or any(ch in normalized for ch in ("*", ":", "/", "<", ">", "'", '"', " "))
        or not is_valid_domain(normalized)
    ):
        raise GcipCliError(f"Invalid or loopback hostname: '{host}'")
    return normalized


def validate_login_page_uri(uri: str) -> str:
    """Validate an IAP GCIP login page URI requiring HTTPS and a real ``apiKey`` param."""
    candidate = uri.strip()
    if (
        not candidate
        or any(ch in candidate for ch in ("\r", "\n", "\t", " ", "<", ">", "'", '"'))
    ):
        raise GcipCliError(
            "Invalid login page URI: contains whitespace, quotes, or placeholder characters"
        )
    parsed = urlparse(candidate)
    if parsed.scheme != "https":
        raise GcipCliError("Invalid login page URI: scheme must be https")
    if parsed.username is not None or parsed.password is not None:
        raise GcipCliError("Invalid login page URI: URL userinfo is forbidden")
    if not parsed.hostname:
        raise GcipCliError("Invalid login page URI: missing hostname")
    if parsed.port is not None:
        raise GcipCliError("Invalid login page URI: explicit ports are forbidden")
    validate_bare_host(parsed.hostname)
    query = parse_qs(parsed.query, keep_blank_values=True)
    api_keys = query.get("apiKey", [])
    if len(api_keys) != 1 or not api_keys[0].strip():
        raise GcipCliError(
            "Invalid login page URI: requires a single non-empty apiKey query parameter"
        )
    api_key = api_keys[0].strip()
    try:
        validate_firebase_web_api_key(api_key, label="login page URI apiKey")
    except GcipCliError:
        raise GcipCliError(
            "Invalid login page URI: apiKey must be a real Firebase Web API key (20-128 URL-safe characters)"
        ) from None
    return candidate


def _parse_csv(
    raw: str,
    *,
    label: str,
    validate_item: Callable[[str], str],
    empty_entry_error: str | None = None,
) -> list[str]:
    """Parse a non-empty comma-separated list, deduplicating while preserving order."""
    if "\r" in raw or "\n" in raw:
        raise GcipCliError(f"{label} must not contain control characters")
    if not raw.strip():
        raise GcipCliError(f"{label} must not be empty")
    parsed: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        trimmed = part.strip()
        if not trimmed:
            raise GcipCliError(empty_entry_error or f"Empty entry in {label}")
        item = validate_item(trimmed)
        if item not in seen:
            seen.add(item)
            parsed.append(item)
    return parsed


def parse_domain_csv(raw: str, label: str = "domains") -> list[str]:
    """Parse a non-empty comma-separated list of bare DNS domains, failing on empty segments."""
    invalid_msg = f"Invalid domain entry in {label}"

    def _validate_domain(entry: str) -> str:
        candidate = entry.lower()
        if not is_valid_domain(candidate):
            raise GcipCliError(invalid_msg)
        return candidate

    return _parse_csv(
        raw,
        label=label,
        validate_item=_validate_domain,
        empty_entry_error=invalid_msg,
    )


def parse_host_csv(raw: str, label: str = "--authorized-domains") -> list[str]:
    """Parse a non-empty comma-separated list of non-loopback hostnames."""
    return _parse_csv(raw, label=label, validate_item=validate_bare_host)


def parse_provider_csv(raw: str | None) -> list[str]:
    """Parse allowed GCIP providers; ``None`` defaults to all, explicit empty fails closed."""
    if raw is None:
        return list(DEFAULT_GCIP_PROVIDERS)
    invalid_msg = (
        "Invalid GCIP provider; expected non-empty comma-separated subset of password,google.com"
    )

    def _validate_provider(entry: str) -> str:
        candidate = entry.lower()
        if candidate not in ALLOWED_GCIP_PROVIDERS:
            raise GcipCliError(invalid_msg)
        return candidate

    return _parse_csv(
        raw,
        label="Allowed providers",
        validate_item=_validate_provider,
        empty_entry_error=invalid_msg,
    )


def _check_not_in_build_context(
    path: Path,
    *,
    build_context_root: Path | None,
    label: str,
) -> None:
    """Reject private input/state files placed inside the Cloud Run build context."""
    if build_context_root is None:
        return
    resolved_root = build_context_root.resolve()
    resolved_parent = path.parent.resolve()
    resolved_candidate = resolved_parent / path.name
    if resolved_candidate == resolved_root or resolved_candidate.is_relative_to(resolved_root):
        raise GcipCliError(
            f"Refusing {label} inside Cloud Run build context '{resolved_root}'; "
            "store private email lists and state files outside cloudbank/"
        )


def _open_nofollow_flags(base_flags: int) -> int:
    """Combine POSIX open flags with ``O_NOFOLLOW`` when supported by the OS."""
    try:
        return base_flags | os.O_NOFOLLOW
    except AttributeError:
        return base_flags


def _open_private_read_flags() -> int:
    """Build non-blocking, non-following read flags so FIFOs and symlinks fail closed."""
    flags = _open_nofollow_flags(os.O_RDONLY)
    try:
        return flags | os.O_NONBLOCK
    except AttributeError:
        return flags


def read_private_file(
    path: Path,
    *,
    build_context_root: Path | None = None,
    label: str = "private file",
) -> str:
    """Open and read a regular, non-symlink, strictly ``0600`` or ``0400`` file via fd."""
    _check_not_in_build_context(path, build_context_root=build_context_root, label=label)
    if path.is_symlink():
        raise GcipCliError(f"Refusing symlink for {label}: '{path}'")

    flags = _open_private_read_flags()
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise GcipCliError(f"{label} not found: '{path}'") from None
    except OSError as exc:
        raise GcipCliError(f"Refusing to open {label} '{path}': {exc.strerror or exc}") from None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GcipCliError(f"Refusing non-regular file for {label}: '{path}'")
        if st.st_uid != os.getuid():
            raise GcipCliError(f"Refusing {label} not owned by current user: '{path}'")
        mode = stat.S_IMODE(st.st_mode)
        if mode not in (0o600, 0o400):
            raise GcipCliError(
                f"Refusing insecure or executable permissions ({oct(mode)}) on {label} '{path}'; "
                "run 'chmod 600' (or 'chmod 400') first"
            )
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            return fh.read()
    finally:
        if fd >= 0:
            os.close(fd)


def write_private_text(
    path: Path,
    content: str,
    *,
    build_context_root: Path | None = None,
    label: str = "private file",
) -> None:
    """Atomically write UTF-8 text to a non-symlink file with ``0600`` permissions."""
    _check_not_in_build_context(path, build_context_root=build_context_root, label=label)
    if path.is_symlink():
        raise GcipCliError(f"Refusing to write {label} to symlink: '{path}'")
    if path.exists():
        st_existing = os.lstat(path)
        if not stat.S_ISREG(st_existing.st_mode):
            raise GcipCliError(f"Refusing to overwrite non-regular {label}: '{path}'")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    serialized = content.encode("utf-8")
    flags = _open_nofollow_flags(os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    fd = os.open(tmp_path, flags, 0o600)
    try:
        try:
            view = memoryview(serialized)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_private_json(
    path: Path,
    payload: Mapping[str, Any],
    *,
    build_context_root: Path | None = None,
    label: str = "private JSON file",
) -> None:
    """Atomically write JSON to ``path`` with strict ``0600`` permissions."""
    write_private_text(
        path,
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        build_context_root=build_context_root,
        label=label,
    )


def validate_distinct_private_paths(
    first: Path,
    second: Path,
    *,
    build_context_root: Path | None = None,
) -> tuple[Path, Path]:
    """Verify two private state paths are distinct, non-symlink, and outside the build context."""
    for p, label in ((first, "--backup-file"), (second, "--manifest-file")):
        _check_not_in_build_context(p, build_context_root=build_context_root, label=label)
        if p.is_symlink():
            raise GcipCliError(f"Refusing symlink for {label}: '{p}'")
    resolved_first = first.parent.resolve() / first.name
    resolved_second = second.parent.resolve() / second.name
    if resolved_first == resolved_second:
        raise GcipCliError("--backup-file and --manifest-file must be distinct paths")
    return first, second


def parse_email_lines(
    raw_text: str,
    *,
    allow_multiple: bool,
    label: str = "email input",
) -> list[str]:
    """Parse newline-delimited emails (skipping blanks/comments) with strict dot-atom checks."""
    emails: list[str] = []
    seen: set[str] = set()
    for raw in raw_text.splitlines():
        cleaned = raw.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        normalized = cleaned.lower()
        if not is_valid_email(normalized):
            raise GcipCliError(f"Invalid email entry encountered in {label}")
        if normalized not in seen:
            seen.add(normalized)
            emails.append(normalized)
    if not emails:
        raise GcipCliError(f"No valid email addresses found in {label}")
    if not allow_multiple and len(emails) > 1:
        raise GcipCliError(f"{label} accepts a single email address")
    return emails


def read_emails(
    *,
    email_file: str | None,
    email_stdin: bool,
    allow_multiple: bool,
    stdin_stream: TextIO | None = None,
    build_context_root: Path | None = None,
    label: str = "email input",
) -> list[str]:
    """Read and validate one or more email addresses from an owner-only file, stdin, or TTY."""
    if email_file is not None and email_stdin:
        raise GcipCliError("Specify at most one of --email-file or --email-stdin")

    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if email_stdin or email_file == "-":
        raw_text = stream.read()
    elif email_file is not None:
        if not email_file.strip():
            raise GcipCliError(f"{label} path must not be blank")
        raw_text = read_private_file(
            Path(email_file),
            build_context_root=build_context_root,
            label=label,
        )
    else:
        if not stream.isatty():
            raise GcipCliError(
                "Email input is required via --email-file <path|-> or --email-stdin in non-interactive mode"
            )
        print("Enter reviewer email address: ", end="", file=sys.stderr, flush=True)
        raw_text = stream.readline()

    return parse_email_lines(raw_text, allow_multiple=allow_multiple, label=label)


def _normalize_validated_list(
    entries: Sequence[str],
    *,
    validator: Callable[[str], bool],
    error_message: str,
) -> list[str]:
    """Trim, lowercase, validate, and deduplicate a list of policy entries."""
    normalized: list[str] = []
    for raw in entries:
        cleaned = raw.strip().lower()
        if not validator(cleaned):
            raise GcipCliError(error_message)
        if cleaned not in normalized:
            normalized.append(cleaned)
    return normalized


def validate_gcip_policy(
    *,
    project_id: str,
    tenant_id: str | None,
    login_page_uri: str,
    allowed_emails: Sequence[str] = (),
    denied_emails: Sequence[str] = (),
    allowed_domains: Sequence[str] = (),
    allowed_providers: Sequence[str] | str | None = None,
    require_tenant_id: bool = True,
) -> dict[str, Any]:
    """Validate and normalize an in-memory or file-loaded GCIP Cloud Run deploy policy."""
    validated_project = validate_project_id(project_id)
    validated_tenant = ""
    if tenant_id:
        validated_tenant = validate_tenant_id(tenant_id)
    elif require_tenant_id:
        raise GcipCliError("Invalid Identity Platform tenant ID: ''")
    validated_uri = validate_login_page_uri(login_page_uri)

    norm_allowed = _normalize_validated_list(
        allowed_emails,
        validator=is_valid_email,
        error_message="Invalid email entry in GCIP allowed_emails",
    )
    norm_denied = _normalize_validated_list(
        denied_emails,
        validator=is_valid_email,
        error_message="Invalid email entry in GCIP denied_emails",
    )
    norm_domains = _normalize_validated_list(
        allowed_domains,
        validator=is_valid_domain,
        error_message="Invalid domain entry in GCIP allowed_domains",
    )

    if not norm_allowed and not norm_domains:
        raise GcipCliError(
            "--iap-auth-mode=gcip requires at least one entry via "
            "--iap-allowed-emails-file or --iap-allowed-domains"
        )

    if allowed_providers is None or isinstance(allowed_providers, str):
        norm_providers = parse_provider_csv(allowed_providers)
    else:
        norm_providers = parse_provider_csv(",".join(allowed_providers))

    return {
        "gcip_project_id": validated_project,
        "gcip_tenant_id": validated_tenant,
        "gcip_login_page_uri": validated_uri,
        "allowed_emails": norm_allowed,
        "allowed_domains": norm_domains,
        "denied_emails": norm_denied,
        "allowed_providers": norm_providers,
    }


def prepare_gcip_policy(
    *,
    project_id: str,
    tenant_id: str,
    login_page_uri: str,
    allowed_emails_file: str | None,
    denied_emails_file: str | None,
    allowed_domains_raw: str | None,
    allowed_providers_raw: str | None,
    build_context_root: Path | None = None,
    stdin_stream: TextIO | None = None,
) -> dict[str, Any]:
    """Validate all GCIP Cloud Run deploy policy inputs using one shared validator."""
    # Validate project, tenant, and URI up front before reading private files.
    validate_project_id(project_id)
    validate_tenant_id(tenant_id)
    validate_login_page_uri(login_page_uri)

    if allowed_emails_file == "-" and denied_emails_file == "-":
        raise GcipCliError(
            "--iap-allowed-emails-file and --iap-denied-emails-file cannot both read from stdin ('-')"
        )

    allowed_emails: list[str] = []
    if allowed_emails_file is not None:
        allowed_emails = read_emails(
            email_file=allowed_emails_file,
            email_stdin=False,
            allow_multiple=True,
            stdin_stream=stdin_stream,
            build_context_root=build_context_root,
            label="--iap-allowed-emails-file",
        )

    denied_emails: list[str] = []
    if denied_emails_file is not None:
        denied_emails = read_emails(
            email_file=denied_emails_file,
            email_stdin=False,
            allow_multiple=True,
            stdin_stream=stdin_stream,
            build_context_root=build_context_root,
            label="--iap-denied-emails-file",
        )

    allowed_domains: list[str] = []
    if allowed_domains_raw is not None:
        allowed_domains = parse_domain_csv(allowed_domains_raw, "--iap-allowed-domains")

    return validate_gcip_policy(
        project_id=project_id,
        tenant_id=tenant_id,
        login_page_uri=login_page_uri,
        allowed_emails=allowed_emails,
        denied_emails=denied_emails,
        allowed_domains=allowed_domains,
        allowed_providers=allowed_providers_raw,
        require_tenant_id=True,
    )


def render_cloud_run_env_yaml(
    *,
    output_path: Path,
    base_env: Mapping[str, str],
    gcip_policy: Mapping[str, Any] | None = None,
    build_context_root: Path | None = None,
) -> None:
    """Safely serialize Cloud Run env vars (including apostrophe emails) to ``0600`` YAML."""
    env_map: dict[str, str] = {str(k): str(v) for k, v in base_env.items()}
    if gcip_policy is not None:
        env_map["PROXY_IAP_GCIP_PROJECT_ID"] = str(gcip_policy["gcip_project_id"])
        env_map["PROXY_IAP_GCIP_TENANT_ID"] = str(gcip_policy["gcip_tenant_id"])
        env_map["PROXY_IAP_ALLOWED_PROVIDERS"] = ",".join(gcip_policy["allowed_providers"])
        if gcip_policy.get("allowed_emails"):
            env_map["PROXY_IAP_ALLOWED_EMAILS"] = ",".join(gcip_policy["allowed_emails"])
        if gcip_policy.get("allowed_domains"):
            env_map["PROXY_IAP_ALLOWED_DOMAINS"] = ",".join(gcip_policy["allowed_domains"])
        if gcip_policy.get("denied_emails"):
            env_map["PROXY_IAP_DENIED_EMAILS"] = ",".join(gcip_policy["denied_emails"])

    rendered = yaml.safe_dump(env_map, sort_keys=False, allow_unicode=False)
    write_private_text(
        output_path,
        rendered,
        build_context_root=build_context_root,
        label="Cloud Run env YAML",
    )
