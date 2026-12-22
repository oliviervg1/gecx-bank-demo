"""Cross-contract tests for ``cloudbank/scripts/deploy_gcip_iap.py`` using real ``manage_gcip_users``."""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CLOUDBANK_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy_gcip_iap as orch  # noqa: E402
import gcip_common  # noqa: E402
import gcip_rest  # noqa: E402
import manage_gcip_users as gcip_mgr  # noqa: E402

VALID_SA = "cloudbank-proxy@test-bank-proj.iam.gserviceaccount.com"
VALID_API_KEY = "AIzaSyFakePublicWebKey987654"
VALID_OAUTH_CLIENT = "123456789012-abc123def456.apps.googleusercontent.com"
PROJECT = "test-bank-proj"
PROJECT_NUMBER = "123456789012"


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.reason = "OK" if 200 <= status_code < 300 else "ERROR"

    def json(self) -> dict[str, Any]:
        assert self._payload is not None
        return self._payload


class _FakeCloudBackend:
    """Offline fake GCP REST + CLI backend that executes the REAL ``manage_gcip_users.run_cli``."""

    def __init__(
        self,
        *,
        service_exists: bool = True,
        service_uid: str = "svc-uid-orig-001",
        service_rev: str = "cloudbank-00001",
        live_run_invokers: list[str] | None = None,
        live_iap_iam_bindings: list[dict[str, Any]] | None = None,
        ingress_policy: dict[str, Any] | None = None,
        initial_sites: list[str] | None = None,
        initial_domains: list[str] | None = None,
        preexisting_tenants: dict[str, dict[str, Any]] | None = None,
        fail_google_email_once: str = "",
        fail_tenant_readback_once: bool = False,
        fail_delete_tenant_once: bool = False,
        fail_clear_iap_once: bool = False,
        fail_google_idp: bool = False,
        fail_auth_ui_build: bool = False,
        appear_service_during_auth_ui: bool = False,
        fail_iam_rollback: bool = False,
        fail_gcip_deploy: bool = False,
        mutate_iap_on_gcip_fail: bool = False,
        drop_principal_on_iam_restore: bool = False,
        alter_condition_on_iam_restore: bool = False,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.service_exists = service_exists
        self.service_uid = service_uid
        self.service_rev = service_rev
        self.live_run_invokers = list(
            live_run_invokers
            if live_run_invokers is not None
            else [f"serviceAccount:service-{PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com"]
        )
        self.live_iap_iam_bindings: list[dict[str, Any]] = (
            list(live_iap_iam_bindings)
            if live_iap_iam_bindings is not None
            else [{"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com"]}]
        )
        self.ingress_policy = (
            ingress_policy
            if ingress_policy is not None
            else {"constraint": "constraints/run.allowedIngress"}
        )
        self.sites: set[str] = set(initial_sites or [])
        self.config: dict[str, Any] = {
            "name": f"projects/{PROJECT_NUMBER}/config",
            "multiTenant": {"allowTenants": bool(preexisting_tenants)},
            "signIn": {"allowDuplicateEmails": False},
            "authorizedDomains": list(initial_domains or ["localhost"]),
        }
        self.tenants: dict[str, dict[str, Any]] = dict(preexisting_tenants or {})
        self.tenant_idps: dict[str, dict[str, dict[str, Any]]] = {}
        self.accounts: dict[str, dict[str, dict[str, Any]]] = {tid: {} for tid in self.tenants}
        self.iap_settings: dict[str, dict[str, Any]] = {}
        self.secrets: dict[str, str] = {"oauth-web-secret": "GOCSPX-fake-secret-from-sm"}
        self.fail_google_email_once = fail_google_email_once
        self.fail_tenant_readback_once = fail_tenant_readback_once
        self.fail_delete_tenant_once = fail_delete_tenant_once
        self.fail_clear_iap_once = fail_clear_iap_once
        self.fail_google_idp = fail_google_idp
        self.fail_auth_ui_build = fail_auth_ui_build
        self.appear_service_during_auth_ui = appear_service_during_auth_ui
        self.fail_iam_rollback = fail_iam_rollback
        self.fail_gcip_deploy = fail_gcip_deploy
        self.mutate_iap_on_gcip_fail = mutate_iap_on_gcip_fail
        self.drop_principal_on_iam_restore = drop_principal_on_iam_restore
        self.alter_condition_on_iam_restore = alter_condition_on_iam_restore
        self._uid_counter = 0
        self._tenant_counter = 0

    def _rest_session(self) -> Any:
        backend = self

        class _Session:
            def request(
                self,
                *,
                method: str,
                url: str,
                params: dict[str, str] | None = None,
                json: dict[str, Any] | None = None,
                headers: dict[str, str] | None = None,
                timeout: float = 15.0,
                allow_redirects: bool = False,
            ) -> _FakeHttpResponse:
                _ = (headers, timeout, allow_redirects)
                if url == f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/config":
                    if method == "GET":
                        return _FakeHttpResponse(200, dict(backend.config))
                    if method == "PATCH":
                        assert params is not None and json is not None
                        mask = params["updateMask"]
                        if mask == "multiTenant.allowTenants":
                            backend.config["multiTenant"] = json["multiTenant"]
                        elif mask == "authorizedDomains":
                            backend.config["authorizedDomains"] = list(json["authorizedDomains"])
                        return _FakeHttpResponse(200, dict(backend.config))

                if url == f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/tenants":
                    if not backend.config.get("multiTenant", {}).get("allowTenants", False):
                        return _FakeHttpResponse(
                            400, {"error": {"status": "INVALID_ARGUMENT", "message": "INVALID_PROJECT_ID"}}
                        )
                    if method == "GET":
                        return _FakeHttpResponse(200, {"tenants": list(backend.tenants.values())})
                    if method == "POST":
                        assert json is not None
                        backend._tenant_counter += 1
                        tid = f"cloudbank-t{backend._tenant_counter:02d}"
                        t_obj = {"name": f"projects/{PROJECT}/tenants/{tid}", **json}
                        backend.tenants[tid] = t_obj
                        backend.accounts.setdefault(tid, {})
                        return _FakeHttpResponse(200, t_obj)

                tenant_prefix = f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/tenants/"
                if url.startswith(tenant_prefix):
                    rest = url[len(tenant_prefix) :]
                    parts = rest.split("/")
                    tid = parts[0]
                    if len(parts) == 1:
                        if method == "GET":
                            if backend.fail_tenant_readback_once:
                                backend.fail_tenant_readback_once = False
                                return _FakeHttpResponse(500, {"error": {"message": "READBACK_FAIL"}})
                            if tid not in backend.tenants:
                                return _FakeHttpResponse(404, {"error": {"message": "TENANT_NOT_FOUND"}})
                            return _FakeHttpResponse(200, backend.tenants[tid])
                        if method == "PATCH":
                            assert json is not None
                            backend.tenants[tid].update(json)
                            return _FakeHttpResponse(200, backend.tenants[tid])
                        if method == "DELETE":
                            if backend.fail_delete_tenant_once:
                                backend.fail_delete_tenant_once = False
                                return _FakeHttpResponse(500, {"error": {"message": "INTERNAL"}})
                            backend.tenants.pop(tid, None)
                            backend.accounts.pop(tid, None)
                            return _FakeHttpResponse(200, {})
                    if len(parts) >= 2 and parts[1] == "defaultSupportedIdpConfigs":
                        idps = backend.tenant_idps.setdefault(tid, {})
                        if method == "GET" and len(parts) == 3:
                            cfg = idps.get(parts[2])
                            return _FakeHttpResponse(200, cfg) if cfg else _FakeHttpResponse(404, {})
                        if backend.fail_google_idp:
                            secret = (json or {}).get("clientSecret", "")
                            return _FakeHttpResponse(
                                400, {"error": {"message": f"INVALID_IDP secret={secret}"}}
                            )
                        if method == "POST":
                            assert params is not None and json is not None
                            idps[params["idpId"]] = dict(json)
                            return _FakeHttpResponse(200, dict(json))
                        if method == "PATCH" and len(parts) == 3:
                            assert json is not None
                            idps[parts[2]] = dict(json)
                            return _FakeHttpResponse(200, dict(json))

                v1_prefix = f"https://identitytoolkit.googleapis.com/v1/projects/{PROJECT}/tenants/"
                if url.startswith(v1_prefix):
                    rest = url[len(v1_prefix) :]
                    tid, _, action = rest.partition("/")
                    accts = backend.accounts.setdefault(tid, {})
                    if action == "accounts:lookup" and method == "POST":
                        email = str((json or {}).get("email", [""])[0]).lower()
                        found = [u for u in accts.values() if u["email"].lower() == email]
                        return _FakeHttpResponse(200, {"users": found})
                    if action == "accounts" and method == "POST":
                        assert json is not None
                        email = str(json["email"]).lower()
                        if backend.fail_google_email_once and email == backend.fail_google_email_once:
                            backend.fail_google_email_once = ""
                            return _FakeHttpResponse(500, {"error": {"message": "INTERNAL"}})
                        if any(u["email"].lower() == email for u in accts.values()):
                            return _FakeHttpResponse(400, {"error": {"message": "EMAIL_EXISTS"}})
                        backend._uid_counter += 1
                        uid = f"uid-{backend._uid_counter}"
                        accts[uid] = {
                            "localId": uid,
                            "email": email,
                            "emailVerified": bool(json.get("emailVerified", False)),
                        }
                        return _FakeHttpResponse(200, {"localId": uid})
                    if action == "accounts:sendOobCode" and method == "POST":
                        return _FakeHttpResponse(200, {"email": (json or {}).get("email", "")})
                    if action == "accounts:batchGet" and method == "GET":
                        return _FakeHttpResponse(200, {"users": list(accts.values())})
                    if action == "accounts:delete" and method == "POST":
                        uid = str((json or {}).get("localId") or "")
                        accts.pop(uid, None)
                        return _FakeHttpResponse(200, {})

                sm_prefix = f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets/"
                if url.startswith(sm_prefix) and url.endswith("/versions/latest:access"):
                    secret_name = url[len(sm_prefix) : -len("/versions/latest:access")]
                    val = backend.secrets.get(secret_name)
                    if val is None:
                        return _FakeHttpResponse(404, {"error": {"message": "NOT_FOUND"}})
                    b64 = base64.b64encode(val.encode("utf-8")).decode("ascii")
                    return _FakeHttpResponse(200, {"payload": {"data": b64}})

                if url.startswith("https://iap.googleapis.com/v1/") and url.endswith(":iapSettings"):
                    res_name = url[len("https://iap.googleapis.com/v1/") : -len(":iapSettings")]
                    cur = backend.iap_settings.setdefault(res_name, {"name": res_name, "accessSettings": {}})
                    if method == "GET":
                        return _FakeHttpResponse(200, cur)
                    if method == "PATCH":
                        assert json is not None
                        gcip = json.get("accessSettings", {}).get("gcipSettings", {})
                        if not gcip.get("tenantIds") and backend.fail_clear_iap_once:
                            backend.fail_clear_iap_once = False
                            return _FakeHttpResponse(500, {"error": {"message": "CLEAR_IAP_FAIL"}})
                        cur["accessSettings"] = {"gcipSettings": gcip}
                        return _FakeHttpResponse(200, cur)

                raise AssertionError(f"Unhandled fake REST call: {method} {url}")

        return _Session()

    def run_cmd(
        self,
        cmd: list[str] | tuple[str, ...],
        *,
        cwd: Path | None = None,
        env_overrides: dict[str, str] | None = None,
        base_env: dict[str, str] | None = None,
        stdin_text: str | None = None,
        capture: bool = False,
        sensitive_values: tuple[str, ...] = (),
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        cmd_list = list(cmd)
        self.calls.append(
            {
                "cmd": cmd_list,
                "cwd": str(cwd) if cwd else None,
                "env_overrides": dict(env_overrides) if env_overrides else None,
                "base_env_keys": sorted(base_env.keys()) if base_env is not None else None,
            }
        )

        # Execute the REAL manage_gcip_users.run_cli against our offline REST backend
        if cmd_list[0] == "uv" and any(a.endswith("manage_gcip_users.py") for a in cmd_list):
            idx = next(i for i, a in enumerate(cmd_list) if a.endswith("manage_gcip_users.py"))
            sub_argv = cmd_list[idx + 1 :]
            client = gcip_rest.GcpRestClient(
                quota_project=PROJECT,
                session=self._rest_session(),
                token_provider=lambda: "fake-adc-token",
            )
            out_buf = io.StringIO()
            in_buf = io.StringIO(stdin_text) if stdin_text is not None else io.StringIO("")
            try:
                rc = gcip_mgr.run_cli(sub_argv, client=client, stdin_stream=in_buf, stdout_stream=out_buf)
            except gcip_common.GcipCliError as exc:
                if check:
                    raise gcip_common.GcipCliError(
                        gcip_common.redact_sensitive(str(exc), sensitive_values)
                    ) from None
                return subprocess.CompletedProcess(cmd_list, 1, stdout="", stderr=str(exc))
            return subprocess.CompletedProcess(cmd_list, rc, stdout=out_buf.getvalue(), stderr="")

        # npm build failure / mid-build service appearance simulation
        if ("npm" in cmd_list[:2]) and cmd_list[-2:] == ["run", "build"]:
            if self.appear_service_during_auth_ui:
                self.appear_service_during_auth_ui = False
                self.service_exists = True
                self.service_uid = "svc-uid-raced-in-888"
            if self.fail_auth_ui_build:
                raise gcip_common.GcipCliError("simulated auth_ui build failure")

        # gcloud commands
        if cmd_list[0] == "gcloud":
            if cmd_list[1:3] == ["projects", "describe"]:
                return subprocess.CompletedProcess(cmd_list, 0, stdout=f"{PROJECT_NUMBER}\n", stderr="")
            if cmd_list[1:4] == ["resource-manager", "org-policies", "describe"]:
                return subprocess.CompletedProcess(
                    cmd_list, 0, stdout=json.dumps(self.ingress_policy), stderr=""
                )
            if cmd_list[1:4] == ["run", "services", "describe"]:
                svc = cmd_list[4]
                if not self.service_exists:
                    return subprocess.CompletedProcess(
                        cmd_list, 1, stdout="", stderr=f"ERROR: Cannot find service [{svc}]"
                    )
                return subprocess.CompletedProcess(
                    cmd_list,
                    0,
                    stdout=json.dumps(
                        {
                            "metadata": {"name": svc, "uid": self.service_uid},
                            "status": {"latestReadyRevisionName": self.service_rev},
                        }
                    ),
                    stderr="",
                )
            if cmd_list[1:4] == ["run", "services", "get-iam-policy"]:
                policy = {"bindings": [{"role": "roles/run.invoker", "members": self.live_run_invokers}]}
                return subprocess.CompletedProcess(cmd_list, 0, stdout=json.dumps(policy), stderr="")
            if cmd_list[1:4] == ["run", "services", "delete"]:
                self.service_exists = False
                return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")
            if cmd_list[1:4] == ["iap", "settings", "get"]:
                svc = next(a.split("=", 1)[1] for a in cmd_list if a.startswith("--service="))
                res = f"projects/{PROJECT_NUMBER}/iap_web/cloud_run-europe-west1/services/{svc}"
                cur = self.iap_settings.get(res, {"name": res, "accessSettings": {}})
                return subprocess.CompletedProcess(cmd_list, 0, stdout=json.dumps(cur), stderr="")
            if cmd_list[1:4] == ["iap", "web", "get-iam-policy"]:
                return subprocess.CompletedProcess(
                    cmd_list,
                    0,
                    stdout=json.dumps({"etag": "Bw123", "bindings": self.live_iap_iam_bindings}),
                    stderr="",
                )
            if cmd_list[1:4] == ["iap", "web", "set-iam-policy"]:
                loaded = json.loads(Path(cmd_list[4]).read_text(encoding="utf-8"))
                self.live_iap_iam_bindings = list(loaded.get("bindings", []))
                if self.drop_principal_on_iam_restore:
                    self.live_iap_iam_bindings = [
                        {"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com"]}
                    ]
                elif self.alter_condition_on_iam_restore:
                    self.live_iap_iam_bindings = [
                        {
                            "role": "roles/iap.httpsResourceAccessor",
                            "members": ["user:owner@example.com", "user:peer@example.com"],
                        },
                        {
                            "role": "roles/iap.httpsResourceAccessor",
                            "members": ["user:cond@example.com"],
                            "condition": {"title": "temp", "expression": "request.time < timestamp('2099-01-01T00:00:00Z')"},
                        },
                    ]
                return subprocess.CompletedProcess(cmd_list, 0, stdout="{}", stderr="")
            return subprocess.CompletedProcess(cmd_list, 0, stdout="{}", stderr="")

        # firebase-tools
        if "firebase-tools" in cmd_list:
            fb_idx = cmd_list.index("firebase-tools")
            sub = cmd_list[fb_idx + 1]
            if sub == "hosting:sites:list":
                sites = [{"name": f"projects/{PROJECT}/sites/{s}"} for s in sorted(self.sites)]
                return subprocess.CompletedProcess(
                    cmd_list,
                    0,
                    stdout=json.dumps({"status": "success", "result": {"sites": sites}}),
                    stderr="",
                )
            if sub == "hosting:sites:create":
                self.sites.add(cmd_list[fb_idx + 2])
                return subprocess.CompletedProcess(cmd_list, 0, stdout="created\n", stderr="")
            if sub == "hosting:sites:delete":
                self.sites.discard(cmd_list[fb_idx + 2])
                return subprocess.CompletedProcess(cmd_list, 0, stdout="deleted\n", stderr="")
            return subprocess.CompletedProcess(cmd_list, 0, stdout="ok\n", stderr="")

        # deploy_cloud_run.sh
        if cmd_list[0].endswith("deploy_cloud_run.sh"):
            mode = cmd_list[cmd_list.index("--iap-auth-mode") + 1]
            svc = cmd_list[cmd_list.index("--service") + 1]
            res = f"projects/{PROJECT_NUMBER}/iap_web/cloud_run-europe-west1/services/{svc}"
            if mode == "iam":
                if self.fail_iam_rollback:
                    raise gcip_common.GcipCliError("simulated iam rollback failure")
            else:
                if self.fail_gcip_deploy:
                    if self.mutate_iap_on_gcip_fail:
                        self.iap_settings[res] = {
                            "name": res,
                            "accessSettings": {"gcipSettings": {"tenantIds": ["cloudbank-t01"]}},
                        }
                    raise gcip_common.GcipCliError("simulated gcip deploy failure")
                if not self.service_exists:
                    self.service_exists = True
                    self.service_uid = "svc-uid-created-777"
                self.service_rev = "cloudbank-00002"
                tid = cmd_list[cmd_list.index("--gcip-tenant-id") + 1]
                self.iap_settings[res] = {
                    "name": res,
                    "accessSettings": {"gcipSettings": {"tenantIds": [tid]}},
                }
            return subprocess.CompletedProcess(cmd_list, 0, stdout="deployed\n", stderr="")

        return subprocess.CompletedProcess(cmd_list, 0, stdout="ok\n", stderr="")


