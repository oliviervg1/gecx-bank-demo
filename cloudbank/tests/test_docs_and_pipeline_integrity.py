"""Documentation accuracy and Cloudbank deployment pipeline integrity tests."""

from __future__ import annotations

import fnmatch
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

# External platform / CXAS lint / Web-API symbols legitimately named in docs.
ALLOWED_EXTERNAL_IDENTIFIERS = frozenset(
    {
        "A013",
        "AudioContext",
        "AudioWorklet",
        "BidiRunSession",
        "BigInt",
        "ClientText",
        "Draft7Validator",
        "E001",
        "E011",
        "EvaluationToolCallBehaviour",
        "HIGHER",
        "I012",
        "I014",
        "I015",
        "I017",
        "I018",
        "InputAudioConfig",
        "InvalidStatus",
        "KeyError",
        "McpToolset",
        "NotAllowedError",
        "NotSupportedError",
        "RunSession",
        "S005",
        "S007",
        "ServerUiState",
        "SimulationEvals",
        "T004",
        "T008",
        "T012",
        "T014",
        "ToolFakeConfig",
        "TrustedHostMiddleware",
        "TurnComplete",
        "V001",
        "V101",
        "V102",
        "V103",
        "V104",
        "agentResponse",
        "agentTransfer",
        "ajv",
        "axe",
        "clientFunction",
        "gcloud",
        "snake_case",
        "toolCall",
    }
)

_EXCLUDED_CORPUS_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "dist",
        "dist-ci",
        "dist-ci-password-only",
        "__pycache__",
        ".pytest_cache",
        "coverage",
        "playwright-report",
        "test-results",
    }
)
_LOCKFILE_NAMES = frozenset({"uv.lock", "package-lock.json"})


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


