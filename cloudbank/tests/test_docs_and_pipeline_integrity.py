"""Documentation accuracy and Cloudbank deployment pipeline integrity tests."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

CLOUDBANK_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = CLOUDBANK_ROOT.parent
PERSONAS_DIR = CLOUDBANK_ROOT / "shared" / "personas"
DOCS_DIR = REPO_ROOT / "docs"


def _fmt_gbp_exact(pence: int) -> str:
    pounds, rem = divmod(pence, 100)
    return f"£{pounds:,}.{rem:02d}"


def _fmt_gbp_whole(pence: int) -> str:
    return f"£{pence // 100:,}"


def _fmt_bps(bps: int) -> str:
    whole, rem = divmod(bps, 100)
    return f"{whole}.{rem:02d}%"


def test_docs_persona_tables_match_fixtures_verbatim() -> None:
    """Every persona balance, pot name, AER, mortgage rate, and anomaly in docs matches personas/*.json."""
    flows_md = (DOCS_DIR / "architecture" / "banking_flows.md").read_text(encoding="utf-8")
    qa_md = (DOCS_DIR / "guides" / "qa_tester_guide.md").read_text(encoding="utf-8")
    beginners_md = (DOCS_DIR / "guides" / "gecx_for_beginners.md").read_text(encoding="utf-8")
    walkthrough_md = (DOCS_DIR / "architecture" / "end_to_end_walkthrough.md").read_text(
        encoding="utf-8"
    )

    for persona in ("chloe", "david", "tom", "sarah"):
        fx = json.loads((PERSONAS_DIR / f"{persona}.json").read_text(encoding="utf-8"))
        first_name = fx["user"]["first_name"]
        cur_str = _fmt_gbp_exact(fx["accounts"]["current"]["balance_pence"])
        sav = fx["accounts"]["savings"]
        goal_name = sav["goal_name"]
        aer_str = f"{_fmt_bps(sav['aer_bps'])} AER"
        sav_bal_whole = _fmt_gbp_whole(sav["balance_pence"])
        sav_bal_exact = _fmt_gbp_exact(sav["balance_pence"])
        sav_target_whole = _fmt_gbp_whole(sav["goal_target_pence"])
        sav_target_exact = _fmt_gbp_exact(sav["goal_target_pence"])
        sav_contrib_whole = f"{_fmt_gbp_whole(sav['monthly_contribution_pence'])}/mo"
        sav_contrib_exact = f"{_fmt_gbp_exact(sav['monthly_contribution_pence'])}/mo"

        anom = next(t for t in fx["transactions"] if t.get("is_anomaly"))
        anom_str = _fmt_gbp_exact(anom["amount_pence"])

        flows_row = next(
            line for line in flows_md.splitlines() if line.startswith(f"| **{first_name}**")
        )
        qa_row = next(
            line for line in qa_md.splitlines() if line.startswith(f"| **{first_name}")
        )

        for expected_tok in (
            cur_str,
            goal_name,
            sav_bal_whole,
            sav_target_whole,
            aer_str,
            sav_contrib_whole,
            anom["vendor"],
            anom_str,
        ):
            assert expected_tok in flows_row, (
                f"banking_flows.md row for {first_name} missing {expected_tok!r}: {flows_row}"
            )

        for expected_tok in (
            cur_str,
            goal_name,
            sav_bal_exact,
            sav_target_exact,
            aer_str,
            sav_contrib_exact,
            anom["vendor"],
            anom_str,
        ):
            assert expected_tok in qa_row, (
                f"qa_tester_guide.md row for {first_name} missing {expected_tok!r}: {qa_row}"
            )

        mtg = fx["accounts"].get("mortgage")
        if mtg is not None:
            mtg_bal_whole = _fmt_gbp_whole(mtg["balance_pence"])
            mtg_bal_exact = _fmt_gbp_exact(mtg["balance_pence"])
            mtg_rate = _fmt_bps(mtg["interest_rate_bps"])
            rem_allow_whole = _fmt_gbp_whole(
                mtg["annual_overpayment_allowance_pence"] - mtg["overpaid_this_year_pence"]
            )
            rem_allow_exact = _fmt_gbp_exact(
                mtg["annual_overpayment_allowance_pence"] - mtg["overpaid_this_year_pence"]
            )
            assert mtg_bal_whole in flows_row and mtg_rate in flows_row and rem_allow_whole in flows_row
            assert mtg_bal_exact in qa_row and mtg_rate in qa_row and rem_allow_exact in qa_row

    sarah_fx = json.loads((PERSONAS_DIR / "sarah.json").read_text(encoding="utf-8"))
    sarah_rate = _fmt_bps(sarah_fx["accounts"]["mortgage"]["interest_rate_bps"])
    assert f"`{sarah_rate}` (`90` months remaining)" in walkthrough_md
    assert f"at `{sarah_rate}`" in beginners_md

    tom_fx = json.loads((PERSONAS_DIR / "tom.json").read_text(encoding="utf-8"))
    tom_aer = f"{_fmt_bps(tom_fx['accounts']['savings']['aer_bps'])} AER"
    assert tom_aer in walkthrough_md
    assert tom_aer in beginners_md
    assert '`{page: "mortgage", subview: "overview"}`' in walkthrough_md


def test_docs_relative_links_and_qa_guide_hygiene() -> None:
    """Verify relative Markdown links resolve (including line anchors) and QA guide hides internals."""
    md_files = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "GEMINI.md",
        REPO_ROOT / "SECURITY.md",
        CLOUDBANK_ROOT / "README.md",
        CLOUDBANK_ROOT / "proxy" / "README.md",
        CLOUDBANK_ROOT / "auth_ui" / "README.md",
        *sorted(DOCS_DIR.rglob("*.md")),
    ]
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

    for md in md_files:
        text = md.read_text(encoding="utf-8")
        for match in link_re.finditer(text):
            raw = match.group(1).strip()
            if raw.startswith(("http://", "https://", "#")):
                continue
            path_part, _, anchor = raw.partition("#")
            target = (md.parent / path_part).resolve()
            assert target.exists(), f"Broken relative link {raw!r} in {md}"
            if anchor:
                m = re.fullmatch(r"L(\d+)(?:-L(\d+))?", anchor)
                if m is not None:
                    start, end = int(m.group(1)), int(m.group(2) or m.group(1))
                    lines = target.read_text(encoding="utf-8").splitlines()
                    assert 1 <= start <= end <= len(lines), (
                        f"Out-of-range anchor {raw!r} (file has {len(lines)} lines) in {md}"
                    )

    qa_text = (DOCS_DIR / "guides" / "qa_tester_guide.md").read_text(encoding="utf-8")
    for line in qa_text.splitlines():
        if "**Expected reply:**" in line:
            assert ".00" not in line, (
                f"QA Expected reply quotes '.00' instead of whole pounds: {line}"
            )
    assert (DOCS_DIR / "tools" / "assist_rewards.md").is_file()
    for internal_tok in (
        "root_agent",
        "everyday_banking_agent",
        "savings_agent",
        "mortgage_agent",
        "rewards_agent",
        "route_banking_intent",
        "assist_everyday_banking",
        "assist_savings",
        "assist_mortgages",
        "assist_rewards",
        "search_help",
        "google_maps",
        "before_model_guard",
        "after_model_guard",
        "ui_view_state",
        "customer_snapshot",
        "customer_location",
        "maps_sources",
        "handoff_context",
        "target_agent",
        "BidiRunSession",
        "gemini-composite-v2",
    ):
        assert internal_tok not in qa_text, (
            f"Internal token {internal_tok!r} leaked in QA guide"
        )


def test_push_sh_pipeline_order_and_no_push_eval() -> None:
    """Verify ordered verification/deploy steps in cloudbank/push.sh and ban cxas push / push-eval."""
    push_sh = CLOUDBANK_ROOT / "push.sh"
    syntax = subprocess.run(["bash", "-n", str(push_sh)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    active_lines = [
        line.strip()
        for line in push_sh.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    active_script = "\n".join(active_lines)

    assert "set -euo pipefail" in active_lines
    assert "CLOUDBANK_GCP_PROJECT_ID" in active_script
    assert "CLOUDBANK_LOCATION" in active_script
    assert "CLOUDBANK_APP_ID" in active_script
    assert "scripts/gecx_workspace.py" in active_script
    assert "push-eval" not in active_script
    assert not re.search(r"\bcxas\s+push\b", active_script)

    required_steps = [
        "uv run --locked python scripts/sync_shared.py --check",
        "uv run --locked cxas lint",
        'uv run --locked python scripts/run_golden_evals.py --config "${CONFIG_FILE}" preflight',
        'uv run --locked python scripts/run_simulations.py --config "${CONFIG_FILE}" preflight',
        "uv run --locked pytest -v",
        'uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" push "${TARGET_RESOURCE}"',
        'uv run --locked python scripts/run_golden_evals.py --config "${CONFIG_FILE}" sync "${TARGET_RESOURCE}"',
        'uv run --locked python scripts/manage_app.py --config "${CONFIG_FILE}" create-version "${VERSION_NAME}" "" "${TARGET_RESOURCE}"',
    ]
    positions = [active_script.find(step) for step in required_steps]
    assert all(pos != -1 for pos in positions), (
        f"Missing required step(s) in cloudbank/push.sh: "
        f"{[s for s, p in zip(required_steps, positions, strict=True) if p == -1]}"
    )
    assert positions == sorted(positions), (
        f"Steps in cloudbank/push.sh are out of chronological order: {positions}"
    )


def test_push_sh_prod_confirmation_env_overrides_and_target_parsing(
    tmp_path: Path,
) -> None:
    """Verify push.sh enforces --yes on prod, fails fast on missing Maps SA, and resolves targets unambiguously."""
    work = tmp_path / "cb"
    (work / "scripts").mkdir(parents=True)
    for rel in ("push.sh", "scripts/gecx_workspace.py", "gecx-config.example.json"):
        (work / rel).write_text((CLOUDBANK_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv_log = tmp_path / "uv_calls.jsonl"
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with Path({str(uv_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")

if "resolve-resource" in args:
    target = args[-1]
    proj = os.environ["CLOUDBANK_GCP_PROJECT_ID"]
    loc = os.environ["CLOUDBANK_LOCATION"]
    app_id = os.environ["CLOUDBANK_APP_ID"]
    if target in ("prod", "production"):
        print(f"projects/{{proj}}/locations/{{loc}}/apps/{{app_id}}")
    elif target == "dev":
        print(f"projects/{{proj}}/locations/{{loc}}/apps/22222222-2222-3333-4444-555555555555")
    elif target.startswith("projects/"):
        print(target)
    else:
        print(f"projects/{{proj}}/locations/{{loc}}/apps/{{target}}")

fail_step = os.environ.get("FAKE_FAIL_STEP", "")
if fail_step and fail_step in args:
    raise SystemExit(1)
""",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "CLOUDBANK_GCP_PROJECT_ID",
            "CLOUDBANK_LOCATION",
            "CLOUDBANK_APP_ID",
            "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT",
            "FAKE_FAIL_STEP",
        }
    }
    base_env = {**clean_env, "PATH": f"{bin_dir}:{clean_env.get('PATH', '')}"}

    def _run_push(*args: str, env: dict[str, str], reset_log: bool = True) -> subprocess.CompletedProcess[str]:
        if reset_log and uv_log.exists():
            uv_log.unlink()
        return subprocess.run(
            ["bash", str(work / "push.sh"), *args],
            env=env,
            input="",
            capture_output=True,
            text=True,
        )

    def _logged_calls() -> list[list[str]]:
        if not uv_log.exists():
            return []
        return [
            json.loads(line)
            for line in uv_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    # 1. Placeholder config without CLOUDBANK_* overrides refuses to run
    r_placeholder = _run_push("--yes", env=base_env)
    assert r_placeholder.returncode != 0 and "set real gcp_project_id" in r_placeholder.stderr

    # 2. Missing maps_mcp_service_account (placeholder or omitted key) fails fast
    env_no_maps = {
        **base_env,
        "CLOUDBANK_GCP_PROJECT_ID": "test-bank-proj",
        "CLOUDBANK_LOCATION": "eu",
        "CLOUDBANK_APP_ID": "11111111-2222-3333-4444-555555555555",
    }
    r_no_maps = _run_push("--yes", env=env_no_maps)
    assert r_no_maps.returncode != 0 and "maps_mcp_service_account" in r_no_maps.stderr
    assert not uv_log.exists()

    empty_maps_cfg = json.loads((work / "gecx-config.example.json").read_text(encoding="utf-8"))
    empty_maps_cfg.pop("maps_mcp_service_account", None)
    (work / "gecx-config.json").write_text(json.dumps(empty_maps_cfg), encoding="utf-8")
    r_empty_maps = _run_push("--yes", env=env_no_maps)
    (work / "gecx-config.json").unlink()
    assert r_empty_maps.returncode != 0 and "maps_mcp_service_account" in r_empty_maps.stderr
    assert not uv_log.exists()

    # 2b. Ambient GECX_CONFIG pointing to a foreign workspace must not redirect push.sh
    foreign_cfg = tmp_path / "foreign_gecx-config.json"
    foreign_cfg.write_text(
        json.dumps(
            {
                "gcp_project_id": "foreign-proj-999",
                "location": "us",
                "deployed_app_id": "99999999-9999-9999-9999-999999999999",
                "app_name": "ForeignApp",
                "maps_mcp_service_account": "maps@foreign-proj-999.iam.gserviceaccount.com",
            }
        ),
        encoding="utf-8",
    )
    r_ambient = _run_push("--yes", env={**base_env, "GECX_CONFIG": str(foreign_cfg)})
    assert r_ambient.returncode != 0 and "set real gcp_project_id" in r_ambient.stderr
    assert not uv_log.exists()

    env = {
        **env_no_maps,
        "CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT": "maps-mcp@test-bank-proj.iam.gserviceaccount.com",
    }
    prod_res = "projects/test-bank-proj/locations/eu/apps/11111111-2222-3333-4444-555555555555"
    dev_res = "projects/test-bank-proj/locations/eu/apps/22222222-2222-3333-4444-555555555555"
    pilot_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    pilot_res = f"projects/test-bank-proj/locations/eu/apps/{pilot_uuid}"

    # 3. Non-interactive prod OVERWRITE without --yes refuses to run
    r_no_yes = _run_push(env=env)
    assert r_no_yes.returncode != 0 and "requires --yes" in r_no_yes.stderr
    assert not any("push" in call for call in _logged_calls())

    # 4. Prod OVERWRITE with --yes runs preflight -> push -> sync with exact structured argv (with and without --force-active-runs)
    r_prod_yes = _run_push("--yes", env=env)
    assert r_prod_yes.returncode == 0, r_prod_yes.stderr
    calls_prod = _logged_calls()
    preflight_idx = calls_prod.index(
        ["run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json", "preflight"]
    )
    push_idx = calls_prod.index(
        ["run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json", "push", prod_res, "--yes"]
    )
    sync_idx = calls_prod.index(
        ["run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json", "sync", prod_res, "--yes"]
    )
    assert preflight_idx < push_idx < sync_idx

    r_prod_force = _run_push("--yes", "--force-active-runs", env=env)
    assert r_prod_force.returncode == 0, r_prod_force.stderr
    calls_prod_force = _logged_calls()
    assert [
        "run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json",
        "push", prod_res, "--yes", "--force-active-runs",
    ] in calls_prod_force
    assert [
        "run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json",
        "sync", prod_res, "--yes", "--force-active-runs",
    ] in calls_prod_force

    # 5. ./push.sh --yes --create-version <pilot-uuid> targets pilot UUID (never hijacks to prod)
    r_pilot = _run_push("--yes", "--create-version", pilot_uuid, env=env)
    assert r_pilot.returncode == 0, r_pilot.stderr
    calls_pilot = _logged_calls()
    assert [
        "run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json",
        "push", pilot_res, "--yes",
    ] in calls_pilot
    assert [
        "run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json",
        "sync", pilot_res, "--yes",
    ] in calls_pilot
    assert any(
        len(call) == 10
        and call[:7] == ["run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json", "create-version"]
        and call[7].startswith("v-")
        and call[8] == ""
        and call[9] == pilot_res
        for call in calls_pilot
    )
    assert not any(prod_res in call for call in calls_pilot)

    # 6. Explicit --create-version=v1 binds cleanly on dev (with and without --force-active-runs); duplicate positionals rejected
    r_dev = _run_push("dev", "--create-version=v1", env=env)
    assert r_dev.returncode == 0, r_dev.stderr
    calls_dev = _logged_calls()
    assert [
        "run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json",
        "push", dev_res,
    ] in calls_dev
    assert [
        "run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json",
        "sync", dev_res, "--yes",
    ] in calls_dev
    assert [
        "run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json",
        "create-version", "v1", "", dev_res,
    ] in calls_dev

    r_dev_force = _run_push("dev", "--force-active-runs", env=env)
    assert r_dev_force.returncode == 0, r_dev_force.stderr
    calls_dev_force = _logged_calls()
    assert [
        "run", "--locked", "python", "scripts/manage_app.py", "--config", "gecx-config.example.json",
        "push", dev_res, "--force-active-runs",
    ] in calls_dev_force
    assert [
        "run", "--locked", "python", "scripts/run_golden_evals.py", "--config", "gecx-config.example.json",
        "sync", dev_res, "--yes", "--force-active-runs",
    ] in calls_dev_force

    r_dup = _run_push("dev", "prod", env=env)
    assert r_dup.returncode != 0 and "unexpected extra positional argument" in r_dup.stderr

    # 7. Preflight failure blocks OVERWRITE import; sync failure prints recovery and skips version
    r_preflight_fail = _run_push("dev", env={**env, "FAKE_FAIL_STEP": "preflight"})
    assert r_preflight_fail.returncode != 0
    assert not any("push" in call for call in _logged_calls())

    r_sync_fail = _run_push("dev", "--version-name", "v-should-not-create", env={**env, "FAKE_FAIL_STEP": "sync"})
    assert r_sync_fail.returncode != 0 and "skipping version snapshot" in r_sync_fail.stderr
    assert f"sync {dev_res} --yes" in r_sync_fail.stderr
    assert not any("create-version" in call for call in _logged_calls())

    # 8. Invalid option-like or reserved version names fail before invoking uv
    for bad_args in (
        ("dev", "--create-version=--help"),
        ("dev", "--version-name", "--help"),
        ("dev", "--version-name", "  PROD  "),
        ("dev", "--create-version=DEV"),
        ("dev", "--create-version=   "),
    ):
        r_bad = _run_push(*bad_args, env=env)
        assert r_bad.returncode != 0 and "invalid version name" in r_bad.stderr
        assert not uv_log.exists(), f"Invalid version args {bad_args} must not invoke uv"


def test_documented_proxy_ports_match_vite_and_proxy_defaults() -> None:
    """Verify onboarding docs match proxy DEFAULT_PORT and vite.config.ts (8765, never 8080)."""
    proxy_main = (CLOUDBANK_ROOT / "proxy" / "src" / "proxy" / "__main__.py").read_text(
        encoding="utf-8"
    )
    port_match = re.search(r"^DEFAULT_PORT\s*=\s*(\d+)\b", proxy_main, re.MULTILINE)
    assert port_match is not None and port_match.group(1) == "8765"
    default_port = port_match.group(1)

    assert "VITE_PROXY_TARGET" in (CLOUDBANK_ROOT / "web" / "vite.config.ts").read_text(encoding="utf-8")
    assert f"ws://127.0.0.1:{default_port}" in (
        CLOUDBANK_ROOT / "web" / "src" / "proxyTarget.ts"
    ).read_text(encoding="utf-8")

    for doc_path in (
        REPO_ROOT / "README.md",
        CLOUDBANK_ROOT / "proxy" / "README.md",
        DOCS_DIR / "guides" / "developer_workflow_and_cicd_guide.md",
    ):
        text = doc_path.read_text(encoding="utf-8")
        rel = doc_path.relative_to(REPO_ROOT)
        assert f"--port {default_port}" in text, f"{rel} missing '--port {default_port}'"
        assert f"127.0.0.1:{default_port}" in text, f"{rel} missing '127.0.0.1:{default_port}'"
        assert "--port 8080" not in text and ":8080" not in text, f"{rel} references stale port 8080"
        assert "VITE_PROXY_URL" not in text, f"{rel} must not bypass Vite's loopback proxy"


def _parse_ignore_rules(path: Path) -> set[str]:
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def test_dockerfile_and_ignore_files_preserve_layout_and_exclude_secrets() -> None:
    """Verify Dockerfile runtime invariants and secret/non-runtime exclusion rules in .dockerignore and .gcloudignore."""
    dockerfile = (CLOUDBANK_ROOT / "Dockerfile").read_text(encoding="utf-8")
    active_docker = "\n".join(
        line.strip()
        for line in dockerfile.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_yml.count('python-version: "3.12"') == 4

    assert re.search(
        r"^FROM node:22-slim@sha256:[0-9a-f]{64} AS web-builder$",
        active_docker,
        re.M,
    ), "Dockerfile missing digest-pinned FROM node:22-slim AS web-builder"
    assert re.search(
        r"^FROM python:3\.12-slim@sha256:[0-9a-f]{64} AS python-builder$",
        active_docker,
        re.M,
    ), "Dockerfile missing digest-pinned FROM python:3.12-slim AS python-builder"
    assert re.search(
        r"^FROM python:3\.12-slim@sha256:[0-9a-f]{64} AS runtime$",
        active_docker,
        re.M,
    ), "Dockerfile missing digest-pinned FROM python:3.12-slim AS runtime"

    for expected_snippet in (
        "unset VITE_PROXY_URL && npm run build",
        "uv sync --locked --no-dev",
        "/app/shared",
        "/app/proxy/src",
        "/app/proxy/.venv",
        "/app/web/dist",
        "PROXY_MAX_SESSION_SECONDS=3300",
        "USER cloudbank:cloudbank",
        'CMD ["/app/proxy/.venv/bin/python", "-m", "proxy"]',
    ):
        assert expected_snippet in active_docker, f"Dockerfile missing {expected_snippet!r}"
    assert not re.search(r"ENV\s+VITE_PROXY_URL=", active_docker)
    assert "--no-editable" not in active_docker
    assert "uv run" not in active_docker

    required_rules = {
        "gecx-config.json",
        "**/gecx-config.json",
        ".env",
        "**/.env*",
        "*.pem",
        "**/*.pem",
        "*.key",
        "**/*.key",
        "*.p12",
        "**/*.p12",
        "*.pfx",
        "**/*.pfx",
        "*.jks",
        "**/*.jks",
        "id_rsa*",
        "**/id_rsa*",
        "*_rsa",
        "**/*_rsa",
        "service-account*.json",
        "**/service-account*.json",
        "*credentials*.json",
        "**/*credentials*.json",
        "gha-creds-*.json",
        "**/gha-creds-*.json",
        "*.gcip-state.json",
        "**/*.gcip-state.json",
        "secrets/",
        "**/secrets/",
        "*.log",
        ".venv/",
        "**/.venv/",
        "node_modules/",
        "**/node_modules/",
        "web/dist/",
        "/auth_ui/",
        "/cxas_app/",
        "/evals/",
        "/scripts/",
        "/tests/",
        "/proxy/tests/",
        "/web/e2e/",
        "/web/src/__tests__/",
        "/web/playwright.config.ts",
        "/web/vitest.config.ts",
    }
    extra_rules_by_file = {
        ".dockerignore": {"**/*.log"},
        ".gcloudignore": set(),
    }
    forbidden_rules = {
        "Dockerfile",
        "/Dockerfile",
        "gecx-config.example.json",
        "/proxy/",
        "/shared/",
        "/web/",
        "*.json",
    }
    for ignore_name, extra_required in extra_rules_by_file.items():
        ignore_path = CLOUDBANK_ROOT / ignore_name
        assert ignore_path.is_file(), f"Missing {ignore_name} in cloudbank/"
        rules = _parse_ignore_rules(ignore_path)
        negated = sorted(r for r in rules if r.startswith("!"))
        assert not negated, f"{ignore_name} must not contain negated rules: {negated}"
        missing = sorted((required_rules | extra_required) - rules)
        assert not missing, f"{ignore_name} missing required exclusion rules: {missing}"
        accidental = sorted(forbidden_rules & rules)
        assert not accidental, f"{ignore_name} accidentally excludes build inputs: {accidental}"


