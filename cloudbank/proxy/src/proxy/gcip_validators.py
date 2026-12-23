"""Single-source Identity Platform (GCIP) email, domain, project, and tenant validators.

Pure standard-library module imported by both `cloudbank/proxy/src/proxy/iap.py`
and `cloudbank/scripts/gcip_common.py` so runtime JWT checks and deployment CLIs
share identical validation rules.
"""
from __future__ import annotations

import re

ALLOWED_GCIP_PROVIDERS: frozenset[str] = frozenset({"password", "google.com"})

GCP_PROJECT_ID_RE = re.compile(
    r"\A(?:[a-z0-9.-]+:)?[a-z][a-z0-9-]{4,28}[a-z0-9]\Z"
)
GCIP_TENANT_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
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
