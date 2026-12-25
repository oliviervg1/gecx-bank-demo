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

"""Standalone repository privacy, placeholder, and public-lockfile hygiene gate.

Uses only the Python 3.11+ standard library and the ``git`` CLI so ``make hygiene``
and the ``privacy-and-hygiene`` GitHub Actions job run without ``uv sync``.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_ALLOWED_PYPI_PREFIXES = (
    "https://pypi.org/simple",
    "https://files.pythonhosted.org/",
)
_PYTHON_LOCKFILES = ("cloudbank/uv.lock", "cloudbank/proxy/uv.lock")
_NPM_LOCKFILES = (
    "cloudbank/web/package-lock.json",
    "cloudbank/auth_ui/package-lock.json",
)
_FORBIDDEN_TRACKED_EXACT = frozenset(
    {
        "cloudbank/gecx-config.json",
        "cloudbank/auth_ui/firebase.json",
        ".firebaserc",
        "cloudbank/auth_ui/.firebaserc",
    }
)
_PY_LOCK_URL_RE = re.compile(r'\b(?:registry|url)\s*=\s*"([^"]+)"')
_NPM_RESOLVED_RE = re.compile(r'"resolved"\s*:\s*"([^"]+)"')

# Character-class escapes keep this script from matching its own pattern table.
_INTERNAL_LEAK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"@[g]oogle\.com\b", re.I),
    re.compile(r"\b[g]ooglers\.com\b", re.I),
    re.compile(r"\b[c]orp\.google\b", re.I),
    re.compile(r"\b[a-z0-9.-]+\.[g]oog\b", re.I),
    re.compile(r"\b[m]tls\.googleapis\.com\b", re.I),
    re.compile(r"\b(?:autopush|staging|test)-ces\b", re.I),
    re.compile(r"\b[c]es-console\b", re.I),
    re.compile(r"\b[c]loudshell\.dev\b", re.I),
    re.compile(r"(?<![A-Za-z0-9_./:-])(?:b|cl|yaqs|xid)/[0-9]{5,}\b"),
    re.compile(r"(?<![A-Za-z0-9_./:-])go/[a-z][a-z0-9_-]{2,}\b"),
    re.compile(r"\b(?:sponge2?|fusion2|g3doc)/[A-Za-z0-9_-]+\b", re.I),
    re.compile(r"\b[C]ustomer Engagement Suite\b", re.I),
    re.compile(r"\b[C]onversational Agents \(C[E]S\)\b", re.I),
    re.compile(r"\b[a]ltostrat\b", re.I),
    re.compile(r"/usr/local/[g]oogle/", re.I),
)


def _git_nul_paths(repo_root: Path, *args: str) -> list[str]:
    """Run a read-only git ls-files -z query in repo_root and return unquoted paths."""
    raw = subprocess.check_output(
        ["git", "ls-files", "-z", *args],
        cwd=repo_root,
        text=True,
    )
    return [entry for entry in raw.split("\0") if entry]


def _check_example_config(repo_root: Path) -> list[str]:
    """Ensure gecx-config.example.json keeps required placeholder values."""
    errors: list[str] = []
    example_path = repo_root / "cloudbank" / "gecx-config.example.json"
    cfg = json.loads(example_path.read_text(encoding="utf-8"))
    if cfg.get("gcp_project_id") != "<your-gcp-project-id>":
        errors.append(
            "gecx-config.example.json missing <your-gcp-project-id> placeholder"
        )
    if cfg.get("maps_mcp_service_account") != "<your-maps-mcp-service-account>":
        errors.append(
            "gecx-config.example.json missing <your-maps-mcp-service-account> placeholder"
        )
    return errors


def _check_catalog_mode(repo_root: Path) -> list[str]:
    """Ensure the public rewards catalogue stays in sample_demo mode."""
    merchants_path = repo_root / "cloudbank" / "shared" / "rewards_merchants.json"
    merchants = json.loads(merchants_path.read_text(encoding="utf-8"))
    if merchants.get("catalog_mode") != "sample_demo":
        return ["public rewards_merchants.json must remain catalog_mode='sample_demo'"]
    return []


def _check_python_lockfiles(repo_root: Path) -> list[str]:
    """Verify uv.lock registry and URL entries resolve strictly to public PyPI."""
    errors: list[str] = []
    for rel in _PYTHON_LOCKFILES:
        txt = (repo_root / rel).read_text(encoding="utf-8")
        total = 0
        bad_lines: list[int] = []
        for match in _PY_LOCK_URL_RE.finditer(txt):
            total += 1
            if not match.group(1).startswith(_ALLOWED_PYPI_PREFIXES):
                bad_lines.append(txt.count("\n", 0, match.start()) + 1)
        if total == 0:
            errors.append(f"{rel}: expected non-empty registry/url entries")
        elif bad_lines:
            errors.append(
                f"{rel}: {len(bad_lines)} disallowed package URL(s) on line(s) {bad_lines[:5]}"
            )
    return errors


def _check_npm_lockfiles(repo_root: Path) -> list[str]:
    """Verify package-lock.json resolved URLs point strictly to public npmjs."""
    errors: list[str] = []
    for rel in _NPM_LOCKFILES:
        txt = (repo_root / rel).read_text(encoding="utf-8")
        total = 0
        bad_lines: list[int] = []
        for match in _NPM_RESOLVED_RE.finditer(txt):
            total += 1
            url = match.group(1)
            if not url.startswith("https://registry.npmjs.org/") or "/-/@" in url:
                bad_lines.append(txt.count("\n", 0, match.start()) + 1)
        if total == 0:
            errors.append(f"{rel}: expected non-empty resolved entries")
        elif bad_lines:
            errors.append(
                f"{rel}: {len(bad_lines)} disallowed resolved URL(s) on line(s) {bad_lines[:5]}"
            )
    return errors


def _check_tracked_git_hygiene(repo_root: Path) -> list[str]:
    """Verify required config templates are tracked and private state files are not."""
    errors: list[str] = []
    tracked = set(_git_nul_paths(repo_root))
    if "cloudbank/gecx-config.example.json" not in tracked:
        errors.append("cloudbank/gecx-config.example.json must be tracked in Git")
    forbidden = sorted(
        f
        for f in tracked
        if f in _FORBIDDEN_TRACKED_EXACT or f.endswith(".gcip-state.json")
    )
    if forbidden:
        errors.append(
            f"forbidden local config/state files tracked in Git: {forbidden}"
        )
    return errors


def _scan_internal_patterns(repo_root: Path) -> tuple[int, list[str]]:
    """Scan all tracked and untracked non-ignored files for disallowed internal strings."""
    scannable = _git_nul_paths(repo_root, "--cached", "--others", "--exclude-standard")
    scanned_files = 0
    hits: list[str] = []
    for rel in scannable:
        path = repo_root / rel
        if not path.is_file():
            continue
        scanned_files += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if any(rx.search(line) for rx in _INTERNAL_LEAK_PATTERNS):
                hits.append(f"{rel}:{line_no}: disallowed internal pattern")
    return scanned_files, hits


def run_hygiene(repo_root: Path) -> tuple[int, list[str]]:
    """Execute all repository hygiene checks and return (scanned_file_count, errors)."""
    errors: list[str] = []
    errors.extend(_check_example_config(repo_root))
    errors.extend(_check_catalog_mode(repo_root))
    errors.extend(_check_python_lockfiles(repo_root))
    errors.extend(_check_npm_lockfiles(repo_root))
    errors.extend(_check_tracked_git_hygiene(repo_root))
    scanned_count, leak_hits = _scan_internal_patterns(repo_root)
    errors.extend(leak_hits)
    return scanned_count, errors


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for make hygiene and CI."""
    args = sys.argv[1:] if argv is None else argv
    repo_root = (
        Path(args[0]).resolve()
        if args
        else Path(__file__).resolve().parents[2]
    )
    scanned_count, errors = run_hygiene(repo_root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(
        f"Hygiene OK: lockfiles verified and zero internal patterns detected across {scanned_count} files."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
