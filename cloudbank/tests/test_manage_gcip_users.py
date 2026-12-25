"""Unit tests for ``cloudbank/scripts/manage_gcip_users.py``, ``gcip_common.py``, and ``gcip_rest.py``."""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import requests

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(CLOUDBANK_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import gcip_common  # noqa: E402
import gcip_rest  # noqa: E402
import manage_gcip_users as gcip  # noqa: E402


@dataclass
class _RecordedRequest:
    method: str
    url: str
    params: dict[str, str] | None
    json_body: dict[str, Any] | None
    headers: dict[str, str]
    timeout: float | None
    allow_redirects: bool


@dataclass
class _FakeResponse:
    status_code: int
    payload: dict[str, Any] | None = None
    reason: str = "OK"

    @property
    def content(self) -> bytes:
        if self.payload is None:
            return b""
        return json.dumps(self.payload).encode("utf-8")

    def json(self) -> dict[str, Any]:
        if self.payload is None:
            raise ValueError("empty response")
        return self.payload


@dataclass
class _FakeSession:
    """In-memory programmable stand-in for ``requests.Session``."""

    responder: Any
    calls: list[_RecordedRequest] = field(default_factory=list)

    def request(
        self,
        *,
        method: str,
        url: str,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        allow_redirects: bool = True,
    ) -> _FakeResponse:
        rec = _RecordedRequest(
            method=method,
            url=url,
            params=dict(params) if params is not None else None,
            json_body=dict(json) if json is not None else None,
            headers=dict(headers) if headers is not None else {},
            timeout=timeout,
            allow_redirects=allow_redirects,
        )
        self.calls.append(rec)
        return self.responder(rec)


_OAUTH_TEST_PREFIX = "ya" + "29."
_FAKE_BEARER_TOKEN = f"{_OAUTH_TEST_PREFIX}fake-bearer-token-secret"
_FAKE_LEAK_TOKEN = f"{_OAUTH_TEST_PREFIX}LEAK"


def _make_client(
    responder: Any,
    project: str = "demo-bank-proj",
) -> tuple[gcip_rest.GcpRestClient, _FakeSession]:
    fake_session = _FakeSession(responder=responder)
    client = gcip_rest.GcpRestClient(
        quota_project=project,
        session=fake_session,  # type: ignore[arg-type]
        token_provider=lambda: _FAKE_BEARER_TOKEN,
    )
    return client, fake_session


def _mode_bits(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_ensure_tenant_journals_delta_survives_tenant_failure_and_preserves_concurrent_domain(
    tmp_path: Path,
) -> None:
    """Verify canonical v2 config route, distinct-path check, concurrent preservation, and crash recovery."""
    project = "demo-bank-proj"
    backup_file = tmp_path / "initial-config.gcip-state.json"
    manifest_file = tmp_path / "deploy.gcip-state.json"

    client_unused, session_unused = _make_client(lambda _r: _FakeResponse(200, {}), project)
    with pytest.raises(gcip_common.GcipCliError, match="distinct paths"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(backup_file),
            ],
            client=client_unused,
        )
    assert session_unused.calls == []

    config_get_calls = 0
    fail_tenant_create = True
    state: dict[str, Any] = {
        "config": {
            # Real Identity Toolkit v2 GET /v2/projects/{project_id}/config returns numeric project number
            "name": "projects/123456789012/config",
            "multiTenant": {"allowTenants": False},
            "signIn": {"allowDuplicateEmails": False},
            "authorizedDomains": ["localhost", "existing-site.web.app"],
        },
        "tenants": {},
    }

    def responder(req: _RecordedRequest) -> _FakeResponse:
        nonlocal config_get_calls, fail_tenant_create
        assert req.timeout == 15.0
        assert req.allow_redirects is False
        assert req.headers["X-Goog-User-Project"] == project
        assert req.headers["Authorization"] == f"Bearer {_FAKE_BEARER_TOKEN}"

        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/config":
            if req.method == "GET":
                config_get_calls += 1
                if config_get_calls == 2:
                    state["config"]["authorizedDomains"].append("concurrent-other.web.app")
                return _FakeResponse(200, json.loads(json.dumps(state["config"])))
            if req.method == "PATCH":
                assert req.params is not None and req.json_body is not None
                mask = req.params["updateMask"]
                if mask == "multiTenant.allowTenants":
                    state["config"]["multiTenant"] = req.json_body["multiTenant"]
                elif mask == "authorizedDomains":
                    state["config"]["authorizedDomains"] = list(req.json_body["authorizedDomains"])
                return _FakeResponse(200, json.loads(json.dumps(state["config"])))

        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants":
            if not state["config"].get("multiTenant", {}).get("allowTenants", False):
                return _FakeResponse(
                    400,
                    {"error": {"status": "INVALID_ARGUMENT", "message": "INVALID_PROJECT_ID"}},
                )
            if req.method == "GET":
                return _FakeResponse(200, {"tenants": list(state["tenants"].values())})
            if req.method == "POST":
                if fail_tenant_create:
                    fail_tenant_create = False
                    return _FakeResponse(500, {"error": {"status": "INTERNAL", "message": "INTERNAL"}})
                assert req.json_body is not None
                tenant = {
                    "name": f"projects/{project}/tenants/cloudbank-Ext-AbC12",
                    **req.json_body,
                }
                state["tenants"]["cloudbank-Ext-AbC12"] = tenant
                return _FakeResponse(200, tenant)

        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants/cloudbank-Ext-AbC12":
            if req.method == "GET":
                return _FakeResponse(200, state["tenants"]["cloudbank-Ext-AbC12"])
            if req.method == "PATCH":
                assert req.json_body is not None
                state["tenants"]["cloudbank-Ext-AbC12"].update(req.json_body)
                return _FakeResponse(200, state["tenants"]["cloudbank-Ext-AbC12"])

        raise AssertionError(f"Unexpected request: {req.method} {req.url}")

    client, _ = _make_client(responder, project)
    ensure_argv = [
        "ensure-tenant",
        "--project",
        project,
        "--display-name",
        "cloudbank-reviewers",
        "--authorized-domains",
        "existing-site.web.app,auth-site.web.app,cloudbank-123.europe-west1.run.app",
        "--backup-file",
        str(backup_file),
        "--manifest-file",
        str(manifest_file),
    ]

    with pytest.raises(gcip_rest.GcipApiError):
        gcip.run_cli(ensure_argv, client=client)

    assert _mode_bits(backup_file) == 0o600
    assert _mode_bits(manifest_file) == 0o600
    initial_backup_bytes = backup_file.read_bytes()
    partial_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert partial_manifest["added_authorized_domains"] == [
        "auth-site.web.app",
        "cloudbank-123.europe-west1.run.app",
    ]
    assert "pending_authorized_domains" not in partial_manifest
    assert "consumed_authorized_domains" not in partial_manifest
    assert "concurrent-other.web.app" in state["config"]["authorizedDomains"]

    out = io.StringIO()
    assert gcip.run_cli(ensure_argv, client=client, stdout_stream=out) == 0
    result = json.loads(out.getvalue())
    assert result["tenant_id"] == "cloudbank-Ext-AbC12"
    assert result["tenant_ownership"] == "created"
    assert backup_file.read_bytes() == initial_backup_bytes

    # Numeric-project backup must still reject reuse against a different project ID
    with pytest.raises(gcip_common.GcipCliError, match="bound to resource"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                "other-bank-proj",
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(tmp_path / "other-manifest.gcip-state.json"),
            ],
            client=client,
        )

    # Backup with matching project-ID sidecar but different numeric project config fails closed vs live config
    wrong_num_backup = tmp_path / "wrong-num-backup.gcip-state.json"
    gcip_common.write_private_json(
        wrong_num_backup,
        {
            "_backup_resource_name": f"projects/{project}/config",
            "name": "projects/999999999999/config",
            "authorizedDomains": ["localhost"],
        },
    )
    with pytest.raises(gcip_common.GcipCliError, match="does not match live project resource name"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(wrong_num_backup),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )

    # Read-only list-authorized-domains returns live domains cleanly
    out_doms = io.StringIO()
    assert gcip.run_cli(["list-authorized-domains", "--project", project], client=client, stdout_stream=out_doms) == 0
    assert "auth-site.web.app" in json.loads(out_doms.getvalue())["authorized_domains"]

    # Teardown refuses without --yes in non-interactive mode
    with pytest.raises(gcip_common.GcipCliError, match="requires --yes"):
        gcip.run_cli(
            [
                "remove-authorized-domains",
                "--project",
                project,
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
            stdin_stream=io.StringIO(""),
        )

    out_rem = io.StringIO()
    assert gcip.run_cli(
        [
            "remove-authorized-domains",
            "--project",
            project,
            "--manifest-file",
            str(manifest_file),
            "--yes",
        ],
        client=client,
        stdout_stream=out_rem,
    ) == 0
    assert state["config"]["authorizedDomains"] == [
        "localhost",
        "existing-site.web.app",
        "concurrent-other.web.app",
    ]

    # Consumed manifest is an idempotent no-op and never re-removes domains later added by another app
    state["config"]["authorizedDomains"].append("auth-site.web.app")
    out_noop = io.StringIO()
    assert gcip.run_cli(
        [
            "remove-authorized-domains",
            "--project",
            project,
            "--manifest-file",
            str(manifest_file),
            "--yes",
        ],
        client=client,
        stdout_stream=out_noop,
    ) == 0
    assert json.loads(out_noop.getvalue())["status"] == "noop_empty_delta"
    assert "auth-site.web.app" in state["config"]["authorizedDomains"]


def test_ensure_tenant_rejects_duplicate_emails_enabled(tmp_path: Path) -> None:
    """Fail closed when Identity Platform project config allows duplicate emails."""
    project = "demo-bank-proj"

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants":
            return _FakeResponse(200, {"tenants": []})
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/config":
            return _FakeResponse(
                200,
                {
                    "name": f"projects/{project}/config",
                    "signIn": {"allowDuplicateEmails": True},
                    "authorizedDomains": ["localhost"],
                },
            )
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, session = _make_client(responder, project)
    with pytest.raises(gcip_common.GcipCliError, match="allowDuplicateEmails=true"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(tmp_path / "b.gcip-state.json"),
                "--manifest-file",
                str(tmp_path / "m.gcip-state.json"),
            ],
            client=client,
        )
    assert not any(c.method in ("POST", "PATCH", "DELETE") for c in session.calls)