def _write_0600(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


class _FakeTtyStringIO(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_real_manager_incremental_provisioning_staged_grants_and_failed_redeploy_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-F2/F3/F9/F10: Real manager partial retry, relative paths, staged grants, and missing explicit deny."""
    caller_cwd = tmp_path / "elsewhere"
    caller_cwd.mkdir()
    _write_0600(caller_cwd / "inputs/pw.txt", "alice@external.example\n")
    _write_0600(caller_cwd / "inputs/goog.txt", "bob@gmail.example\ndana@gmail.example\n")
    deny_src = _write_0600(caller_cwd / "inputs/deny.txt", "blocked@external.example\n")

    backend = _FakeCloudBackend(service_exists=True, fail_google_email_once="dana@gmail.example")
    monkeypatch.setattr(orch, "_run_cmd", backend.run_cmd)
    monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(orch, "_require_auth_ui_installed", lambda: None)
    monkeypatch.setenv("IAP_MEMBERS", "user:stale@example.com")
    monkeypatch.setenv("GCIP_TENANT_ID", "stale-tenant")

    base_argv = [
        "deploy",
        "--state-dir",
        "rel-state",
        "--project",
        PROJECT,
        "--location",
        "eu",
        "--app-id",
        "app-uuid-123",
        "--region",
        "europe-west1",
        "--service",
        "cloudbank",
        "--service-account",
        VALID_SA,
        "--site",
        "auth-site",
        "--providers",
        "password,google.com",
        "--oauth-client-id",
        VALID_OAUTH_CLIENT,
        "--oauth-secret-name",
        "oauth-web-secret",
        "--password-emails-file",
        "inputs/pw.txt",
        "--google-emails-file",
        "inputs/goog.txt",
        "--iap-allowed-domains",
        "partner.example",
        "--iap-denied-emails-file",
        "inputs/deny.txt",
        "--maps-static-api-key-secret",
        "maps-key-secret",
        "--maps-static-signing-secret",
        "maps-sign-secret",
        "--web-api-key",
        VALID_API_KEY,
        "--max-sessions",
        "12",
        "--route-all-traffic",
        "--clear-revision-tags",
        "--yes",
    ]

    # Missing explicit --iap-denied-emails-file on initial deploy fails closed with ZERO cloud writes
    with pytest.raises(gcip_common.GcipCliError, match="not found"):
        orch.run_cli(
            [*base_argv[: base_argv.index("inputs/deny.txt")], "inputs/typo-deny.txt", *base_argv[base_argv.index("inputs/deny.txt") + 1 :]],
            invocation_cwd=caller_cwd,
        )
    assert backend.calls == []

    # Attempt 1 fails mid-batch on dana@gmail.example AFTER bob@gmail.example succeeded
    with pytest.raises(gcip_common.GcipCliError, match="INTERNAL"):
        orch.run_cli(base_argv, invocation_cwd=caller_cwd)

    state_dir = caller_cwd / "rel-state"
    partial_doc = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert partial_doc["committed_policy"] is None
    assert partial_doc["identities"]["provisioned_google_emails"] == ["bob@gmail.example"]

    # Attempt 2 completes cutover cleanly (skips bob, creates dana)
    out = io.StringIO()
    assert orch.run_cli(base_argv, invocation_cwd=caller_cwd, stdout_stream=out) == 0
    assert (state_dir / "denied-emails.txt").read_text(encoding="utf-8").splitlines() == [
        "blocked@external.example"
    ]

    # Typo in explicit --iap-denied-emails-file on REPEAT deploy fails closed with ZERO cloud writes
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="not found"):
        orch.run_cli(
            ["deploy", "--state-dir", "rel-state", "--iap-denied-emails-file", "inputs/typo.txt", "--yes"],
            invocation_cwd=caller_cwd,
        )
    assert backend.calls == []

    # Failed redeploy with changed grants & denies at auth_ui build MUST NOT corrupt committed grants/denies!
    _write_0600(caller_cwd / "inputs/new-deny.txt", "other-blocked@external.example\n")
    _write_0600(caller_cwd / "inputs/extra-pw.txt", "failed-attempt@external.example\n")
    backend.fail_auth_ui_build = True
    with pytest.raises(gcip_common.GcipCliError, match="simulated auth_ui build failure"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                "rel-state",
                "--password-emails-file",
                "inputs/extra-pw.txt",
                "--iap-denied-emails-file",
                "inputs/new-deny.txt",
                "--yes",
            ],
            invocation_cwd=caller_cwd,
        )
    backend.fail_auth_ui_build = False
    assert not (state_dir / ".staged-allowed-emails.txt").exists()
    assert not (state_dir / ".staged-denied-emails.txt").exists()

    # Delete original deny file and run add-users from another cwd -> original committed grants/denies survive!
    deny_src.unlink()
    other_cwd = tmp_path / "another-cwd"
    other_cwd.mkdir()
    _write_0600(other_cwd / "more-pw.txt", "carol@external.example\n")
    backend.calls.clear()
    assert (
        orch.run_cli(
            ["add-users", "--state-dir", str(state_dir), "--password-emails-file", "more-pw.txt", "--yes"],
            invocation_cwd=other_cwd,
        )
        == 0
    )
    allowed = (state_dir / "allowed-emails.txt").read_text(encoding="utf-8").splitlines()
    assert "failed-attempt@external.example" not in allowed
    assert allowed == [
        "alice@external.example",
        "bob@gmail.example",
        "carol@external.example",
        "dana@gmail.example",
    ]
    assert (state_dir / "denied-emails.txt").read_text(encoding="utf-8").splitlines() == [
        "blocked@external.example"
    ]

    # Changed --app-id, --location, or --tenant-id in same state dir is rejected (R2-F9)
    with pytest.raises(gcip_common.GcipCliError, match="bound to app_id"):
        orch.run_cli(
            ["deploy", "--state-dir", str(state_dir), "--app-id", "different-app", "--yes"],
            invocation_cwd=other_cwd,
        )
    with pytest.raises(gcip_common.GcipCliError, match="bound to location"):
        orch.run_cli(
            ["deploy", "--state-dir", str(state_dir), "--location", "us", "--yes"],
            invocation_cwd=other_cwd,
        )
    with pytest.raises(gcip_common.GcipCliError, match="conflicts with recorded tenant_id"):
        orch.run_cli(
            ["deploy", "--state-dir", str(state_dir), "--tenant-id", "other-tid", "--yes"],
            invocation_cwd=other_cwd,
        )

    # Missing committed deny snapshot fails add-users BEFORE any invitation or cloud write (R2-F2)
    (state_dir / "denied-emails.txt").unlink()
    _write_0600(other_cwd / "never-invited.txt", "never@external.example\n")
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="not found"):
        orch.run_cli(
            ["add-users", "--state-dir", str(state_dir), "--password-emails-file", "never-invited.txt", "--yes"],
            invocation_cwd=other_cwd,
        )
    assert backend.calls == []

    # Missing or replaced Cloud Run service aborts add-users BEFORE sending invitations (R3-F1)
    _write_0600(state_dir / "denied-emails.txt", "blocked@external.example\n")
    orig_uid = backend.service_uid
    backend.service_uid = "svc-uid-replaced-out-of-band"
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="UID changed"):
        orch.run_cli(
            ["add-users", "--state-dir", str(state_dir), "--password-emails-file", "never-invited.txt", "--yes"],
            invocation_cwd=other_cwd,
        )
    assert not any(c["cmd"][0] == "uv" for c in backend.calls)

    backend.service_exists = False
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="no longer exists"):
        orch.run_cli(
            ["add-users", "--state-dir", str(state_dir), "--password-emails-file", "never-invited.txt", "--yes"],
            invocation_cwd=other_cwd,
        )
    assert not any(c["cmd"][0] == "uv" for c in backend.calls)
    backend.service_exists = True
    backend.service_uid = orig_uid

    # Same-directory flock serializes concurrent CLI writers (R2-F3)
    with orch.state_dir_lock(state_dir):
        with pytest.raises(gcip_common.GcipCliError, match="holds the lock"):
            orch.run_cli(["deploy", "--state-dir", str(state_dir), "--yes"], invocation_cwd=other_cwd)


def test_teardown_iam_pause_resume_bidirectional_check_failure_and_terminal_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-F1/F5/F8: Awaiting-IAM-verification pause, add-users blocked, bidirectional IAM diff, rollback fail, terminal teardown."""
    pw_file = _write_0600(tmp_path / "pw.txt", "ext@external.example\n")
    monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(orch, "_require_auth_ui_installed", lambda: None)

    backend = _FakeCloudBackend(
        service_exists=True,
        live_iap_iam_bindings=[
            {"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com", "user:peer@example.com"]},
            {
                "role": "roles/iap.httpsResourceAccessor",
                "members": ["user:cond@example.com"],
                "condition": {"title": "temp", "expression": "true"},
            },
        ],
    )
    monkeypatch.setattr(orch, "_run_cmd", backend.run_cmd)
    state_dir = tmp_path / "iam-td"
    assert (
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(state_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-iam",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
        == 0
    )

    # 0. Pre-write refusal guards: conditional/unrelated IAM member and --delete-service on preexisting (R3-F4)
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="unconditional roles/iap.httpsResourceAccessor"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:cond@example.com", "--yes"]
        )
    with pytest.raises(gcip_common.GcipCliError, match="unconditional roles/iap.httpsResourceAccessor"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:stranger@example.com", "--yes"]
        )
    with pytest.raises(gcip_common.GcipCliError, match="Refusing --delete-service"):
        orch.run_cli(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert backend.calls == []

    # Interrupted clear-iap-gcip leaves teardown_mode set and blocks deploy/add-users (R3-F3)
    backend.fail_clear_iap_once = True
    with pytest.raises(gcip_common.GcipCliError, match="CLEAR_IAP_FAIL"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
        )
    assert json.loads((state_dir / "state.json").read_text(encoding="utf-8"))["checkpoint"]["teardown_mode"] == "restore_iam"
    with pytest.raises(gcip_common.GcipCliError, match="teardown"):
        orch.run_cli(["deploy", "--state-dir", str(state_dir), "--yes"])
    with pytest.raises(gcip_common.GcipCliError, match="teardown"):
        orch.run_cli(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(pw_file), "--yes"])

    # 1. IAM rollback failure aborts BEFORE deleting tenant, domains, or Hosting site (R2-F5)
    backend.fail_iam_rollback = True
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="simulated iam rollback failure"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
        )
    assert len(backend.tenants) == 1
    assert "site-iam" in backend.sites
    backend.fail_iam_rollback = False

    # 2. Bidirectional IAM diff catches dropped principals AND altered conditional bindings (R2-F1)
    backend.drop_principal_on_iam_restore = True
    with pytest.raises(gcip_common.GcipCliError, match="live IAP IAM bindings differ"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
        )
    backend.drop_principal_on_iam_restore = False
    backend.alter_condition_on_iam_restore = True
    with pytest.raises(gcip_common.GcipCliError, match="live IAP IAM bindings differ"):
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
        )
    backend.alter_condition_on_iam_restore = False

    # 3. First non-interactive restore ALWAYS pauses even if --confirm-iam-access-verified is passed prematurely (R3-F3)
    out_p1 = io.StringIO()
    assert (
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(state_dir),
                "--restore-iam-member",
                "user:owner@example.com",
                "--confirm-iam-access-verified",
                "--yes",
            ],
            stdout_stream=out_p1,
        )
        == 0
    )
    assert json.loads(out_p1.getvalue())["status"] == "paused_for_iam_verification"

    # Unchanged repeat WITHOUT --confirm-iam-access-verified STILL pauses! (R2-F1)
    out_p2 = io.StringIO()
    assert (
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"],
            stdout_stream=out_p2,
        )
        == 0
    )
    assert json.loads(out_p2.getvalue())["status"] == "paused_for_iam_verification"
    assert len(backend.tenants) == 1

    # Conflicting rollback mode and add-users / deploy are blocked during pause!
    with pytest.raises(gcip_common.GcipCliError, match="teardown"):
        orch.run_cli(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(pw_file), "--yes"])
    with pytest.raises(gcip_common.GcipCliError, match="teardown"):
        orch.run_cli(["deploy", "--state-dir", str(state_dir), "--yes"])
    with pytest.raises(gcip_common.GcipCliError, match="conflicting --delete-service"):
        orch.run_cli(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])

    # Missing tenant manifest aborts BEFORE list-users / delete-user / delete-tenant (R3-F4)
    manifest_file = state_dir / "gcip-manifest.gcip-state.json"
    saved_manifest = manifest_file.read_text(encoding="utf-8")
    manifest_file.unlink()
    backend.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="not found"):
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(state_dir),
                "--restore-iam-member",
                "user:owner@example.com",
                "--confirm-iam-access-verified",
                "--yes",
            ]
        )
    assert not any(c["cmd"][0] == "uv" for c in backend.calls)
    _write_0600(manifest_file, saved_manifest)

    # Failed delete-tenant aborts before domain/site cleanup, then retry resumes cleanly and completes (R3-F4)
    backend.fail_delete_tenant_once = True
    with pytest.raises(gcip_common.GcipCliError, match="INTERNAL"):
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(state_dir),
                "--restore-iam-member",
                "user:owner@example.com",
                "--confirm-iam-access-verified",
                "--yes",
            ]
        )
    assert "site-iam" in backend.sites

    out_done = io.StringIO()
    assert (
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(state_dir),
                "--restore-iam-member",
                "user:owner@example.com",
                "--confirm-iam-access-verified",
                "--yes",
            ],
            stdout_stream=out_done,
        )
        == 0
    )
    assert json.loads(out_done.getvalue())["status"] == "complete"
    assert "site-iam" not in backend.sites

    # 4. Terminal completed teardown is a true no-op even if a same-name site is later recreated (R2-F8)
    backend.sites.add("site-iam")
    backend.calls.clear()
    out_noop = io.StringIO()
    assert (
        orch.run_cli(
            ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"],
            stdout_stream=out_noop,
        )
        == 0
    )
    assert json.loads(out_noop.getvalue())["status"] == "already_complete"
    assert backend.calls == []
    assert "site-iam" in backend.sites

    # Deploy also refuses a completed teardown state dir (requires fresh --state-dir)
    with pytest.raises(gcip_common.GcipCliError, match="stage='complete'"):
        orch.run_cli(["deploy", "--state-dir", str(state_dir), "--yes"])


