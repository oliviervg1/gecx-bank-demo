"""Unit tests for ``cloudbank/scripts/deploy_cloud_run.sh`` GCIP mode and traffic reconciliation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
VALID_SA = "cloudbank-proxy@test-bank-proj.iam.gserviceaccount.com"
VALID_LOGIN_URI = "https://auth-site.web.app/?apiKey=AIzaSyRealWebKey12345"
VALID_TENANT_ID = "cloudbank-ExtDemo-AbC12"


def _build_deploy_harness(tmp_path: Path) -> dict[str, Any]:
    """Create an isolated copy of deploy_cloud_run.sh + real gcip_common.py with fake gcloud & uv."""
    cb_dir = tmp_path / "cloudbank"
    (cb_dir / "scripts").mkdir(parents=True)
    script_copy = cb_dir / "scripts" / "deploy_cloud_run.sh"
    script_copy.write_text(
        (CLOUDBANK_ROOT / "scripts" / "deploy_cloud_run.sh").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    script_copy.chmod(0o755)
    (cb_dir / "scripts" / "gcip_common.py").write_text(
        (CLOUDBANK_ROOT / "scripts" / "gcip_common.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    proxy_pkg = cb_dir / "proxy" / "src" / "proxy"
    proxy_pkg.mkdir(parents=True)
    (proxy_pkg / "__init__.py").write_text("", encoding="utf-8")
    (proxy_pkg / "gcip_validators.py").write_text(
        (CLOUDBANK_ROOT / "proxy" / "src" / "proxy" / "gcip_validators.py").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    (cb_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (cb_dir / ".gcloudignore").write_text("gecx-config.json\n", encoding="utf-8")
    (cb_dir / "gecx-config.example.json").write_text(
        (CLOUDBANK_ROOT / "gecx-config.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gcloud_log = tmp_path / "gcloud_calls.jsonl"
    uv_log = tmp_path / "uv_calls.jsonl"
    helper_uv_log = tmp_path / "helper_uv_calls.jsonl"
    captured_env_dir = tmp_path / "captured_env"
    captured_env_dir.mkdir()
    state_file = tmp_path / "fake_state.json"

    fake_gcloud = bin_dir / "gcloud"
    fake_gcloud.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, shutil, sys\n"
        "args = sys.argv[1:]\n"
        f"log_path = pathlib.Path({str(gcloud_log)!r})\n"
        f"env_dir = pathlib.Path({str(captured_env_dir)!r})\n"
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
        "    sys.exit(0)\n"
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

    # Fake uv records helper invocations separately before running real scripts/gcip_common.py,
    # and records/stubs manage_gcip_users.py set-iap-gcip.
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        f"log_path = pathlib.Path({str(uv_log)!r})\n"
        f"helper_log_path = pathlib.Path({str(helper_uv_log)!r})\n"
        "if 'scripts/gcip_common.py' in args:\n"
        "    with helper_log_path.open('a', encoding='utf-8') as fh:\n"
        "        fh.write(json.dumps({'args': args}) + '\\n')\n"
        "    idx = args.index('scripts/gcip_common.py')\n"
        "    res = subprocess.run([sys.executable, *args[idx:]])\n"
        "    sys.exit(res.returncode)\n"
        "with log_path.open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'args': args}) + '\\n')\n"
        "print(json.dumps({'gcip_enabled': True}))\n",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CLOUDBANK_", "PROXY_", "IAP_", "GCIP_", "SA_EMAIL"))
    }
    clean_env["PATH"] = f"{bin_dir}:{clean_env.get('PATH', '')}"
    clean_env.update(
        {
            "CLOUDBANK_GCP_PROJECT_ID": "test-bank-proj",
            "CLOUDBANK_LOCATION": "eu",
            "CLOUDBANK_APP_ID": "11111111-2222-3333-4444-555555555555",
        }
    )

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
        uv_log.unlink(missing_ok=True)
        helper_uv_log.unlink(missing_ok=True)
        for item in captured_env_dir.iterdir():
            item.unlink()

    def run(
        args: list[str],
        *,
        stdin_text: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        merged_env = {**clean_env, **(extra_env or {})}
        return subprocess.run(
            ["bash", str(script_copy), *args],
            env=merged_env,
            input=stdin_text,
            capture_output=True,
            text=True,
        )

    reset_state()
    return {
        "cb_dir": cb_dir,
        "run": run,
        "reset": reset_state,
        "gcloud_log": gcloud_log,
        "uv_log": uv_log,
        "helper_uv_log": helper_uv_log,
        "env_dir": captured_env_dir,
    }


def _write_email_file(path: Path, lines: list[str], mode: int = 0o600) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


def test_gcip_two_step_url_sync_apostrophe_email_and_exact_iap_invocation(tmp_path: Path) -> None:
    """Verify both env_0 and env_1 YAML files, zero email argv leaks (including helper), rev-2 traffic, and exact set-iap-gcip call."""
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

    res = h["run"](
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
    assert res.returncode == 0, res.stderr

    gcloud_raw = h["gcloud_log"].read_text(encoding="utf-8")
    uv_raw = h["uv_log"].read_text(encoding="utf-8")
    helper_raw = h["helper_uv_log"].read_text(encoding="utf-8")
    assert "https://cloudbank-123456789012.europe-west1.run.app" in res.stdout
    assert "https://cloudbank-legacy99-ew.a.run.app" not in res.stdout
    for leaked in ("o'connor@example.com", "reviewer.two@example.org", "blocked@example.org"):
        assert leaked not in res.stdout.lower()
        assert leaked not in res.stderr.lower()
        assert leaked not in gcloud_raw.lower()
        assert leaked not in uv_raw.lower()
        assert leaked not in helper_raw.lower()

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

    uv_calls = [json.loads(line)["args"] for line in uv_raw.splitlines()]
    assert uv_calls == [
        [
            "run",
            "--locked",
            "python",
            "scripts/manage_gcip_users.py",
            "set-iap-gcip",
            "--project",
            "test-bank-proj",
            "--project-number",
            "123456789012",
            "--region",
            "europe-west1",
            "--service",
            "cloudbank",
            "--tenant-id",
            VALID_TENANT_ID,
            "--login-page-uri",
            VALID_LOGIN_URI,
        ]
    ]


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
    ):
        h["reset"]()
        r = h["run"](bad_args)
        assert r.returncode != 0
        assert hidden_value not in r.stdout
        assert hidden_value not in r.stderr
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
    ]
    for args_case, env_case, expected in refusal_cases:
        h["reset"]()
        r = h["run"](args_case, extra_env=env_case)
        assert r.returncode != 0, f"Expected refusal for {args_case} / {env_case}"
        assert expected in r.stderr
        assert not h["gcloud_log"].exists()
        assert not h["uv_log"].exists()

    # Stdin email input succeeds with --yes and populates env_0.yaml
    h["reset"]()
    r_stdin = h["run"]([*base, "--iap-allowed-emails-file", "-"], stdin_text="stdin-user@example.com\n")
    assert r_stdin.returncode == 0, r_stdin.stderr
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

    # Stale project number override mismatching authoritative gcloud projects describe aborts before writes
    h["reset"]()
    r_pnum = h["run"](base_gcip, extra_env={"CLOUDBANK_GCP_PROJECT_NUMBER": "999999999999"})
    assert r_pnum.returncode != 0
    assert "does not match authoritative project number" in r_pnum.stderr
    assert not h["uv_log"].exists()

    # Non-service NOT_FOUND (e.g. missing project) and PERMISSION_DENIED abort with zero build/deploy/IAP writes
    for err_msg in (
        "ERROR: (gcloud.run.services.describe) PERMISSION_DENIED",
        "ERROR: (gcloud.run.services.describe) Project [test-bank-proj] was not found (NOT_FOUND)",
    ):
        h["reset"](pre_describe_error=err_msg)
        r_err = h["run"](base_gcip)
        assert r_err.returncode != 0
        assert "refusing to treat lookup error as new service" in r_err.stderr
        calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
        assert not any(c[:2] == ["builds", "submit"] for c in calls)
        assert not any(c[:2] == ["run", "deploy"] for c in calls)
        assert not h["uv_log"].exists()

    # Empty describe response aborts cleanly
    h["reset"](pre_describe_empty=True)
    r_empty = h["run"](base_gcip)
    assert r_empty.returncode != 0
    assert "empty or malformed JSON" in r_empty.stderr
    assert not h["uv_log"].exists()

    # Default stale split refused before IAP mutation
    h["reset"](stale_split=True)
    r_split = h["run"](base_gcip)
    assert r_split.returncode != 0
    assert "--route-all-traffic" in r_split.stderr
    assert not h["uv_log"].exists()

    # Default stale revision tag refused before IAP mutation
    h["reset"](stale_tag=True)
    r_tag = h["run"](base_gcip)
    assert r_tag.returncode != 0
    assert "--clear-revision-tags" in r_tag.stderr
    assert not h["uv_log"].exists()

    # Spec-only stale pin refused before IAP mutation
    h["reset"](spec_only_pin=True)
    r_spec = h["run"](base_gcip)
    assert r_spec.returncode != 0
    assert "--route-all-traffic" in r_spec.stderr
    assert not h["uv_log"].exists()

    # Competing concurrent revision aborts strictly before set-iap-gcip
    h["reset"](competing_revision_after_deploy=True)
    r_comp = h["run"](base_gcip)
    assert r_comp.returncode != 0
    assert "not reconciled to expected revision" in r_comp.stderr
    assert not h["uv_log"].exists()

    # Failed traffic reconciliation aborts before set-iap-gcip
    h["reset"](stale_split=True, fail_reconcile=True)
    r_fail_rec = h["run"]([*base_gcip, "--route-all-traffic"])
    assert r_fail_rec.returncode != 0
    assert "post-reconciliation Cloud Run traffic and readiness assertion failed" in r_fail_rec.stderr
    assert not h["uv_log"].exists()

    # Post-reconciliation Ready=False on fresh final describe aborts before set-iap-gcip
    h["reset"](stale_split=True, ready_false_after_reconcile=True)
    r_post_ready = h["run"]([*base_gcip, "--route-all-traffic"])
    assert r_post_ready.returncode != 0
    assert "post-reconciliation Cloud Run traffic and readiness assertion failed" in r_post_ready.stderr
    assert not h["uv_log"].exists()

    # Explicit --clear-revision-tags passes --clear-tags and invokes exact set-iap-gcip call
    h["reset"](stale_tag=True)
    r_tag_ok = h["run"]([*base_gcip, "--clear-revision-tags"])
    assert r_tag_ok.returncode == 0, r_tag_ok.stderr
    gcloud_calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    traffic_call = next(c for c in gcloud_calls if c[:3] == ["run", "services", "update-traffic"])
    assert "--clear-tags" in traffic_call
    uv_calls = [json.loads(line)["args"] for line in h["uv_log"].read_text(encoding="utf-8").splitlines()]
    assert len(uv_calls) == 1
    assert uv_calls[0][3:5] == ["scripts/manage_gcip_users.py", "set-iap-gcip"]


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
    r_rollback = h["run"](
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
    assert r_rollback.returncode != 0
    assert "clear-iap-gcip" in r_rollback.stderr
    calls = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    assert not any(c[:2] == ["run", "deploy"] for c in calls)

    h["reset"](
        exists=True,
        run_iam_policy={"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]},
    )
    r_public = h["run"](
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
    assert r_public.returncode != 0
    assert "allUsers" in r_public.stderr
    calls2 = [json.loads(line)["args"] for line in h["gcloud_log"].read_text(encoding="utf-8").splitlines()]
    assert not any(c[:2] == ["builds", "submit"] for c in calls2)
    assert not any(c[:2] == ["run", "deploy"] for c in calls2)
    assert not h["uv_log"].exists()


def test_gcip_refuses_activation_when_deterministic_host_absent_from_service_urls(
    tmp_path: Path,
) -> None:
    """In gcip mode, refuse activating IAP if the live service URLs omit the canonical CSP-permitted host."""
    h = _build_deploy_harness(tmp_path)
    h["reset"](urls=["https://cloudbank-legacy99-ew.a.run.app"])
    res = h["run"](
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
    assert res.returncode != 0
    assert "canonical deterministic host" in res.stderr
    assert not h["uv_log"].exists()