def test_docs_backticked_identifiers_and_links_exist_in_non_test_codebase() -> None:
    """Verify backticked identifiers and links resolve against production code (excluding tests and lockfiles)."""
    agent_tests_dir = CLOUDBANK_ROOT / "tests"
    proxy_tests_dir = CLOUDBANK_ROOT / "proxy" / "tests"
    web_tests_dir = CLOUDBANK_ROOT / "web" / "src" / "__tests__"
    web_e2e_dir = CLOUDBANK_ROOT / "web" / "e2e"
    auth_ui_tests_dir = CLOUDBANK_ROOT / "auth_ui" / "src" / "__tests__"
    auth_ui_e2e_dir = CLOUDBANK_ROOT / "auth_ui" / "e2e"

    code_chunks: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if path.name in _LOCKFILE_NAMES:
            continue
        if any(part in path.parts for part in _EXCLUDED_CORPUS_DIRS):
            continue
        if (
            path.is_relative_to(agent_tests_dir)
            or path.is_relative_to(proxy_tests_dir)
            or path.is_relative_to(web_tests_dir)
            or path.is_relative_to(web_e2e_dir)
            or path.is_relative_to(auth_ui_tests_dir)
            or path.is_relative_to(auth_ui_e2e_dir)
            or path.is_relative_to(DOCS_DIR)
            or path.suffix == ".md"
        ):
            continue
        if path.suffix in (
            ".py",
            ".ts",
            ".tsx",
            ".js",
            ".mjs",
            ".json",
            ".yaml",
            ".yml",
            ".sh",
            ".txt",
            ".css",
            ".html",
            ".toml",
        ) or path.name in ("Makefile", "Dockerfile"):
            code_chunks.append(path.read_text(encoding="utf-8", errors="ignore"))
    code_corpus = "\n".join(code_chunks)

    md_files = [
        REPO_ROOT / "README.md",
        CLOUDBANK_ROOT / "README.md",
        CLOUDBANK_ROOT / "proxy" / "README.md",
        CLOUDBANK_ROOT / "auth_ui" / "README.md",
        *sorted(DOCS_DIR.rglob("*.md")),
    ]

    ident_re = re.compile(r"`([A-Za-z_][A-Za-z0-9_]{2,})(?:\(\))?`")
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

    unknown_identifiers: list[tuple[str, str]] = []
    for md in md_files:
        text = md.read_text(encoding="utf-8")
        for match in ident_re.finditer(text):
            ident = match.group(1)
            if ident in ALLOWED_EXTERNAL_IDENTIFIERS:
                continue
            if ident not in code_corpus:
                unknown_identifiers.append((str(md.relative_to(REPO_ROOT)), ident))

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

    assert not unknown_identifiers, (
        f"Docs reference identifiers absent from non-test codebase: {unknown_identifiers}"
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
    syntax = subprocess.run(
        ["bash", "-n", str(push_sh)], capture_output=True, text=True
    )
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
    positions = []
    for step in required_steps:
        pos = active_script.find(step)
        assert pos != -1, f"Missing required step in cloudbank/push.sh: {step!r}"
        positions.append(pos)
    assert positions == sorted(positions), (
        f"Steps in cloudbank/push.sh are out of chronological order: {positions}"
    )


def test_push_sh_prod_confirmation_env_overrides_and_target_parsing(
    tmp_path: Path,
) -> None:
    """Verify push.sh enforces --yes on prod, fails fast on missing Maps SA, and resolves targets unambiguously."""
    work = tmp_path / "cb"
    (work / "scripts").mkdir(parents=True)
    (work / "push.sh").write_text(
        (CLOUDBANK_ROOT / "push.sh").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (work / "scripts" / "gecx_workspace.py").write_text(
        (CLOUDBANK_ROOT / "scripts" / "gecx_workspace.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (work / "gecx-config.example.json").write_text(
        (CLOUDBANK_ROOT / "gecx-config.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv_log = tmp_path / "uv_calls.log"
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f"""#!/usr/bin/env bash
echo "$*" >> {uv_log}
if [[ "$*" == *"resolve-resource"* ]]; then
  target="${{@: -1}}"
  case "$target" in
    prod|production) echo "projects/${{CLOUDBANK_GCP_PROJECT_ID}}/locations/${{CLOUDBANK_LOCATION}}/apps/${{CLOUDBANK_APP_ID}}" ;;
    dev) echo "projects/${{CLOUDBANK_GCP_PROJECT_ID}}/locations/${{CLOUDBANK_LOCATION}}/apps/22222222-2222-3333-4444-555555555555" ;;
    projects/*) echo "$target" ;;
    *) echo "projects/${{CLOUDBANK_GCP_PROJECT_ID}}/locations/${{CLOUDBANK_LOCATION}}/apps/$target" ;;
  esac
fi
if [[ "${{FAKE_FAIL_STEP:-}}" != "" && "$*" == *"${{FAKE_FAIL_STEP}}"* ]]; then
  exit 1
fi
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

    # 1. Placeholder config without CLOUDBANK_* env overrides refuses to run
    r_placeholder = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes"],
        env=base_env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_placeholder.returncode != 0
    assert "set real gcp_project_id" in r_placeholder.stderr

    # 2. Missing maps_mcp_service_account (placeholder or genuinely absent/empty key) fails fast with actionable error
    env_no_maps = {
        **base_env,
        "CLOUDBANK_GCP_PROJECT_ID": "test-bank-proj",
        "CLOUDBANK_LOCATION": "eu",
        "CLOUDBANK_APP_ID": "11111111-2222-3333-4444-555555555555",
    }
    r_no_maps = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes"],
        env=env_no_maps,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_no_maps.returncode != 0
    assert "maps_mcp_service_account" in r_no_maps.stderr
    assert not uv_log.exists()

    # 2b. Genuinely empty/omitted maps_mcp_service_account key (final trailing field) still prints actionable error
    empty_maps_cfg = json.loads((work / "gecx-config.example.json").read_text(encoding="utf-8"))
    empty_maps_cfg.pop("maps_mcp_service_account", None)
    (work / "gecx-config.json").write_text(json.dumps(empty_maps_cfg), encoding="utf-8")
    r_empty_maps = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes"],
        env=env_no_maps,
        input="",
        capture_output=True,
        text=True,
    )
    (work / "gecx-config.json").unlink()
    assert r_empty_maps.returncode != 0
    assert "maps_mcp_service_account" in r_empty_maps.stderr
    assert not uv_log.exists()

    # 2c. Ambient GECX_CONFIG pointing to a foreign workspace must NOT redirect push.sh
    foreign_dir = tmp_path / "foreign_workspace"
    foreign_dir.mkdir()
    foreign_cfg = foreign_dir / "gecx-config.json"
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
    r_ambient = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes"],
        env={**base_env, "GECX_CONFIG": str(foreign_cfg)},
        input="",
        capture_output=True,
        text=True,
    )
    assert r_ambient.returncode != 0
    assert "set real gcp_project_id" in r_ambient.stderr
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
    uv_log.write_text("", encoding="utf-8")
    r_no_yes = subprocess.run(
        ["bash", str(work / "push.sh")],
        env=env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_no_yes.returncode != 0
    assert "requires --yes" in r_no_yes.stderr
    assert "push " not in uv_log.read_text(encoding="utf-8")

    # 4. Prod OVERWRITE with --yes runs preflight BEFORE push and reuses canonical target
    uv_log.write_text("", encoding="utf-8")
    r_prod_yes = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes"],
        env=env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_prod_yes.returncode == 0, r_prod_yes.stderr
    calls_prod = uv_log.read_text(encoding="utf-8").splitlines()
    preflight_idx = next(i for i, c in enumerate(calls_prod) if "run_golden_evals.py --config gecx-config.example.json preflight" in c)
    push_idx = next(i for i, c in enumerate(calls_prod) if f"manage_app.py --config gecx-config.example.json push {prod_res}" in c)
    sync_idx = next(i for i, c in enumerate(calls_prod) if f"run_golden_evals.py --config gecx-config.example.json sync {prod_res} --yes" in c)
    assert preflight_idx < push_idx < sync_idx

    # 5. ./push.sh --yes --create-version <pilot-uuid> targets pilot UUID (never hijacks to prod!)
    uv_log.write_text("", encoding="utf-8")
    r_pilot = subprocess.run(
        ["bash", str(work / "push.sh"), "--yes", "--create-version", pilot_uuid],
        env=env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_pilot.returncode == 0, r_pilot.stderr
    calls_pilot = uv_log.read_text(encoding="utf-8").splitlines()
    assert any(f"push {pilot_res}" in c for c in calls_pilot)
    assert any(f"sync {pilot_res}" in c for c in calls_pilot)
    assert any("create-version v-" in c and c.endswith(f" {pilot_res}") for c in calls_pilot)
    assert not any(prod_res in c for c in calls_pilot)

    # 6. Explicit --create-version=v1 and --version-name v2 bind cleanly on dev
    uv_log.write_text("", encoding="utf-8")
    r_dev = subprocess.run(
        ["bash", str(work / "push.sh"), "dev", "--create-version=v1"],
        env=env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_dev.returncode == 0, r_dev.stderr
    calls_dev = uv_log.read_text(encoding="utf-8").splitlines()
    assert any(f"push {dev_res}" in c for c in calls_dev)
    assert any(f"create-version v1  {dev_res}" in c for c in calls_dev)

    # 7. Duplicate positional target arguments are rejected loudly
    r_dup = subprocess.run(
        ["bash", str(work / "push.sh"), "dev", "prod"],
        env=env,
        input="",
        capture_output=True,
        text=True,
    )
    assert r_dup.returncode != 0
    assert "unexpected extra positional argument" in r_dup.stderr

    # 8. Preflight failure blocks OVERWRITE import completely
    uv_log.write_text("", encoding="utf-8")
    r_preflight_fail = subprocess.run(
        ["bash", str(work / "push.sh"), "dev"],
        env={**env, "FAKE_FAIL_STEP": "preflight"},
        input="",
        capture_output=True,
        text=True,
    )
    assert r_preflight_fail.returncode != 0
    assert not any("manage_app.py --config gecx-config.example.json push" in c for c in uv_log.read_text(encoding="utf-8").splitlines())

    # 9. Sync failure after push prints recovery guidance and skips create-version
    uv_log.write_text("", encoding="utf-8")
    r_sync_fail = subprocess.run(
        ["bash", str(work / "push.sh"), "dev", "--version-name", "v-should-not-create"],
        env={**env, "FAKE_FAIL_STEP": " sync "},
        input="",
        capture_output=True,
        text=True,
    )
    assert r_sync_fail.returncode != 0
    assert "skipping version snapshot" in r_sync_fail.stderr
    assert f"sync {dev_res} --yes" in r_sync_fail.stderr
    assert not any("create-version" in c for c in uv_log.read_text(encoding="utf-8").splitlines())

    # 10. Invalid option-like, whitespace-only, or padded/uppercase reserved version names fail BEFORE any remote work
    for bad_args in (
        ["dev", "--create-version=--help"],
        ["dev", "--version-name", "--help"],
        ["dev", "--version-name", "  PROD  "],
        ["dev", "--create-version=DEV"],
        ["dev", "--create-version=   "],
    ):
        uv_log.write_text("", encoding="utf-8")
        r_bad_ver = subprocess.run(
            ["bash", str(work / "push.sh"), *bad_args],
            env=env,
            input="",
            capture_output=True,
            text=True,
        )
        assert r_bad_ver.returncode != 0, f"Expected failure for {bad_args}"
        assert "invalid version name" in r_bad_ver.stderr
        assert uv_log.read_text(encoding="utf-8") == "", (
            f"Invalid version args {bad_args} must not run uv/push commands"
        )


def test_documented_proxy_ports_match_vite_and_proxy_defaults() -> None:
    """Verify onboarding docs match proxy DEFAULT_PORT and vite.config.ts (8765, never 8080)."""
    proxy_main = (CLOUDBANK_ROOT / "proxy" / "src" / "proxy" / "__main__.py").read_text(
        encoding="utf-8"
    )
    port_match = re.search(r"^DEFAULT_PORT\s*=\s*(\d+)\b", proxy_main, re.MULTILINE)
    assert port_match is not None, "DEFAULT_PORT missing in proxy/__main__.py"
    default_port = port_match.group(1)
    assert default_port == "8765"

    vite_cfg = (CLOUDBANK_ROOT / "web" / "vite.config.ts").read_text(encoding="utf-8")
    proxy_target_ts = (CLOUDBANK_ROOT / "web" / "src" / "proxyTarget.ts").read_text(
        encoding="utf-8"
    )
    assert f"ws://127.0.0.1:{default_port}" in proxy_target_ts
    assert "VITE_PROXY_TARGET" in vite_cfg

    doc_paths = (
        REPO_ROOT / "README.md",
        CLOUDBANK_ROOT / "proxy" / "README.md",
        DOCS_DIR / "guides" / "developer_workflow_and_cicd_guide.md",
    )
    for doc_path in doc_paths:
        text = doc_path.read_text(encoding="utf-8")
        rel = doc_path.relative_to(REPO_ROOT)
        assert f"--port {default_port}" in text, f"{rel} missing '--port {default_port}'"
        assert f"127.0.0.1:{default_port}" in text, f"{rel} missing '127.0.0.1:{default_port}'"
        assert "--port 8080" not in text, f"{rel} must not instruct '--port 8080'"
        assert ":8080" not in text, f"{rel} must not reference stale port 8080"
        assert "VITE_PROXY_URL" not in text, (
            f"{rel} must not recommend bypassing Vite's loopback proxy via VITE_PROXY_URL"
        )


def _glob_no_slash(text: str, pattern: str) -> bool:
    """Match a glob pattern where `*` and `?` do NOT cross `/` separators (Docker/Go semantics)."""
    regex_parts = [r"\A"]
    for ch in pattern:
        if ch == "*":
            regex_parts.append("[^/]*")
        elif ch == "?":
            regex_parts.append("[^/]")
        else:
            regex_parts.append(re.escape(ch))
    regex_parts.append(r"\Z")
    return re.match("".join(regex_parts), text) is not None


def _matches_ignore_rules(
    rel_posix_path: str,
    ignore_lines: list[str],
    *,
    docker_semantics: bool,
) -> bool:
    """Evaluate `.dockerignore` (root-anchored slash-less globs) or `.gcloudignore` (gitignore) rules."""
    path = rel_posix_path.strip("/")
    segments = path.split("/")
    for raw in ignore_lines:
        rule = raw.strip()
        if not rule or rule.startswith("#") or rule.startswith("!"):
            continue
        rooted = rule.startswith("/")
        dir_only = rule.endswith("/")
        pat = rule.strip("/")
        if pat.startswith("**/"):
            sub_pat = pat[3:]
            for idx in range(len(segments)):
                tail = "/".join(segments[idx:])
                if _glob_no_slash(tail, sub_pat) or tail.startswith(f"{sub_pat}/"):
                    return True
                if not dir_only and _glob_no_slash(segments[idx], sub_pat):
                    return True
            continue
        if docker_semantics or rooted or "/" in pat:
            if dir_only:
                if path == pat or path.startswith(f"{pat}/"):
                    return True
            elif _glob_no_slash(path, pat) or path.startswith(f"{pat}/"):
                return True
        else:
            for idx, seg in enumerate(segments):
                is_last = idx == len(segments) - 1
                if dir_only and (not is_last or rel_posix_path.endswith("/")):
                    if fnmatch.fnmatchcase(seg, pat):
                        return True
                elif not dir_only and fnmatch.fnmatchcase(seg, pat):
                    return True
    return False


def test_dockerfile_and_ignore_files_preserve_layout_and_exclude_secrets() -> None:
    """Verify Dockerfile runtime invariants and both .dockerignore and .gcloudignore hygiene."""
    # Sanity-check that docker_semantics=True matches slash-less globs ONLY at context root
    assert _matches_ignore_rules("private.pem", ["*.pem"], docker_semantics=True) is True
    assert _matches_ignore_rules("proxy/src/private.pem", ["*.pem"], docker_semantics=True) is False
    assert (
        _matches_ignore_rules("proxy/src/private.pem", ["**/*.pem"], docker_semantics=True)
        is True
    )

    dockerfile = (CLOUDBANK_ROOT / "Dockerfile").read_text(encoding="utf-8")
    active_docker = "\n".join(
        line.strip()
        for line in dockerfile.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )

    assert "FROM node:22-slim AS web-builder" in active_docker
    assert "FROM python:3.12-slim AS runtime" in active_docker
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_yml.count('python-version: "3.12"') == 4
    assert "unset VITE_PROXY_URL && npm run build" in active_docker
    assert not re.search(r"ENV\s+VITE_PROXY_URL=", active_docker)
    assert "uv sync --locked --no-dev" in active_docker
    assert "--no-editable" not in active_docker
    assert "/app/shared" in active_docker
    assert "/app/proxy/src" in active_docker
    assert "/app/proxy/.venv" in active_docker
    assert "/app/web/dist" in active_docker
    assert "PROXY_MAX_SESSION_SECONDS=3300" in active_docker
    assert "USER cloudbank:cloudbank" in active_docker
    assert 'CMD ["/app/proxy/.venv/bin/python", "-m", "proxy"]' in active_docker
    assert "uv run" not in active_docker

    for ignore_name, is_docker in ((".dockerignore", True), (".gcloudignore", False)):
        ignore_path = CLOUDBANK_ROOT / ignore_name
        assert ignore_path.is_file(), f"Missing {ignore_name} in cloudbank/"
        rules = ignore_path.read_text(encoding="utf-8").splitlines()

        for must_exclude in (
            "gecx-config.json",
            "nested/gecx-config.json",
            ".env",
            ".env.local",
            ".env.production",
            "proxy/.env",
            "service-account-key.json",
            "shared/service-account-x.json",
            "application_default_credentials.json",
            "web/src/credentials-dev.json",
            "gha-creds-prod.json",
            "proxy/gha-creds-prod.json",
            "deploy.gcip-state.json",
            "nested/backup.gcip-state.json",
            "private.pem",
            "proxy/src/private.pem",
            "proxy/tls.key",
            "shared/cert.p12",
            "shared/cert.pfx",
            "shared/keystore.jks",
            "proxy/id_rsa",
            "proxy/deploy_rsa",
            "secrets/oauth.json",
            "proxy/secrets/oauth.json",
            "app.log",
            "proxy/app.log",
            "web/npm-debug.log",
            ".venv/",
            "proxy/.venv/",
            "node_modules/",
            "web/node_modules/",
            "web/dist/",
            "auth_ui/",
            "auth_ui/package.json",
            "auth_ui/dist/",
            "auth_ui/dist-ci/",
            "auth_ui/firebase.json",
            "auth_ui/.firebaserc",
            "cxas_app/",
            "evals/",
            "tests/",
            "proxy/tests/",
        ):
            assert _matches_ignore_rules(
                must_exclude, rules, docker_semantics=is_docker
            ), (
                f"{ignore_name} failed to exclude sensitive or build-cache path {must_exclude!r}"
            )

        for must_keep in (
            "Dockerfile",
            "gecx-config.example.json",
            "proxy/pyproject.toml",
            "proxy/uv.lock",
            "proxy/src/proxy/main.py",
            "proxy/src/proxy/iap.py",
            "shared/personas/chloe.json",
            "shared/customer_snapshot.schema.json",
            "web/package.json",
            "web/package-lock.json",
            "web/index.html",
            "web/vite.config.ts",
        ):
            assert not _matches_ignore_rules(
                must_keep, rules, docker_semantics=is_docker
            ), (
                f"{ignore_name} unexpectedly excluded required build input {must_keep!r}"
            )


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
    jobs = ci_cfg["jobs"]
    assert "auth-ui-check" in jobs
    auth_job = jobs["auth-ui-check"]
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
    for step in auth_job["steps"]:
        uses = step.get("uses")
        if uses:
            assert re.search(r"@[0-9a-f]{40}\b", str(uses)), f"Unpinned action in auth-ui-check: {uses}"
            if str(uses).startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False

    dependabot = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    auth_dep = next(
        (u for u in dependabot["updates"] if u.get("directory") == "/cloudbank/auth_ui"),
        None,
    )
    assert auth_dep is not None, "Missing /cloudbank/auth_ui entry in .github/dependabot.yml"
    assert auth_dep["package-ecosystem"] == "npm"
    ignore_by_dep = {
        item["dependency-name"]: item.get("update-types")
        for item in auth_dep.get("ignore", [])
    }
    for pkg_name in ("firebase", "typescript", "@types/node"):
        assert ignore_by_dep.get(pkg_name) == ["version-update:semver-major"], (
            f"Dependabot ignore for {pkg_name!r} must gate strictly semver-major"
        )

    gitignore_lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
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
    assert ".PHONY: help install lint test build e2e audit hygiene check" in makefile_lines
    recipes: dict[str, list[str]] = {}
    current_target: str | None = None
    for line in makefile_lines:
        m = re.match(r"^([a-zA-Z0-9_-]+):", line)
        if m:
            target_name = m.group(1)
            current_target = target_name
            recipes[target_name] = []
        elif current_target is not None and line.startswith("\t"):
            recipes[current_target].append(line.strip())
        elif line and not line.startswith("#"):
            current_target = None

    assert "cd cloudbank/auth_ui && npm ci" in recipes["install"]
    assert "cd cloudbank/auth_ui && npm run typecheck" in recipes["lint"]
    assert "cd cloudbank/auth_ui && npm run lint" in recipes["lint"]
    assert "cd cloudbank/auth_ui && npm test" in recipes["test"]
    assert "cd cloudbank/auth_ui && npm run build:ci" in recipes["build"]
    assert "cd cloudbank/auth_ui && npm run test:e2e" in recipes["e2e"]
    assert "cd cloudbank/auth_ui && npm audit --audit-level=high" in recipes["audit"]
    assert '"cloudbank/auth_ui/package-lock.json"' in "\n".join(makefile_lines)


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