def test_service_uid_ownership_replacement_partial_cutover_and_manifest_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-F4/F5/F6/F7/F10: UID mismatch, unexpected appearance, partial cutover, decline A -> deploy B, manifest reconcile, OAuth redaction."""
    pw_file = _write_0600(tmp_path / "pw.txt", "ext@external.example\n")
    monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(orch, "_require_auth_ui_installed", lambda: None)

    # 1. Decline Service A -> ZERO backups/state written -> deploy Service B in same dir (R2-F6)
    backend_ab = _FakeCloudBackend(service_exists=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_ab.run_cmd)
    ab_dir = tmp_path / "ab-dir"
    with pytest.raises(gcip_common.GcipCliError, match="Aborted"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(ab_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service",
                "service-a",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ab",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
            ],
            stdin_stream=_FakeTtyStringIO("n\n"),
        )
    assert not (ab_dir / "state.json").exists()
    assert not (ab_dir / "backups").exists()

    assert (
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(ab_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service",
                "service-b",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ab",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
        == 0
    )

    # Stray unbound backup without state.json is rejected with ZERO cloud writes (R2-F6)
    stray_dir = tmp_path / "stray-dir"
    (stray_dir / "backups").mkdir(parents=True, mode=0o700)
    os.chmod(stray_dir, 0o700)
    os.chmod(stray_dir / "backups", 0o700)
    _write_0600(stray_dir / "backups/iap-iam-backup.json", "{}")
    backend_ab.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="unbound backup/manifest"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(stray_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service",
                "service-b",
                "--service-account",
                VALID_SA,
                "--site",
                "site-stray",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    assert backend_ab.calls == []

    # 2. Failed first attempt on absent service -> clean retry binds created UID -> replacement blocked, original deletes (R2-F4)
    backend_uid = _FakeCloudBackend(service_exists=False, fail_auth_ui_build=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_uid.run_cmd)
    uid_dir = tmp_path / "uid-dir"
    uid_argv = [
        "deploy",
        "--state-dir",
        str(uid_dir),
        "--project",
        PROJECT,
        "--location",
        "eu",
        "--app-id",
        "app-1",
        "--service-account",
        VALID_SA,
        "--site",
        "site-uid",
        "--providers",
        "password",
        "--password-emails-file",
        str(pw_file),
        "--web-api-key",
        VALID_API_KEY,
        "--yes",
    ]
    with pytest.raises(gcip_common.GcipCliError, match="simulated auth_ui build failure"):
        orch.run_cli(uid_argv)
    assert json.loads((uid_dir / "state.json").read_text(encoding="utf-8"))["ownership"]["service_ownership"] == "absent_initially"
    backend_uid.fail_auth_ui_build = False
    assert orch.run_cli(uid_argv) == 0
    uid_doc = json.loads((uid_dir / "state.json").read_text(encoding="utf-8"))
    assert uid_doc["ownership"]["service_ownership"] == "created"
    assert uid_doc["ownership"]["service_uid"] == "svc-uid-created-777"

    backend_uid.service_uid = "svc-uid-replaced-999"
    with pytest.raises(gcip_common.GcipCliError, match="does not match owned UID"):
        orch.run_cli(["teardown", "--state-dir", str(uid_dir), "--delete-service", "--yes"])
    assert backend_uid.service_exists is True
    backend_uid.service_uid = "svc-uid-created-777"
    assert orch.run_cli(["teardown", "--state-dir", str(uid_dir), "--delete-service", "--yes"]) == 0
    assert backend_uid.service_exists is False

    # 3. Initial deploy fails after post-create tenant write (read-back 500) -> teardown reconciles manifest & deletes tenant (R2-F7)
    backend_rb = _FakeCloudBackend(service_exists=False, fail_tenant_readback_once=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_rb.run_cmd)
    rb_dir = tmp_path / "rb-dir"
    with pytest.raises(gcip_common.GcipCliError, match="READBACK_FAIL"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(rb_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-rb",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    assert len(backend_rb.tenants) == 1
    assert json.loads((rb_dir / "state.json").read_text(encoding="utf-8"))["ownership"]["tenant_id"] == ""
    out_rb_td = io.StringIO()
    assert orch.run_cli(["teardown", "--state-dir", str(rb_dir), "--yes"], stdout_stream=out_rb_td) == 0
    assert json.loads(out_rb_td.getvalue())["tenant_deleted"] is True
    assert len(backend_rb.tenants) == 0

    # 4. Two-failure monotonic checkpoint test: partial IAP activation + failed retry at auth_ui MUST NOT demote auth_ui_ready (R2-F5/R3-F2)
    backend_part = _FakeCloudBackend(service_exists=True, fail_gcip_deploy=True, mutate_iap_on_gcip_fail=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_part.run_cmd)
    part_dir = tmp_path / "part-dir"
    part_argv = [
        "deploy",
        "--state-dir",
        str(part_dir),
        "--project",
        PROJECT,
        "--location",
        "eu",
        "--app-id",
        "app-1",
        "--service-account",
        VALID_SA,
        "--site",
        "site-part",
        "--providers",
        "password",
        "--password-emails-file",
        str(pw_file),
        "--web-api-key",
        VALID_API_KEY,
        "--yes",
    ]
    with pytest.raises(gcip_common.GcipCliError, match="simulated gcip deploy failure"):
        orch.run_cli(part_argv)
    # Second attempt fails at auth_ui build; checkpoint.phase MUST stay auth_ui_ready (never demote to users_ready!)
    backend_part.fail_auth_ui_build = True
    with pytest.raises(gcip_common.GcipCliError, match="simulated auth_ui build failure"):
        orch.run_cli(part_argv)
    assert json.loads((part_dir / "state.json").read_text(encoding="utf-8"))["checkpoint"]["phase"] == "auth_ui_ready"
    backend_part.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="Ambiguous partial cutover"):
        orch.run_cli(
            ["teardown", "--state-dir", str(part_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
        )
    assert not any("clear-iap-gcip" in c["cmd"] for c in backend_part.calls)
    assert len(backend_part.tenants) == 1
    assert "site-part" in backend_part.sites

    # Service appearing mid-initial-build aborts immediately before deploy_cloud_run.sh runs (R3-F1)
    backend_race = _FakeCloudBackend(service_exists=False, appear_service_during_auth_ui=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_race.run_cmd)
    race_dir = tmp_path / "race-dir"
    with pytest.raises(gcip_common.GcipCliError, match="appeared unexpectedly"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(race_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-race",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    assert not any(c["cmd"][0].endswith("deploy_cloud_run.sh") for c in backend_race.calls)
    # Pre-cutover teardown cleans up tenant/domains/site while retaining the unexpected service (R4-F1)
    out_race_td = io.StringIO()
    assert orch.run_cli(["teardown", "--state-dir", str(race_dir), "--yes"], stdout_stream=out_race_td) == 0
    assert json.loads(out_race_td.getvalue())["status"] == "complete"
    assert backend_race.service_exists is True
    assert len(backend_race.tenants) == 0
    assert "site-race" not in backend_race.sites

    # Clean post-auth_ui deploy failure where neither IAP nor Cloud Run revision changed tears down safely as pre_cutover
    backend_clean_fail = _FakeCloudBackend(
        service_exists=True, fail_gcip_deploy=True, mutate_iap_on_gcip_fail=False
    )
    monkeypatch.setattr(orch, "_run_cmd", backend_clean_fail.run_cmd)
    cf_dir = tmp_path / "clean-fail-dir"
    with pytest.raises(gcip_common.GcipCliError, match="simulated gcip deploy failure"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(cf_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-cf",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    out_cf = io.StringIO()
    assert orch.run_cli(["teardown", "--state-dir", str(cf_dir), "--yes"], stdout_stream=out_cf) == 0
    assert json.loads(out_cf.getvalue())["status"] == "complete"
    assert backend_clean_fail.service_exists is True

    # 5. Real OAuth stdin failure redacts secret from error and never persists secret to state.json (R2-F10)
    backend_idp = _FakeCloudBackend(service_exists=False, fail_google_idp=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_idp.run_cmd)
    idp_dir = tmp_path / "idp-fail"
    raw_secret = "GOCSPX-ultra-secret-oauth-99999"
    with pytest.raises(gcip_common.GcipCliError) as exc_info:
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(idp_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-idp",
                "--providers",
                "password,google.com",
                "--oauth-client-id",
                VALID_OAUTH_CLIENT,
                "--oauth-secret-stdin",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ],
            stdin_stream=io.StringIO(raw_secret),
        )
    assert raw_secret not in str(exc_info.value)
    assert raw_secret not in (idp_dir / "state.json").read_text(encoding="utf-8")


def test_ingress_live_iam_drift_missing_prereqs_and_validation_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-F6/F8/F10: Ingress gate, live IAM drift, missing jq/node_modules, interactive add-users, validation."""
    pw_file = _write_0600(tmp_path / "pw.txt", "ext@external.example\n")

    # Missing jq rejected before any cloud writes
    monkeypatch.setattr(orch.shutil, "which", lambda name: None if name == "jq" else f"/usr/bin/{name}")
    with pytest.raises(gcip_common.GcipCliError, match="jq"):
        orch.run_cli(["deploy", "--state-dir", str(tmp_path / "no-jq"), "--yes"])

    # Missing cloudbank/auth_ui/node_modules/.bin/{tsc,vite} rejected before any cloud writes (even if node_modules/ exists)
    monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
    fake_auth_ui = tmp_path / "partial-auth-ui"
    (fake_auth_ui / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(orch, "AUTH_UI_DIR", fake_auth_ui)
    with pytest.raises(gcip_common.GcipCliError, match="npm ci"):
        orch.run_cli(["deploy", "--state-dir", str(tmp_path / "no-nm"), "--yes"])

    monkeypatch.setattr(orch, "_require_auth_ui_installed", lambda: None)

    # Restrictive org ingress policy blocks before any state write
    backend_ing = _FakeCloudBackend(
        service_exists=False,
        ingress_policy={"listPolicy": {"allowedValues": ["internal", "internal-and-cloud-load-balancing"]}},
    )
    monkeypatch.setattr(orch, "_run_cmd", backend_ing.run_cmd)
    ing_dir = tmp_path / "ing-fail"
    with pytest.raises(gcip_common.GcipCliError, match="allowedIngress"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(ing_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ing",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    assert not (ing_dir / "state.json").exists()

    # Unexpected service appearance before first write fails closed (R2-F4)
    backend_app = _FakeCloudBackend(service_exists=False, fail_auth_ui_build=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_app.run_cmd)
    app_dir = tmp_path / "app-dir"
    with pytest.raises(gcip_common.GcipCliError, match="simulated auth_ui build failure"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(app_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-app",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    backend_app.fail_auth_ui_build = False
    backend_app.service_exists = True
    with pytest.raises(gcip_common.GcipCliError, match="appeared unexpectedly"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(app_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-app",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )

    # Interactive add-users prompts for new delta even with existing roster and stops on empty input
    backend_live = _FakeCloudBackend(service_exists=True)
    monkeypatch.setattr(orch, "_run_cmd", backend_live.run_cmd)
    live_dir = tmp_path / "live-dir"
    assert (
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(live_dir),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-live",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
        == 0
    )
    backend_live.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="No new reviewer emails"):
        orch.run_cli(["add-users", "--state-dir", str(live_dir)], stdin_stream=_FakeTtyStringIO("\n"))
    assert backend_live.calls == []

    # Live IAM drift caught on redeploy despite clean backup
    backend_live.live_run_invokers = ["allUsers"]
    with pytest.raises(gcip_common.GcipCliError, match="allUsers"):
        orch.run_cli(["deploy", "--state-dir", str(live_dir), "--yes"])

    # Shared validation parity with deploy_cloud_run.sh
    with pytest.raises(gcip_common.GcipCliError, match="gserviceaccount.com"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(tmp_path / "bad-sa"),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                "alice@example.com",
                "--site",
                "site-ok",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    with pytest.raises(gcip_common.GcipCliError, match="distinct secrets"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(tmp_path / "dup-maps"),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ok",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--maps-static-api-key-secret",
                "same-secret",
                "--maps-static-signing-secret",
                "same-secret",
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    with pytest.raises(gcip_common.GcipCliError, match="strictly exceed --max-sessions"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(tmp_path / "bad-conc"),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ok",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--concurrency",
                "10",
                "--max-sessions",
                "10",
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    with pytest.raises(gcip_common.GcipCliError, match="Refusing forbidden CLI flag"):
        orch.run_cli(["deploy", "--state-dir", str(tmp_path / "f"), "--email", "a@b.com"])

    # Invalid --tenant-id on a fresh state directory fails BEFORE state write or cloud calls (R3-F5)
    fresh_bad_tid = tmp_path / "fresh-bad-tid"
    backend_live.calls.clear()
    with pytest.raises(gcip_common.GcipCliError, match="Invalid"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(fresh_bad_tid),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "site-ok",
                "--tenant-id",
                "bad/tenant!",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
    assert not (fresh_bad_tid / "state.json").exists()
    assert backend_live.calls == []

    assert stat.S_IMODE(os.lstat(live_dir / "state.json").st_mode) == 0o600


def test_hosting_adoption_historical_google_redirect_adopted_tenant_and_corepack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-F4/F8: Hosting adoption guard, deferred redirect confirmation, live domain absence, adopted tenant, corepack."""
    pw_file = _write_0600(tmp_path / "pw.txt", "reviewer@external.example\n")
    monkeypatch.setattr(orch, "_require_auth_ui_installed", lambda: None)
    monkeypatch.setattr(
        orch.shutil,
        "which",
        lambda name: (
            "/usr/bin/corepack"
            if name == "corepack"
            else (f"/usr/bin/{name}" if name in ("gcloud", "uv", "jq") else None)
        ),
    )

    # 1. Preexisting Hosting site refused without --adopt-existing-site; retained when adopted; adopted tenant retained
    backend_pre = _FakeCloudBackend(
        service_exists=False,
        initial_sites=["existing-site"],
        preexisting_tenants={
            "adopted-tid": {
                "name": f"projects/{PROJECT}/tenants/adopted-tid",
                "displayName": "shared-team-tenant",
            }
        },
    )
    backend_pre.accounts["adopted-tid"]["uid-pre"] = {
        "localId": "uid-pre",
        "email": "existing-team-user@example.com",
        "emailVerified": True,
    }
    monkeypatch.setattr(orch, "_run_cmd", backend_pre.run_cmd)
    pre_state = tmp_path / "pre-state"
    with pytest.raises(gcip_common.GcipCliError, match="--adopt-existing-site"):
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(pre_state),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "existing-site",
                "--tenant-id",
                "adopted-tid",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )

    assert (
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(pre_state),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "existing-site",
                "--adopt-existing-site",
                "--tenant-id",
                "adopted-tid",
                "--providers",
                "password",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
        == 0
    )
    assert any(c["cmd"][:3] == ["corepack", "npm", "run"] for c in backend_pre.calls)
    out_td = io.StringIO()
    assert (
        orch.run_cli(
            ["teardown", "--state-dir", str(pre_state), "--delete-service", "--yes"],
            stdout_stream=out_td,
        )
        == 0
    )
    td_res = json.loads(out_td.getvalue())
    assert td_res["tenant_deleted"] is False
    assert td_res["hosting_site_deleted"] is False
    assert "existing-site" in backend_pre.sites
    assert "uid-pre" in backend_pre.accounts["adopted-tid"]

    # 2. Created site with historical Google config -> retained pending -> deferred redirect confirm completes
    backend_hist = _FakeCloudBackend(service_exists=False)
    monkeypatch.setattr(orch, "_run_cmd", backend_hist.run_cmd)
    hist_state = tmp_path / "hist-state"
    assert (
        orch.run_cli(
            [
                "deploy",
                "--state-dir",
                str(hist_state),
                "--project",
                PROJECT,
                "--location",
                "eu",
                "--app-id",
                "app-1",
                "--service-account",
                VALID_SA,
                "--site",
                "created-site",
                "--providers",
                "password,google.com",
                "--oauth-client-id",
                VALID_OAUTH_CLIENT,
                "--oauth-secret-name",
                "oauth-web-secret",
                "--password-emails-file",
                str(pw_file),
                "--web-api-key",
                VALID_API_KEY,
                "--yes",
            ]
        )
        == 0
    )
    # Redeploy password-only -> google_idp_ever_configured stays True
    assert orch.run_cli(["deploy", "--state-dir", str(hist_state), "--providers", "password", "--yes"]) == 0

    out_ret = io.StringIO()
    assert (
        orch.run_cli(
            ["teardown", "--state-dir", str(hist_state), "--delete-service", "--yes"],
            stdout_stream=out_ret,
        )
        == 0
    )
    assert json.loads(out_ret.getvalue())["status"] == "hosting_retained_pending"
    assert "created-site" in backend_hist.sites

    # Live domain still present blocks deletion even with --confirm-oauth-redirect-removed
    backend_hist.config["authorizedDomains"].append("created-site.web.app")
    out_still = io.StringIO()
    assert (
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(hist_state),
                "--delete-service",
                "--confirm-oauth-redirect-removed",
                "--yes",
            ],
            stdout_stream=out_still,
        )
        == 0
    )
    assert json.loads(out_still.getvalue())["hosting_site_deleted"] is False

    # Remove live domain and pass --confirm-oauth-redirect-removed -> deletes created site and marks complete
    backend_hist.config["authorizedDomains"].remove("created-site.web.app")
    out_del = io.StringIO()
    assert (
        orch.run_cli(
            [
                "teardown",
                "--state-dir",
                str(hist_state),
                "--delete-service",
                "--confirm-oauth-redirect-removed",
                "--yes",
            ],
            stdout_stream=out_del,
        )
        == 0
    )
    del_res = json.loads(out_del.getvalue())
    assert del_res["status"] == "complete"
    assert del_res["hosting_site_deleted"] is True
    assert "created-site" not in backend_hist.sites
    # Deleted tenant_id must NOT be rehydrated from the old manifest on deferred Hosting resume (R3-F6)
    assert json.loads((hist_state / "state.json").read_text(encoding="utf-8"))["ownership"]["tenant_id"] == ""