def test_deploy_cloud_run_py_static_hygiene() -> None:
    """Verify deploy_cloud_run.py is executable, jq-free, and uses non-interactive gcloud."""
    script_path = CLOUDBANK_ROOT / "scripts" / "deploy_cloud_run.py"
    assert script_path.is_file()
    assert not (CLOUDBANK_ROOT / "scripts" / "deploy_cloud_run.sh").exists()
    assert os.access(script_path, os.X_OK), "deploy_cloud_run.py must be executable"

    source = script_path.read_text(encoding="utf-8")
    assert "CLOUDSDK_CORE_INTERACTIVE_UX_STYLE" in source
    assert "--no-allow-unauthenticated" in source
    assert "--session-affinity" in source


def test_auth_ui_ci_dependabot_and_makefile_coverage() -> None:
    """Verify CI, Dependabot, .gitignore, and Makefile cover cloudbank/auth_ui cleanly."""
    ci_cfg = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    auth_job = ci_cfg["jobs"]["auth-ui-check"]
    assert auth_job["defaults"]["run"]["working-directory"] == "cloudbank/auth_ui"
    step_cmd_lines = {
        line.strip()
        for step in auth_job["steps"]
        for line in str(step.get("run", "")).splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for expected_cmd in (
        "npm ci",
        "npm run typecheck",
        "npm run lint",
        "npm test",
        "npm run build:ci",
        "npm audit --audit-level=high",
        "npx playwright install chromium",
        "npm run test:e2e",
    ):
        assert expected_cmd in step_cmd_lines, f"auth-ui-check missing exact command {expected_cmd!r}"
    for job_name, job_cfg in ci_cfg["jobs"].items():
        for step in job_cfg.get("steps", []):
            uses = step.get("uses")
            if uses:
                assert re.search(r"@[0-9a-f]{40}\b", str(uses)), (
                    f"Unpinned action in CI job {job_name}: {uses}"
                )
                if str(uses).startswith("actions/checkout@"):
                    assert step.get("with", {}).get("persist-credentials") is False

    hygiene_cmds = {
        line.strip()
        for step in ci_cfg["jobs"]["privacy-and-hygiene"]["steps"]
        for line in str(step.get("run", "")).splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "make hygiene" in hygiene_cmds
    assert "shellcheck cloudbank/push.sh" in hygiene_cmds

    docker_cmds = {
        line.strip()
        for step in ci_cfg["jobs"]["docker-build"]["steps"]
        for line in str(step.get("run", "")).splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert any(
        cmd.startswith("docker build")
        and "--file cloudbank/Dockerfile" in cmd
        and cmd.endswith(" cloudbank")
        for cmd in docker_cmds
    ), f"docker-build job missing cloudbank/Dockerfile build command: {docker_cmds}"

    dependabot = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    auth_dep = next(
        (u for u in dependabot["updates"] if u.get("directory") == "/cloudbank/auth_ui"),
        None,
    )
    assert auth_dep is not None and auth_dep["package-ecosystem"] == "npm"
    ignore_by_dep = {
        item["dependency-name"]: item.get("update-types")
        for item in auth_dep.get("ignore", [])
    }
    for pkg_name in ("firebase", "typescript", "@types/node"):
        assert ignore_by_dep.get(pkg_name) == ["version-update:semver-major"]

    gitignore_lines = _parse_ignore_rules(REPO_ROOT / ".gitignore")
    for expected_ignore in (
        ".firebase/",
        ".firebaserc",
        "cloudbank/auth_ui/firebase.json",
        "cloudbank/auth_ui/dist-ci/",
        "cloudbank/auth_ui/dist-ci-password-only/",
        "*.gcip-state.json",
    ):
        assert expected_ignore in gitignore_lines

    makefile_lines = (REPO_ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    active_recipes = {line.strip() for line in makefile_lines if line.startswith("\t")}
    for required_recipe in (
        "cd cloudbank/auth_ui && npm ci",
        "cd cloudbank/auth_ui && npm run typecheck",
        "cd cloudbank/auth_ui && npm run lint",
        "cd cloudbank/auth_ui && npm test",
        "cd cloudbank/auth_ui && npm run build:ci",
        "cd cloudbank/auth_ui && npm run test:e2e",
        "cd cloudbank/auth_ui && npm audit --audit-level=high",
        "@python3 cloudbank/scripts/check_hygiene.py",
    ):
        assert required_recipe in active_recipes, f"Makefile missing active recipe {required_recipe!r}"

    hygiene_script = CLOUDBANK_ROOT / "scripts" / "check_hygiene.py"
    assert hygiene_script.is_file()
    assert os.access(hygiene_script, os.X_OK), "check_hygiene.py must be executable"
    assert '"cloudbank/auth_ui/package-lock.json"' in hygiene_script.read_text(encoding="utf-8")


def test_check_hygiene_script_catches_defects(tmp_path: Path) -> None:
    """Verify standalone check_hygiene.py catches every defect class cleanly (without coupling pytest to public catalog_mode)."""
    scripts_dir = str(CLOUDBANK_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import check_hygiene  # noqa: PLC0415

    vendored_md = (CLOUDBANK_ROOT / "scripts" / "VENDORED.md").read_text(encoding="utf-8")
    assert "`check_hygiene.py`" in vendored_md

    # Build a minimal valid synthetic git repo under tmp_path and inject each failure class.
    repo = tmp_path / "repo"
    (repo / "cloudbank" / "shared").mkdir(parents=True)
    (repo / "cloudbank" / "proxy").mkdir(parents=True)
    (repo / "cloudbank" / "web").mkdir(parents=True)
    (repo / "cloudbank" / "auth_ui").mkdir(parents=True)
    (repo / "cloudbank" / "gecx-config.example.json").write_text(
        json.dumps(
            {
                "gcp_project_id": "<your-gcp-project-id>",
                "maps_mcp_service_account": "<your-maps-mcp-service-account>",
            }
        ),
        encoding="utf-8",
    )
    (repo / "cloudbank" / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "sample_demo"}),
        encoding="utf-8",
    )
    for py_lock in ("cloudbank/uv.lock", "cloudbank/proxy/uv.lock"):
        (repo / py_lock).write_text(
            'url = "https://pypi.org/simple"\n', encoding="utf-8"
        )
    for npm_lock in (
        "cloudbank/web/package-lock.json",
        "cloudbank/auth_ui/package-lock.json",
    ):
        (repo / npm_lock).write_text(
            json.dumps({"resolved": "https://registry.npmjs.org/vite/-/vite-8.0.0.tgz"}),
            encoding="utf-8",
        )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)

    clean_scanned, clean_errors = check_hygiene.run_hygiene(repo)
    assert clean_scanned == 6
    assert clean_errors == [], clean_errors

    # Inject every failure class: placeholder drift, catalog_mode, credentialed disallowed lockfile URLs,
    # tracked forbidden config + non-ASCII state file, and leak patterns in ASCII + non-ASCII filenames.
    (repo / "cloudbank" / "gecx-config.example.json").write_text(
        json.dumps({"gcp_project_id": "real-proj", "maps_mcp_service_account": "sa@real"}),
        encoding="utf-8",
    )
    (repo / "cloudbank" / "shared" / "rewards_merchants.json").write_text(
        json.dumps({"catalog_mode": "partner_pilot"}),
        encoding="utf-8",
    )
    (repo / "cloudbank" / "uv.lock").write_text(
        'registry = "https://pypi.org/simple"\n'
        'url =\n  "https://user:pysecret-tok-999@private.internal.example/simple?key=pyquery888"\n',
        encoding="utf-8",
    )
    (repo / "cloudbank" / "auth_ui" / "package-lock.json").write_text(
        '{\n'
        '  "packages": {\n'
        '    "a": {"resolved": "https://registry.npmjs.org/vite/-/vite-8.0.0.tgz"},\n'
        '    "b": {\n'
        '      "resolved":\n'
        '        "https://evil.example/pkg.tgz?token=npmsecret777"\n'
        '    }\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )
    (repo / "cloudbank" / "gecx-config.json").write_text("{}", encoding="utf-8")
    (repo / "café.gcip-state.json").write_text("{}", encoding="utf-8")
    (repo / "leak.txt").write_text(
        "contact alice@" + "goo" + "gle.com for help\n", encoding="utf-8"
    )
    (repo / "café.txt").write_text(
        "see /usr/local/" + "goo" + "gle/work\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "add", "cloudbank/gecx-config.json", "café.gcip-state.json"],
        cwd=repo,
        check=True,
    )

    _, defect_errors = check_hygiene.run_hygiene(repo)
    joined = "\n".join(defect_errors)
    assert "<your-gcp-project-id>" in joined
    assert "<your-maps-mcp-service-account>" in joined
    assert "catalog_mode='sample_demo'" in joined
    assert "cloudbank/uv.lock: 1 disallowed package URL(s) on line(s) [2]" in joined
    assert "cloudbank/auth_ui/package-lock.json: 1 disallowed resolved URL(s) on line(s) [5]" in joined
    # Sensitive credentials or query strings from rejected URLs must never appear in CI diagnostics
    assert "pysecret-tok-999" not in joined
    assert "pyquery888" not in joined
    assert "npmsecret777" not in joined
    assert "forbidden local config/state files tracked in Git" in joined
    assert "cloudbank/gecx-config.json" in joined
    assert "café.gcip-state.json" in joined
    assert "leak.txt:1: disallowed internal pattern" in joined
    assert "café.txt:1: disallowed internal pattern" in joined


def test_deploy_gcip_iap_driver_static_hygiene() -> None:
    """Verify sequential deploy_gcip_iap.py is executable and documented in VENDORED.md."""
    driver_path = CLOUDBANK_ROOT / "scripts" / "deploy_gcip_iap.py"
    assert driver_path.is_file()
    assert not (CLOUDBANK_ROOT / "scripts" / "gcip_deploy_state.py").exists()
    assert os.access(driver_path, os.X_OK), "deploy_gcip_iap.py must be executable"

    vendored_md = (CLOUDBANK_ROOT / "scripts" / "VENDORED.md").read_text(encoding="utf-8")
    assert "`deploy_cloud_run.py`" in vendored_md
    assert "`deploy_gcip_iap.py`" in vendored_md
    assert "`gcip_deploy_state.py`" not in vendored_md

    scripts_dir = str(CLOUDBANK_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import deploy_gcip_iap  # noqa: PLC0415

    parser = deploy_gcip_iap.build_parser()
    for cmd in (
        ["deploy", "--state-dir", "/tmp/s", "--service-account", "a@b.iam.gserviceaccount.com", "--site", "auth-site"],
        ["add-users", "--state-dir", "/tmp/s"],
        ["teardown", "--state-dir", "/tmp/s", "--delete-service"],
    ):
        ns = parser.parse_args(cmd)
        assert ns.command == cmd[0]
