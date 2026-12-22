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
``manage_gcip_users.py`` and ``deploy_cloud_run.sh`` (matching
``cloudbank/proxy/src/proxy/iap.py``). Enforces owner-only (``0600``/``0400``),
regular, non-symlink file descriptors for private inputs and blocks private
files located inside the Cloud Run build context directory.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import parse_qs, quote, urlparse

import yaml

ALLOWED_GCIP_PROVIDERS: frozenset[str] = frozenset({"password", "google.com"})
DEFAULT_GCIP_PROVIDERS: tuple[str, ...] = ("password", "google.com")

_GCP_PROJECT_ID_RE = re.compile(
    r"\A(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]\Z"
)
_NUMERIC_ID_RE = re.compile(r"\A[0-9]+\Z")
_REGION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_SERVICE_NAME_RE = re.compile(r"\A[a-z](?:[a-z0-9-]{0,47}[a-z0-9])?\Z")
_TENANT_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_SECRET_NAME_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")
_OAUTH_CLIENT_ID_RE = re.compile(r"\A[A-Za-z0-9._-]+\Z")
_UID_RE = re.compile(r"\A[A-Za-z0-9._:-]{1,128}\Z")
_LOCAL_PART_RE = re.compile(
    r"\A[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*\Z"
)
_DOMAIN_RE = re.compile(
    r"\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\Z"
)