def test_existing_backup_validation_rejects_empty_malformed_and_wrong_resource(tmp_path: Path) -> None:
    """Verify existing empty, malformed, or wrong-resource backups fail closed before any write."""
    project = "demo-bank-proj"
    manifest_file = tmp_path / "manifest.gcip-state.json"
    client, session = _make_client(lambda _r: _FakeResponse(200, {}), project)

    # 1. Empty config backup
    empty_backup = tmp_path / "empty.gcip-state.json"
    empty_backup.write_text("", encoding="utf-8")
    empty_backup.chmod(0o600)
    with pytest.raises(gcip_common.GcipCliError, match="empty or malformed JSON"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(empty_backup),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )

    # 2. Malformed JSON backup
    bad_json = tmp_path / "bad.gcip-state.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    bad_json.chmod(0o600)
    with pytest.raises(gcip_common.GcipCliError, match="empty or malformed JSON"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(bad_json),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )

    # 3. Backup belonging to a different project
    other_project_backup = tmp_path / "other-proj.gcip-state.json"
    gcip_common.write_private_json(
        other_project_backup,
        {
            "_backup_resource_name": "projects/other-proj-999/config",
            "name": "projects/other-proj-999/config",
        },
    )
    with pytest.raises(gcip_common.GcipCliError, match="bound to resource"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(other_project_backup),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )

    # 4. IAP backup belonging to a different service
    other_service_backup = tmp_path / "other-iap.gcip-state.json"
    other_service_resource = (
        "projects/123456789012/iap_web/cloud_run-europe-west1/services/different-svc"
    )
    gcip_common.write_private_json(
        other_service_backup,
        {
            "_backup_resource_name": other_service_resource,
            "name": other_service_resource,
        },
    )
    with pytest.raises(gcip_common.GcipCliError, match="bound to resource"):
        gcip.run_cli(
            [
                "set-iap-gcip",
                "--project",
                project,
                "--project-number",
                "123456789012",
                "--region",
                "europe-west1",
                "--service",
                "cloudbank",
                "--tenant-id",
                "t-1",
                "--login-page-uri",
                "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
                "--backup-file",
                str(other_service_backup),
            ],
            client=client,
        )
    # 5. Explicitly blank backup path rejected before any API call
    with pytest.raises(gcip_common.GcipCliError, match="--backup-file path must not be blank"):
        gcip.run_cli(
            [
                "set-iap-gcip",
                "--project",
                project,
                "--project-number",
                "123456789012",
                "--region",
                "europe-west1",
                "--service",
                "cloudbank",
                "--tenant-id",
                "t-1",
                "--login-page-uri",
                "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
                "--backup-file",
                "",
            ],
            client=client,
        )
    assert session.calls == []

    # 6. Conflicting resource name returned by API fails closed before writing backup or patching
    mismatch_backup = tmp_path / "mismatch-response.gcip-state.json"

    def mismatch_responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants":
            return _FakeResponse(200, {"tenants": []})
        return _FakeResponse(
            200,
            {
                "name": "projects/different-project-999/config",
                "signIn": {"allowDuplicateEmails": False},
                "authorizedDomains": ["localhost"],
            },
        )

    mismatch_client, mismatch_session = _make_client(mismatch_responder, project)
    with pytest.raises(gcip_common.GcipCliError, match="does not match expected"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(mismatch_backup),
                "--manifest-file",
                str(manifest_file),
            ],
            client=mismatch_client,
        )
    assert not mismatch_backup.exists()
    assert not any(c.method in ("POST", "PATCH", "DELETE") for c in mismatch_session.calls)


