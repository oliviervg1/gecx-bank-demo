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

"""Deploy the single-origin Cloudbank web + proxy container to Cloud Run behind Direct IAP.

Supports two strictly mutually isolated Direct IAP authentication modes:

- ``iam`` (default): Google Cloud IAM (``roles/iap.httpsResourceAccessor``).
- ``gcip``: Identity Platform External Identities (``gcipSettings``).

Exports a shared plan / preflight / execute boundary (``CloudRunDeployPlan``,
``build_cloud_run_deploy_plan``, ``run_cloud_run_preflight``, and
``execute_cloud_run_deploy``) used both by standalone CLI invocations and
directly in-process by ``deploy_gcip_iap.py``. Requires ``gcloud`` only
(zero ``jq`` dependency).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TextIO

SCRIPT_DIR = Path(__file__).resolve().parent
CLOUDBANK_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gcip_common import (  # noqa: E402
    GcipCliError,
    is_valid_domain,
    is_valid_email,
    parse_provider_csv,
    prepare_gcip_policy,
    redact_sensitive,
    reject_forbidden_argv_flags,
    render_cloud_run_env_yaml,
    require_confirmation,
    resolve_project_number_gcloud,
    run_subprocess,
    validate_bare_host,
    validate_distinct_secret_names,
    validate_login_page_uri,
    validate_oauth_client_id,
    validate_project_id,
    validate_region,
    validate_service_account,
    validate_service_name,
    validate_tenant_id,
    write_private_json,
)
from gcip_rest import GcpRestClient  # noqa: E402
from gecx_workspace import find_config, load_workspace  # noqa: E402

_LOCATION_RE = re.compile(r"\A[a-z0-9-]+\Z")
_APP_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_AR_REPO_RE = re.compile(r"\A[a-z][a-z0-9-]{0,61}[a-z0-9]\Z")
_IMAGE_TAG_RE = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")
_CXAS_ROLE_RE = re.compile(
    r"\A(?:roles/[A-Za-z0-9._-]+|projects/[A-Za-z0-9._:-]+/roles/[A-Za-z0-9._-]+|"
    r"organizations/[0-9]+/roles/[A-Za-z0-9._-]+)\Z"
)
_IAM_MEMBER_RE = re.compile(
    r"\A(?:user|group|domain|serviceAccount|principal|principalSet):[A-Za-z0-9._@/:+-]+\Z"
)
_SINGLE_RESTORE_PRINCIPAL_RE = re.compile(
    r"\A(?:user|group|serviceAccount):[A-Za-z0-9._@+-]+\Z"
)
_PUBLIC_PRINCIPALS = frozenset({"allusers", "allauthenticatedusers"})

_FORBIDDEN_CLI_FLAGS = frozenset(
    {
        "--iap-allowed-emails",
        "--iap-denied-emails",
        "--auth-token",
        "--allow-unauthenticated",
        "--email",
        "--emails",
        "--password",
        "--client-secret",
    }
)


@dataclass(frozen=True)
class CloudRunDeployPlan:
    """Immutable, fully validated parameters for a Cloud Run Direct IAP deploy."""

    cloudbank_dir: Path
    tmp_dir: Path
    project: str
    location: str
    app_id: str
    region: str
    service: str
    ar_repo: str
    image_tag: str
    service_account: str
    cxas_role: str
    iap_auth_mode: Literal["iam", "gcip"]
    iap_principals: tuple[str, ...] = field(repr=False)
    oauth_client_id: str
    oauth_secret_name: str
    gcip_policy: Mapping[str, Any] | None = field(repr=False)
    extra_hosts: tuple[str, ...]
    maps_static_api_key_secret: str
    maps_static_signing_secret: str
    max_instances: int
    concurrency: int
    max_sessions: int
    max_sessions_per_user: int
    max_session_seconds: int
    route_all_traffic: bool
    clear_revision_tags: bool
    assume_yes: bool

    def with_gcip_tenant(self, tenant_id: str) -> CloudRunDeployPlan:
        """Return a copy of this plan with a validated ``gcip_tenant_id`` filled in."""
        if self.iap_auth_mode != "gcip" or self.gcip_policy is None:
            raise GcipCliError("with_gcip_tenant is only valid for GCIP deployment plans")
        validated = validate_tenant_id(tenant_id)
        return replace(self, gcip_policy={**self.gcip_policy, "gcip_tenant_id": validated})


@dataclass(frozen=True)
class CloudRunPreflight:
    """Read-only pre-deploy discoveries for a target Cloud Run service."""

    project_number: str
    iap_audience: str
    deterministic_host: str
    service_exists: bool
    preexisting_hosts: tuple[str, ...]
    preexisting_iap_iam_policy: dict[str, Any] | None = field(repr=False)


def _positive_int(raw: str, flag: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", raw.strip()):
        raise GcipCliError(f"{flag} must be a positive integer (got '{raw}')")
    return int(raw.strip())


def _is_placeholder(val: str) -> bool:
    return not val or val == "null" or (val.startswith("<") and val.endswith(">"))


def _assert_dir_outside_build_context(target_dir: Path, build_root: Path) -> None:
    resolved_dir = target_dir.resolve()
    resolved_root = build_root.resolve()
    if resolved_dir == resolved_root or resolved_dir.is_relative_to(resolved_root):
        raise GcipCliError(
            f"Refusing temporary directory '{resolved_dir}' inside Cloud Run build context "
            f"'{resolved_root}'; set TMPDIR outside cloudbank/"
        )


def _make_private_temp_path(build_root: Path, *, tmp_dir: Path, suffix: str) -> Path:
    _assert_dir_outside_build_context(tmp_dir, build_root)
    fd, raw_path = tempfile.mkstemp(prefix="cloudbank-deploy-", suffix=suffix, dir=str(tmp_dir))
    os.close(fd)
    path = Path(raw_path)
    os.chmod(path, 0o600)
    _assert_dir_outside_build_context(path.parent, build_root)
    return path


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _parse_json_object(raw: str, label: str) -> dict[str, Any]:
    if not raw.strip():
        raise GcipCliError(f"{label} returned empty or malformed JSON")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise GcipCliError(f"{label} returned empty or malformed JSON") from None
    if not isinstance(parsed, dict):
        raise GcipCliError(f"{label} returned empty or malformed JSON")
    return parsed


def _check_not_public_principal(raw_entry: str) -> None:
    lowered = raw_entry.lower()
    if (
        lowered in _PUBLIC_PRINCIPALS
        or lowered.endswith(":allusers")
        or lowered.endswith(":allauthenticatedusers")
        or "*" in lowered
        or ("<" in lowered and ">" in lowered)
    ):
        raise GcipCliError(
            f"Public or placeholder IAP principal '{raw_entry}' is forbidden "
            "(allUsers and allAuthenticatedUsers are refused)"
        )


def validate_single_unconditional_iam_principal(
    raw_entry: str,
    *,
    label: str = "--restore-iam-member",
) -> str:
    """Validate one non-public principal (``user:``, ``group:``, or ``serviceAccount:``)."""
    trimmed = raw_entry.strip()
    if not trimmed or "," in trimmed:
        raise GcipCliError(
            f"{label} must specify a single principal (user:, group:, or serviceAccount:)"
        )
    _check_not_public_principal(trimmed)
    if not _SINGLE_RESTORE_PRINCIPAL_RE.fullmatch(trimmed):
        raise GcipCliError(
            f"Invalid {label} '{trimmed}' "
            "(expected a single user:, group:, or serviceAccount: principal)"
        )
    return trimmed


def _parse_iam_principals(members_raw: str, domains_raw: str) -> tuple[str, ...]:
    principals: list[str] = []
    seen: set[str] = set()

    def add_unique(principal: str) -> None:
        if principal not in seen:
            seen.add(principal)
            principals.append(principal)

    if members_raw:
        for entry in members_raw.split(","):
            trimmed = entry.strip()
            if not trimmed:
                raise GcipCliError("Empty entry in --iap-members / IAP_MEMBERS")
            _check_not_public_principal(trimmed)
            if not _IAM_MEMBER_RE.fullmatch(trimmed):
                raise GcipCliError(
                    f"Invalid IAP member '{trimmed}' "
                    "(expected user:, group:, domain:, or serviceAccount: prefix)"
                )
            add_unique(trimmed)

    if domains_raw:
        for dom in domains_raw.split(","):
            trimmed = dom.strip()
            if trimmed.startswith("domain:"):
                trimmed = trimmed[len("domain:") :]
            if not trimmed:
                raise GcipCliError("Empty entry in --iap-domains / IAP_DOMAINS")
            _check_not_public_principal(trimmed)
            lowered = trimmed.lower()
            if not is_valid_domain(lowered):
                raise GcipCliError(f"Invalid IAP domain '{trimmed}'")
            add_unique(f"domain:{lowered}")

    if not principals:
        raise GcipCliError(
            "At least one IAP principal is required via --iap-members / IAP_MEMBERS "
            "or --iap-domains / IAP_DOMAINS"
        )
    return tuple(principals)


def _parse_extra_hosts(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    hosts: list[str] = []
    for entry in raw.split(","):
        trimmed = entry.strip()
        if trimmed.startswith("http://"):
            raise GcipCliError(f"Non-HTTPS origin '{trimmed}' is forbidden in --extra-hosts")
        stripped = trimmed.removeprefix("https://").rstrip("/")
        hosts.append(validate_bare_host(stripped))
    return tuple(hosts)


def _extract_service_hosts(svc: Mapping[str, Any]) -> list[str]:
    urls: list[str] = []
    status = svc.get("status")
    if isinstance(status, Mapping) and isinstance(status.get("url"), str) and status["url"]:
        urls.append(status["url"])
    metadata = svc.get("metadata")
    annotations = metadata.get("annotations") if isinstance(metadata, Mapping) else None
    raw_urls_json = (
        annotations.get("run.googleapis.com/urls") if isinstance(annotations, Mapping) else None
    )
    if isinstance(raw_urls_json, str) and raw_urls_json.strip():
        try:
            parsed_urls = json.loads(raw_urls_json)
        except ValueError:
            parsed_urls = []
        if isinstance(parsed_urls, list):
            urls.extend(u for u in parsed_urls if isinstance(u, str) and u)

    hosts: list[str] = []
    for raw_url in urls:
        if not raw_url.startswith("https://"):
            raise GcipCliError(f"Refusing non-HTTPS Cloud Run URL '{raw_url}'")
        bare = raw_url.removeprefix("https://").split("/", 1)[0]
        hosts.append(validate_bare_host(bare))
    return hosts


def _build_hosts_and_origins(candidates: Sequence[str]) -> tuple[str, str]:
    merged = list(dict.fromkeys(h for h in candidates if h))
    return ",".join(merged), ",".join(f"https://{h}" for h in merged)


def _service_ready_status(svc: Mapping[str, Any]) -> str:
    status = svc.get("status")
    conditions = status.get("conditions") if isinstance(status, Mapping) else None
    if isinstance(conditions, list):
        for cond in conditions:
            if isinstance(cond, Mapping) and cond.get("type") == "Ready":
                return str(cond.get("status") or "")
    return ""


def _service_container_image(svc: Mapping[str, Any]) -> str:
    spec = svc.get("spec")
    template = spec.get("template") if isinstance(spec, Mapping) else None
    t_spec = template.get("spec") if isinstance(template, Mapping) else None
    containers = t_spec.get("containers") if isinstance(t_spec, Mapping) else None
    if isinstance(containers, list) and containers and isinstance(containers[0], Mapping):
        return str(containers[0].get("image") or "")
    return ""


def _gcloud_json(args: Sequence[str], *, label: str, env: Mapping[str, str]) -> dict[str, Any]:
    proc = run_subprocess(["gcloud", *args], base_env=env, capture=True)
    return _parse_json_object(proc.stdout, label)


def _verify_no_public_run_invoker(
    *, service: str, project: str, region: str, env: Mapping[str, str]
) -> None:
    policy = _gcloud_json(
        [
            "run",
            "services",
            "get-iam-policy",
            service,
            f"--project={project}",
            f"--region={region}",
            "--format=json",
            "--quiet",
        ],
        label="Cloud Run service IAM policy lookup",
        env=env,
    )
    public: list[str] = []
    for binding in policy.get("bindings") or []:
        if isinstance(binding, Mapping) and binding.get("role") == "roles/run.invoker":
            for member in binding.get("members") or []:
                if str(member).lower() in _PUBLIC_PRINCIPALS:
                    public.append(str(member))
    if public:
        raise GcipCliError(
            f"Cloud Run service '{service}' grants roles/run.invoker to public principals "
            f"({', '.join(public)}); remove allUsers / allAuthenticatedUsers before IAP deployment"
        )


def _find_traffic_issues(svc: Mapping[str, Any], expected_rev: str) -> tuple[list[str], list[str]]:
    status_traffic = (
        svc.get("status", {}).get("traffic") if isinstance(svc.get("status"), Mapping) else None
    ) or []
    spec_traffic = (
        svc.get("spec", {}).get("traffic") if isinstance(svc.get("spec"), Mapping) else None
    ) or []

    stale_splits: list[str] = []
    untagged_expected_100 = 0
    for item in status_traffic:
        if not isinstance(item, Mapping):
            continue
        rev = str(item.get("revisionName") or "")
        pct = int(item.get("percent") or 0)
        tag = str(item.get("tag") or "")
        if rev == expected_rev and pct == 100 and not tag:
            untagged_expected_100 += 1
        elif (rev != expected_rev and pct > 0) or (rev == expected_rev and pct != 100 and not tag):
            stale_splits.append(f"status:{rev or 'unknown'}={pct}%")
    if untagged_expected_100 != 1:
        stale_splits.append("status:unreconciled-traffic")

    untagged_spec = 0
    for item in spec_traffic:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("tag") or ""):
            continue
        untagged_spec += 1
        pct = int(item.get("percent") or 0)
        rev = str(item.get("revisionName") or "")
        latest = bool(item.get("latestRevision", False))
        if pct != 100 or (not latest and rev != expected_rev):
            stale_splits.append(f"spec:{rev or 'latest'}={pct}%")
    if untagged_spec != 1:
        stale_splits.append("spec:multiple-or-missing-traffic")

    stale_tags: list[str] = []
    for item in (*status_traffic, *spec_traffic):
        if isinstance(item, Mapping) and str(item.get("tag") or ""):
            stale_tags.append(f"{item['tag']}->{item.get('revisionName') or 'latest'}")

    return sorted(set(stale_splits)), sorted(set(stale_tags))


def check_existing_service_traffic_safety(
    svc: Mapping[str, Any],
    *,
    service: str,
    route_all_traffic: bool,
    clear_revision_tags: bool,
) -> None:
    """Fail closed before cloud mutations if an existing service has pinned splits or tags without consent."""
    status = _as_mapping(svc.get("status"))
    spec = _as_mapping(svc.get("spec"))
    status_traffic = status.get("traffic") or []
    spec_traffic = spec.get("traffic") or []

    tags: list[str] = []
    for item in (*status_traffic, *spec_traffic):
        if isinstance(item, Mapping) and str(item.get("tag") or ""):
            tags.append(f"{item['tag']}->{item.get('revisionName') or 'latest'}")
    if tags and not clear_revision_tags:
        raise GcipCliError(
            f"Cloud Run service '{service}' has existing revision traffic tags ({', '.join(sorted(set(tags)))}); "
            "re-run with --clear-revision-tags to explicitly clear them"
        )

    untagged_spec = [
        t for t in spec_traffic if isinstance(t, Mapping) and not str(t.get("tag") or "")
    ]
    pins: list[str] = []
    if len(untagged_spec) != 1:
        pins.append("spec:multiple-or-missing-traffic")
    else:
        sole = untagged_spec[0]
        if int(sole.get("percent") or 0) != 100 or not bool(sole.get("latestRevision", False)):
            pins.append(f"spec:{sole.get('revisionName') or 'pinned'}={sole.get('percent') or 0}%")

    latest_ready = str(status.get("latestReadyRevisionName") or "")
    untagged_status = [
        t for t in status_traffic if isinstance(t, Mapping) and not str(t.get("tag") or "")
    ]
    if len(untagged_status) != 1 or (
        latest_ready
        and (
            str(untagged_status[0].get("revisionName") or "") != latest_ready
            or int(untagged_status[0].get("percent") or 0) != 100
        )
    ):
        pins.append("status:pinned-or-split-traffic")

    if pins and not route_all_traffic:
        raise GcipCliError(
            f"Cloud Run service '{service}' has pinned or split traffic ({', '.join(sorted(set(pins)))}); "
            "re-run with --route-all-traffic to explicitly authorize shifting 100% traffic to the new revision"
        )


def _verify_and_reconcile_traffic(
    *,
    service: str,
    project: str,
    region: str,
    expected_rev: str,
    expected_gen: int,
    expected_img: str,
    route_all_traffic: bool,
    clear_revision_tags: bool,
    env: Mapping[str, str],
    stdout_to_stderr: bool = False,
) -> dict[str, Any]:
    describe_args = [
        "run",
        "services",
        "describe",
        service,
        f"--project={project}",
        f"--region={region}",
        "--format=json",
        "--quiet",
    ]
    svc = _gcloud_json(describe_args, label="Cloud Run service describe", env=env)
    status = _as_mapping(svc.get("status"))
    meta = _as_mapping(svc.get("metadata"))

    pre_ok = (
        status.get("latestCreatedRevisionName") == expected_rev
        and status.get("latestReadyRevisionName") == expected_rev
        and int(meta.get("generation") or 0) == expected_gen
        and int(status.get("observedGeneration") or 0) == expected_gen
        and _service_container_image(svc) == expected_img
        and _service_ready_status(svc) == "True"
    )
    if not pre_ok:
        raise GcipCliError(
            f"Cloud Run service '{service}' is not reconciled to expected revision "
            f"'{expected_rev}' (generation '{expected_gen}', Ready=True); aborting before IAP mutation"
        )

    stale_splits, stale_tags = _find_traffic_issues(svc, expected_rev)
    if stale_splits and not route_all_traffic:
        raise GcipCliError(
            f"Cloud Run service '{service}' has stale traffic splits/pins ({', '.join(stale_splits)}) "
            f"not routing 100% to '{expected_rev}'; re-run with --route-all-traffic to reconcile before IAP mutation"
        )
    if stale_tags and not clear_revision_tags:
        raise GcipCliError(
            f"Cloud Run service '{service}' has revision traffic tags ({', '.join(stale_tags)}); "
            "re-run with --clear-revision-tags to clear stale tagged routes before IAP mutation"
        )

    if stale_splits or stale_tags:
        traffic_cmd = [
            "gcloud",
            "run",
            "services",
            "update-traffic",
            service,
            f"--project={project}",
            f"--region={region}",
            f"--to-revisions={expected_rev}=100",
        ]
        if stale_tags:
            traffic_cmd.append("--clear-tags")
        traffic_cmd.append("--quiet")
        run_subprocess(traffic_cmd, base_env=env, stdout_to_stderr=stdout_to_stderr)

    final_svc = _gcloud_json(describe_args, label="final Cloud Run service describe", env=env)
    f_status = _as_mapping(final_svc.get("status"))
    f_meta = _as_mapping(final_svc.get("metadata"))
    f_spec = _as_mapping(final_svc.get("spec"))
    f_st_traffic = f_status.get("traffic") or []
    f_sp_traffic = f_spec.get("traffic") or []
    f_gen = int(f_meta.get("generation") or 0)
    has_any_tag = any(
        isinstance(t, Mapping) and str(t.get("tag") or "") for t in (*f_st_traffic, *f_sp_traffic)
    )
    verified_ok = (
        f_status.get("latestCreatedRevisionName") == expected_rev
        and f_status.get("latestReadyRevisionName") == expected_rev
        and f_gen >= expected_gen
        and int(f_status.get("observedGeneration") or -1) == f_gen
        and _service_container_image(final_svc) == expected_img
        and _service_ready_status(final_svc) == "True"
        and len(f_st_traffic) == 1
        and f_st_traffic[0].get("revisionName") == expected_rev
        and int(f_st_traffic[0].get("percent") or 0) == 100
        and len(f_sp_traffic) == 1
        and int(f_sp_traffic[0].get("percent") or 0) == 100
        and (
            bool(f_sp_traffic[0].get("latestRevision", False))
            or f_sp_traffic[0].get("revisionName") == expected_rev
        )
        and not has_any_tag
    )
    if not verified_ok:
        raise GcipCliError(
            f"Post-reconciliation Cloud Run traffic and readiness assertion failed for '{service}' "
            f"(expected sole 100% untagged Ready route to '{expected_rev}')"
        )
    return final_svc


def _build_in_memory_gcip_policy(
    *,
    project_id: str,
    tenant_id: str | None,
    login_page_uri: str,
    allowed_emails: Sequence[str],
    denied_emails: Sequence[str],
    allowed_domains: Sequence[str],
    allowed_providers: Sequence[str],
    require_gcip_tenant: bool,
) -> dict[str, Any]:
    """Validate an in-memory GCIP policy supplied directly by Python callers (zero temp files)."""
    validated_project = validate_project_id(project_id)
    validated_tenant = ""
    if tenant_id:
        validated_tenant = validate_tenant_id(tenant_id)
    elif require_gcip_tenant:
        raise GcipCliError("Invalid Identity Platform tenant ID: ''")
    validated_uri = validate_login_page_uri(login_page_uri)

    norm_allowed: list[str] = []
    for addr in allowed_emails:
        cleaned = addr.strip().lower()
        if not is_valid_email(cleaned):
            raise GcipCliError("Invalid email entry in GCIP allowed_emails")
        if cleaned not in norm_allowed:
            norm_allowed.append(cleaned)

    norm_denied: list[str] = []
    for addr in denied_emails:
        cleaned = addr.strip().lower()
        if not is_valid_email(cleaned):
            raise GcipCliError("Invalid email entry in GCIP denied_emails")
        if cleaned not in norm_denied:
            norm_denied.append(cleaned)

    norm_domains: list[str] = []
    for dom in allowed_domains:
        cleaned = dom.strip().lower()
        if not is_valid_domain(cleaned):
            raise GcipCliError("Invalid domain entry in GCIP allowed_domains")
        if cleaned not in norm_domains:
            norm_domains.append(cleaned)

    if not norm_allowed and not norm_domains:
        raise GcipCliError(
            "--iap-auth-mode=gcip requires at least one entry via allowed emails or allowed domains"
        )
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


def _resolve_optional(cli_val: str | None, env: Mapping[str, str], env_key: str) -> tuple[str | None, bool]:
    """Return ``(value, was_explicitly_set)`` preserving explicit empty exports."""
    if cli_val is not None:
        return cli_val, True
    if env_key in env:
        return env[env_key], True
    return None, False


def build_cloud_run_deploy_plan(
    *,
    cloudbank_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    config_path: str | None = None,
    project: str | None = None,
    location: str | None = None,
    app_id: str | None = None,
    region: str | None = None,
    service: str | None = None,
    ar_repo: str | None = None,
    image_tag: str | None = None,
    service_account: str | None = None,
    cxas_role: str | None = None,
    iap_auth_mode: str | None = None,
    iap_members: str | None = None,
    iap_domains: str | None = None,
    iap_oauth_client_id: str | None = None,
    iap_oauth_secret_name: str | None = None,
    gcip_project_id: str | None = None,
    gcip_tenant_id: str | None = None,
    gcip_login_page_uri: str | None = None,
    iap_allowed_emails_file: str | None = None,
    iap_denied_emails_file: str | None = None,
    iap_allowed_domains: str | None = None,
    iap_allowed_providers: str | None = None,
    in_memory_gcip_policy: Mapping[str, Sequence[str]] | None = None,
    require_gcip_tenant: bool = True,
    extra_hosts: str | None = None,
    maps_static_api_key_secret: str | None = None,
    maps_static_signing_secret: str | None = None,
    max_instances: str | None = None,
    concurrency: str | None = None,
    max_sessions: str | None = None,
    max_sessions_per_user: str | None = None,
    max_session_seconds: str | None = None,
    route_all_traffic: bool = False,
    clear_revision_tags: bool = False,
    assume_yes: bool = False,
    stdin_stream: TextIO | None = None,
) -> CloudRunDeployPlan:
    """Validate all Cloud Run deployment inputs with zero side effects."""
    run_env = dict(os.environ if env is None else env)
    cb_dir = (cloudbank_dir if cloudbank_dir is not None else CLOUDBANK_DIR).resolve()

    if run_env.get("PROXY_AUTH_TOKEN"):
        raise GcipCliError(
            "PROXY_AUTH_TOKEN must not be set for Cloud Run Direct IAP deployments "
            "(browser WebSockets authenticate via Direct IAP)"
        )

    mode_raw = (iap_auth_mode or run_env.get("IAP_AUTH_MODE") or "iam").strip().lower()
    if mode_raw not in ("iam", "gcip"):
        raise GcipCliError(f"Invalid --iap-auth-mode '{mode_raw}' (expected 'iam' or 'gcip')")
    mode: Literal["iam", "gcip"] = "iam" if mode_raw == "iam" else "gcip"

    try:
        cfg_file = find_config(config_path or cb_dir)
    except FileNotFoundError as exc:
        raise GcipCliError(str(exc)) from None
    ws = load_workspace(cfg_file, env=run_env)

    resolved_project = (project or run_env.get("CLOUDBANK_GCP_PROJECT_ID") or ws.project_id).strip()
    resolved_location = (location or run_env.get("CLOUDBANK_LOCATION") or ws.location).strip()
    resolved_app_id = (app_id or run_env.get("CLOUDBANK_APP_ID") or ws.prod_app_id).strip()
    if _is_placeholder(resolved_project) or _is_placeholder(resolved_location) or _is_placeholder(resolved_app_id):
        raise GcipCliError(
            "Set real gcp_project_id, location, and deployed_app_id in gecx-config.json or "
            "CLOUDBANK_GCP_PROJECT_ID / CLOUDBANK_LOCATION / CLOUDBANK_APP_ID"
        )

    validate_project_id(resolved_project)
    if not _LOCATION_RE.fullmatch(resolved_location):
        raise GcipCliError(f"Invalid CXAS location '{resolved_location}'")
    if not _APP_ID_RE.fullmatch(resolved_app_id):
        raise GcipCliError(f"Invalid CXAS deployed_app_id '{resolved_app_id}'")

    resolved_region = validate_region(
        (region or run_env.get("CLOUDBANK_CLOUD_RUN_REGION") or "europe-west1").strip()
    )
    resolved_service = validate_service_name(
        (service or run_env.get("CLOUDBANK_CLOUD_RUN_SERVICE") or "cloudbank").strip()
    )
    resolved_ar_repo = (ar_repo or run_env.get("CLOUDBANK_AR_REPO") or "cloudbank").strip()
    if not _AR_REPO_RE.fullmatch(resolved_ar_repo):
        raise GcipCliError(f"Invalid Artifact Registry repository name '{resolved_ar_repo}'")

    resolved_sa = validate_service_account(
        service_account or run_env.get("SA_EMAIL") or run_env.get("CLOUDBANK_SERVICE_ACCOUNT") or ""
    )
    resolved_cxas_role = (
        cxas_role if cxas_role is not None else run_env.get("CLOUDBANK_CXAS_ROLE", "")
    ).strip()
    if resolved_cxas_role and not _CXAS_ROLE_RE.fullmatch(resolved_cxas_role):
        raise GcipCliError(f"Invalid --cxas-role '{resolved_cxas_role}'")

    resolved_oauth_cid = (iap_oauth_client_id or run_env.get("IAP_OAUTH_CLIENT_ID") or "").strip()
    resolved_oauth_sec = (iap_oauth_secret_name or run_env.get("IAP_OAUTH_SECRET_NAME") or "").strip()
    resolved_maps_key = (maps_static_api_key_secret or run_env.get("MAPS_STATIC_API_KEY_SECRET") or "").strip()
    resolved_maps_sign = (maps_static_signing_secret or run_env.get("MAPS_STATIC_SIGNING_SECRET") or "").strip()

    if resolved_maps_sign and not resolved_maps_key:
        raise GcipCliError("--maps-static-signing-secret requires --maps-static-api-key-secret")
    validate_distinct_secret_names(
        [
            ("--maps-static-api-key-secret", resolved_maps_key),
            ("--maps-static-signing-secret", resolved_maps_sign),
            ("--iap-oauth-secret-name", resolved_oauth_sec),
        ]
    )

    lim_instances = _positive_int(
        str(max_instances or run_env.get("CLOUDBANK_MAX_INSTANCES") or "1"), "--max-instances"
    )
    lim_concurrency = _positive_int(
        str(concurrency or run_env.get("CLOUDBANK_CONCURRENCY") or "80"), "--concurrency"
    )
    lim_sessions = _positive_int(
        str(max_sessions or run_env.get("PROXY_MAX_SESSIONS") or "4"), "--max-sessions"
    )
    lim_per_user = _positive_int(
        str(max_sessions_per_user or run_env.get("PROXY_MAX_SESSIONS_PER_USER") or "2"),
        "--max-sessions-per-user",
    )
    lim_seconds = _positive_int(
        str(max_session_seconds or run_env.get("PROXY_MAX_SESSION_SECONDS") or "3300"),
        "--max-session-seconds",
    )
    if lim_seconds >= 3600:
        raise GcipCliError(
            f"--max-session-seconds ({lim_seconds}) must be strictly below Cloud Run --timeout=3600"
        )
    if lim_concurrency <= lim_sessions:
        raise GcipCliError(
            f"--concurrency ({lim_concurrency}) must exceed --max-sessions ({lim_sessions}) to leave static asset headroom"
        )

    members_raw = (iap_members if iap_members is not None else run_env.get("IAP_MEMBERS", "")).strip()
    domains_raw = (iap_domains if iap_domains is not None else run_env.get("IAP_DOMAINS", "")).strip()
    gcip_proj_val, gcip_proj_set = _resolve_optional(gcip_project_id, run_env, "GCIP_PROJECT_ID")
    gcip_tid_val, gcip_tid_set = _resolve_optional(gcip_tenant_id, run_env, "GCIP_TENANT_ID")
    gcip_uri_val, gcip_uri_set = _resolve_optional(gcip_login_page_uri, run_env, "GCIP_LOGIN_PAGE_URI")
    allowed_file, allowed_file_set = _resolve_optional(
        iap_allowed_emails_file, run_env, "IAP_ALLOWED_EMAILS_FILE"
    )
    denied_file, denied_file_set = _resolve_optional(
        iap_denied_emails_file, run_env, "IAP_DENIED_EMAILS_FILE"
    )
    allowed_dom_raw, allowed_dom_set = _resolve_optional(
        iap_allowed_domains, run_env, "IAP_ALLOWED_DOMAINS"
    )
    allowed_prov_raw, allowed_prov_set = _resolve_optional(
        iap_allowed_providers, run_env, "IAP_ALLOWED_PROVIDERS"
    )

    principals: tuple[str, ...] = ()
    gcip_policy: dict[str, Any] | None = None
    if mode == "iam":
        if in_memory_gcip_policy is not None or any(
            (
                gcip_proj_set,
                gcip_tid_set,
                gcip_uri_set,
                allowed_file_set,
                denied_file_set,
                allowed_dom_set,
                allowed_prov_set,
            )
        ):
            raise GcipCliError(
                "GCIP options (--gcip-*, --iap-allowed-*, --iap-denied-*) are forbidden when --iap-auth-mode=iam"
            )
        if bool(resolved_oauth_cid) != bool(resolved_oauth_sec):
            raise GcipCliError("--iap-oauth-client-id and --iap-oauth-secret-name must be provided together")
        if resolved_oauth_cid:
            validate_oauth_client_id(resolved_oauth_cid)
        principals = _parse_iam_principals(members_raw, domains_raw)
    else:
        if members_raw or domains_raw or resolved_oauth_cid or resolved_oauth_sec:
            raise GcipCliError(
                "--iap-members, --iap-domains, and --iap-oauth-* cannot be combined with --iap-auth-mode=gcip"
            )
        if in_memory_gcip_policy is not None:
            gcip_policy = _build_in_memory_gcip_policy(
                project_id=gcip_proj_val if gcip_proj_set and gcip_proj_val is not None else resolved_project,
                tenant_id=gcip_tid_val,
                login_page_uri=gcip_uri_val or "",
                allowed_emails=in_memory_gcip_policy.get("allowed_emails", ()),
                denied_emails=in_memory_gcip_policy.get("denied_emails", ()),
                allowed_domains=in_memory_gcip_policy.get("allowed_domains", ()),
                allowed_providers=in_memory_gcip_policy.get("allowed_providers", ()),
                require_gcip_tenant=require_gcip_tenant,
            )
        else:
            if (allowed_file == "-" or denied_file == "-") and not assume_yes:
                raise GcipCliError("--yes is required when reading email lists from stdin ('-')")
            gcip_policy = prepare_gcip_policy(
                project_id=gcip_proj_val if gcip_proj_set and gcip_proj_val is not None else resolved_project,
                tenant_id=gcip_tid_val or "",
                login_page_uri=gcip_uri_val or "",
                allowed_emails_file=allowed_file if allowed_file_set else None,
                denied_emails_file=denied_file if denied_file_set else None,
                allowed_domains_raw=allowed_dom_raw if allowed_dom_set else None,
                allowed_providers_raw=allowed_prov_raw if allowed_prov_set else None,
                build_context_root=cb_dir,
                stdin_stream=stdin_stream,
            )

    resolved_extra_hosts = _parse_extra_hosts(
        (extra_hosts if extra_hosts is not None else run_env.get("CLOUDBANK_EXTRA_ALLOWED_HOSTS", "")).strip()
    )
    if not (cb_dir / "Dockerfile").is_file() or not (cb_dir / ".gcloudignore").is_file():
        raise GcipCliError(f"Dockerfile and .gcloudignore must exist in {cb_dir}")

    resolved_tag = (
        image_tag or run_env.get("CLOUDBANK_IMAGE_TAG") or datetime.now(UTC).strftime("v-%Y%m%d-%H%M%S")
    ).strip()
    if not _IMAGE_TAG_RE.fullmatch(resolved_tag):
        raise GcipCliError(f"Invalid --image-tag '{resolved_tag}'")

    tmp_dir = Path(run_env.get("TMPDIR") or tempfile.gettempdir())
    if tmp_dir.exists():
        _assert_dir_outside_build_context(tmp_dir, cb_dir)

    return CloudRunDeployPlan(
        cloudbank_dir=cb_dir,
        tmp_dir=tmp_dir,
        project=resolved_project,
        location=resolved_location,
        app_id=resolved_app_id,
        region=resolved_region,
        service=resolved_service,
        ar_repo=resolved_ar_repo,
        image_tag=resolved_tag,
        service_account=resolved_sa,
        cxas_role=resolved_cxas_role,
        iap_auth_mode=mode,
        iap_principals=principals,
        oauth_client_id=resolved_oauth_cid,
        oauth_secret_name=resolved_oauth_sec,
        gcip_policy=gcip_policy,
        extra_hosts=resolved_extra_hosts,
        maps_static_api_key_secret=resolved_maps_key,
        maps_static_signing_secret=resolved_maps_sign,
        max_instances=lim_instances,
        concurrency=lim_concurrency,
        max_sessions=lim_sessions,
        max_sessions_per_user=lim_per_user,
        max_session_seconds=lim_seconds,
        route_all_traffic=route_all_traffic,
        clear_revision_tags=clear_revision_tags,
        assume_yes=assume_yes,
    )


def run_cloud_run_preflight(
    plan: CloudRunDeployPlan,
    *,
    env: Mapping[str, str],
    capture_iap_iam_policy: bool = False,
    check_existing_traffic: bool = False,
    check_iam_gcip_clear: bool = True,
) -> CloudRunPreflight:
    """Run read-only project-number, existing-service, invoker, and IAP preflight checks."""
    if not shutil.which("gcloud", path=env.get("PATH")):
        raise GcipCliError("gcloud CLI is required to deploy to Cloud Run")

    project_number = resolve_project_number_gcloud(plan.project, check_env_hint=True, env=env)
    iap_audience = f"/projects/{project_number}/locations/{plan.region}/services/{plan.service}"
    deterministic_host = f"{plan.service}-{project_number}.{plan.region}.run.app"

    desc_proc = run_subprocess(
        [
            "gcloud",
            "run",
            "services",
            "describe",
            plan.service,
            f"--project={plan.project}",
            f"--region={plan.region}",
            "--format=json",
            "--quiet",
        ],
        base_env=env,
        capture=True,
        check=False,
    )
    if desc_proc.returncode != 0:
        err_lower = (desc_proc.stderr or "").lower()
        if f"cannot find service [{plan.service.lower()}]" not in err_lower:
            raise GcipCliError(
                f"Unable to inspect Cloud Run service '{plan.service}' (refusing to treat lookup error "
                f"as new service): {redact_sensitive((desc_proc.stderr or '').strip())}"
            )
        return CloudRunPreflight(
            project_number=project_number,
            iap_audience=iap_audience,
            deterministic_host=deterministic_host,
            service_exists=False,
            preexisting_hosts=(),
            preexisting_iap_iam_policy=None,
        )

    existing_svc = _parse_json_object(desc_proc.stdout, "pre-deploy Cloud Run service describe")
    existing_meta = _as_mapping(existing_svc.get("metadata"))
    if not str(existing_meta.get("name") or ""):
        raise GcipCliError("Pre-deploy Cloud Run service describe returned JSON missing metadata.name")

    _verify_no_public_run_invoker(
        service=plan.service, project=plan.project, region=plan.region, env=env
    )
    if check_existing_traffic:
        check_existing_service_traffic_safety(
            existing_svc,
            service=plan.service,
            route_all_traffic=plan.route_all_traffic,
            clear_revision_tags=plan.clear_revision_tags,
        )

    if plan.iap_auth_mode == "iam" and check_iam_gcip_clear:
        cur_iap = _gcloud_json(
            [
                "iap",
                "settings",
                "get",
                f"--project={plan.project}",
                "--resource-type=cloud-run",
                f"--region={plan.region}",
                f"--service={plan.service}",
                "--format=json",
                "--quiet",
            ],
            label="Cloud Run IAP settings lookup",
            env=env,
        )
        access = _as_mapping(cur_iap.get("accessSettings"))
        gcip_cfg = _as_mapping(access.get("gcipSettings"))
        if (gcip_cfg.get("tenantIds") or []) or str(gcip_cfg.get("loginPageUri") or ""):
            raise GcipCliError(
                f"IAP gcipSettings is still active on '{plan.service}'; clear it first with "
                f"'uv run --locked python scripts/manage_gcip_users.py clear-iap-gcip "
                f"--project {plan.project} --project-number {project_number} --region {plan.region} "
                f"--service {plan.service} --yes' before redeploying --iap-auth-mode=iam"
            )

    iap_iam_policy: dict[str, Any] | None = None
    if capture_iap_iam_policy:
        iap_iam_policy = _gcloud_json(
            [
                "iap",
                "web",
                "get-iam-policy",
                f"--project={plan.project}",
                "--resource-type=cloud-run",
                f"--region={plan.region}",
                f"--service={plan.service}",
                "--format=json",
                "--quiet",
            ],
            label="pre-deploy Cloud Run IAP IAM policy lookup",
            env=env,
        )

    return CloudRunPreflight(
        project_number=project_number,
        iap_audience=iap_audience,
        deterministic_host=deterministic_host,
        service_exists=True,
        preexisting_hosts=tuple(_extract_service_hosts(existing_svc)),
        preexisting_iap_iam_policy=iap_iam_policy,
    )


def _ensure_iam_and_secrets(
    plan: CloudRunDeployPlan,
    *,
    env: Mapping[str, str],
    out: TextIO,
) -> list[str]:
    id_proc = run_subprocess(
        [
            "gcloud",
            "beta",
            "services",
            "identity",
            "create",
            "--service=iap.googleapis.com",
            f"--project={plan.project}",
            "--quiet",
        ],
        base_env=env,
        capture=True,
        check=False,
    )
    if id_proc.returncode != 0:
        print(
            "warning: unable to verify or create iap.googleapis.com service identity; continuing...",
            file=sys.stderr,
        )

    if plan.cxas_role:
        print(f"==> Binding least-privilege runtime roles on '{plan.service_account}'...", file=out)
        for role in (plan.cxas_role, "roles/serviceusage.serviceUsageConsumer"):
            run_subprocess(
                [
                    "gcloud",
                    "projects",
                    "add-iam-policy-binding",
                    plan.project,
                    f"--member=serviceAccount:{plan.service_account}",
                    f"--role={role}",
                    "--condition=None",
                    "--quiet",
                ],
                base_env=env,
                capture=True,
            )

    maps_secret_pairs: list[str] = []
    for env_var, sec_name in (
        ("PROXY_MAPS_STATIC_API_KEY", plan.maps_static_api_key_secret),
        ("PROXY_MAPS_STATIC_SIGNING_SECRET", plan.maps_static_signing_secret),
    ):
        if sec_name:
            print(f"==> Granting per-secret accessor on '{sec_name}' to '{plan.service_account}'...", file=out)
            run_subprocess(
                [
                    "gcloud",
                    "secrets",
                    "add-iam-policy-binding",
                    sec_name,
                    f"--project={plan.project}",
                    f"--member=serviceAccount:{plan.service_account}",
                    "--role=roles/secretmanager.secretAccessor",
                    "--condition=None",
                    "--quiet",
                ],
                base_env=env,
                capture=True,
            )
            maps_secret_pairs.append(f"{env_var}={sec_name}:latest")
    return maps_secret_pairs


def _build_container_image(
    plan: CloudRunDeployPlan,
    *,
    env: Mapping[str, str],
    out: TextIO,
    stdout_to_stderr: bool = False,
) -> str:
    print(f"==> [2/6] Ensuring Artifact Registry Docker repository '{plan.ar_repo}' exists in '{plan.region}'...", file=out)
    ar_desc = run_subprocess(
        [
            "gcloud",
            "artifacts",
            "repositories",
            "describe",
            plan.ar_repo,
            f"--project={plan.project}",
            f"--location={plan.region}",
            "--quiet",
        ],
        base_env=env,
        capture=True,
        check=False,
    )
    if ar_desc.returncode != 0:
        run_subprocess(
            [
                "gcloud",
                "artifacts",
                "repositories",
                "create",
                plan.ar_repo,
                f"--project={plan.project}",
                f"--location={plan.region}",
                "--repository-format=docker",
                "--description=Cloudbank single-origin web and BidiRunSession proxy images",
                "--quiet",
            ],
            base_env=env,
            stdout_to_stderr=stdout_to_stderr,
        )

    image_uri = f"{plan.region}-docker.pkg.dev/{plan.project.replace(':', '/')}/{plan.ar_repo}/{plan.service}:{plan.image_tag}"
    print("==> [3/6] Building single-origin container image via Cloud Build...", file=out)
    run_subprocess(
        [
            "gcloud",
            "builds",
            "submit",
            ".",
            f"--project={plan.project}",
            f"--region={plan.region}",
            f"--tag={image_uri}",
            "--quiet",
        ],
        cwd=plan.cloudbank_dir,
        base_env=env,
        stdout_to_stderr=stdout_to_stderr,
    )
    return image_uri


def _write_service_env_yaml(
    plan: CloudRunDeployPlan,
    *,
    env_file: Path,
    iap_audience: str,
    hosts_csv: str,
    origins_csv: str,
) -> None:
    render_cloud_run_env_yaml(
        output_path=env_file,
        base_env={
            "CLOUDBANK_GCP_PROJECT_ID": plan.project,
            "CLOUDBANK_LOCATION": plan.location,
            "CLOUDBANK_APP_ID": plan.app_id,
            "PROXY_HOST": "0.0.0.0",
            "PROXY_ALLOW_REMOTE": "1",
            "PROXY_STATIC_DIR": "/app/web/dist",
            "PROXY_MAX_SESSIONS": str(plan.max_sessions),
            "PROXY_MAX_SESSIONS_PER_USER": str(plan.max_sessions_per_user),
            "PROXY_MAX_SESSION_SECONDS": str(plan.max_session_seconds),
            "PROXY_IAP_AUDIENCE": iap_audience,
            "PROXY_IAP_AUTH_MODE": plan.iap_auth_mode,
            "PROXY_ALLOWED_HOSTS": hosts_csv,
            "PROXY_ALLOWED_ORIGINS": origins_csv,
        },
        gcip_policy=plan.gcip_policy,
        build_context_root=plan.cloudbank_dir,
    )


def _deploy_and_sync_service(
    plan: CloudRunDeployPlan,
    preflight: CloudRunPreflight,
    *,
    image_uri: str,
    maps_secret_pairs: Sequence[str],
    env_file: Path,
    env: Mapping[str, str],
    out: TextIO,
) -> tuple[str, int]:
    init_hosts, init_origins = _build_hosts_and_origins(
        [preflight.deterministic_host, *preflight.preexisting_hosts, *plan.extra_hosts]
    )
    _write_service_env_yaml(
        plan,
        env_file=env_file,
        iap_audience=preflight.iap_audience,
        hosts_csv=init_hosts,
        origins_csv=init_origins,
    )

    print(
        f"==> [4/6] Deploying Cloud Run service '{plan.service}' with Direct IAP "
        f"({plan.iap_auth_mode} mode) and session affinity...",
        file=out,
    )
    deploy_cmd = [
        "run",
        "deploy",
        plan.service,
        f"--image={image_uri}",
        f"--project={plan.project}",
        f"--region={plan.region}",
        f"--service-account={plan.service_account}",
        f"--env-vars-file={env_file}",
    ]
    if maps_secret_pairs:
        deploy_cmd.append(f"--update-secrets={','.join(maps_secret_pairs)}")
    deploy_cmd.extend(
        [
            f"--max-instances={plan.max_instances}",
            f"--concurrency={plan.concurrency}",
            "--timeout=3600",
            "--no-allow-unauthenticated",
            "--iap",
            "--session-affinity",
            "--format=json",
            "--quiet",
        ]
    )
    deployed_svc = _gcloud_json(deploy_cmd, label="Cloud Run deploy response", env=env)

    print("==> [5/6] Syncing deployed Cloud Run URLs and verifying reconciled 100% traffic...", file=out)
    post_svc = _gcloud_json(
        [
            "run",
            "services",
            "describe",
            plan.service,
            f"--project={plan.project}",
            f"--region={plan.region}",
            "--format=json",
            "--quiet",
        ],
        label="post-deploy Cloud Run service describe",
        env=env,
    )
    discovered_hosts = _extract_service_hosts(post_svc)
    if plan.iap_auth_mode == "gcip" and preflight.deterministic_host not in discovered_hosts:
        raise GcipCliError(
            f"Cloud Run service did not advertise canonical deterministic host '{preflight.deterministic_host}' "
            "in its live URLs; refusing to activate IAP GCIP with a potentially CSP-incompatible alias"
        )

    final_hosts, final_origins = _build_hosts_and_origins(
        [preflight.deterministic_host, *discovered_hosts, *plan.extra_hosts]
    )
    last_write_svc = deployed_svc
    if final_hosts != init_hosts or final_origins != init_origins:
        _write_service_env_yaml(
            plan,
            env_file=env_file,
            iap_audience=preflight.iap_audience,
            hosts_csv=final_hosts,
            origins_csv=final_origins,
        )
        last_write_svc = _gcloud_json(
            [
                "run",
                "services",
                "update",
                plan.service,
                f"--project={plan.project}",
                f"--region={plan.region}",
                f"--env-vars-file={env_file}",
                "--format=json",
                "--quiet",
            ],
            label="Cloud Run service update response",
            env=env,
        )

    lw_status = _as_mapping(last_write_svc.get("status"))
    lw_meta = _as_mapping(last_write_svc.get("metadata"))
    expected_rev = str(lw_status.get("latestCreatedRevisionName") or "")
    expected_gen_raw = str(lw_meta.get("generation") or "")
    if not expected_rev or not expected_gen_raw.isdigit():
        raise GcipCliError("Cloud Run deploy/update response did not return expected revision identity and generation")
    return expected_rev, int(expected_gen_raw)


def _bind_iap_access(
    plan: CloudRunDeployPlan,
    preflight: CloudRunPreflight,
    final_svc: Mapping[str, Any],
    *,
    env: Mapping[str, str],
    out: TextIO,
    rest_client: GcpRestClient | None = None,
    set_iap_gcip_fn: Callable[..., Any] | None = None,
) -> str:
    print(
        f"==> [6/6] Binding IAP Service Agent invoker role and IAP access policy ({plan.iap_auth_mode} mode)...",
        file=out,
    )
    run_subprocess(
        [
            "gcloud",
            "run",
            "services",
            "add-iam-policy-binding",
            plan.service,
            f"--project={plan.project}",
            f"--region={plan.region}",
            f"--member=serviceAccount:service-{preflight.project_number}@gcp-sa-iap.iam.gserviceaccount.com",
            "--role=roles/run.invoker",
            "--condition=None",
            "--quiet",
        ],
        base_env=env,
        capture=True,
    )

    if plan.iap_auth_mode == "gcip":
        assert plan.gcip_policy is not None
        tenant_id = validate_tenant_id(str(plan.gcip_policy.get("gcip_tenant_id") or ""))
        login_page_uri = str(plan.gcip_policy["gcip_login_page_uri"])
        if set_iap_gcip_fn is not None:
            set_iap_gcip_fn(
                project=plan.project,
                project_number=preflight.project_number,
                region=plan.region,
                service=plan.service,
                tenant_id=tenant_id,
                login_page_uri=login_page_uri,
            )
        else:
            import manage_gcip_users  # noqa: PLC0415

            client = rest_client if rest_client is not None else GcpRestClient(quota_project=plan.project)
            manage_gcip_users.set_iap_gcip(
                client,
                project=plan.project,
                project_number=preflight.project_number,
                region=plan.region,
                service=plan.service,
                tenant_id=tenant_id,
                login_page_uri=login_page_uri,
            )
        url = f"https://{preflight.deterministic_host}"
        print(f"==> Cloud Run Direct IAP (gcip mode) deployment complete: {url}", file=out)
        return url

    iap_settings_file: Path | None = None
    try:
        if plan.oauth_client_id and plan.oauth_secret_name:
            sec_proc = run_subprocess(
                [
                    "gcloud",
                    "secrets",
                    "versions",
                    "access",
                    "latest",
                    f"--secret={plan.oauth_secret_name}",
                    f"--project={plan.project}",
                    "--quiet",
                ],
                base_env=env,
                capture=True,
            )
            secret_val = sec_proc.stdout.rstrip("\r\n")
            if not secret_val:
                raise GcipCliError(f"Secret Manager secret '{plan.oauth_secret_name}' returned an empty value")
            iap_settings_file = _make_private_temp_path(
                plan.cloudbank_dir, tmp_dir=plan.tmp_dir, suffix=".json"
            )
            write_private_json(
                iap_settings_file,
                {
                    "accessSettings": {
                        "oauthSettings": {
                            "clientId": plan.oauth_client_id,
                            "clientSecret": secret_val,
                        }
                    }
                },
                build_context_root=plan.cloudbank_dir,
                label="IAP OAuth settings",
            )
            run_subprocess(
                [
                    "gcloud",
                    "iap",
                    "settings",
                    "set",
                    str(iap_settings_file),
                    f"--project={plan.project}",
                    "--resource-type=cloud-run",
                    f"--region={plan.region}",
                    f"--service={plan.service}",
                    "--quiet",
                ],
                base_env=env,
                capture=True,
                sensitive_values=(secret_val,),
            )
    finally:
        if iap_settings_file is not None:
            iap_settings_file.unlink(missing_ok=True)

    for member in plan.iap_principals:
        run_subprocess(
            [
                "gcloud",
                "iap",
                "web",
                "add-iam-policy-binding",
                f"--project={plan.project}",
                "--resource-type=cloud-run",
                f"--region={plan.region}",
                f"--service={plan.service}",
                f"--member={member}",
                "--role=roles/iap.httpsResourceAccessor",
                "--condition=None",
                "--quiet",
            ],
            base_env=env,
            capture=True,
        )

    f_status = _as_mapping(final_svc.get("status"))
    primary_url = str(f_status.get("url") or f"https://{preflight.deterministic_host}")
    print(f"==> Cloud Run Direct IAP ({plan.iap_auth_mode} mode) deployment complete: {primary_url}", file=out)
    return primary_url


def execute_cloud_run_deploy(
    plan: CloudRunDeployPlan,
    *,
    preflight: CloudRunPreflight | None = None,
    env: Mapping[str, str] | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
    set_iap_gcip_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Execute a validated ``CloudRunDeployPlan`` (preflight -> build -> deploy -> traffic -> IAP)."""
    run_env = dict(os.environ if env is None else env)
    run_env["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    out = stdout_stream if stdout_stream is not None else sys.stdout

    if plan.iap_auth_mode == "gcip":
        if plan.gcip_policy is None or not str(plan.gcip_policy.get("gcip_tenant_id") or ""):
            raise GcipCliError("GCIP deployment plan requires a validated tenant_id before execution")
        validate_tenant_id(str(plan.gcip_policy["gcip_tenant_id"]))

    pf = preflight
    if pf is None:
        print(f"==> [1/6] Resolving authoritative project number for '{plan.project}'...", file=out)
        pf = run_cloud_run_preflight(plan, env=run_env)

    child_to_stderr = out is not sys.stdout
    env_file = _make_private_temp_path(plan.cloudbank_dir, tmp_dir=plan.tmp_dir, suffix=".yaml")
    try:
        maps_secret_pairs = _ensure_iam_and_secrets(plan, env=run_env, out=out)
        image_uri = _build_container_image(
            plan, env=run_env, out=out, stdout_to_stderr=child_to_stderr
        )
        expected_rev, expected_gen = _deploy_and_sync_service(
            plan,
            pf,
            image_uri=image_uri,
            maps_secret_pairs=maps_secret_pairs,
            env_file=env_file,
            env=run_env,
            out=out,
        )
        final_svc = _verify_and_reconcile_traffic(
            service=plan.service,
            project=plan.project,
            region=plan.region,
            expected_rev=expected_rev,
            expected_gen=expected_gen,
            expected_img=image_uri,
            route_all_traffic=plan.route_all_traffic,
            clear_revision_tags=plan.clear_revision_tags,
            env=run_env,
            stdout_to_stderr=child_to_stderr,
        )
        _verify_no_public_run_invoker(
            service=plan.service, project=plan.project, region=plan.region, env=run_env
        )
        primary_url = _bind_iap_access(
            plan,
            pf,
            final_svc,
            env=run_env,
            out=out,
            rest_client=rest_client,
            set_iap_gcip_fn=set_iap_gcip_fn,
        )
        return {
            "project": plan.project,
            "project_number": pf.project_number,
            "region": plan.region,
            "service": plan.service,
            "revision": expected_rev,
            "url": primary_url,
        }
    finally:
        env_file.unlink(missing_ok=True)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser preserving full parity for both ``iam`` and ``gcip`` modes."""
    parser = argparse.ArgumentParser(
        prog="deploy_cloud_run.py",
        description=(
            "Deploy the single-origin Cloudbank web + proxy container to Cloud Run "
            "behind Direct IAP (iam or gcip mode)."
        ),
    )
    parser.add_argument("--config", default=None, help="Path to gecx-config.json.")
    parser.add_argument("--project", default=None, help="GCP project ID.")
    parser.add_argument("--location", default=None, help="CXAS app location.")
    parser.add_argument("--app-id", default=None, help="Deployed CXAS app ID.")
    parser.add_argument("--region", default=None, help="Cloud Run & Artifact Registry region.")
    parser.add_argument("--service", default=None, help="Cloud Run service name.")
    parser.add_argument("--ar-repo", default=None, help="Artifact Registry Docker repository.")
    parser.add_argument("--image-tag", default=None, help="Container image tag.")
    parser.add_argument("--service-account", default=None, help="Dedicated runtime SA email.")
    parser.add_argument("--cxas-role", default=None, help="Optional CXAS IAM role to bind.")
    parser.add_argument("--iap-auth-mode", default=None, help="Direct IAP mode: iam or gcip.")
    parser.add_argument("--iap-members", default=None, help="IAM mode: CSV principals.")
    parser.add_argument("--iap-domains", default=None, help="IAM mode: CSV domains.")
    parser.add_argument("--iap-oauth-client-id", default=None, help="IAM mode: custom OAuth ID.")
    parser.add_argument("--iap-oauth-secret-name", default=None, help="IAM mode: OAuth secret.")
    parser.add_argument("--gcip-project-id", default=None, help="GCIP mode: Identity Platform project.")
    parser.add_argument("--gcip-tenant-id", default=None, help="GCIP mode: tenant ID.")
    parser.add_argument("--gcip-login-page-uri", default=None, help="GCIP mode: HTTPS login URI.")
    parser.add_argument("--iap-allowed-emails-file", default=None, help="GCIP mode: 0600 file or '-'.")
    parser.add_argument("--iap-denied-emails-file", default=None, help="GCIP mode: 0600 file or '-'.")
    parser.add_argument("--iap-allowed-domains", default=None, help="GCIP mode: CSV allowed domains.")
    parser.add_argument("--iap-allowed-providers", default=None, help="GCIP mode: CSV providers.")
    parser.add_argument("--extra-hosts", default=None, help="Optional CSV custom hostnames.")
    parser.add_argument("--maps-static-api-key-secret", default=None, help="Maps Static API key secret.")
    parser.add_argument("--maps-static-signing-secret", default=None, help="Maps Static signing secret.")
    parser.add_argument("--max-instances", default=None, help="Cloud Run --max-instances.")
    parser.add_argument("--concurrency", default=None, help="Cloud Run --concurrency.")
    parser.add_argument("--max-sessions", default=None, help="PROXY_MAX_SESSIONS.")
    parser.add_argument("--max-sessions-per-user", default=None, help="PROXY_MAX_SESSIONS_PER_USER.")
    parser.add_argument("--max-session-seconds", default=None, help="PROXY_MAX_SESSION_SECONDS (<3600).")
    parser.add_argument("--route-all-traffic", action="store_true", help="Shift 100%% traffic to new rev.")
    parser.add_argument("--clear-revision-tags", action="store_true", help="Clear stale revision tags.")
    parser.add_argument("-y", "--yes", action="store_true", help="Confirm without interactive TTY prompt.")
    return parser


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    cloudbank_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin_stream: TextIO | None = None,
    stdout_stream: TextIO | None = None,
    rest_client: GcpRestClient | None = None,
    set_iap_gcip_fn: Callable[..., Any] | None = None,
) -> int:
    """Parse CLI arguments, confirm, and execute the Cloud Run Direct IAP deploy plan."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    reject_forbidden_argv_flags(
        raw_args,
        _FORBIDDEN_CLI_FLAGS,
        "never pass private emails, secrets, --auth-token, or --allow-unauthenticated via CLI flags; "
        "use --iap-allowed-emails-file / --iap-denied-emails-file (0600 file outside cloudbank/ or '-')",
    )
    args = build_parser().parse_args(raw_args)
    run_env = dict(os.environ if env is None else env)
    run_env["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"

    plan = build_cloud_run_deploy_plan(
        cloudbank_dir=cloudbank_dir,
        env=run_env,
        config_path=args.config,
        project=args.project,
        location=args.location,
        app_id=args.app_id,
        region=args.region,
        service=args.service,
        ar_repo=args.ar_repo,
        image_tag=args.image_tag,
        service_account=args.service_account,
        cxas_role=args.cxas_role,
        iap_auth_mode=args.iap_auth_mode,
        iap_members=args.iap_members,
        iap_domains=args.iap_domains,
        iap_oauth_client_id=args.iap_oauth_client_id,
        iap_oauth_secret_name=args.iap_oauth_secret_name,
        gcip_project_id=args.gcip_project_id,
        gcip_tenant_id=args.gcip_tenant_id,
        gcip_login_page_uri=args.gcip_login_page_uri,
        iap_allowed_emails_file=args.iap_allowed_emails_file,
        iap_denied_emails_file=args.iap_denied_emails_file,
        iap_allowed_domains=args.iap_allowed_domains,
        iap_allowed_providers=args.iap_allowed_providers,
        extra_hosts=args.extra_hosts,
        maps_static_api_key_secret=args.maps_static_api_key_secret,
        maps_static_signing_secret=args.maps_static_signing_secret,
        max_instances=args.max_instances,
        concurrency=args.concurrency,
        max_sessions=args.max_sessions,
        max_sessions_per_user=args.max_sessions_per_user,
        max_session_seconds=args.max_session_seconds,
        route_all_traffic=bool(args.route_all_traffic),
        clear_revision_tags=bool(args.clear_revision_tags),
        assume_yes=bool(args.yes),
        stdin_stream=stdin_stream,
    )
    if not shutil.which("gcloud", path=run_env.get("PATH")):
        raise GcipCliError("gcloud CLI is required to deploy to Cloud Run")

    require_confirmation(
        f"Cloud Run Direct IAP ({plan.iap_auth_mode} mode) deployment of '{plan.service}' "
        f"in project '{plan.project}' ({plan.region})",
        assume_yes=plan.assume_yes,
        stdin_stream=stdin_stream,
    )
    execute_cloud_run_deploy(
        plan,
        env=run_env,
        stdout_stream=stdout_stream,
        rest_client=rest_client,
        set_iap_gcip_fn=set_iap_gcip_fn,
    )
    return 0


def main() -> None:
    """CLI entrypoint printing redacted diagnostics on failure."""
    try:
        raise SystemExit(run_cli())
    except GcipCliError as exc:
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
