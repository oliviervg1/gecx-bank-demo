"""End-to-end behavior tests for ``deploy_gcip_iap.py`` executing real ``deploy_cloud_run`` and ``manage_gcip_users``."""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CLOUDBANK_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deploy_gcip_iap as driver  # noqa: E402
import gcip_common  # noqa: E402
import gcip_rest  # noqa: E402

VALID_SA = "cloudbank-proxy@test-bank-proj.iam.gserviceaccount.com"
VALID_API_KEY = "AIzaSyFakePublicWebKey987654"
VALID_OAUTH_CLIENT = "123456789012-abc123def456.apps.googleusercontent.com"
PROJECT = "test-bank-proj"
PROJECT_NUMBER = "123456789012"
APP_ID = "11111111-2222-3333-4444-555555555555"


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.reason = "OK" if 200 <= status_code < 300 else "ERROR"

    def json(self) -> dict[str, Any]:
        assert self._payload is not None
        return self._payload


class _FakeCloudStack:
    """Realistic in-memory + fake-CLI backend running REAL ``deploy_cloud_run`` and ``manage_gcip_users``."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.cb_dir = tmp_path / "cloudbank"
        self.cb_dir.mkdir(parents=True)
        (self.cb_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (self.cb_dir / ".gcloudignore").write_text("gecx-config.json\n", encoding="utf-8")
        (self.cb_dir / "gecx-config.example.json").write_text(
            (CLOUDBANK_ROOT / "gecx-config.example.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        auth_bin = self.cb_dir / "auth_ui" / "node_modules" / ".bin"
        auth_bin.mkdir(parents=True)
        for tool in ("tsc", "vite"):
            p = auth_bin / tool
            p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            p.chmod(0o755)

        self.bin_dir = tmp_path / "bin"
        self.bin_dir.mkdir()
        self.cmd_log = tmp_path / "cmd_log.jsonl"
        self.npx_cache_log = tmp_path / "npx_cache_log.jsonl"
        self.env_dir = tmp_path / "captured_env"
        self.env_dir.mkdir()
        self.cloud_state_path = tmp_path / "cloud_state.json"

        self._write_fake_binaries()

        # REST state (strictly no account/tenant resurrection after deletion)
        self.config: dict[str, Any] = {
            "name": f"projects/{PROJECT_NUMBER}/config",
            "multiTenant": {"allowTenants": False},
            "signIn": {"allowDuplicateEmails": False},
            "authorizedDomains": ["localhost"],
        }
        self.tenants: dict[str, dict[str, Any]] = {}
        self.idps: dict[str, dict[str, Any]] = {}
        self.accounts: dict[str, dict[str, dict[str, Any]]] = {}
        self.iap_settings: dict[str, Any] = {
            "name": f"projects/{PROJECT_NUMBER}/iap_web/cloud_run-europe-west1/services/cloudbank",
            "accessSettings": {},
        }
        self.secrets = {"oauth-web-secret": "GOCSPX-fake-secret-from-sm"}
        self.rest_mutations: list[tuple[str, str]] = []
        self._uid_seq = 0
        self.set_cloud_state()

    def _write_fake_binaries(self) -> None:
        fake_gcloud = self.bin_dir / "gcloud"
        fake_gcloud.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, shutil, sys\n"
            "args = sys.argv[1:]\n"
            f"log_path = pathlib.Path({str(self.cmd_log)!r})\n"
            f"env_dir = pathlib.Path({str(self.env_dir)!r})\n"
            f"state_path = pathlib.Path({str(self.cloud_state_path)!r})\n"
            "st = json.loads(state_path.read_text(encoding='utf-8'))\n"
            "with log_path.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(['gcloud', *args]) + '\\n')\n"
            "for a in args:\n"
            "    if a.startswith('--env-vars-file='):\n"
            "        idx = len(list(env_dir.iterdir()))\n"
            "        shutil.copyfile(a.split('=', 1)[1], env_dir / f'env_{idx}.yaml')\n"
            "def build_svc():\n"
            "    rev = st.get('latest_rev', 'cloudbank-00001')\n"
            "    gen = st.get('gen', 1)\n"
            "    urls = [f\"https://cloudbank-{st['project_number']}.europe-west1.run.app\"]\n"
            "    return {\n"
            "        'metadata': {'name': 'cloudbank', 'generation': gen, 'annotations': {'run.googleapis.com/urls': json.dumps(urls)}},\n"
            "        'spec': {'template': {'spec': {'containers': [{'image': st.get('image_uri', '')}]}}, 'traffic': st['spec_traffic']},\n"
            "        'status': {'url': urls[0], 'observedGeneration': gen, 'latestCreatedRevisionName': rev, 'latestReadyRevisionName': rev, 'conditions': [{'type': 'Ready', 'status': 'True'}], 'traffic': st['traffic']},\n"
            "    }\n"
            "if args[:2] == ['projects', 'describe']:\n"
            "    print(st['project_number'])\n"
            "elif args[:3] == ['run', 'services', 'describe']:\n"
            "    if not st['service_exists']:\n"
            "        sys.stderr.write('ERROR: (gcloud.run.services.describe) Cannot find service [cloudbank].\\n')\n"
            "        sys.exit(1)\n"
            "    print(json.dumps(build_svc()))\n"
            "elif args[:3] == ['run', 'services', 'delete']:\n"
            "    if not st['service_exists']:\n"
            "        sys.stderr.write('ERROR: Cannot find service [cloudbank].\\n')\n"
            "        sys.exit(1)\n"
            "    st['service_exists'] = False\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "elif args[:2] == ['run', 'deploy']:\n"
            "    st['service_exists'] = True\n"
            "    st['rev_num'] = st.get('rev_num', 0) + 1\n"
            "    st['gen'] = st.get('gen', 0) + 1\n"
            "    st['image_uri'] = next(a.split('=', 1)[1] for a in args if a.startswith('--image='))\n"
            "    rev = f\"cloudbank-0000{st['rev_num']}\"\n"
            "    st['latest_rev'] = rev\n"
            "    if st.get('deploy_causes_split'):\n"
            "        st['traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'revisionName': rev, 'percent': 50}]\n"
            "        st['spec_traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'latestRevision': True, 'percent': 50}]\n"
            "    elif st.get('pinned_split'):\n"
            "        st['traffic'] = [{'revisionName': 'cloudbank-00001', 'percent': 100}]\n"
            "        st['spec_traffic'] = [{'revisionName': 'cloudbank-00001', 'percent': 100}]\n"
            "    else:\n"
            "        st['traffic'] = [{'revisionName': rev, 'percent': 100}]\n"
            "        st['spec_traffic'] = [{'latestRevision': True, 'percent': 100}]\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "    print(json.dumps(build_svc()))\n"
            "elif args[:3] == ['run', 'services', 'update-traffic']:\n"
            "    target_rev = next(a.split('=', 1)[1].split('=')[0] for a in args if a.startswith('--to-revisions='))\n"
            "    st['gen'] = st.get('gen', 1) + 1\n"
            "    st['pinned_split'] = False\n"
            "    st['deploy_causes_split'] = False\n"
            "    st['traffic'] = [{'revisionName': target_rev, 'percent': 100}]\n"
            "    st['spec_traffic'] = [{'revisionName': target_rev, 'percent': 100}]\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "elif args[:3] == ['run', 'services', 'get-iam-policy']:\n"
            "    print(json.dumps(st['run_iam_policy']))\n"
            "elif args[:3] == ['iap', 'settings', 'get']:\n"
            "    print(json.dumps(st['iap_settings']))\n"
            "elif args[:3] == ['iap', 'web', 'get-iam-policy']:\n"
            "    print(json.dumps(st['iap_iam_policy']))\n"
            "elif args[:3] == ['iap', 'web', 'set-iam-policy']:\n"
            "    loaded = json.loads(pathlib.Path(args[3]).read_text(encoding='utf-8'))\n"
            "    st['iap_iam_policy'] = loaded\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "elif args[:3] == ['iap', 'web', 'add-iam-policy-binding']:\n"
            "    member = next(a.split('=', 1)[1] for a in args if a.startswith('--member='))\n"
            "    role = next(a.split('=', 1)[1] for a in args if a.startswith('--role='))\n"
            "    pol = st['iap_iam_policy']\n"
            "    bindings = pol.setdefault('bindings', [])\n"
            "    target = next((b for b in bindings if b.get('role') == role and not b.get('condition')), None)\n"
            "    if target is None:\n"
            "        bindings.append({'role': role, 'members': [member]})\n"
            "    elif member not in target['members']:\n"
            "        target['members'].append(member)\n"
            "    if st.get('drift_iap_iam_after_binding'):\n"
            "        bindings.append({'role': role, 'members': ['user:unexpected-drift@example.com']})\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n",
            encoding="utf-8",
        )
        fake_gcloud.chmod(0o755)

        fake_npm = self.bin_dir / "npm"
        fake_npm.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, sys\n"
            f"with pathlib.Path({str(self.cmd_log)!r}).open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(['npm', *sys.argv[1:]]) + '\\n')\n",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        fake_npx = self.bin_dir / "npx"
        fake_npx.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            f"log_path = pathlib.Path({str(self.cmd_log)!r})\n"
            f"cache_log_path = pathlib.Path({str(self.npx_cache_log)!r})\n"
            f"state_path = pathlib.Path({str(self.cloud_state_path)!r})\n"
            "st = json.loads(state_path.read_text(encoding='utf-8'))\n"
            "with log_path.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(['npx', *args]) + '\\n')\n"
            "with cache_log_path.open('a', encoding='utf-8') as fh:\n"
            "    cache_val = os.environ.get('npm_config_cache')\n"
            "    cache_upper = os.environ.get('NPM_CONFIG_CACHE')\n"
            "    fh.write(json.dumps({'args': args, 'npm_config_cache': cache_val, 'NPM_CONFIG_CACHE': cache_upper, 'exists': bool(cache_val and pathlib.Path(cache_val).is_dir())}) + '\\n')\n"
            "if 'hosting:sites:list' in args:\n"
            "    print(json.dumps({'status': 'success', 'result': {'sites': [{'name': n} for n in st['hosting_sites']]}}))\n"
            "elif 'hosting:sites:create' in args:\n"
            "    idx = args.index('hosting:sites:create')\n"
            "    site = args[idx + 1]\n"
            "    proj = args[args.index('--project') + 1]\n"
            "    full = f'projects/{proj}/sites/{site}'\n"
            "    if full in st['hosting_sites']:\n"
            "        sys.stderr.write('Site already exists\\n')\n"
            "        sys.exit(1)\n"
            "    st['hosting_sites'].append(full)\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "elif 'hosting:sites:delete' in args:\n"
            "    if st.get('fail_next_hosting_delete'):\n"
            "        st['fail_next_hosting_delete'] = False\n"
            "        state_path.write_text(json.dumps(st), encoding='utf-8')\n"
            "        sys.stderr.write('Transient Firebase API failure\\n')\n"
            "        sys.exit(1)\n"
            "    idx = args.index('hosting:sites:delete')\n"
            "    site = args[idx + 1]\n"
            "    proj = args[args.index('--project') + 1]\n"
            "    full = f'projects/{proj}/sites/{site}'\n"
            "    if full not in st['hosting_sites']:\n"
            "        sys.stderr.write('Site not found\\n')\n"
            "        sys.exit(1)\n"
            "    st['hosting_sites'].remove(full)\n"
            "    state_path.write_text(json.dumps(st), encoding='utf-8')\n",
            encoding="utf-8",
        )
        fake_npx.chmod(0o755)

    def set_cloud_state(self, **overrides: Any) -> None:
        base: dict[str, Any] = {
            "project_number": PROJECT_NUMBER,
            "service_exists": False,
            "rev_num": 0,
            "gen": 0,
            "latest_rev": "cloudbank-00001",
            "image_uri": "",
            "traffic": [{"revisionName": "cloudbank-00001", "percent": 100}],
            "spec_traffic": [{"latestRevision": True, "percent": 100}],
            "pinned_split": False,
            "deploy_causes_split": False,
            "run_iam_policy": {"bindings": []},
            "iap_iam_policy": {"bindings": [], "etag": "BwTest01="},
            "iap_settings": self.iap_settings,
            "hosting_sites": [],
            "drift_iap_iam_after_binding": False,
            "fail_next_hosting_delete": False,
        }
        if self.cloud_state_path.exists():
            current = json.loads(self.cloud_state_path.read_text(encoding="utf-8"))
            base.update(current)
        base.update(overrides)
        self.cloud_state_path.write_text(json.dumps(base), encoding="utf-8")

    def read_cloud_state(self) -> dict[str, Any]:
        return json.loads(self.cloud_state_path.read_text(encoding="utf-8"))

    def _sync_iap_to_cloud_state(self) -> None:
        st = self.read_cloud_state()
        st["iap_settings"] = self.iap_settings
        self.cloud_state_path.write_text(json.dumps(st), encoding="utf-8")

    def cmd_calls(self) -> list[list[str]]:
        if not self.cmd_log.exists():
            return []
        return [json.loads(line) for line in self.cmd_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def latest_env_yaml(self) -> dict[str, Any]:
        files = sorted(self.env_dir.glob("env_*.yaml"), key=lambda p: int(p.stem.split("_")[1]))
        assert files, "No Cloud Run env YAML captured"
        return yaml.safe_load(files[-1].read_text(encoding="utf-8"))

    def rest_client(self) -> gcip_rest.GcpRestClient:
        be = self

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
                if method != "GET":
                    be.rest_mutations.append((method, url))
                if url == f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/config":
                    if method == "GET":
                        return _FakeHttpResponse(200, dict(be.config))
                    if method == "PATCH":
                        assert params is not None and json is not None
                        if params["updateMask"] == "multiTenant.allowTenants":
                            be.config["multiTenant"] = json["multiTenant"]
                        elif params["updateMask"] == "authorizedDomains":
                            be.config["authorizedDomains"] = list(json["authorizedDomains"])
                        return _FakeHttpResponse(200, dict(be.config))

                if url == f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/tenants":
                    if method == "GET":
                        return _FakeHttpResponse(200, {"tenants": list(be.tenants.values())})
                    if method == "POST":
                        assert json is not None
                        tid = "cloudbank-t01"
                        obj = {"name": f"projects/{PROJECT}/tenants/{tid}", **json}
                        be.tenants[tid] = obj
                        be.accounts[tid] = {}
                        return _FakeHttpResponse(200, obj)

                t_prefix = f"https://identitytoolkit.googleapis.com/v2/projects/{PROJECT}/tenants/"
                if url.startswith(t_prefix):
                    parts = url[len(t_prefix) :].split("/")
                    tid = parts[0]
                    if len(parts) == 1:
                        if tid not in be.tenants:
                            return _FakeHttpResponse(404, {"error": {"message": "TENANT_NOT_FOUND"}})
                        if method == "GET":
                            return _FakeHttpResponse(200, be.tenants[tid])
                        if method == "PATCH":
                            assert json is not None
                            be.tenants[tid].update(json)
                            return _FakeHttpResponse(200, be.tenants[tid])
                        if method == "DELETE":
                            be.tenants.pop(tid)
                            be.accounts.pop(tid, None)
                            return _FakeHttpResponse(200, {})
                    if len(parts) >= 2 and parts[1] == "defaultSupportedIdpConfigs":
                        if method == "GET":
                            return _FakeHttpResponse(404, {}) if tid not in be.idps else _FakeHttpResponse(200, be.idps[tid])
                        assert json is not None
                        be.idps[tid] = dict(json)
                        return _FakeHttpResponse(200, dict(json))

                v1_prefix = f"https://identitytoolkit.googleapis.com/v1/projects/{PROJECT}/tenants/"
                if url.startswith(v1_prefix):
                    tid, _, action = url[len(v1_prefix) :].partition("/")
                    if tid not in be.accounts:
                        return _FakeHttpResponse(404, {"error": {"message": "TENANT_NOT_FOUND"}})
                    accts = be.accounts[tid]
                    if action == "accounts:lookup" and method == "POST":
                        email = str((json or {}).get("email", [""])[0]).lower()
                        return _FakeHttpResponse(200, {"users": [u for u in accts.values() if u["email"] == email]})
                    if action == "accounts" and method == "POST":
                        assert json is not None
                        email = str(json["email"]).lower()
                        if any(u["email"] == email for u in accts.values()):
                            return _FakeHttpResponse(400, {"error": {"message": "EMAIL_EXISTS"}})
                        be._uid_seq += 1
                        uid = f"uid-{be._uid_seq}"
                        has_pw = bool(json.get("password"))
                        acct: dict[str, Any] = {
                            "localId": uid,
                            "email": email,
                            "emailVerified": False,
                            "disabled": False,
                            "providerUserInfo": [{"providerId": "password"}] if has_pw else [],
                        }
                        if has_pw:
                            acct["passwordHash"] = "hashed-pw"
                        accts[uid] = acct
                        return _FakeHttpResponse(200, {"localId": uid})
                    if action == "accounts:sendOobCode" and method == "POST":
                        return _FakeHttpResponse(200, {})
                    if action == "accounts:batchGet" and method == "GET":
                        return _FakeHttpResponse(200, {"users": list(accts.values())})
                    if action == "accounts:update" and method == "POST":
                        uid = str((json or {}).get("localId") or "")
                        if uid not in accts:
                            return _FakeHttpResponse(404, {"error": {"message": "USER_NOT_FOUND"}})
                        if (json or {}).get("disableUser"):
                            accts[uid]["disabled"] = True
                        return _FakeHttpResponse(200, accts[uid])
                    if action == "accounts:delete" and method == "POST":
                        uid = str((json or {}).get("localId") or "")
                        if uid not in accts:
                            return _FakeHttpResponse(404, {"error": {"message": "USER_NOT_FOUND"}})
                        accts.pop(uid)
                        return _FakeHttpResponse(200, {})

                sm_prefix = f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets/"
                if url.startswith(sm_prefix) and url.endswith("/versions/latest:access"):
                    sec = url[len(sm_prefix) : -len("/versions/latest:access")]
                    b64 = base64.b64encode(be.secrets[sec].encode("utf-8")).decode("ascii")
                    return _FakeHttpResponse(200, {"payload": {"data": b64}})

                if url.startswith("https://iap.googleapis.com/v1/") and url.endswith(":iapSettings"):
                    if method == "GET":
                        return _FakeHttpResponse(200, dict(be.iap_settings))
                    if method == "PATCH":
                        assert json is not None
                        be.iap_settings["accessSettings"] = dict(json.get("accessSettings") or {})
                        be._sync_iap_to_cloud_state()
                        return _FakeHttpResponse(200, dict(be.iap_settings))

                raise AssertionError(f"Unexpected REST call: {method} {url}")

        fake_session: Any = _Session()
        return gcip_rest.GcpRestClient(
            quota_project=PROJECT,
            session=fake_session,
            token_provider=lambda: "fake-adc-token",
        )

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        base = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("CLOUDBANK_", "PROXY_", "IAP_", "GCIP_", "SA_EMAIL", "MAPS_STATIC_"))
        }
        base["PATH"] = f"{self.bin_dir}:{base.get('PATH', '')}"
        if extra:
            base.update(extra)
        return base

    def run(
        self,
        argv: list[str],
        *,
        stdin_text: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        out = io.StringIO()
        log_out = io.StringIO()
        rc = driver.run_cli(
            argv,
            cloudbank_dir=self.cb_dir,
            env=self.env(extra_env),
            stdin_stream=io.StringIO(stdin_text),
            stdout_stream=out,
            deploy_log_stream=log_out,
            rest_client=self.rest_client(),
        )
        assert rc == 0
        return json.loads(out.getvalue())


def _write_0600(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _base_deploy_args(state_dir: Path, pw_file: Path, goog_file: Path) -> list[str]:
    return [
        "deploy",
        "--state-dir",
        str(state_dir),
        "--project",
        PROJECT,
        "--location",
        "eu",
        "--app-id",
        APP_ID,
        "--service-account",
        VALID_SA,
        "--site",
        "cloudbank-auth",
        "--providers",
        "password,google.com",
        "--oauth-client-id",
        VALID_OAUTH_CLIENT,
        "--oauth-secret-name",
        "oauth-web-secret",
        "--password-emails-file",
        str(pw_file),
        "--google-emails-file",
        str(goog_file),
        "--web-api-key",
        VALID_API_KEY,
        "--yes",
    ]


def test_created_service_deploy_add_revoke_teardown_and_hosting_only_release(tmp_path: Path) -> None:
    """Verify full created-service lifecycle: deploy, deny preservation, revoke-users, terminal teardown, and hosting-only release."""
    stack = _FakeCloudStack(tmp_path)
    state_dir = tmp_path / "state"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    deny_file = _write_0600(tmp_path / "deny.txt", ["blocked@example.org"])

    dep = stack.run(
        [
            *_base_deploy_args(state_dir, pw_file, goog_file),
            "--iap-allowed-domains",
            "example.org",
            "--iap-denied-emails-file",
            str(deny_file),
        ]
    )
    assert dep["tenant_id"] == "cloudbank-t01"
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((state_dir / "deployment.gcip-state.json").stat().st_mode) == 0o600
    env_after_deploy = stack.latest_env_yaml()
    assert env_after_deploy["PROXY_IAP_ALLOWED_EMAILS"] == "alice@example.com,bob@gmail.com"
    assert env_after_deploy["PROXY_IAP_ALLOWED_DOMAINS"] == "example.org"
    assert env_after_deploy["PROXY_IAP_DENIED_EMAILS"] == "blocked@example.org"

    # add-users preserves recorded denies in Cloud Run env YAML and private deployment state (F11)
    new_pw = _write_0600(tmp_path / "new-pw.txt", ["carol@example.com"])
    add_res = stack.run(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(new_pw), "--yes"])
    assert add_res["total_allowed_emails"] == 3
    assert add_res["total_denied_emails"] == 1
    env_after_add = stack.latest_env_yaml()
    assert env_after_add["PROXY_IAP_ALLOWED_EMAILS"] == "alice@example.com,bob@gmail.com,carol@example.com"
    assert env_after_add["PROXY_IAP_DENIED_EMAILS"] == "blocked@example.org"

    # revoke-users removes from allowlist, appends to denied_emails, disables account, and persists across future add-users (F11)
    rev_file = _write_0600(tmp_path / "revoke.txt", ["carol@example.com"])
    rev_res = stack.run(
        [
            "revoke-users",
            "--state-dir",
            str(state_dir),
            "--emails-file",
            str(rev_file),
            "--disable-accounts",
            "--yes",
        ]
    )
    assert rev_res["disabled_accounts"] == 1
    assert rev_res["total_denied_emails"] == 2
    env_after_revoke = stack.latest_env_yaml()
    assert env_after_revoke["PROXY_IAP_ALLOWED_EMAILS"] == "alice@example.com,bob@gmail.com"
    assert env_after_revoke["PROXY_IAP_DENIED_EMAILS"] == "blocked@example.org,carol@example.com"
    carol_acct = next(u for u in stack.accounts["cloudbank-t01"].values() if u["email"] == "carol@example.com")
    assert carol_acct["disabled"] is True

    # Re-adding a revoked reviewer is refused cleanly; adding a new reviewer preserves carol's denial
    with pytest.raises(gcip_common.GcipCliError, match="recorded denied_emails"):
        stack.run(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(rev_file), "--yes"])
    dave_file = _write_0600(tmp_path / "dave.txt", ["dave@example.com"])
    stack.run(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(dave_file), "--yes"])
    assert stack.latest_env_yaml()["PROXY_IAP_DENIED_EMAILS"] == "blocked@example.org,carol@example.com"

    # Teardown deletes created service, tenant, and domains, retaining Hosting site pending OAuth redirect removal
    td = stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert td["service_deleted"] is True
    assert td["tenant_deleted"] is True
    assert td["hosting_site_deleted"] is False
    assert stack.read_cloud_state()["service_exists"] is False
    assert stack.tenants == {}
    assert stack.config["authorizedDomains"] == ["localhost"]

    # Repeat teardown is strictly terminal (never reissues Cloud Run delete or tenant delete) (F10, F14)
    calls_before_repeat = len(stack.cmd_calls())
    rest_before_repeat = len(stack.rest_mutations)
    td2 = stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert td2["status"] == "already_torn_down"
    assert len(stack.cmd_calls()) == calls_before_repeat
    assert len(stack.rest_mutations) == rest_before_repeat

    # release-hosting blocks while EITHER .firebaseapp.com OR OAuth confirmation is unresolved (F8, F10)
    stack.config["authorizedDomains"] = ["localhost", "cloudbank-auth.firebaseapp.com"]
    with pytest.raises(gcip_common.GcipCliError, match="cloudbank-auth.firebaseapp.com"):
        stack.run(["release-hosting", "--state-dir", str(state_dir), "--confirm-oauth-redirect-removed", "--yes"])
    stack.config["authorizedDomains"] = ["localhost"]
    with pytest.raises(gcip_common.GcipCliError, match="--confirm-oauth-redirect-removed"):
        stack.run(["release-hosting", "--state-dir", str(state_dir), "--yes"])

    # Hosting-only release deletes ONLY the Hosting site with zero Cloud Run / tenant calls (F10)
    calls_before_rel = len(stack.cmd_calls())
    rest_before_rel = len(stack.rest_mutations)
    rel = stack.run(["release-hosting", "--state-dir", str(state_dir), "--confirm-oauth-redirect-removed", "--yes"])
    assert rel["hosting_site_deleted"] is True
    new_cmds = stack.cmd_calls()[calls_before_rel:]
    assert len(new_cmds) == 1
    assert "hosting:sites:delete" in new_cmds[0]
    assert len(stack.rest_mutations) == rest_before_rel


def test_preexisting_service_iam_rollback_baseline_verification_and_hosting_only_release(
    tmp_path: Path,
) -> None:
    """Verify preexisting-service backup, conditional/absent principal refusals, IAM rollback, and hosting-only release."""
    stack = _FakeCloudStack(tmp_path)
    baseline_policy = {
        "bindings": [
            {"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com"]},
            {
                "role": "roles/iap.httpsResourceAccessor",
                "members": ["user:contractor@example.com"],
                "condition": {"title": "temp", "expression": "request.time < timestamp('2030-01-01T00:00:00Z')"},
            },
        ],
        "etag": "BwPre01=",
    }
    stack.set_cloud_state(service_exists=True, iap_iam_policy=baseline_policy)

    state_dir = tmp_path / "state"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    stack.run(_base_deploy_args(state_dir, pw_file, goog_file))

    assert (state_dir / "iap-iam-backup.gcip-state.json").is_file()
    saved_state = json.loads((state_dir / "deployment.gcip-state.json").read_text(encoding="utf-8"))
    assert saved_state["service_ownership"] == "preexisting"

    # Refuses --delete-service on preexisting service BEFORE clearing IAP (F14)
    with pytest.raises(gcip_common.GcipCliError, match="Refusing --delete-service on preexisting"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["cloudbank-t01"]

    # Refuses absent, conditional-only, domain, and public principals BEFORE clearing IAP (F13)
    for bad_member, pattern in (
        ("user:contractor@example.com", "unconditional roles/iap.httpsResourceAccessor"),
        ("user:stranger@example.com", "unconditional roles/iap.httpsResourceAccessor"),
        ("domain:example.com", "single user:, group:, or serviceAccount:"),
        ("allUsers", "Public or placeholder IAP principal"),
    ):
        with pytest.raises(gcip_common.GcipCliError, match=pattern):
            stack.run(["teardown", "--state-dir", str(state_dir), "--restore-iam-member", bad_member, "--yes"])
        assert stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["cloudbank-t01"]

    # Valid unconditional principal restores exact baseline policy and rolls back to IAM mode (F13)
    td = stack.run(
        ["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"]
    )
    assert td["service_deleted"] is False
    assert td["tenant_deleted"] is True
    assert td["hosting_site_deleted"] is False
    assert stack.read_cloud_state()["service_exists"] is True
    assert stack.latest_env_yaml()["PROXY_IAP_AUTH_MODE"] == "iam"

    # Final release-hosting NEVER deletes the restored Cloud Run service or touches tenants (F10)
    calls_before_rel = len(stack.cmd_calls())
    rel = stack.run(["release-hosting", "--state-dir", str(state_dir), "--confirm-oauth-redirect-removed", "--yes"])
    assert rel["hosting_site_deleted"] is True
    assert stack.read_cloud_state()["service_exists"] is True
    new_cmds = stack.cmd_calls()[calls_before_rel:]
    assert not any(c[:4] == ["gcloud", "run", "services", "delete"] for c in new_cmds)
    assert any("hosting:sites:delete" in c for c in new_cmds)


def test_iam_rollback_missing_backup_and_post_restore_drift_abort_before_tenant_delete(
    tmp_path: Path,
) -> None:
    """Verify missing iap-iam-backup.json aborts before IAP clear and post-restore IAM drift aborts before tenant deletion (F13)."""
    stack = _FakeCloudStack(tmp_path)
    stack.set_cloud_state(
        service_exists=True,
        iap_iam_policy={"bindings": [{"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com"]}]},
    )
    state_dir = tmp_path / "state"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    stack.run(_base_deploy_args(state_dir, pw_file, goog_file))

    # 1. Missing backup refuses BEFORE clearing live IAP
    backup = state_dir / "iap-iam-backup.gcip-state.json"
    backup_bytes = backup.read_text(encoding="utf-8")
    backup.unlink()
    with pytest.raises(gcip_common.GcipCliError, match="Missing pre-cutover"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"])
    assert stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["cloudbank-t01"]

    # 2. Restored backup present, but live IAM policy drifts after rollback -> aborts BEFORE deleting tenant/users
    backup.write_text(backup_bytes, encoding="utf-8")
    backup.chmod(0o600)
    stack.set_cloud_state(drift_iap_iam_after_binding=True)
    with pytest.raises(gcip_common.GcipCliError, match="drifted from reviewed baseline"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--restore-iam-member", "user:owner@example.com", "--yes"])
    assert "cloudbank-t01" in stack.tenants
    assert len(stack.accounts["cloudbank-t01"]) == 2


def test_adopt_existing_site_ownership_verified_before_gcip_writes(tmp_path: Path) -> None:
    """Verify --adopt-existing-site rejects missing and foreign-project sites with zero GCIP mutations (F8)."""
    stack = _FakeCloudStack(tmp_path)
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])

    # Missing site
    with pytest.raises(gcip_common.GcipCliError, match="not found in project"):
        stack.run([*_base_deploy_args(tmp_path / "s1", pw_file, goog_file), "--adopt-existing-site"])
    assert stack.rest_mutations == []
    assert stack.tenants == {}

    # Foreign-project site with matching site ID
    stack.set_cloud_state(hosting_sites=["projects/other-foreign-proj/sites/cloudbank-auth"])
    with pytest.raises(gcip_common.GcipCliError, match="not found in project"):
        stack.run([*_base_deploy_args(tmp_path / "s2", pw_file, goog_file), "--adopt-existing-site"])
    assert stack.rest_mutations == []
    assert stack.tenants == {}

    # Owned same-project site succeeds and is retained on teardown & refused on release-hosting
    stack.set_cloud_state(hosting_sites=[f"projects/{PROJECT}/sites/cloudbank-auth"])
    state_dir = tmp_path / "s3"
    stack.run([*_base_deploy_args(state_dir, pw_file, goog_file), "--adopt-existing-site"])
    td = stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--confirm-oauth-redirect-removed", "--yes"])
    assert td["hosting_site_deleted"] is False
    assert f"projects/{PROJECT}/sites/cloudbank-auth" in stack.read_cloud_state()["hosting_sites"]
    with pytest.raises(gcip_common.GcipCliError, match="adopted/reused Hosting site"):
        stack.run(["release-hosting", "--state-dir", str(state_dir), "--confirm-oauth-redirect-removed", "--yes"])


def test_preflight_refusals_and_secret_distinctness_cause_zero_cloud_writes(tmp_path: Path) -> None:
    """Verify F9 secret distinctness and F15 preflight/provider-alignment checks fail before any writes."""
    stack = _FakeCloudStack(tmp_path)
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])

    refusal_cases: list[tuple[list[str], str]] = [
        # F9: OAuth secret reused as Maps key or signing secret
        (
            [*_base_deploy_args(tmp_path / "r1", pw_file, goog_file), "--maps-static-api-key-secret", "oauth-web-secret"],
            "must be distinct secrets",
        ),
        (
            [
                *_base_deploy_args(tmp_path / "r2", pw_file, goog_file),
                "--maps-static-api-key-secret",
                "maps-key",
                "--maps-static-signing-secret",
                "oauth-web-secret",
            ],
            "must be distinct secrets",
        ),
        # F15: placeholder app-id, invalid cxas-role, non-HTTPS extra-hosts, short/synthetic API key
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r3"), "--project", PROJECT, "--location", "eu",
                "--app-id", "<your-app-id>", "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "password", "--password-emails-file", str(pw_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "Set real gcp_project_id",
        ),
        (
            [*_base_deploy_args(tmp_path / "r4", pw_file, goog_file), "--cxas-role", "not-a-role"],
            "Invalid --cxas-role",
        ),
        (
            [*_base_deploy_args(tmp_path / "r5", pw_file, goog_file), "--extra-hosts", "http://bad.example.com"],
            "Non-HTTPS",
        ),
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r6"), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "password", "--password-emails-file", str(pw_file), "--web-api-key", "short12345", "--yes",
            ],
            "20-128 URL-safe characters",
        ),
        # F15: strict provider/email-file alignment
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r7"), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "password", "--password-emails-file", str(pw_file),
                "--google-emails-file", str(goog_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "Refusing --google-emails-file when 'google.com' provider is disabled",
        ),
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r8"), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "google.com", "--oauth-client-id", VALID_OAUTH_CLIENT,
                "--oauth-secret-name", "oauth-web-secret", "--password-emails-file", str(pw_file),
                "--google-emails-file", str(goog_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "Refusing --password-emails-file when 'password' provider is disabled",
        ),
        # F11: explicit blank deny file fails closed
        (
            [*_base_deploy_args(tmp_path / "r9", pw_file, goog_file), "--iap-denied-emails-file", ""],
            "must not be blank",
        ),
        # Site == project refused
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r10"), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", PROJECT,
                "--providers", "password", "--password-emails-file", str(pw_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "dedicated secondary Firebase Hosting site",
        ),
        # F29: synthetic CI site and project fail closed BEFORE any cloud writes (matching auth_ui_cli.mjs)
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r11"), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth-ci",
                "--providers", "password", "--password-emails-file", str(pw_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "synthetic CI placeholder",
        ),
        (
            [
                "deploy", "--state-dir", str(tmp_path / "r12"), "--project", "cloudbank-ci-project", "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "password", "--password-emails-file", str(pw_file), "--web-api-key", VALID_API_KEY, "--yes",
            ],
            "synthetic CI placeholder",
        ),
    ]
    for argv, expected in refusal_cases:
        with pytest.raises(gcip_common.GcipCliError, match=expected):
            stack.run(argv)
    assert stack.rest_mutations == []
    assert stack.tenants == {}
    assert not any("hosting:sites:create" in c or "builds" in c for c in stack.cmd_calls())

    # Public roles/run.invoker (allUsers) on preexisting service aborts BEFORE any site/tenant/user/build mutations (F15)
    stack.set_cloud_state(
        service_exists=True,
        run_iam_policy={"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]},
    )
    with pytest.raises(gcip_common.GcipCliError, match="allUsers"):
        stack.run(_base_deploy_args(tmp_path / "r_pub", pw_file, goog_file))
    assert stack.rest_mutations == []
    assert stack.tenants == {}
    assert not any("hosting:sites:create" in c or "builds" in c for c in stack.cmd_calls())


def test_ephemeral_policy_traffic_consent_state_dir_reuse_and_google_retry(tmp_path: Path) -> None:
    """Verify F12 uncommitted grant isolation, Google retry handling, state-dir reuse guard, and F16 traffic consent."""
    stack = _FakeCloudStack(tmp_path)
    state_dir = tmp_path / "state"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    stack.run(_base_deploy_args(state_dir, pw_file, goog_file))

    # 0. Interactive cancellation on add-users leaves state untouched and performs zero provisioning (F12)
    cancelled_file = _write_0600(tmp_path / "cancelled.txt", ["cancelled@example.com"])

    class _FakeTty(io.StringIO):
        def isatty(self) -> bool:
            return True

    with pytest.raises(gcip_common.GcipCliError, match="Aborted: adding 1 reviewer"):
        driver.run_cli(
            ["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(cancelled_file)],
            cloudbank_dir=stack.cb_dir,
            env=stack.env(),
            stdin_stream=_FakeTty("n\n"),
            stdout_stream=io.StringIO(),
            deploy_log_stream=io.StringIO(),
            rest_client=stack.rest_client(),
        )
    assert "cancelled@example.com" not in json.loads((state_dir / "deployment.gcip-state.json").read_text(encoding="utf-8"))["allowed_emails"]

    # 1. Rollout fails on post-deploy stale split without --route-all-traffic AFTER Google user A was pre-provisioned (F12, F16)
    goog_a = _write_0600(tmp_path / "goog-a.txt", ["goog-a@gmail.com"])
    stack.set_cloud_state(deploy_causes_split=True)
    with pytest.raises(gcip_common.GcipCliError, match="--route-all-traffic"):
        stack.run(["add-users", "--state-dir", str(state_dir), "--google-emails-file", str(goog_a), "--yes"])

    # State record MUST NOT contain failed goog-a@gmail.com!
    saved = json.loads((state_dir / "deployment.gcip-state.json").read_text(encoding="utf-8"))
    assert "goog-a@gmail.com" not in saved["allowed_emails"]

    # 2. Unrelated add-users for B succeeds with --route-all-traffic and NEVER leaks failed A (F12)
    pw_b = _write_0600(tmp_path / "pw-b.txt", ["pw-b@example.com"])
    stack.run(
        [
            "add-users",
            "--state-dir",
            str(state_dir),
            "--password-emails-file",
            str(pw_b),
            "--route-all-traffic",
            "--yes",
        ]
    )
    env_b = stack.latest_env_yaml()
    assert "pw-b@example.com" in env_b["PROXY_IAP_ALLOWED_EMAILS"]
    assert "goog-a@gmail.com" not in env_b["PROXY_IAP_ALLOWED_EMAILS"]

    # 3. Retrying add-users for pre-provisioned Google user A succeeds cleanly without collision (F12)
    stack.run(
        [
            "add-users",
            "--state-dir",
            str(state_dir),
            "--google-emails-file",
            str(goog_a),
            "--route-all-traffic",
            "--yes",
        ]
    )
    assert "goog-a@gmail.com" in stack.latest_env_yaml()["PROXY_IAP_ALLOWED_EMAILS"]

    # 4. Colliding a Google add-users against an existing password account STILL fails closed!
    with pytest.raises(gcip_common.GcipCliError, match="Refusing collision"):
        stack.run(["add-users", "--state-dir", str(state_dir), "--google-emails-file", str(pw_file), "--yes"])

    # 5. Reusing populated state_dir for any re-deploy fails closed (F12, F19, F20, F21)
    with pytest.raises(gcip_common.GcipCliError, match="non-empty --state-dir"):
        stack.run([*_base_deploy_args(state_dir, pw_file, goog_file), "--service", "other-svc"])

    # 6. Pinned traffic on preexisting service blocks teardown --restore-iam-member BEFORE clearing IAP unless --route-all-traffic (F16)
    stack2 = _FakeCloudStack(tmp_path / "t2")
    stack2.set_cloud_state(
        service_exists=True,
        iap_iam_policy={"bindings": [{"role": "roles/iap.httpsResourceAccessor", "members": ["user:owner@example.com"]}]},
    )
    s2_dir = tmp_path / "t2_state"
    stack2.run(_base_deploy_args(s2_dir, pw_file, goog_file))
    stack2.set_cloud_state(
        pinned_split=True,
        spec_traffic=[{"revisionName": "cloudbank-00000", "percent": 100}],
        traffic=[{"revisionName": "cloudbank-00000", "percent": 100}],
    )
    with pytest.raises(gcip_common.GcipCliError, match="--route-all-traffic"):
        stack2.run(["teardown", "--state-dir", str(s2_dir), "--restore-iam-member", "user:owner@example.com", "--yes"])
    # Live IAP was NOT cleared when traffic consent was missing!
    assert stack2.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["cloudbank-t01"]
    td_ok = stack2.run(
        [
            "teardown",
            "--state-dir",
            str(s2_dir),
            "--restore-iam-member",
            "user:owner@example.com",
            "--route-all-traffic",
            "--yes",
        ]
    )
    assert td_ok["status"] == "completed"


def test_teardown_schema_manifest_project_number_and_live_iap_mismatch_guards(tmp_path: Path) -> None:
    """Verify F14 strict state schema validation, manifest binding, project number, and live IAP target checks."""
    stack = _FakeCloudStack(tmp_path)
    state_dir = tmp_path / "state"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    stack.run(_base_deploy_args(state_dir, pw_file, goog_file))

    state_path = state_dir / "deployment.gcip-state.json"
    orig_state = json.loads(state_path.read_text(encoding="utf-8"))
    manifest_path = state_dir / "gcip-manifest.gcip-state.json"
    orig_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1. Malformed / missing required fields in deployment.gcip-state.json fail closed (F11, F14)
    bad_state = dict(orig_state)
    del bad_state["denied_emails"]
    state_path.write_text(json.dumps(bad_state), encoding="utf-8")
    with pytest.raises(gcip_common.GcipCliError, match="denied_emails"):
        stack.run(["add-users", "--state-dir", str(state_dir), "--password-emails-file", str(pw_file), "--yes"])
    state_path.write_text(json.dumps(orig_state), encoding="utf-8")

    # 2. Mismatched tenant_id in manifest aborts BEFORE clearing IAP, deleting service, OR removing domains (F14)
    bad_manifest = {**orig_manifest, "tenant_id": "other-tenant-99"}
    manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(gcip_common.GcipCliError, match="does not match deployment state"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["cloudbank-t01"]
    assert stack.read_cloud_state()["service_exists"] is True
    assert "cloudbank-auth.web.app" in stack.config["authorizedDomains"]
    manifest_path.write_text(json.dumps(orig_manifest), encoding="utf-8")

    # 3. Live project number mismatch aborts BEFORE any mutations (F14)
    stack.set_cloud_state(project_number="999999999999")
    with pytest.raises(gcip_common.GcipCliError, match="Live project number"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert stack.read_cloud_state()["service_exists"] is True
    stack.set_cloud_state(project_number=PROJECT_NUMBER)

    # 4. Live IAP gcipSettings pointing at a DIFFERENT tenant aborts BEFORE clearing IAP or deleting service (F14)
    stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] = ["different-tenant-77"]
    with pytest.raises(gcip_common.GcipCliError, match="does not match this state directory"):
        stack.run(["teardown", "--state-dir", str(state_dir), "--delete-service", "--yes"])
    assert stack.iap_settings["accessSettings"]["gcipSettings"]["tenantIds"] == ["different-tenant-77"]
    assert stack.read_cloud_state()["service_exists"] is True

    # 5. Forbidden CLI flags never echo secrets and state dir inside cloudbank/ is refused
    secret = "private.user@example.com"
    with pytest.raises(gcip_common.GcipCliError) as exc_flag:
        driver.run_cli(["deploy", f"--email={secret}"])
    assert secret not in str(exc_flag.value)
    with pytest.raises(gcip_common.GcipCliError, match="inside Cloud Run build context"):
        driver._ensure_state_dir(str(CLOUDBANK_ROOT / "bad-state"))


def test_clean_state_dir_guards_google_retry_edge_cases_and_hosting_delete_recovery(
    tmp_path: Path,
) -> None:
    """Verify F19/F20/F21 clean state-dir enforcement, F22 strict Google retry checks, and F23 Hosting delete recovery."""
    stack = _FakeCloudStack(tmp_path)
    state_dir = tmp_path / "state_active"
    pw_file = _write_0600(tmp_path / "pw.txt", ["alice@example.com"])
    goog_file = _write_0600(tmp_path / "goog.txt", ["bob@gmail.com"])
    stack.run([*_base_deploy_args(state_dir, pw_file, goog_file), "--iap-allowed-domains", "example.org"])

    # F20: revoke without --disable-accounts -> repeating deploy on same state_dir is refused (denies stay intact!)
    rev_file = _write_0600(tmp_path / "rev.txt", ["alice@example.com"])
    stack.run(["revoke-users", "--state-dir", str(state_dir), "--emails-file", str(rev_file), "--yes"])
    calls_before = len(stack.cmd_calls())
    with pytest.raises(gcip_common.GcipCliError, match="non-empty --state-dir"):
        stack.run([*_base_deploy_args(state_dir, pw_file, goog_file), "--iap-allowed-domains", "example.org"])
    # F19: Google -> password-only downgrade redeploy on same state_dir is also refused!
    with pytest.raises(gcip_common.GcipCliError, match="non-empty --state-dir"):
        stack.run(
            [
                "deploy", "--state-dir", str(state_dir), "--project", PROJECT, "--location", "eu",
                "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-auth",
                "--providers", "password", "--password-emails-file", str(pw_file),
                "--web-api-key", VALID_API_KEY, "--yes",
            ]
        )
    assert len(stack.cmd_calls()) == calls_before
    assert "alice@example.com" in json.loads((state_dir / "deployment.gcip-state.json").read_text(encoding="utf-8"))["denied_emails"]

    # F21: leftover manifest or IAM backup from an incomplete run refuses deploy with zero writes
    for leftover_name in ("gcip-manifest.gcip-state.json", "iap-iam-backup.gcip-state.json"):
        stale_dir = tmp_path / f"stale_{leftover_name}"
        stale_dir.mkdir(mode=0o700)
        stale_dir.chmod(0o700)
        _write_0600(stale_dir / leftover_name, ["{}"])
        with pytest.raises(gcip_common.GcipCliError, match="non-empty --state-dir"):
            stack.run(_base_deploy_args(stale_dir, pw_file, goog_file))
    assert len(stack.cmd_calls()) == calls_before

    # F22: Google placeholder retry rejects verified providerless accounts and malformed providerUserInfo
    stack.accounts["cloudbank-t01"]["uid-verified-noprov"] = {
        "localId": "uid-verified-noprov",
        "email": "verified-noprov@gmail.com",
        "emailVerified": True,
        "disabled": False,
        "providerUserInfo": [],
    }
    stack.accounts["cloudbank-t01"]["uid-malformed-prov"] = {
        "localId": "uid-malformed-prov",
        "email": "malformed-prov@gmail.com",
        "emailVerified": False,
        "disabled": False,
        "providerUserInfo": [{}],
    }
    for email in ("verified-noprov@gmail.com", "malformed-prov@gmail.com"):
        f = _write_0600(tmp_path / f"{email}.txt", [email])
        with pytest.raises(gcip_common.GcipCliError, match="Refusing collision"):
            stack.run(["add-users", "--state-dir", str(state_dir), "--google-emails-file", str(f), "--yes"])

    # F23: Failed Hosting delete during password-only teardown still persists teardown_complete=True,
    # allowing clean release-hosting retry with zero Cloud Run / IAP / tenant reissues!
    stack_pw = _FakeCloudStack(tmp_path / "pw_only")
    s_pw = tmp_path / "state_pw_only"
    stack_pw.run(
        [
            "deploy", "--state-dir", str(s_pw), "--project", PROJECT, "--location", "eu",
            "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-pw",
            "--providers", "password", "--password-emails-file", str(pw_file),
            "--web-api-key", VALID_API_KEY, "--yes",
        ]
    )
    stack_pw.set_cloud_state(fail_next_hosting_delete=True)
    with pytest.raises(gcip_common.GcipCliError, match="hosting:sites:delete"):
        stack_pw.run(["teardown", "--state-dir", str(s_pw), "--delete-service", "--yes"])

    failed_del_rec = json.loads(stack_pw.npx_cache_log.read_text(encoding="utf-8").splitlines()[-1])
    assert failed_del_rec["args"][:3] == ["--yes", driver._FIREBASE_TOOLS_SPEC, "hosting:sites:delete"]
    assert failed_del_rec["exists"] is True
    assert not Path(failed_del_rec["npm_config_cache"]).exists()

    saved_pw = json.loads((s_pw / "deployment.gcip-state.json").read_text(encoding="utf-8"))
    assert saved_pw["teardown_complete"] is True
    assert saved_pw["hosting_site_deleted"] is False
    assert stack_pw.read_cloud_state()["service_exists"] is False
    assert stack_pw.tenants == {}

    cmds_before = len(stack_pw.cmd_calls())
    rest_before = len(stack_pw.rest_mutations)
    rel = stack_pw.run(["release-hosting", "--state-dir", str(s_pw), "--yes"])
    assert rel["hosting_site_deleted"] is True
    assert len(stack_pw.rest_mutations) == rest_before
    new_cmds = stack_pw.cmd_calls()[cmds_before:]
    assert len(new_cmds) == 1 and "hosting:sites:delete" in new_cmds[0]


def test_firebase_tools_pinned_and_uses_cleaned_temp_cache(tmp_path: Path) -> None:
    """Every firebase-tools invocation uses the pinned version and a cleaned temporary npm cache."""
    stack = _FakeCloudStack(tmp_path / "npx_pin")
    state_dir = tmp_path / "state_npx_pin"
    pw_file = _write_0600(tmp_path / "pw.txt", ["reviewer@example.com"])
    ambient_cache = tmp_path / "ambient_npm_cache"
    ambient_cache.mkdir()
    stack.set_cloud_state(hosting_sites=[f"projects/{PROJECT}/sites/cloudbank-pin"])

    env_with_ambient = {
        "PATH": f"{stack.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "NPM_CONFIG_CACHE": str(ambient_cache),
    }
    res = driver.run_cli(
        [
            "deploy", "--state-dir", str(state_dir), "--project", PROJECT, "--location", "eu",
            "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-pin",
            "--adopt-existing-site", "--providers", "password",
            "--password-emails-file", str(pw_file), "--web-api-key", VALID_API_KEY, "--yes",
        ],
        cloudbank_dir=stack.cb_dir,
        env=env_with_ambient,
        rest_client=stack.rest_client(),
        stdout_stream=io.StringIO(),
    )
    assert res == 0

    deploy_records = [
        json.loads(line)
        for line in stack.npx_cache_log.read_text(encoding="utf-8").splitlines()
    ]
    assert [r["args"][2] for r in deploy_records] == ["hosting:sites:list", "deploy"]
    deploy_caches = set()
    for rec in deploy_records:
        assert rec["args"][:2] == ["--yes", driver._FIREBASE_TOOLS_SPEC]
        assert rec["args"][1] == "firebase-tools@16.0.1"
        assert rec["NPM_CONFIG_CACHE"] is None
        cache_dir = rec["npm_config_cache"]
        assert cache_dir and cache_dir != str(ambient_cache)
        assert rec["exists"] is True
        assert not Path(cache_dir).exists()
        deploy_caches.add(cache_dir)
    # Single deploy shares one temporary cache across all firebase-tools calls.
    assert len(deploy_caches) == 1

    # Verify default (non-adopted) deploy pins and shares one cleaned cache across create + deploy.
    stack_create = _FakeCloudStack(tmp_path / "npx_pin_create")
    state_create = tmp_path / "state_npx_pin_create"
    res_create = driver.run_cli(
        [
            "deploy", "--state-dir", str(state_create), "--project", PROJECT, "--location", "eu",
            "--app-id", APP_ID, "--service-account", VALID_SA, "--site", "cloudbank-create",
            "--providers", "password", "--password-emails-file", str(pw_file),
            "--web-api-key", VALID_API_KEY, "--yes",
        ],
        cloudbank_dir=stack_create.cb_dir,
        env={
            "PATH": f"{stack_create.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "NPM_CONFIG_CACHE": str(ambient_cache),
        },
        rest_client=stack_create.rest_client(),
        stdout_stream=io.StringIO(),
    )
    assert res_create == 0
    create_records = [
        json.loads(line)
        for line in stack_create.npx_cache_log.read_text(encoding="utf-8").splitlines()
    ]
    assert [r["args"][2] for r in create_records] == ["hosting:sites:create", "deploy"]
    create_caches = set()
    for rec in create_records:
        assert rec["args"][:2] == ["--yes", driver._FIREBASE_TOOLS_SPEC]
        assert rec["NPM_CONFIG_CACHE"] is None
        cache_dir = rec["npm_config_cache"]
        assert cache_dir and cache_dir != str(ambient_cache)
        assert rec["exists"] is True
        assert not Path(cache_dir).exists()
        create_caches.add(cache_dir)
    assert len(create_caches) == 1

    stack.set_cloud_state(hosting_sites=[f"projects/{PROJECT}/sites/cloudbank-del"])
    driver._delete_hosting_site(
        {"site": "cloudbank-del", "project": PROJECT},
        env=env_with_ambient,
    )
    all_records = [
        json.loads(line)
        for line in stack.npx_cache_log.read_text(encoding="utf-8").splitlines()
    ]
    delete_rec = all_records[-1]
    assert delete_rec["args"][:3] == ["--yes", "firebase-tools@16.0.1", "hosting:sites:delete"]
    assert delete_rec["NPM_CONFIG_CACHE"] is None
    assert delete_rec["exists"] is True
    assert not Path(delete_rec["npm_config_cache"]).exists()