def test_unowned_same_display_name_tenant_refused_and_delete_tenant_manifest_guards(
    tmp_path: Path,
) -> None:
    """Verify tenant ownership checks refuse unowned display-name collisions and unsafe manifest deletes."""
    project = "demo-bank-proj"
    backup_file = tmp_path / "backup.gcip-state.json"
    manifest_file = tmp_path / "manifest.gcip-state.json"

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.method == "GET" and req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants":
            return _FakeResponse(
                200,
                {
                    "tenants": [
                        {
                            "name": f"projects/{project}/tenants/other-team-tenant",
                            "displayName": "cloudbank-reviewers",
                        }
                    ]
                },
            )
        if req.method == "GET" and req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants/other-team-tenant":
            return _FakeResponse(
                200,
                {
                    "name": f"projects/{project}/tenants/other-team-tenant",
                    "displayName": "cloudbank-reviewers",
                    "allowPasswordSignup": True,
                    "enableEmailLinkSignin": False,
                    "enableAnonymousUser": False,
                    "client": {"permissions": {"disabledUserSignup": True, "disabledUserDeletion": True}},
                },
            )
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/config":
            return _FakeResponse(
                200,
                {
                    "name": f"projects/{project}/config",
                    "multiTenant": {"allowTenants": True},
                    "signIn": {"allowDuplicateEmails": False},
                    "authorizedDomains": ["localhost", "auth-site.web.app"],
                },
            )
        if req.method in ("PATCH", "DELETE"):
            return _FakeResponse(200, {})
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, session = _make_client(responder, project)
    with pytest.raises(gcip_common.GcipCliError, match="Preexisting unowned tenant"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--display-name",
                "cloudbank-reviewers",
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )
    assert not any(c.method in ("POST", "PATCH", "DELETE") for c in session.calls)

    # Adopt with explicit --tenant-id -> tenant_ownership='reused'
    out = io.StringIO()
    assert gcip.run_cli(
        [
            "ensure-tenant",
            "--project",
            project,
            "--tenant-id",
            "other-team-tenant",
            "--display-name",
            "cloudbank-reviewers",
            "--authorized-domains",
            "auth-site.web.app",
            "--backup-file",
            str(backup_file),
            "--manifest-file",
            str(manifest_file),
        ],
        client=client,
        stdout_stream=out,
    ) == 0
    assert json.loads(out.getvalue())["tenant_ownership"] == "reused"

    # delete-tenant with supplied manifest refuses blank, missing, wrong ID, missing ownership, and unforced reused
    session.calls.clear()
    for blank_manifest in ("", "   "):
        with pytest.raises(gcip_common.GcipCliError, match="--manifest-file path must not be blank"):
            gcip.run_cli(
                ["delete-tenant", "--project", project, "--tenant-id", "other-team-tenant", "--manifest-file", blank_manifest, "--yes"],
                client=client,
            )
    missing_manifest = tmp_path / "does-not-exist.gcip-state.json"
    with pytest.raises(gcip_common.GcipCliError, match="Manifest file not found"):
        gcip.run_cli(
            ["delete-tenant", "--project", project, "--tenant-id", "other-team-tenant", "--manifest-file", str(missing_manifest), "--yes"],
            client=client,
        )

    with pytest.raises(gcip_common.GcipCliError, match="does not match requested"):
        gcip.run_cli(
            ["delete-tenant", "--project", project, "--tenant-id", "different-tenant", "--manifest-file", str(manifest_file), "--yes"],
            client=client,
        )

    no_ownership_manifest = tmp_path / "no-ownership.gcip-state.json"
    gcip_common.write_private_json(
        no_ownership_manifest,
        {"project": project, "tenant_id": "other-team-tenant"},
    )
    with pytest.raises(gcip_common.GcipCliError, match="without valid tenant_ownership"):
        gcip.run_cli(
            ["delete-tenant", "--project", project, "--tenant-id", "other-team-tenant", "--manifest-file", str(no_ownership_manifest), "--yes"],
            client=client,
        )
    with pytest.raises(gcip_common.GcipCliError, match="without valid tenant_ownership"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "auth-site.web.app",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(no_ownership_manifest),
            ],
            client=client,
        )

    with pytest.raises(gcip_common.GcipCliError, match="Refusing to delete reused tenant"):
        gcip.run_cli(
            ["delete-tenant", "--project", project, "--tenant-id", "other-team-tenant", "--manifest-file", str(manifest_file), "--yes"],
            client=client,
        )
    assert not any(c.method == "DELETE" for c in session.calls)

    # Verified matching reused tenant WITH --force-reused succeeds
    assert gcip.run_cli(
        [
            "delete-tenant",
            "--project",
            project,
            "--tenant-id",
            "other-team-tenant",
            "--manifest-file",
            str(manifest_file),
            "--force-reused",
            "--yes",
        ],
        client=client,
        stdout_stream=io.StringIO(),
    ) == 0
    assert any(c.method == "DELETE" and c.url.endswith("/tenants/other-team-tenant") for c in session.calls)