_EMAIL_IN_TEXT_RE = re.compile(r"(?i)[A-Za-z0-9._%'+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_OOB_CODE_RE = re.compile(r"(?i)(oobCode=)[^\s&\"'\\\]\)]+")
_OOB_LINK_RE = re.compile(r'(?i)("?oobLink"?\s*[:=]\s*"?)[^\s"\']+')
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")

MAX_EMAIL_LENGTH = 254
MAX_EMAIL_LOCAL_LENGTH = 64
MAX_DOMAIN_LENGTH = 253


class GcipCliError(RuntimeError):
    """Raised on operator validation, safety, or API errors with redacted text."""


def is_valid_domain(value: str) -> bool:
    """Validate a bounded bare DNS domain name with no wildcards or leading/trailing dots."""
    if not value or len(value) > MAX_DOMAIN_LENGTH or "*" in value or "@" in value:
        return False
    return bool(_DOMAIN_RE.fullmatch(value))


def is_valid_email(value: str) -> bool:
    """Validate a bounded dot-atom email address matching ``proxy/iap.py``."""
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
    lower_key = api_key.lower()
    if (
        len(api_key) < 10
        or "<" in api_key
        or ">" in api_key
        or "placeholder" in lower_key
        or lower_key.startswith("ci-")
        or lower_key.endswith("-ci")
    ):
        raise GcipCliError("Invalid login page URI: apiKey appears to be a placeholder")
    return candidate


def parse_domain_csv(raw: str, label: str = "domains") -> list[str]:
    """Parse a non-empty comma-separated list of bare DNS domains, failing on empty segments."""
    if "\r" in raw or "\n" in raw:
        raise GcipCliError(f"{label} must not contain control characters")
    if not raw.strip():
        raise GcipCliError(f"{label} must not be empty")
    parsed: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip().lower()
        if not candidate or not is_valid_domain(candidate):
            raise GcipCliError(f"Invalid domain entry in {label}")
        if candidate not in seen:
            seen.add(candidate)
            parsed.append(candidate)
    return parsed


def parse_host_csv(raw: str, label: str = "--authorized-domains") -> list[str]:
    """Parse a non-empty comma-separated list of non-loopback hostnames."""
    if "\r" in raw or "\n" in raw:
        raise GcipCliError(f"{label} must not contain control characters")
    if not raw.strip():
        raise GcipCliError(f"{label} must not be empty")
    hosts: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        trimmed = part.strip()
        if not trimmed:
            raise GcipCliError(f"Empty entry in {label}")
        host = validate_bare_host(trimmed)
        if host not in seen:
            seen.add(host)
            hosts.append(host)
    return hosts


def parse_provider_csv(raw: str | None) -> list[str]:
    """Parse allowed GCIP providers; ``None`` defaults to all, explicit empty fails closed."""
    if raw is None:
        return list(DEFAULT_GCIP_PROVIDERS)
    if "\r" in raw or "\n" in raw:
        raise GcipCliError("Allowed providers must not contain control characters")
    if not raw.strip():
        raise GcipCliError("Allowed providers must not be empty")
    parsed: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip().lower()
        if not candidate or candidate not in ALLOWED_GCIP_PROVIDERS:
            raise GcipCliError(
                "Invalid GCIP provider; expected non-empty comma-separated subset of password,google.com"
            )
        if candidate not in seen:
            seen.add(candidate)
            parsed.append(candidate)
    return parsed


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


def _posix_open_flag(name: str) -> int:
    """Resolve a known POSIX ``os`` open flag."""
    if name == "O_NOFOLLOW":
        return os.O_NOFOLLOW
    if name == "O_NONBLOCK":
        return os.O_NONBLOCK
    raise AttributeError(name)


def _open_private_read_flags() -> int:
    """Build non-blocking, non-following read flags so FIFOs and symlinks fail closed."""
    flags = os.O_RDONLY
    for flag_name in ("O_NOFOLLOW", "O_NONBLOCK"):
        try:
            flags |= _posix_open_flag(flag_name)
        except AttributeError:
            pass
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
    validated_project = validate_project_id(project_id)
    validated_tenant = validate_tenant_id(tenant_id)
    validated_uri = validate_login_page_uri(login_page_uri)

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

    if not allowed_emails and not allowed_domains:
        raise GcipCliError(
            "--iap-auth-mode=gcip requires at least one entry via "
            "--iap-allowed-emails-file or --iap-allowed-domains"
        )

    allowed_providers = parse_provider_csv(allowed_providers_raw)

    return {
        "gcip_project_id": validated_project,
        "gcip_tenant_id": validated_tenant,
        "gcip_login_page_uri": validated_uri,
        "allowed_emails": allowed_emails,
        "allowed_domains": allowed_domains,
        "denied_emails": denied_emails,
        "allowed_providers": allowed_providers,
    }


def render_cloud_run_env_yaml(
    *,
    output_path: Path,
    base_env: Mapping[str, str],
    gcip_policy_path: Path | None = None,
    build_context_root: Path | None = None,
) -> None:
    """Safely serialize Cloud Run env vars (including apostrophe emails) to ``0600`` YAML."""
    env_map: dict[str, str] = {str(k): str(v) for k, v in base_env.items()}
    if gcip_policy_path is not None:
        policy = json.loads(
            read_private_file(
                gcip_policy_path,
                build_context_root=build_context_root,
                label="GCIP policy cache",
            )
        )
        env_map["PROXY_IAP_GCIP_PROJECT_ID"] = str(policy["gcip_project_id"])
        env_map["PROXY_IAP_GCIP_TENANT_ID"] = str(policy["gcip_tenant_id"])
        env_map["PROXY_IAP_ALLOWED_PROVIDERS"] = ",".join(policy["allowed_providers"])
        if policy.get("allowed_emails"):
            env_map["PROXY_IAP_ALLOWED_EMAILS"] = ",".join(policy["allowed_emails"])
        if policy.get("allowed_domains"):
            env_map["PROXY_IAP_ALLOWED_DOMAINS"] = ",".join(policy["allowed_domains"])
        if policy.get("denied_emails"):
            env_map["PROXY_IAP_DENIED_EMAILS"] = ",".join(policy["denied_emails"])

    rendered = yaml.safe_dump(env_map, sort_keys=False, allow_unicode=False)
    write_private_text(
        output_path,
        rendered,
        build_context_root=build_context_root,
        label="Cloud Run env YAML",
    )


def _build_helper_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gcip_common.py")
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare-gcip-policy")
    p_prep.add_argument("--output", required=True)
    p_prep.add_argument("--gcip-project-id", required=True)
    p_prep.add_argument("--gcip-tenant-id", required=True)
    p_prep.add_argument("--gcip-login-page-uri", required=True)
    p_prep.add_argument("--allowed-emails-file", default=None)
    p_prep.add_argument("--denied-emails-file", default=None)
    p_prep.add_argument("--allowed-domains", default=None)
    p_prep.add_argument("--allowed-providers", default=None)
    p_prep.add_argument("--build-context-dir", default=None)

    p_render = sub.add_parser("render-env-yaml")
    p_render.add_argument("--output", required=True)
    p_render.add_argument("--project", required=True)
    p_render.add_argument("--location", required=True)
    p_render.add_argument("--app-id", required=True)
    p_render.add_argument("--max-sessions", required=True)
    p_render.add_argument("--max-sessions-per-user", required=True)
    p_render.add_argument("--max-session-seconds", required=True)
    p_render.add_argument("--iap-audience", required=True)
    p_render.add_argument("--iap-auth-mode", required=True)
    p_render.add_argument("--hosts-csv", required=True)
    p_render.add_argument("--origins-csv", required=True)
    p_render.add_argument("--gcip-policy-file", default=None)
    p_render.add_argument("--build-context-dir", default=None)

    return parser


def run_helper_cli(
    argv: Sequence[str] | None = None,
    *,
    stdin_stream: TextIO | None = None,
) -> int:
    """CLI entrypoint used by ``deploy_cloud_run.sh`` for GCIP policy & YAML generation."""
    args = _build_helper_parser().parse_args(argv)
    build_root = Path(args.build_context_dir) if args.build_context_dir else None
    if args.command == "prepare-gcip-policy":
        policy = prepare_gcip_policy(
            project_id=args.gcip_project_id,
            tenant_id=args.gcip_tenant_id,
            login_page_uri=args.gcip_login_page_uri,
            allowed_emails_file=args.allowed_emails_file,
            denied_emails_file=args.denied_emails_file,
            allowed_domains_raw=args.allowed_domains,
            allowed_providers_raw=args.allowed_providers,
            build_context_root=build_root,
            stdin_stream=stdin_stream,
        )
        write_private_json(
            Path(args.output),
            policy,
            build_context_root=build_root,
            label="GCIP policy cache",
        )
        return 0

    base_env = {
        "CLOUDBANK_GCP_PROJECT_ID": args.project,
        "CLOUDBANK_LOCATION": args.location,
        "CLOUDBANK_APP_ID": args.app_id,
        "PROXY_HOST": "0.0.0.0",
        "PROXY_ALLOW_REMOTE": "1",
        "PROXY_STATIC_DIR": "/app/web/dist",
        "PROXY_MAX_SESSIONS": args.max_sessions,
        "PROXY_MAX_SESSIONS_PER_USER": args.max_sessions_per_user,
        "PROXY_MAX_SESSION_SECONDS": args.max_session_seconds,
        "PROXY_IAP_AUDIENCE": args.iap_audience,
        "PROXY_IAP_AUTH_MODE": args.iap_auth_mode,
        "PROXY_ALLOWED_HOSTS": args.hosts_csv,
        "PROXY_ALLOWED_ORIGINS": args.origins_csv,
    }
    policy_path = Path(args.gcip_policy_file) if args.gcip_policy_file else None
    render_cloud_run_env_yaml(
        output_path=Path(args.output),
        base_env=base_env,
        gcip_policy_path=policy_path,
        build_context_root=build_root,
    )
    return 0


def main() -> None:
    """Run ``gcip_common.py`` helper subcommands with redacted stderr diagnostics."""
    try:
        raise SystemExit(run_helper_cli())
    except GcipCliError as exc:
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
