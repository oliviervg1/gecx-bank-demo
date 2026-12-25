"""Unit tests for ``cloudbank/scripts/deploy_cloud_run.py`` (IAM and GCIP modes + traffic guards)."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(CLOUDBANK_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import deploy_cloud_run as dcr  # noqa: E402
import gcip_common  # noqa: E402

VALID_SA = "cloudbank-proxy@test-bank-proj.iam.gserviceaccount.com"
VALID_LOGIN_URI = "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345"
VALID_TENANT_ID = "cloudbank-ExtDemo-AbC12"


def _build_deploy_harness(tmp_path: Path) -> dict[str, Any]:
    """Create an isolated cloudbank dir + fake ``gcloud`` binary for ``deploy_cloud_run.py``."""
    cb_dir = tmp_path / "cloudbank"
    cb_dir.mkdir(parents=True)
    (cb_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (cb_dir / ".gcloudignore").write_text("gecx-config.json\n", encoding="utf-8")
    (cb_dir / "gecx-config.example.json").write_text(
        (CLOUDBANK_ROOT / "gecx-config.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gcloud_log = tmp_path / "gcloud_calls.jsonl"
    captured_env_dir = tmp_path / "captured_env"
    captured_env_dir.mkdir()
    captured_iap_settings = tmp_path / "captured_iap_settings.json"
    state_file = tmp_path / "fake_state.json"

    fake_gcloud = bin_dir / "gcloud"
    fake_gcloud.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, shutil, sys\n"
        "args = sys.argv[1:]\n"
        f"log_path = pathlib.Path({str(gcloud_log)!r})\n"
        f"env_dir = pathlib.Path({str(captured_env_dir)!r})\n"
        f"iap_out = pathlib.Path({str(captured_iap_settings)!r})\n"
        f"state_path = pathlib.Path({str(state_file)!r})\n"
        "state = json.loads(state_path.read_text(encoding='utf-8'))\n"
        "with log_path.open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'args': args, 'ux': os.environ.get('CLOUDSDK_CORE_INTERACTIVE_UX_STYLE')}) + '\\n')\n"
        "for a in args:\n"
        "    if a.startswith('--env-vars-file='):\n"
        "        idx = len(list(env_dir.iterdir()))\n"
        "        shutil.copyfile(a.split('=', 1)[1], env_dir / f'env_{idx}.yaml')\n"
        "def build_svc(rev, created_rev, gen, ready, traffic, spec_traffic):\n"
        "    urls = state.get('urls', ['https://cloudbank-123456789012.europe-west1.run.app'])\n"
        "    return {\n"
        "        'metadata': {\n"
        "            'name': 'cloudbank',\n"
        "            'generation': gen,\n"
        "            'annotations': {'run.googleapis.com/urls': json.dumps(urls)},\n"
        "        },\n"
        "        'spec': {\n"
        "            'template': {'spec': {'containers': [{'image': state.get('image_uri', '')}]}},\n"
        "            'traffic': spec_traffic,\n"
        "        },\n"
        "        'status': {\n"
        "            'url': urls[0],\n"
        "            'observedGeneration': gen,\n"
        "            'latestReadyRevisionName': rev,\n"
        "            'latestCreatedRevisionName': created_rev,\n"
        "            'conditions': [{'type': 'Ready', 'status': ready}],\n"
        "            'traffic': traffic,\n"
        "        },\n"
        "    }\n"
        "if args[:2] == ['projects', 'describe']:\n"
        "    print(state.get('project_number', '123456789012'))\n"
        "elif args[:3] == ['artifacts', 'repositories', 'describe']:\n"
        "    sys.exit(1 if state.get('ar_missing') else 0)\n"
        "elif args[:4] == ['secrets', 'versions', 'access', 'latest']:\n"
        "    if state.get('secret_read_fail_stdout_only'):\n"
        "        sys.stdout.write(state['secret_read_fail_stdout_only'])\n"
        "        sys.exit(1)\n"
        "    print(state.get('oauth_secret_value', 'synthetic-oauth-client-secret'))\n"
        "elif args[:3] == ['iap', 'settings', 'set']:\n"
        "    shutil.copyfile(args[3], iap_out)\n"
        "elif args[:2] == ['run', 'deploy']:\n"
        "    state['exists'] = True\n"
        "    state['rev_num'] = state.get('rev_num', 0) + 1\n"
        "    state['gen'] = state.get('gen', 0) + 1\n"
        "    state['image_uri'] = next(a.split('=', 1)[1] for a in args if a.startswith('--image='))\n"
        "    rev = f'cloudbank-0000{state[\"rev_num\"]}'\n"
        "    state['latest_created'] = rev\n"
        "    state['latest_ready'] = rev\n"
        "    if state.get('stale_split'):\n"
        "        state['traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'revisionName': rev, 'percent': 50}]\n"
        "        state['spec_traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'latestRevision': True, 'percent': 50}]\n"
        "    elif state.get('spec_only_pin'):\n"
        "        state['traffic'] = [{'revisionName': rev, 'percent': 100}]\n"
        "        state['spec_traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 100}]\n"
        "    elif state.get('stale_tag'):\n"
        "        state['traffic'] = [{'revisionName': rev, 'percent': 100}, {'revisionName': 'cloudbank-00000', 'percent': 0, 'tag': 'canary'}]\n"
        "        state['spec_traffic'] = [{'latestRevision': True, 'percent': 100}, {'revisionName': 'cloudbank-00000', 'percent': 0, 'tag': 'canary'}]\n"
        "    else:\n"
        "        state['traffic'] = [{'revisionName': rev, 'percent': 100}]\n"
        "        state['spec_traffic'] = [{'latestRevision': True, 'percent': 100}]\n"
        "    state_path.write_text(json.dumps(state), encoding='utf-8')\n"
        "    print(json.dumps(build_svc(rev, rev, state['gen'], 'True', state['traffic'], state['spec_traffic'])))\n"
        "elif args[:3] == ['run', 'services', 'update']:\n"
        "    state['rev_num'] = state.get('rev_num', 1) + 1\n"
        "    state['gen'] = state.get('gen', 1) + 1\n"
        "    rev = f'cloudbank-0000{state[\"rev_num\"]}'\n"
        "    state['latest_created'] = rev\n"
        "    state['latest_ready'] = rev\n"
        "    if state.get('stale_split'):\n"
        "        state['traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'revisionName': rev, 'percent': 50}]\n"
        "        state['spec_traffic'] = [{'revisionName': 'cloudbank-00000', 'percent': 50}, {'latestRevision': True, 'percent': 50}]\n"
        "    elif state.get('stale_tag'):\n"
        "        state['traffic'] = [{'revisionName': rev, 'percent': 100}, {'revisionName': 'cloudbank-00000', 'percent': 0, 'tag': 'canary'}]\n"
        "        state['spec_traffic'] = [{'latestRevision': True, 'percent': 100}, {'revisionName': 'cloudbank-00000', 'percent': 0, 'tag': 'canary'}]\n"
        "    else:\n"
        "        state['traffic'] = [{'revisionName': rev, 'percent': 100}]\n"
        "        state['spec_traffic'] = [{'latestRevision': True, 'percent': 100}]\n"
        "    state_path.write_text(json.dumps(state), encoding='utf-8')\n"
        "    print(json.dumps(build_svc(rev, rev, state['gen'], 'True', state['traffic'], state['spec_traffic'])))\n"
        "elif args[:3] == ['run', 'services', 'update-traffic']:\n"
        "    target_rev = next(a.split('=', 1)[1].split('=')[0] for a in args if a.startswith('--to-revisions='))\n"
        "    state['gen'] = state.get('gen', 1) + 1\n"
        "    state['reconciled'] = True\n"
        "    if not state.get('fail_reconcile'):\n"
        "        if '--clear-tags' in args:\n"
        "            state['traffic'] = [{'revisionName': target_rev, 'percent': 100}]\n"
        "            state['spec_traffic'] = [{'revisionName': target_rev, 'percent': 100}]\n"
        "        else:\n"
        "            existing_tags = [t for t in state.get('traffic', []) if t.get('tag')]\n"
        "            existing_spec_tags = [t for t in state.get('spec_traffic', []) if t.get('tag')]\n"
        "            state['traffic'] = [{'revisionName': target_rev, 'percent': 100}, *existing_tags]\n"
        "            state['spec_traffic'] = [{'revisionName': target_rev, 'percent': 100}, *existing_spec_tags]\n"
        "    state_path.write_text(json.dumps(state), encoding='utf-8')\n"
        "elif args[:3] == ['run', 'services', 'describe']:\n"
        "    state['describe_count'] = state.get('describe_count', 0) + 1\n"
        "    state_path.write_text(json.dumps(state), encoding='utf-8')\n"
        "    if not state.get('exists'):\n"
        "        if state.get('pre_describe_error'):\n"
        "            sys.stderr.write(state['pre_describe_error'] + '\\n')\n"
        "            sys.exit(1)\n"
        "        if state.get('pre_describe_empty'):\n"
        "            sys.exit(0)\n"
        "        sys.stderr.write('ERROR: (gcloud.run.services.describe) Cannot find service [cloudbank].\\n')\n"
        "        sys.exit(1)\n"
        "    rev_created = state.get('latest_created', 'cloudbank-00001')\n"
        "    rev_ready = state.get('latest_ready', rev_created)\n"
        "    ready = state.get('ready_status', 'True')\n"
        "    if state.get('competing_revision_after_deploy') and state['describe_count'] >= 3:\n"
        "        rev_created = 'cloudbank-00099'\n"
        "        rev_ready = 'cloudbank-00099'\n"
        "    if state.get('ready_false_after_reconcile') and state.get('reconciled'):\n"
        "        ready = 'False'\n"
        "    print(json.dumps(build_svc(\n"
        "        rev_ready,\n"
        "        rev_created,\n"
        "        state.get('gen', 1),\n"
        "        ready,\n"
        "        state.get('traffic', [{'revisionName': rev_ready, 'percent': 100}]),\n"
        "        state.get('spec_traffic', [{'latestRevision': True, 'percent': 100}]),\n"
        "    )))\n"
        "elif args[:3] == ['run', 'services', 'get-iam-policy']:\n"
        "    print(json.dumps(state.get('run_iam_policy', {'bindings': []})))\n"
        "elif args[:3] == ['iap', 'settings', 'get']:\n"
        "    print(json.dumps(state.get('iap_settings', {})))\n",
        encoding="utf-8",
    )
    fake_gcloud.chmod(0o755)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CLOUDBANK_", "PROXY_", "IAP_", "GCIP_", "SA_EMAIL", "MAPS_STATIC_"))
    }
    clean_env["PATH"] = f"{bin_dir}:{clean_env.get('PATH', '')}"
    clean_env.update(
        {
            "CLOUDBANK_GCP_PROJECT_ID": "test-bank-proj",
            "CLOUDBANK_LOCATION": "eu",
            "CLOUDBANK_APP_ID": "11111111-2222-3333-4444-555555555555",
        }
    )

    iap_gcip_calls: list[dict[str, str]] = []

    def reset_state(**overrides: Any) -> None:
        base = {
            "exists": False,
            "rev_num": 0,
            "gen": 0,
            "describe_count": 0,
            "urls": ["https://cloudbank-123456789012.europe-west1.run.app"],
            "ready_status": "True",
            "run_iam_policy": {"bindings": []},
            "iap_settings": {},
        }
        base.update(overrides)
        state_file.write_text(json.dumps(base), encoding="utf-8")
        gcloud_log.unlink(missing_ok=True)
        captured_iap_settings.unlink(missing_ok=True)
        iap_gcip_calls.clear()
        for item in captured_env_dir.iterdir():
            item.unlink()

    def run(
        args: list[str],
        *,
        stdin_text: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        merged_env = {**clean_env, **(extra_env or {})}
        out_buf = io.StringIO()
        try:
            rc = dcr.run_cli(
                args,
                cloudbank_dir=cb_dir,
                env=merged_env,
                stdin_stream=io.StringIO(stdin_text),
                stdout_stream=out_buf,
                set_iap_gcip_fn=lambda **call_kwargs: iap_gcip_calls.append(
                    {k: str(v) for k, v in call_kwargs.items()}
                ),
            )
            return rc, out_buf.getvalue(), ""
        except gcip_common.GcipCliError as exc:
            return 1, out_buf.getvalue(), gcip_common.redact_sensitive(str(exc))

    reset_state()
    return {
        "cb_dir": cb_dir,
        "run": run,
        "reset": reset_state,
        "gcloud_log": gcloud_log,
        "iap_gcip_calls": iap_gcip_calls,
        "env_dir": captured_env_dir,
        "iap_settings_out": captured_iap_settings,
    }


def _write_email_file(path: Path, lines: list[str], mode: int = 0o600) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


def test_gcip_two_step_url_sync_apostrophe_email_and_exact_iap_invocation(tmp_path: Path) -> None:
    """Verify both env_0 and env_1 YAML files, zero email argv leaks, rev-2 traffic, and exact set-iap-gcip call."""
    h = _build_deploy_harness(tmp_path)
    allowed_file = _write_email_file(
        tmp_path / "allowed.txt",
        ["# external reviewers", "O'Connor@Example.COM", "reviewer.two@example.org"],
    )
    denied_file = _write_email_file(tmp_path / "denied.txt", ["blocked@example.org"])
    h["reset"](
        urls=[
            "https://cloudbank-legacy99-ew.a.run.app",
            "https://cloudbank-123456789012.europe-west1.run.app",
        ],
        stale_split=True,
    )

    rc, stdout, stderr = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "gcip",
            "--gcip-tenant-id",
            VALID_TENANT_ID,
            "--gcip-login-page-uri",
            VALID_LOGIN_URI,
            "--iap-allowed-emails-file",
            str(allowed_file),
            "--iap-allowed-domains",
            "example.org",
            "--iap-denied-emails-file",
            str(denied_file),
            "--iap-allowed-providers",
            "password,google.com",
            "--route-all-traffic",
            "--yes",
        ]
    )
    assert rc == 0, stderr

    gcloud_raw = h["gcloud_log"].read_text(encoding="utf-8")
    assert "https://cloudbank-123456789012.europe-west1.run.app" in stdout
    assert "https://cloudbank-legacy99-ew.a.run.app" not in stdout
    for leaked in ("o'connor@example.com", "reviewer.two@example.org", "blocked@example.org"):
        assert leaked not in stdout.lower()
        assert leaked not in stderr.lower()
        assert leaked not in gcloud_raw.lower()

    env_files = sorted(h["env_dir"].glob("env_*.yaml"))
    assert len(env_files) == 2
    for idx, env_path in enumerate(env_files):
        parsed = yaml.safe_load(env_path.read_text(encoding="utf-8"))
        assert parsed["PROXY_IAP_AUTH_MODE"] == "gcip"
        assert parsed["PROXY_IAP_GCIP_PROJECT_ID"] == "test-bank-proj"
        assert parsed["PROXY_IAP_GCIP_TENANT_ID"] == VALID_TENANT_ID
        assert parsed["PROXY_IAP_ALLOWED_EMAILS"] == "o'connor@example.com,reviewer.two@example.org"
        assert parsed["PROXY_IAP_ALLOWED_DOMAINS"] == "example.org"
        assert parsed["PROXY_IAP_DENIED_EMAILS"] == "blocked@example.org"
        assert parsed["PROXY_IAP_ALLOWED_PROVIDERS"] == "password,google.com"
        if idx == 1:
            assert "cloudbank-legacy99-ew.a.run.app" in parsed["PROXY_ALLOWED_HOSTS"]

    gcloud_calls = [json.loads(line)["args"] for line in gcloud_raw.splitlines()]
    traffic_calls = [c for c in gcloud_calls if c[:3] == ["run", "services", "update-traffic"]]
    assert len(traffic_calls) == 1
    assert "--to-revisions=cloudbank-00002=100" in traffic_calls[0]
    assert "--clear-tags" not in traffic_calls[0]
    assert "--quiet" in traffic_calls[0]
    assert not any(c[:3] == ["iap", "web", "add-iam-policy-binding"] for c in gcloud_calls)

    assert h["iap_gcip_calls"] == [
        {
            "project": "test-bank-proj",
            "project_number": "123456789012",
            "region": "europe-west1",
            "service": "cloudbank",
            "tenant_id": VALID_TENANT_ID,
            "login_page_uri": VALID_LOGIN_URI,
        }
    ]


def test_iam_mode_oauth_maps_secrets_and_non_https_url_refusal(tmp_path: Path) -> None:
    """Verify IAM mode custom OAuth settings, Maps Static --update-secrets, and non-HTTPS URL refusal."""
    h = _build_deploy_harness(tmp_path)
    h["reset"](ar_missing=True)

    rc, stdout, stderr = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "iam",
            "--iap-domains",
            "example.com",
            "--iap-members",
            "user:alice@example.com",
            "--iap-oauth-client-id",
            "123456.apps.googleusercontent.com",
            "--iap-oauth-secret-name",
            "iap-oauth-secret",
            "--maps-static-api-key-secret",
            "cloudbank-maps-key",
            "--maps-static-signing-secret",
            "cloudbank-maps-sign",
            "--cxas-role",
            "roles/ces.client",
            "--yes",
        ]
    )
    assert rc == 0, stderr
    assert "iam mode" in stdout
    assert not h["iap_gcip_calls"]

    calls = [json.loads(line) for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    assert all(c["ux"] == "OFF" for c in calls)
    args_list = [c["args"] for c in calls]
    assert any(a[:3] == ["artifacts", "repositories", "create"] for a in args_list)
    deploy_call = next(a for a in args_list if a[:2] == ["run", "deploy"])
    assert "--no-allow-unauthenticated" in deploy_call
    assert "--iap" in deploy_call
    assert "--session-affinity" in deploy_call
    assert (
        "--update-secrets=PROXY_MAPS_STATIC_API_KEY=cloudbank-maps-key:latest,"
        "PROXY_MAPS_STATIC_SIGNING_SECRET=cloudbank-maps-sign:latest"
    ) in deploy_call
    assert not any(a.startswith("--set-secrets") for a in deploy_call)
    iap_settings = json.loads(h["iap_settings_out"].read_text(encoding="utf-8"))
    assert iap_settings == {
        "accessSettings": {
            "oauthSettings": {
                "clientId": "123456.apps.googleusercontent.com",
                "clientSecret": "synthetic-oauth-client-secret",
            }
        }
    }
    iap_members = [
        next(x.split("=", 1)[1] for x in a if x.startswith("--member="))
        for a in args_list
        if a[:3] == ["iap", "web", "add-iam-policy-binding"]
    ]
    assert iap_members == ["user:alice@example.com", "domain:example.com"]

    # Non-HTTPS URL advertised by Cloud Run aborts cleanly
    h["reset"](urls=["http://insecure.example.com"])
    rc_bad, _, err_bad = h["run"](
        ["--service-account", VALID_SA, "--iap-domains", "example.com", "--yes"]
    )
    assert rc_bad != 0
    assert "non-HTTPS" in err_bad


def test_secret_free_refusals_private_file_checks_in_context_tmpdir_and_stdin_mode(
    tmp_path: Path,
) -> None:
    """Verify value-free flag refusals, private-file/TMPDIR containment, explicit blanks, and stdin gating."""
    h = _build_deploy_harness(tmp_path)
    valid_allowed = _write_email_file(tmp_path / "allowed.txt", ["reviewer@example.com"])
    insecure_allowed = _write_email_file(tmp_path / "insecure.txt", ["reviewer@example.com"], mode=0o644)
    symlink_allowed = tmp_path / "sym-allowed.txt"
    symlink_allowed.symlink_to(valid_allowed)
    in_context_allowed = _write_email_file(h["cb_dir"] / "in-context.txt", ["reviewer@example.com"])
    in_context_tmpdir = h["cb_dir"] / "tmp-inside-context"
    in_context_tmpdir.mkdir()
    empty_deny = _write_email_file(tmp_path / "empty-deny.txt", ["# comments only"])

    secret_val = "private.leak.check@example.com"
    secret_tok = "synthetic-forbidden-token-999"
    for bad_args, hidden_value in (
        (["--service-account", VALID_SA, "--iap-auth-mode", "gcip", f"--iap-allowed-emails={secret_val}", "--yes"], secret_val),
        (["--service-account", VALID_SA, "--iap-auth-mode", "gcip", "--iap-allowed-emails", secret_val, "--yes"], secret_val),
        (["--service-account", VALID_SA, "--iap-auth-mode", "gcip", f"--iap-denied-emails={secret_val}", "--yes"], secret_val),
        (["--service-account", VALID_SA, "--iap-domains", "example.com", f"--auth-token={secret_tok}", "--yes"], secret_tok),
        (["--service-account", secret_val, "--iap-domains", "example.com", "--yes"], secret_val),
    ):
        h["reset"]()
        rc, out, err = h["run"](bad_args)
        assert rc != 0
        assert hidden_value not in out
        assert hidden_value not in err
        assert not h["gcloud_log"].exists()

    base = [
        "--service-account",
        VALID_SA,
        "--iap-auth-mode",
        "gcip",
        "--gcip-tenant-id",
        VALID_TENANT_ID,
        "--gcip-login-page-uri",
        VALID_LOGIN_URI,
        "--yes",
    ]
    refusal_cases: list[tuple[list[str], dict[str, str], str]] = [
        ([*base, "--iap-allowed-emails-file", str(insecure_allowed)], {}, "Refusing insecure or executable permissions"),
        ([*base, "--iap-allowed-emails-file", str(symlink_allowed)], {}, "Refusing symlink"),
        ([*base, "--iap-allowed-emails-file", str(in_context_allowed)], {}, "inside Cloud Run build context"),
        ([*base, "--iap-allowed-emails-file", str(valid_allowed)], {"TMPDIR": str(in_context_tmpdir)}, "inside Cloud Run build context"),
        ([*base, "--iap-allowed-domains", "example.com", "--iap-denied-emails-file", ""], {}, "must not be blank"),
        ([*base, "--iap-allowed-domains", "example.com"], {"IAP_DENIED_EMAILS_FILE": ""}, "must not be blank"),
        ([*base, "--iap-allowed-domains", "example.com"], {"IAP_ALLOWED_PROVIDERS": ""}, "must not be empty"),
        ([*base, "--iap-allowed-domains", "example.com,"], {}, "Invalid domain entry"),
        ([*base, "--iap-allowed-domains", "example.com", "--iap-denied-emails-file", str(empty_deny)], {}, "No valid email addresses"),
        ([*base, "--iap-allowed-emails-file", "-", "--iap-denied-emails-file", "-"], {}, "cannot both read from stdin"),
        ([*base, "--iap-allowed-domains", "example.com", "--iap-members", "user:a@example.com"], {}, "cannot be combined"),
        ([*base, "--iap-allowed-domains", "example.com", "--iap-oauth-client-id", "cid", "--iap-oauth-secret-name", "sec"], {}, "cannot be combined"),
        (
            [
                "--service-account",
                VALID_SA,
                "--iap-auth-mode",
                "gcip",
                "--gcip-tenant-id",
                VALID_TENANT_ID,
                "--gcip-login-page-uri",
                "https://auth-site.web.app/",
                "--iap-allowed-emails-file",
                str(valid_allowed),
                "--yes",
            ],
            {},
            "apiKey",
        ),
        (
            [
                "--service-account",
                VALID_SA,
                "--iap-auth-mode",
                "gcip",
                "--gcip-tenant-id",
                VALID_TENANT_ID,
                "--gcip-login-page-uri",
                VALID_LOGIN_URI,
                "--iap-allowed-emails-file",
                "-",
            ],
            {},
            "--yes is required when reading email lists from stdin",
        ),
        (["--service-account", VALID_SA, "--iap-auth-mode", "iam", "--iap-domains", "example.com", "--gcip-tenant-id", VALID_TENANT_ID, "--yes"], {}, "forbidden when --iap-auth-mode=iam"),
        (["--service-account", VALID_SA, "--iap-domains", "example.com", "--yes"], {"PROXY_AUTH_TOKEN": "tok"}, "PROXY_AUTH_TOKEN"),
        (["--service-account", "123-compute@developer.gserviceaccount.com", "--iap-domains", "example.com", "--yes"], {}, "Refusing default Compute Engine"),
    ]
    for args_case, env_case, expected in refusal_cases:
        h["reset"]()
        rc, _, err = h["run"](args_case, extra_env=env_case)
        assert rc != 0, f"Expected refusal for {args_case} / {env_case}"
        assert expected in err
        assert not h["gcloud_log"].exists()
        assert not h["iap_gcip_calls"]

    # Stdin email input succeeds with --yes and populates env_0.yaml
    h["reset"]()
    rc_stdin, _, err_stdin = h["run"]([*base, "--iap-allowed-emails-file", "-"], stdin_text="stdin-user@example.com\n")
    assert rc_stdin == 0, err_stdin
    env0 = yaml.safe_load((h["env_dir"] / "env_0.yaml").read_text(encoding="utf-8"))
    assert env0["PROXY_IAP_ALLOWED_EMAILS"] == "stdin-user@example.com"


def test_traffic_reconciliation_describe_errors_competing_revision_and_project_number_guard(
    tmp_path: Path,
) -> None:
    """Verify stale splits/tags refusals, explicit --clear-tags, describe error guards, competing rev, and project number mismatch."""
    h = _build_deploy_harness(tmp_path)
    allowed_file = _write_email_file(tmp_path / "allowed.txt", ["reviewer@example.com"])
    base_gcip = [
        "--service-account",
        VALID_SA,
        "--iap-auth-mode",
        "gcip",
        "--gcip-tenant-id",
        VALID_TENANT_ID,
        "--gcip-login-page-uri",
        VALID_LOGIN_URI,
        "--iap-allowed-emails-file",
        str(allowed_file),
        "--yes",
    ]

    h["reset"]()
    rc_pnum, _, err_pnum = h["run"](base_gcip, extra_env={"CLOUDBANK_GCP_PROJECT_NUMBER": "999999999999"})
    assert rc_pnum != 0
    assert "does not match authoritative project number" in err_pnum
    assert not h["iap_gcip_calls"]

    for err_msg in (
        "ERROR: (gcloud.run.services.describe) PERMISSION_DENIED",
        "ERROR: (gcloud.run.services.describe) Project [test-bank-proj] was not found (NOT_FOUND)",
    ):
        h["reset"](pre_describe_error=err_msg)
        rc_err, _, err_out = h["run"](base_gcip)
        assert rc_err != 0
        assert "refusing to treat lookup error as new service" in err_out
        calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
        assert not any(c[:2] == ["builds", "submit"] for c in calls)
        assert not any(c[:2] == ["run", "deploy"] for c in calls)
        assert not h["iap_gcip_calls"]

    h["reset"](pre_describe_empty=True)
    rc_empty, _, err_empty = h["run"](base_gcip)
    assert rc_empty != 0
    assert "empty or malformed JSON" in err_empty
    assert not h["iap_gcip_calls"]

    h["reset"](stale_split=True)
    rc_split, _, err_split = h["run"](base_gcip)
    assert rc_split != 0
    assert "--route-all-traffic" in err_split
    assert not h["iap_gcip_calls"]

    h["reset"](stale_tag=True)
    rc_tag, _, err_tag = h["run"](base_gcip)
    assert rc_tag != 0
    assert "--clear-revision-tags" in err_tag
    assert not h["iap_gcip_calls"]

    h["reset"](spec_only_pin=True)
    rc_spec, _, err_spec = h["run"](base_gcip)
    assert rc_spec != 0
    assert "--route-all-traffic" in err_spec
    assert not h["iap_gcip_calls"]

    h["reset"](competing_revision_after_deploy=True)
    rc_comp, _, err_comp = h["run"](base_gcip)
    assert rc_comp != 0
    assert "not reconciled to expected revision" in err_comp
    assert not h["iap_gcip_calls"]

    h["reset"](stale_split=True, fail_reconcile=True)
    rc_fail_rec, _, err_fail_rec = h["run"]([*base_gcip, "--route-all-traffic"])
    assert rc_fail_rec != 0
    assert "Post-reconciliation Cloud Run traffic and readiness assertion failed" in err_fail_rec
    assert not h["iap_gcip_calls"]

    h["reset"](stale_split=True, ready_false_after_reconcile=True)
    rc_post_ready, _, err_post_ready = h["run"]([*base_gcip, "--route-all-traffic"])
    assert rc_post_ready != 0
    assert "Post-reconciliation Cloud Run traffic and readiness assertion failed" in err_post_ready
    assert not h["iap_gcip_calls"]

    h["reset"](stale_tag=True)
    rc_tag_ok, _, err_tag_ok = h["run"]([*base_gcip, "--clear-revision-tags"])
    assert rc_tag_ok == 0, err_tag_ok
    gcloud_calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    traffic_call = next(c for c in gcloud_calls if c[:3] == ["run", "services", "update-traffic"])
    assert "--clear-tags" in traffic_call
    assert len(h["iap_gcip_calls"]) == 1
    assert h["iap_gcip_calls"][0]["tenant_id"] == VALID_TENANT_ID


def test_rollback_ordering_and_public_run_invoker_refusal(tmp_path: Path) -> None:
    """Verify IAM deploy refuses while gcipSettings is active, and allUsers on roles/run.invoker aborts."""
    h = _build_deploy_harness(tmp_path)

    h["reset"](
        exists=True,
        iap_settings={
            "accessSettings": {
                "gcipSettings": {
                    "tenantIds": [VALID_TENANT_ID],
                    "loginPageUri": VALID_LOGIN_URI,
                }
            }
        },
    )
    rc_rb, _, err_rb = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "iam",
            "--iap-domains",
            "example.com",
            "--yes",
        ]
    )
    assert rc_rb != 0
    assert "clear-iap-gcip" in err_rb
    calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    assert not any(c[:2] == ["run", "deploy"] for c in calls)

    h["reset"](
        exists=True,
        run_iam_policy={"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]},
    )
    rc_pub, _, err_pub = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "gcip",
            "--gcip-tenant-id",
            VALID_TENANT_ID,
            "--gcip-login-page-uri",
            VALID_LOGIN_URI,
            "--iap-allowed-domains",
            "example.com",
            "--yes",
        ]
    )
    assert rc_pub != 0
    assert "allUsers" in err_pub
    calls2 = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    assert not any(c[:2] == ["builds", "submit"] for c in calls2)
    assert not any(c[:2] == ["run", "deploy"] for c in calls2)
    assert not h["iap_gcip_calls"]


def test_gcip_refuses_activation_when_deterministic_host_absent_from_service_urls(
    tmp_path: Path,
) -> None:
    """In gcip mode, refuse activating IAP if the live service URLs omit the canonical CSP-permitted host."""
    h = _build_deploy_harness(tmp_path)
    h["reset"](urls=["https://cloudbank-legacy99-ew.a.run.app"])
    rc, _, err = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "gcip",
            "--gcip-tenant-id",
            VALID_TENANT_ID,
            "--gcip-login-page-uri",
            VALID_LOGIN_URI,
            "--iap-allowed-domains",
            "example.com",
            "--yes",
        ]
    )
    assert rc != 0
    assert "canonical deterministic host" in err
    assert not h["iap_gcip_calls"]


@pytest.mark.parametrize("bad_secret_pair", [
    ["--maps-static-signing-secret", "sign-only"],
    ["--maps-static-api-key-secret", "same-sec", "--maps-static-signing-secret", "same-sec"],
    ["--iap-oauth-client-id", "cid", "--iap-oauth-secret-name", "same-sec", "--maps-static-api-key-secret", "same-sec"],
])
def test_maps_secret_pairing_and_distinctness_guards(tmp_path: Path, bad_secret_pair: list[str]) -> None:
    """Verify Maps Static secret pairing and distinctness constraints fail closed before writes."""
    h = _build_deploy_harness(tmp_path)
    rc, _, _ = h["run"](
        ["--service-account", VALID_SA, "--iap-domains", "example.com", *bad_secret_pair, "--yes"]
    )
    assert rc != 0
    assert not h["gcloud_log"].exists()


def test_secret_read_nonzero_stdout_never_echoes_secret_payload(tmp_path: Path) -> None:
    """Verify failing gcloud secrets access emitting stdout-only payload never leaks secret text (F24)."""
    h = _build_deploy_harness(tmp_path)
    leaked_secret = "GOCSPX-partial-stdout-secret-999"
    h["reset"](secret_read_fail_stdout_only=leaked_secret)
    rc, out, err = h["run"](
        [
            "--service-account",
            VALID_SA,
            "--iap-auth-mode",
            "iam",
            "--iap-domains",
            "example.com",
            "--iap-oauth-client-id",
            "123456.apps.googleusercontent.com",
            "--iap-oauth-secret-name",
            "iap-oauth-secret",
            "--yes",
        ]
    )
    assert rc != 0
    assert leaked_secret not in out
    assert leaked_secret not in err


def test_in_memory_gcip_policy_rejects_null_or_missing_providers(tmp_path: Path) -> None:
    """Verify in_memory_gcip_policy never widens None/omitted allowed_providers to both providers."""
    harness = _build_deploy_harness(tmp_path)
    for bad_policy in (
        {"allowed_emails": ["reviewer@example.com"], "allowed_providers": None},
        {"allowed_emails": ["reviewer@example.com"]},
        {"allowed_emails": ["reviewer@example.com"], "allowed_providers": []},
    ):
        with pytest.raises(gcip_common.GcipCliError, match="Allowed providers must not be empty"):
            dcr.build_cloud_run_deploy_plan(
                cloudbank_dir=harness["cb_dir"],
                env={},
                project="test-bank-proj",
                location="eu",
                app_id="demo-app-1",
                region="europe-west1",
                service="cloudbank",
                service_account=VALID_SA,
                iap_auth_mode="gcip",
                gcip_project_id="test-bank-proj",
                gcip_tenant_id=VALID_TENANT_ID,
                gcip_login_page_uri=VALID_LOGIN_URI,
                in_memory_gcip_policy=bad_policy,  # type: ignore[arg-type]
                assume_yes=True,
            )

    # Explicit None for denied_emails (even with a positive allowed_domains grant) must fail closed.
    with pytest.raises(gcip_common.GcipCliError, match="denied_emails.*must not be None"):
        dcr.build_cloud_run_deploy_plan(
            cloudbank_dir=harness["cb_dir"],
            env={},
            project="test-bank-proj",
            location="eu",
            app_id="demo-app-1",
            region="europe-west1",
            service="cloudbank",
            service_account=VALID_SA,
            iap_auth_mode="gcip",
            gcip_project_id="test-bank-proj",
            gcip_tenant_id=VALID_TENANT_ID,
            gcip_login_page_uri=VALID_LOGIN_URI,
            in_memory_gcip_policy={
                "allowed_domains": ["example.com"],
                "denied_emails": None,
                "allowed_providers": ["password"],
            },  # type: ignore[dict-item]
            assume_yes=True,
        )