def test_private_file_descriptor_rejects_insecure_executable_symlink_fifo_and_build_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify non-blocking fd validation rejects 0644, 0700, symlinks, FIFOs, and in-context paths."""
    fake_build_root = tmp_path / "cloudbank"
    fake_build_root.mkdir()
    monkeypatch.setattr(gcip, "BUILD_CONTEXT_ROOT", fake_build_root)

    client, session = _make_client(lambda _r: _FakeResponse(200, {}), "demo-bank-proj")

    # 0400 read-only owner file succeeds cleanly
    ro_file = tmp_path / "ro.txt"
    ro_file.write_text("alice@example.com\n", encoding="utf-8")
    ro_file.chmod(0o400)
    assert gcip_common.read_private_file(ro_file, build_context_root=fake_build_root) == "alice@example.com\n"

    # 0644 group/other readable refused
    insecure = tmp_path / "insecure.txt"
    insecure.write_text("alice@example.com\n", encoding="utf-8")
    insecure.chmod(0o644)
    with pytest.raises(gcip_common.GcipCliError, match="Refusing insecure or executable permissions"):
        gcip.run_cli(
            ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email-file", str(insecure)],
            client=client,
        )

    # 0700 owner-executable refused
    executable = tmp_path / "exec.txt"
    executable.write_text("alice@example.com\n", encoding="utf-8")
    executable.chmod(0o700)
    with pytest.raises(gcip_common.GcipCliError, match="Refusing insecure or executable permissions"):
        gcip.run_cli(
            ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email-file", str(executable)],
            client=client,
        )

    # Symlink refused
    valid_target = tmp_path / "valid.txt"
    valid_target.write_text("alice@example.com\n", encoding="utf-8")
    valid_target.chmod(0o600)
    link_file = tmp_path / "link.txt"
    link_file.symlink_to(valid_target)
    with pytest.raises(gcip_common.GcipCliError, match="Refusing symlink"):
        gcip.run_cli(
            ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email-file", str(link_file)],
            client=client,
        )

    # FIFO rejected immediately without blocking
    fifo_path = tmp_path / "named.pipe"
    os.mkfifo(fifo_path, 0o600)
    with pytest.raises(gcip_common.GcipCliError, match="Refusing non-regular file"):
        gcip.run_cli(
            ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email-file", str(fifo_path)],
            client=client,
        )

    # File placed inside cloudbank/ build context refused
    in_context = fake_build_root / "reviewers.txt"
    in_context.write_text("alice@example.com\n", encoding="utf-8")
    in_context.chmod(0o600)
    with pytest.raises(gcip_common.GcipCliError, match="inside Cloud Run build context"):
        gcip.run_cli(
            ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email-file", str(in_context)],
            client=client,
        )
    assert session.calls == []


def test_configure_google_idp_secret_manager_and_redaction() -> None:
    """Verify google.com IdP creation via Secret Manager REST API and zero secret leakage."""
    project = "demo-bank-proj"
    tenant_id = "cloudbank-Ext-AbC12"
    raw_secret = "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lue"

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == (
            f"https://secretmanager.googleapis.com/v1/projects/{project}"
            "/secrets/google-idp-secret/versions/latest:access"
        ):
            encoded = base64.b64encode(raw_secret.encode("utf-8")).decode("ascii")
            return _FakeResponse(200, {"payload": {"data": encoded}})
        if req.method == "GET" and req.url == (
            f"https://identitytoolkit.googleapis.com/v2/projects/{project}"
            f"/tenants/{tenant_id}/defaultSupportedIdpConfigs/google.com"
        ):
            return _FakeResponse(404, {"error": {"message": "NOT_FOUND"}})
        if req.method == "POST" and req.url == (
            f"https://identitytoolkit.googleapis.com/v2/projects/{project}"
            f"/tenants/{tenant_id}/defaultSupportedIdpConfigs"
        ):
            assert req.params == {"idpId": "google.com"}
            assert req.json_body == {
                "enabled": True,
                "clientId": "12345-web.apps.googleusercontent.com",
                "clientSecret": raw_secret,
            }
            return _FakeResponse(200, {"name": f"{req.url}/google.com", "enabled": True})
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, _ = _make_client(responder, project)
    out = io.StringIO()
    assert gcip.run_cli(
        [
            "configure-google-idp",
            "--project",
            project,
            "--tenant-id",
            tenant_id,
            "--client-id",
            "12345-web.apps.googleusercontent.com",
            "--auth-domain",
            "auth-site.web.app",
            "--client-secret-name",
            "google-idp-secret",
        ],
        client=client,
        stdout_stream=out,
    ) == 0
    assert raw_secret not in out.getvalue()
    assert json.loads(out.getvalue())["authorized_redirect_uri"] == "https://auth-site.web.app/__/auth/handler"

    def failing_responder(req: _RecordedRequest) -> _FakeResponse:
        if req.method == "GET":
            return _FakeResponse(200, {"enabled": True})
        return _FakeResponse(
            400,
            {"error": {"message": f"Invalid clientSecret {raw_secret} for reviewer@example.com"}},
        )

    fail_client, _ = _make_client(failing_responder, project)
    with pytest.raises(gcip_rest.GcipApiError) as exc_info:
        gcip.run_cli(
            [
                "configure-google-idp",
                "--project",
                project,
                "--tenant-id",
                tenant_id,
                "--client-id",
                "12345-web.apps.googleusercontent.com",
                "--auth-domain",
                "auth-site.web.app",
                "--client-secret-stdin",
            ],
            client=fail_client,
            stdin_stream=io.StringIO(raw_secret + "\n"),
        )
    assert exc_info.value.error_code == ""
    assert raw_secret not in str(exc_info.value)
    assert "reviewer@example.com" not in str(exc_info.value)


def test_provision_user_fresh_throwaway_password_google_collision_and_send_reset_fallback() -> None:
    """Verify fresh password creation with redacted throwaway password, Google collision refusal, and send-reset fallback."""
    project = "demo-bank-proj"
    tenant_id = "cloudbank-Ext-AbC12"
    accounts: dict[str, dict[str, Any]] = {}
    captured_passwords: list[str] = []
    oob_calls: list[dict[str, Any]] = []

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/config":
            return _FakeResponse(200, {"signIn": {"allowDuplicateEmails": False}})
        assert req.json_body is not None
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts":
            email = req.json_body["email"]
            assert req.json_body["emailVerified"] is False
            if "password" in req.json_body:
                pwd = req.json_body["password"]
                assert isinstance(pwd, str) and len(pwd) >= 32
                captured_passwords.append(pwd)
            if email in accounts:
                return _FakeResponse(400, {"error": {"message": "EMAIL_EXISTS"}})
            uid = f"uid-{len(accounts) + 1}"
            accounts[email] = {"localId": uid, "email": email, "has_password": "password" in req.json_body}
            return _FakeResponse(200, {"localId": uid})
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:lookup":
            email = req.json_body["email"][0]
            if email in accounts:
                return _FakeResponse(200, {"users": [accounts[email]]})
            return _FakeResponse(200, {"users": []})
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:sendOobCode":
            assert req.json_body["requestType"] == "PASSWORD_RESET"
            assert req.json_body["returnOobLink"] is False
            if req.json_body["email"] == "failreset@example.com":
                return _FakeResponse(503, {"error": {"status": "UNAVAILABLE", "message": "SMTP down oobCode=SECRET99"}})
            oob_calls.append(dict(req.json_body))
            return _FakeResponse(200, {"email": req.json_body["email"]})
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, session = _make_client(responder, project)

    # 1. Fresh Email/Password user creation succeeds, triggers returnOobLink=False, and never leaks password or email
    out_fresh = io.StringIO()
    assert gcip.run_cli(
        ["provision-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
        client=client,
        stdin_stream=io.StringIO("fresh.reviewer@example.com\n"),
        stdout_stream=out_fresh,
    ) == 0
    fresh_text = out_fresh.getvalue()
    assert "fresh.reviewer@example.com" not in fresh_text
    assert len(captured_passwords) == 1
    assert captured_passwords[0] not in fresh_text
    assert json.loads(fresh_text)["users"][0] == {
        "masked_email": "f***@***",
        "uid": "uid-1",
        "status": "created",
        "reset_email_sent": True,
    }

    # 2. Pre-provision unverified Google user (no password, no batchCreate)
    out_g = io.StringIO()
    assert gcip.run_cli(
        ["provision-google-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
        client=client,
        stdin_stream=io.StringIO("o'connor@example.com\n"),
        stdout_stream=out_g,
    ) == 0
    assert not any("batchCreate" in c.url for c in session.calls)
    assert accounts["o'connor@example.com"]["has_password"] is False

    # 3. Google provisioning refuses collision on existing account without calling POST /accounts
    session.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="Refusing collision"):
        gcip.run_cli(
            ["provision-google-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
            client=client,
            stdin_stream=io.StringIO("o'connor@example.com\n"),
        )
    assert not any(c.url.endswith("/accounts") for c in session.calls)

    # 4. Running provision-user on existing Google user leaves it untouched (reset_email_sent: False)
    oob_before = len(oob_calls)
    out_p = io.StringIO()
    assert gcip.run_cli(
        ["provision-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
        client=client,
        stdin_stream=io.StringIO("o'connor@example.com\n"),
        stdout_stream=out_p,
    ) == 0
    assert json.loads(out_p.getvalue())["users"][0] == {
        "masked_email": "o***@***",
        "uid": "uid-2",
        "status": "already_exists",
        "reset_email_sent": False,
    }
    assert len(oob_calls) == oob_before

    # 5. Operator explicitly triggers password fallback via send-reset
    out_r = io.StringIO()
    assert gcip.run_cli(
        ["send-reset", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
        client=client,
        stdin_stream=io.StringIO("o'connor@example.com\n"),
        stdout_stream=out_r,
    ) == 0
    assert oob_calls[-1]["email"] == "o'connor@example.com"
    assert "o'connor@example.com" not in out_r.getvalue()

    # 6. Partial failure prints masked send-reset retry hint without leaking email or oobCode
    with pytest.raises(gcip_common.GcipCliError) as exc_info:
        gcip.run_cli(
            ["provision-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin"],
            client=client,
            stdin_stream=io.StringIO("failreset@example.com\n"),
        )
    msg = str(exc_info.value)
    assert "send-reset" in msg
    assert "f***@***" in msg
    assert "failreset@example.com" not in msg
    assert "SECRET99" not in msg


def test_list_disable_delete_user_and_delete_tenant_routes_and_yes_gates() -> None:
    """Verify paginated user masking, UID/email lookup, and --yes gating across destructive commands."""
    project = "demo-bank-proj"
    tenant_id = "cloudbank-Ext-AbC12"

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:batchGet":
            if req.params and req.params.get("nextPageToken") == "p2":
                return _FakeResponse(
                    200,
                    {
                        "users": [
                            {
                                "localId": "u2",
                                "email": "bob@example.com",
                                "emailVerified": False,
                                "disabled": True,
                                "providerUserInfo": [{"providerId": "google.com"}],
                            }
                        ]
                    },
                )
            return _FakeResponse(
                200,
                {
                    "users": [
                        {
                            "localId": "u1",
                            "email": "alice@example.com",
                            "emailVerified": True,
                            "disabled": False,
                            "providerUserInfo": [{"providerId": "password"}],
                        }
                    ],
                    "nextPageToken": "p2",
                },
            )
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:lookup":
            return _FakeResponse(200, {"users": [{"localId": "u1"}]})
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:update":
            assert req.json_body == {"localId": "u1", "disableUser": True}
            return _FakeResponse(200, {"localId": "u1"})
        if req.url == f"https://identitytoolkit.googleapis.com/v1/projects/{project}/tenants/{tenant_id}/accounts:delete":
            assert req.json_body == {"localId": "u1"}
            return _FakeResponse(200, {})
        if req.method == "DELETE" and req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants/{tenant_id}":
            return _FakeResponse(200, {})
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, _ = _make_client(responder, project)
    out = io.StringIO()
    assert gcip.run_cli(
        ["list-users", "--project", project, "--tenant-id", tenant_id],
        client=client,
        stdout_stream=out,
    ) == 0
    assert "alice@example.com" not in out.getvalue()
    assert "bob@example.com" not in out.getvalue()
    users = json.loads(out.getvalue())["users"]
    assert [u["uid"] for u in users] == ["u1", "u2"]
    assert [u["masked_email"] for u in users] == ["a***@***", "b***@***"]

    for cmd in (
        ["disable-user", "--project", project, "--tenant-id", tenant_id, "--uid", "u1"],
        ["delete-user", "--project", project, "--tenant-id", tenant_id, "--uid", "u1"],
        ["delete-tenant", "--project", project, "--tenant-id", tenant_id],
    ):
        with pytest.raises(gcip_common.GcipCliError, match="requires --yes"):
            gcip.run_cli(cmd, client=client, stdin_stream=io.StringIO(""))

    assert gcip.run_cli(
        ["disable-user", "--project", project, "--tenant-id", tenant_id, "--email-stdin", "--yes"],
        client=client,
        stdin_stream=io.StringIO("alice@example.com\n"),
        stdout_stream=io.StringIO(),
    ) == 0
    assert gcip.run_cli(
        ["delete-user", "--project", project, "--tenant-id", tenant_id, "--uid", "u1", "--yes"],
        client=client,
        stdout_stream=io.StringIO(),
    ) == 0
    assert gcip.run_cli(
        ["delete-tenant", "--project", project, "--tenant-id", tenant_id, "--yes"],
        client=client,
        stdout_stream=io.StringIO(),
    ) == 0


def test_iap_gcip_scoped_mask_workforce_refusal_clobber_detection_and_confirmation(tmp_path: Path) -> None:
    """Verify literal IAP v1 URL/mask, Workforce refusal, unrelated-field clobber detection, and project_number confirmation."""
    project = "demo-bank-proj"
    project_number = "123456789012"
    region = "europe-west1"
    service = "cloudbank"
    tenant_id = "cloudbank-Ext-AbC12"
    login_uri = "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345"
    expected_name = f"projects/{project_number}/iap_web/cloud_run-{region}/services/{service}"
    expected_url = f"https://iap.googleapis.com/v1/{expected_name}:iapSettings"
    expected_mask = (
        "iapSettings.accessSettings.gcipSettings.tenantIds,"
        "iapSettings.accessSettings.gcipSettings.loginPageUri"
    )

    iap_state: dict[str, Any] = {
        "name": expected_name,
        "accessSettings": {
            "oauthSettings": {
                "clientId": "custom-client.apps.googleusercontent.com",
                "clientSecretSha256": "deadbeef1234567890",
            },
            "corsSettings": {"allowHttpOptions": True},
        },
        "applicationSettings": {"cookieDomain": "example.com"},
    }

    def responder(req: _RecordedRequest) -> _FakeResponse:
        assert req.url == expected_url
        if req.method == "GET":
            return _FakeResponse(200, json.loads(json.dumps(iap_state)))
        if req.method == "PATCH":
            assert req.params == {"updateMask": expected_mask}
            assert req.json_body is not None
            assert req.json_body["name"] == expected_name
            assert set(req.json_body["accessSettings"].keys()) == {"gcipSettings"}
            iap_state["accessSettings"]["gcipSettings"] = dict(
                req.json_body["accessSettings"]["gcipSettings"]
            )
            return _FakeResponse(200, json.loads(json.dumps(iap_state)))
        raise AssertionError(f"Unexpected {req.method}")

    client, _ = _make_client(responder, project)
    backup_file = tmp_path / "iap-before.gcip-state.json"

    assert gcip.run_cli(
        [
            "set-iap-gcip",
            "--project",
            project,
            "--project-number",
            project_number,
            "--region",
            region,
            "--service",
            service,
            "--tenant-id",
            tenant_id,
            "--login-page-uri",
            login_uri,
            "--backup-file",
            str(backup_file),
        ],
        client=client,
        stdout_stream=io.StringIO(),
    ) == 0
    assert _mode_bits(backup_file) == 0o600
    assert iap_state["accessSettings"]["oauthSettings"]["clientSecretSha256"] == "deadbeef1234567890"

    with pytest.raises(gcip_common.GcipCliError, match=f"project_number '{project_number}'"):
        gcip.run_cli(
            [
                "clear-iap-gcip",
                "--project",
                project,
                "--project-number",
                project_number,
                "--region",
                region,
                "--service",
                service,
            ],
            client=client,
            stdin_stream=io.StringIO(""),
        )

    assert gcip.run_cli(
        [
            "clear-iap-gcip",
            "--project",
            project,
            "--project-number",
            project_number,
            "--region",
            region,
            "--service",
            service,
            "--yes",
        ],
        client=client,
        stdout_stream=io.StringIO(),
    ) == 0
    assert iap_state["accessSettings"]["oauthSettings"]["clientSecretSha256"] == "deadbeef1234567890"

    # Incompatible workforceIdentitySettings aborts before PATCH
    iap_state["accessSettings"]["workforceIdentitySettings"] = {"workforcePools": ["pool-1"]}
    with pytest.raises(gcip_common.GcipCliError, match="workforceIdentitySettings"):
        gcip.run_cli(
            [
                "set-iap-gcip",
                "--project",
                project,
                "--project-number",
                project_number,
                "--region",
                region,
                "--service",
                service,
                "--tenant-id",
                tenant_id,
                "--login-page-uri",
                login_uri,
            ],
            client=client,
        )

    # Read-back detects unexpected clobbering of oauthSettings.clientSecretSha256
    del iap_state["accessSettings"]["workforceIdentitySettings"]
    get_count = 0

    def clobber_responder(req: _RecordedRequest) -> _FakeResponse:
        nonlocal get_count
        if req.method == "GET":
            get_count += 1
            snapshot = json.loads(json.dumps(iap_state))
            if get_count == 2:
                snapshot["accessSettings"]["gcipSettings"] = {
                    "tenantIds": [tenant_id],
                    "loginPageUri": login_uri,
                }
                snapshot["accessSettings"]["oauthSettings"]["clientSecretSha256"] = "clobbered"
            return _FakeResponse(200, snapshot)
        return _FakeResponse(200, iap_state)

    clobber_client, _ = _make_client(clobber_responder, project)
    with pytest.raises(gcip_common.GcipCliError, match="oauth_client_secret_sha256"):
        gcip.run_cli(
            [
                "set-iap-gcip",
                "--project",
                project,
                "--project-number",
                project_number,
                "--region",
                region,
                "--service",
                service,
                "--tenant-id",
                tenant_id,
                "--login-page-uri",
                login_uri,
            ],
            client=clobber_client,
        )


def test_forbidden_private_argv_symlink_write_redirect_3xx_and_credential_redaction(
    tmp_path: Path,
) -> None:
    """Verify private CLI flag refusal, symlink write protection, 3xx failure, and credential/network redaction."""
    for forbidden in (
        ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email", "a@example.com"],
        ["provision-user", "--project", "demo-bank-proj", "--tenant-id", "t1", "--email=a@example.com"],
        ["configure-google-idp", "--project", "demo-bank-proj", "--tenant-id", "t1", "--client-secret=raw"],
    ):
        with pytest.raises(gcip_common.GcipCliError, match="forbidden CLI flag") as exc_f:
            gcip.run_cli(forbidden)
        assert "a@example.com" not in str(exc_f.value)
        assert "=raw" not in str(exc_f.value)

    real_file = tmp_path / "target.json"
    real_file.write_text("{}", encoding="utf-8")
    link = tmp_path / "symlink.json"
    link.symlink_to(real_file)
    with pytest.raises(gcip_common.GcipCliError, match="symlink"):
        gcip_common.write_private_json(link, {"k": "v"})

    client_302, _ = _make_client(lambda _r: _FakeResponse(302, None, reason="Found"), "demo-bank-proj")
    with pytest.raises(gcip_rest.GcipApiError) as exc_302:
        client_302.request_json("PATCH", "https://iap.googleapis.com/v1/projects/1/iap_web:iapSettings")
    assert exc_302.value.status_code == 302
    assert exc_302.value.error_code == "UNEXPECTED_REDIRECT"

    bad_cred_client = gcip_rest.GcpRestClient(
        quota_project="demo-bank-proj",
        token_provider=lambda: (_ for _ in ()).throw(
            RuntimeError(f"refresh failed token={_FAKE_LEAK_TOKEN}")
        ),
    )
    with pytest.raises(gcip_common.GcipCliError) as exc_cred:
        bad_cred_client.request_json("GET", "https://iap.googleapis.com/v1/projects/1/iap_web:iapSettings")
    assert _FAKE_LEAK_TOKEN not in str(exc_cred.value)
    assert "Credential provider failed" in str(exc_cred.value)

    def exploding_responder(_r: _RecordedRequest) -> _FakeResponse:
        raise requests.ConnectionError(
            f"Timeout carrying Bearer {_FAKE_BEARER_TOKEN} and pw-secret for bob@example.com"
        )

    client_net, _ = _make_client(exploding_responder, "demo-bank-proj")
    with pytest.raises(gcip_common.GcipCliError) as exc_net:
        client_net.request_json(
            "POST",
            "https://identitytoolkit.googleapis.com/v1/projects/demo-bank-proj/tenants/t1/accounts",
            json_body={"email": "bob@example.com"},
            sensitive_values=("bob@example.com", "pw-secret"),
        )
    assert _FAKE_BEARER_TOKEN not in str(exc_net.value)
    assert "pw-secret" not in str(exc_net.value)
    assert "bob@example.com" not in str(exc_net.value)


def test_cross_step_validator_parity_with_proxy_iap() -> None:
    """Verify gcip_common reuses the single-source proxy.gcip_validators module."""
    from proxy import gcip_validators

    assert gcip_common.is_valid_email is gcip_validators.is_valid_email
    assert gcip_common.is_valid_domain is gcip_validators.is_valid_domain
    assert gcip_common.ALLOWED_GCIP_PROVIDERS is gcip_validators.ALLOWED_GCIP_PROVIDERS
    assert gcip_common._TENANT_ID_RE is gcip_validators.GCIP_TENANT_ID_RE
    assert gcip_common._GCP_PROJECT_ID_RE is gcip_validators.GCP_PROJECT_ID_RE

    for email in (
        "alice@example.com",
        "o'connor@example.co.uk",
        "first.last+tag@sub.example.org",
    ):
        assert gcip_common.is_valid_email(email) is True
    for bad_email in (
        "",
        "no-at-sign",
        ".leadingdot@example.com",
        "trailingdot.@example.com",
        "double..dot@example.com",
        "wild*@example.com",
        "user@*.example.com",
        "user@localhost",
        "a@b@example.com",
    ):
        assert gcip_common.is_valid_email(bad_email) is False

    assert gcip_common.parse_provider_csv(None) == ["password", "google.com"]
    with pytest.raises(gcip_common.GcipCliError, match="must not be empty"):
        gcip_common.parse_provider_csv("")
    with pytest.raises(gcip_common.GcipCliError, match="Invalid GCIP provider"):
        gcip_common.parse_provider_csv("password,")
    with pytest.raises(gcip_common.GcipCliError, match="Invalid domain entry"):
        gcip_common.parse_domain_csv("example.com,")


def test_rejected_domain_patch_reconciles_uncommitted_intent_and_rejects_legacy_pending(
    tmp_path: Path,
) -> None:
    """Verify rejected PATCH reverts uncommitted domains, retries reconcile live state, and legacy pending fails closed."""
    project = "demo-bank-proj"
    backup_file = tmp_path / "backup.gcip-state.json"
    manifest_file = tmp_path / "manifest.gcip-state.json"
    patch_behavior = {"mode": "reject_400"}
    state: dict[str, Any] = {
        "config": {
            "name": f"projects/{project}/config",
            "multiTenant": {"allowTenants": True},
            "signIn": {"allowDuplicateEmails": False},
            "authorizedDomains": ["localhost"],
        },
        "tenants": {},
    }

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/config":
            if req.method == "GET":
                return _FakeResponse(200, json.loads(json.dumps(state["config"])))
            if req.method == "PATCH":
                if patch_behavior["mode"] == "reject_400":
                    return _FakeResponse(400, {"error": {"status": "INVALID_ARGUMENT", "message": "BAD_DOMAIN"}})
                if patch_behavior["mode"] == "network_timeout":
                    raise requests.ConnectionError("transient network drop")
                assert req.json_body is not None
                state["config"]["authorizedDomains"] = list(req.json_body["authorizedDomains"])
                return _FakeResponse(200, json.loads(json.dumps(state["config"])))
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants":
            if req.method == "GET":
                return _FakeResponse(200, {"tenants": list(state["tenants"].values())})
            if req.method == "POST":
                assert req.json_body is not None
                tenant = {"name": f"projects/{project}/tenants/t-ok-01", **req.json_body}
                state["tenants"]["t-ok-01"] = tenant
                return _FakeResponse(200, tenant)
        if req.url == f"https://identitytoolkit.googleapis.com/v2/projects/{project}/tenants/t-ok-01":
            if req.method == "GET":
                return _FakeResponse(200, state["tenants"]["t-ok-01"])
            if req.method == "PATCH":
                assert req.json_body is not None
                state["tenants"]["t-ok-01"].update(req.json_body)
                return _FakeResponse(200, state["tenants"]["t-ok-01"])
        raise AssertionError(f"Unexpected {req.method} {req.url}")

    client, _ = _make_client(responder, project)

    # 1. Definite HTTP 400 rejection reverts uncommitted 'a.example.com' from the manifest immediately.
    with pytest.raises(gcip_rest.GcipApiError):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "a.example.com",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )
    assert json.loads(manifest_file.read_text(encoding="utf-8"))["added_authorized_domains"] == []

    # 2. Ambiguous network drop preserves 'a.example.com' for crash safety, then a retry for 'b.example.com'
    #    reconciles against live config (where 'a.example.com' is absent) so 'a.example.com' is dropped.
    patch_behavior["mode"] = "network_timeout"
    with pytest.raises(gcip_common.GcipCliError, match="HTTP request failed"):
        gcip.run_cli(
            [
                "ensure-tenant",
                "--project",
                project,
                "--authorized-domains",
                "a.example.com",
                "--backup-file",
                str(backup_file),
                "--manifest-file",
                str(manifest_file),
            ],
            client=client,
        )
    assert json.loads(manifest_file.read_text(encoding="utf-8"))["added_authorized_domains"] == ["a.example.com"]

    patch_behavior["mode"] = "ok"
    out = io.StringIO()
    assert gcip.run_cli(
        [
            "ensure-tenant",
            "--project",
            project,
            "--authorized-domains",
            "b.example.com",
            "--backup-file",
            str(backup_file),
            "--manifest-file",
            str(manifest_file),
        ],
        client=client,
        stdout_stream=out,
    ) == 0
    assert json.loads(manifest_file.read_text(encoding="utf-8"))["added_authorized_domains"] == ["b.example.com"]

    # Another deployment later adds 'a.example.com'; our teardown must remove ONLY 'b.example.com' and preserve 'a.example.com'.
    state["config"]["authorizedDomains"].append("a.example.com")
    out_rem = io.StringIO()
    assert gcip.run_cli(
        [
            "remove-authorized-domains",
            "--project",
            project,
            "--manifest-file",
            str(manifest_file),
            "--yes",
        ],
        client=client,
        stdout_stream=out_rem,
    ) == 0
    assert state["config"]["authorizedDomains"] == ["localhost", "a.example.com"]

    # 3. Non-empty legacy pending_authorized_domains fails closed before any mutation.
    legacy_manifest = tmp_path / "legacy.gcip-state.json"
    gcip_common.write_private_json(
        legacy_manifest,
        {
            "project": project,
            "tenant_id": "t-ok-01",
            "tenant_ownership": "created",
            "added_authorized_domains": [],
            "pending_authorized_domains": ["stale-pending.web.app"],
        },
    )
    with pytest.raises(gcip_common.GcipCliError, match="legacy 'pending_authorized_domains'"):
        gcip.run_cli(
            [
                "remove-authorized-domains",
                "--project",
                project,
                "--manifest-file",
                str(legacy_manifest),
                "--yes",
            ],
            client=client,
        )


def test_run_subprocess_requires_capture_for_sensitive_values_and_redacts_child_output() -> None:
    """Verify run_subprocess rejects uncaptured sensitive calls, redacts stderr, and hides stdout on failure."""
    secret = "super-secret-oauth-value"
    with pytest.raises(ValueError, match="requires capture=True"):
        gcip_common.run_subprocess(
            [sys.executable, "-c", "print('ok')"],
            capture=False,
            sensitive_values=(secret,),
        )

    # Failing child that prints secret to stdout and stderr must not leak secret in raised error.
    with pytest.raises(gcip_common.GcipCliError) as exc_info:
        gcip_common.run_subprocess(
            [
                sys.executable,
                "-c",
                "import sys; s = sys.stdin.read(); sys.stdout.write('OUT_' + 'MARKER=' + s); "
                "sys.stderr.write('ERR secret=' + s + ' alice@example.com'); sys.exit(2)",
            ],
            stdin_text=secret,
            capture=True,
            sensitive_values=(secret,),
        )
    msg = str(exc_info.value)
    assert secret not in msg
    assert "alice@example.com" not in msg
    assert "OUT_MARKER" not in msg
    assert "[REDACTED]" in msg
    assert "[REDACTED_EMAIL]" in msg

    # Failing child emitting secret ONLY on stdout must not dump stdout into error detail.
    with pytest.raises(gcip_common.GcipCliError) as exc_stdout_only:
        gcip_common.run_subprocess(
            [
                sys.executable,
                "-c",
                "import sys; s = sys.stdin.read(); sys.stdout.write('TOK_' + 'LEAK=' + s); sys.exit(3)",
            ],
            stdin_text=secret,
            capture=True,
            sensitive_values=(secret,),
        )
    assert secret not in str(exc_stdout_only.value)
    assert "TOK_LEAK" not in str(exc_stdout_only.value)


def test_gcp_rest_client_caches_adc_credentials_and_refreshes_with_explicit_timeout() -> None:
    """Verify GcpRestClient passes the bounded-timeout transport into ADC discovery and refreshes."""
    from unittest.mock import MagicMock, patch

    class _FakeAdcCreds:
        def __init__(self, *, token: str | None = None, expired: bool = True) -> None:
            self.token: str | None = token
            self.expired = expired
            self.refresh_calls = 0

        def refresh(self, request: Any) -> None:
            self.refresh_calls += 1
            request("https://oauth2.googleapis.com/token", method="POST")
            self.token = f"{_OAUTH_TEST_PREFIX}tok-{self.refresh_calls}"
            self.expired = False

    creds = _FakeAdcCreds()
    fake_http_session = MagicMock()
    fake_http_session.request.return_value = MagicMock(status_code=200, headers={}, content=b"ok")
    api_session = _FakeSession(responder=lambda _r: _FakeResponse(200, {"ok": True}))
    discovery_requests: list[Any] = []

    def fake_default(*, scopes: Any = None, request: Any = None) -> tuple[_FakeAdcCreds, str]:
        assert scopes == [gcip_rest.CLOUD_PLATFORM_SCOPE]
        assert request is not None
        discovery_requests.append(request)
        # Simulate external-account discovery calling the supplied transport before returning.
        request("https://metadata.example.invalid/project", method="GET")
        return creds, "demo-bank-proj"

    with (
        patch("gcip_rest.google.auth.default", side_effect=fake_default) as mock_default,
        patch(
            "google.auth.transport.requests.requests.Session",
            return_value=fake_http_session,
        ) as session_cls,
    ):
        client = gcip_rest.GcpRestClient(
            quota_project="demo-bank-proj",
            session=api_session,  # type: ignore[arg-type]
            timeout=12.5,
        )
        # First call discovers ADC (using bounded request) and refreshes once with explicit 12.5s timeout.
        assert client.request_json("GET", "https://iap.googleapis.com/v1/x") == {"ok": True}
        # Second call reuses the cached credentials and token with zero extra discovery/refresh.
        assert client.request_json("GET", "https://iap.googleapis.com/v1/y") == {"ok": True}
        assert mock_default.call_count == 1
        assert creds.refresh_calls == 1
        assert session_cls.call_count == 1

        # Expiry triggers a single refresh reusing the same cached _TimedAuthRequest session.
        creds.expired = True
        assert client.request_json("GET", "https://iap.googleapis.com/v1/z") == {"ok": True}
        assert mock_default.call_count == 1
        assert creds.refresh_calls == 2
        assert session_cls.call_count == 1

    assert [c.headers["Authorization"] for c in api_session.calls] == [
        f"Bearer {_OAUTH_TEST_PREFIX}tok-1",
        f"Bearer {_OAUTH_TEST_PREFIX}tok-1",
        f"Bearer {_OAUTH_TEST_PREFIX}tok-2",
    ]
    # 1 discovery GET + 2 token POST refreshes, all carrying timeout=12.5 on one Session.
    assert fake_http_session.request.call_count == 3
    assert fake_http_session.request.call_args_list[0].args[:2] == (
        "GET",
        "https://metadata.example.invalid/project",
    )
    assert fake_http_session.request.call_args_list[0].kwargs["timeout"] == 12.5
    for call in fake_http_session.request.call_args_list[1:]:
        assert call.args[:2] == ("POST", "https://oauth2.googleapis.com/token")
        assert call.kwargs["timeout"] == 12.5

    # Discovery returning an already-valid token requires zero extra refresh calls.
    fresh_creds = _FakeAdcCreds(token=f"{_OAUTH_TEST_PREFIX}already-valid", expired=False)
    fresh_http = MagicMock()
    fresh_http.request.return_value = MagicMock(status_code=200, headers={}, content=b"ok")
    fresh_api = _FakeSession(responder=lambda _r: _FakeResponse(200, {"ok": True}))

    def fake_default_valid(*, scopes: Any = None, request: Any = None) -> tuple[_FakeAdcCreds, str]:
        assert request is not None
        request("https://metadata.example.invalid/project", method="GET")
        return fresh_creds, "demo-bank-proj"

    with (
        patch("gcip_rest.google.auth.default", side_effect=fake_default_valid) as mock_valid_default,
        patch(
            "google.auth.transport.requests.requests.Session",
            return_value=fresh_http,
        ),
    ):
        valid_client = gcip_rest.GcpRestClient(
            quota_project="demo-bank-proj",
            session=fresh_api,  # type: ignore[arg-type]
            timeout=9.0,
        )
        assert valid_client.request_json("GET", "https://iap.googleapis.com/v1/w") == {"ok": True}
        assert mock_valid_default.call_count == 1
        assert fresh_creds.refresh_calls == 0
    assert fresh_http.request.call_count == 1
    assert fresh_http.request.call_args.kwargs["timeout"] == 9.0
    assert fresh_api.calls[0].headers["Authorization"] == f"Bearer {_OAUTH_TEST_PREFIX}already-valid"


def test_unified_backup_format_and_direct_python_entrypoints(tmp_path: Path) -> None:
    """Verify backups always bind _backup_resource_name and direct Python calls avoid Namespace/StringIO shims."""
    project = "demo-bank-proj"
    backup_file = tmp_path / "iap-backup.gcip-state.json"
    resource_name = "projects/123456789012/iap_web/cloud_run-europe-west1/services/cloudbank"
    iap_url = f"https://iap.googleapis.com/v1/{resource_name}:iapSettings"

    iap_state: dict[str, Any] = {
        "name": resource_name,
        "accessSettings": {"gcipSettings": {}},
    }

    def responder(req: _RecordedRequest) -> _FakeResponse:
        if req.url == iap_url and req.method == "GET":
            return _FakeResponse(200, json.loads(json.dumps(iap_state)))
        if req.url == iap_url and req.method == "PATCH":
            assert req.json_body is not None
            iap_state["accessSettings"]["gcipSettings"] = dict(
                req.json_body["accessSettings"]["gcipSettings"]
            )
            return _FakeResponse(200, json.loads(json.dumps(iap_state)))
        if req.url.endswith("/defaultSupportedIdpConfigs/google.com") and req.method == "GET":
            return _FakeResponse(404, {})
        if req.url.endswith("/defaultSupportedIdpConfigs") and req.method == "POST":
            return _FakeResponse(200, {"name": f"{req.url}/google.com"})
        raise AssertionError(f"Unexpected request: {req.method} {req.url}")

    client, session = _make_client(responder, project)
    res = gcip.set_iap_gcip(
        client,
        project=project,
        project_number="123456789012",
        region="europe-west1",
        service="cloudbank",
        tenant_id="tenant-A1",
        login_page_uri="https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
        backup_file=backup_file,
    )
    assert res["gcip_enabled"] is True
    saved_backup = json.loads(backup_file.read_text(encoding="utf-8"))
    # Even when live payload already carries matching "name", _backup_resource_name is always written.
    assert saved_backup["_backup_resource_name"] == resource_name

    # A backup missing _backup_resource_name fails closed even if "name" matches.
    unbound_backup = tmp_path / "unbound-backup.gcip-state.json"
    gcip_common.write_private_json(unbound_backup, {"name": resource_name})
    with pytest.raises(gcip_common.GcipCliError, match="bound to resource"):
        gcip.set_iap_gcip(
            client,
            project=project,
            project_number="123456789012",
            region="europe-west1",
            service="cloudbank",
            tenant_id="tenant-A1",
            login_page_uri="https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
            backup_file=unbound_backup,
        )

    # Direct configure_google_idp accepts client_secret_value cleanly and rejects blank/conflicting sources.
    idp_res = gcip.configure_google_idp(
        client,
        project=project,
        tenant_id="tenant-A1",
        client_id="12345.apps.googleusercontent.com",
        auth_domain="auth-site.web.app",
        client_secret_value="direct-secret-val",
    )
    assert idp_res["action"] == "created"
    assert session.calls[-1].json_body == {
        "enabled": True,
        "clientId": "12345.apps.googleusercontent.com",
        "clientSecret": "direct-secret-val",
    }
    with pytest.raises(gcip_common.GcipCliError, match="Empty OAuth client secret"):
        gcip.configure_google_idp(
            client,
            project=project,
            tenant_id="tenant-A1",
            client_id="12345.apps.googleusercontent.com",
            auth_domain="auth-site.web.app",
            client_secret_value="   ",
        )
    with pytest.raises(gcip_common.GcipCliError, match="Specify exactly one"):
        gcip.configure_google_idp(
            client,
            project=project,
            tenant_id="tenant-A1",
            client_id="12345.apps.googleusercontent.com",
            auth_domain="auth-site.web.app",
            client_secret_value="direct-secret-val",
            client_secret_name="oauth-sec",
        )

    # Direct Python delete_tenant fails closed when manifest_file is None without explicit opt-in.
    calls_before_delete = len(session.calls)
    with pytest.raises(gcip_common.GcipCliError, match="requires manifest_file"):
        gcip.delete_tenant(
            client,
            project=project,
            tenant_id="tenant-A1",
            manifest_file=None,
            assume_yes=True,
        )
    assert len(session.calls) == calls_before_delete

    # Sequence authorized_domains with embedded newline is rejected identically to CLI CSV parsing.
    with pytest.raises(gcip_common.GcipCliError, match="control characters"):
        gcip.ensure_tenant(
            client,
            project=project,
            display_name="reviewers",
            authorized_domains=("auth-site.web.app\n",),
            backup_file=tmp_path / "b.json",
            manifest_file=tmp_path / "m.json",
        )

    # Invalid tenant_id on send-reset fails before reading stdin.
    unread_stdin = io.StringIO("reviewer@example.com\n")
    with pytest.raises(gcip_common.GcipCliError, match="Invalid Identity Platform tenant ID"):
        gcip.run_cli(
            ["send-reset", "--project", project, "--tenant-id", "bad/tenant", "--email-stdin"],
            client=client,
            stdin_stream=unread_stdin,
        )
    assert unread_stdin.tell() == 0


def test_validate_gcip_policy_deduplicates_and_validates_inputs() -> None:
    """Verify shared gcip_common.validate_gcip_policy normalizes emails, domains, and providers."""
    policy = gcip_common.validate_gcip_policy(
        project_id="demo-bank-proj",
        tenant_id=None,
        login_page_uri="https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
        allowed_emails=("Alice@Example.com", "alice@example.com"),
        denied_emails=("Bob@Example.com",),
        allowed_domains=("Example.ORG", "example.org"),
        allowed_providers=("PASSWORD", "google.com"),
        require_tenant_id=False,
    )
    assert policy == {
        "gcip_project_id": "demo-bank-proj",
        "gcip_tenant_id": "",
        "gcip_login_page_uri": "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
        "allowed_emails": ["alice@example.com"],
        "allowed_domains": ["example.org"],
        "denied_emails": ["bob@example.com"],
        "allowed_providers": ["password", "google.com"],
    }
    with pytest.raises(gcip_common.GcipCliError, match="Allowed providers must not be empty"):
        gcip_common.validate_gcip_policy(
            project_id="demo-bank-proj",
            tenant_id="tenant-1",
            login_page_uri="https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345",
            allowed_emails=("alice@example.com",),
            allowed_providers=(),
        )
