# Cloudbank developer workflow targets.
# Requires Python 3.11+, uv, and Node.js 22.13+.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

.PHONY: help install lint test build e2e audit hygiene check

help: ## Show available workflow targets
	@awk 'BEGIN {FS = ":.*## "; printf "\nCloudbank Make Targets:\n\n"} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2} END {printf "\n"}' $(MAKEFILE_LIST)

install: ## Sync locked Python environments (cloudbank, proxy) and npm packages (web, auth_ui)
	cd cloudbank && uv sync --locked
	cd cloudbank/proxy && uv sync --locked
	cd cloudbank/web && npm ci
	cd cloudbank/auth_ui && npm ci

lint: ## Run CXAS lint, Composite v2 audit, sync_shared check, Ruff, Pyright, tsc, and ESLint
	cd cloudbank && uv run --locked cxas lint
	cd cloudbank && uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report
	cd cloudbank && uv run --locked python scripts/sync_shared.py --check
	cd cloudbank && uv run --locked ruff check .
	cd cloudbank && uv run --locked pyright
	cd cloudbank/proxy && uv run --locked ruff check .
	cd cloudbank/proxy && uv run --locked pyright
	cd cloudbank/web && npm run typecheck
	cd cloudbank/web && npm run lint
	cd cloudbank/auth_ui && npm run typecheck
	cd cloudbank/auth_ui && npm run lint

test: ## Run offline pytest suites (agent + proxy) and Vitest suites (web + auth_ui)
	cd cloudbank && uv run --locked pytest -v
	cd cloudbank/proxy && uv run --locked pytest -v
	cd cloudbank/web && npm test
	cd cloudbank/auth_ui && npm test

build: ## Build production React web bundle and offline CI auth_ui bundles
	cd cloudbank/web && npm run build
	cd cloudbank/auth_ui && npm run build:ci

e2e: build ## Run Playwright + axe-core WCAG 2.1 AA end-to-end browser tests (web + auth_ui)
	cd cloudbank/web && npm run test:e2e
	cd cloudbank/auth_ui && npm run test:e2e

audit: ## Run locked pip-audit (cloudbank, proxy) and npm audit --audit-level=high (web, auth_ui)
	@for py_dir in cloudbank cloudbank/proxy; do \
		(cd "$$py_dir" && reqs="$$(mktemp)" && trap 'rm -f "$$reqs"' EXIT && \
		uv export --frozen --no-hashes --no-emit-project > "$$reqs" && \
		uv run --locked pip-audit --no-deps --disable-pip -r "$$reqs"); \
	done
	cd cloudbank/web && npm audit --audit-level=high
	cd cloudbank/auth_ui && npm audit --audit-level=high

define HYGIENE_PY
import json, pathlib, re, subprocess, sys

cfg = json.loads(pathlib.Path("cloudbank/gecx-config.example.json").read_text(encoding="utf-8"))
assert cfg.get("gcp_project_id") == "<your-gcp-project-id>", (
    "gecx-config.example.json missing <your-gcp-project-id> placeholder"
)
assert cfg.get("maps_mcp_service_account") == "<your-maps-mcp-service-account>", (
    "gecx-config.example.json missing <your-maps-mcp-service-account> placeholder"
)

merchants = json.loads(pathlib.Path("cloudbank/shared/rewards_merchants.json").read_text(encoding="utf-8"))
assert merchants.get("catalog_mode") == "sample_demo", (
    "public rewards_merchants.json must remain catalog_mode='sample_demo'"
)

allowed_py = ("https://pypi.org/simple", "https://files.pythonhosted.org/")
for lock in ("cloudbank/uv.lock", "cloudbank/proxy/uv.lock"):
    txt = pathlib.Path(lock).read_text(encoding="utf-8")
    vals = re.findall(r'\b(?:registry|url)\s*=\s*"([^"]+)"', txt)
    assert vals, f"{lock}: expected non-empty registry/url entries"
    bad = [v for v in vals if not v.startswith(allowed_py)]
    assert not bad, f"{lock}: disallowed package URLs: {bad[:5]}"

for npm_lock in ("cloudbank/web/package-lock.json", "cloudbank/auth_ui/package-lock.json"):
    pkg_txt = pathlib.Path(npm_lock).read_text(encoding="utf-8")
    resolved = re.findall(r'"resolved"\s*:\s*"([^"]+)"', pkg_txt)
    assert resolved, f"{npm_lock}: expected non-empty resolved entries"
    bad_npm = [u for u in resolved if not u.startswith("https://registry.npmjs.org/") or "/-/@" in u]
    assert not bad_npm, f"{npm_lock}: disallowed resolved URLs: {bad_npm[:5]}"

tracked = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
forbidden_tracked = [
    f for f in tracked
    if f in ("cloudbank/gecx-config.json", "cloudbank/auth_ui/firebase.json", ".firebaserc", "cloudbank/auth_ui/.firebaserc")
    or f.endswith(".gcip-state.json")
]
assert not forbidden_tracked, f"forbidden local config/state files tracked in Git: {forbidden_tracked}"

scannable = subprocess.check_output(
    ["git", "ls-files", "--cached", "--others", "--exclude-standard"], text=True
).splitlines()

rxs = [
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
]

hits = []
for f in scannable:
    p = pathlib.Path(f)
    if not p.is_file():
        continue
    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        if any(rx.search(line) for rx in rxs):
            hits.append(f"{f}:{idx}: disallowed internal pattern")

if hits:
    print("\n".join(hits), file=sys.stderr)
    sys.exit(1)
print(f"Hygiene OK: lockfiles verified and zero internal patterns detected across {len(scannable)} files.")
endef
export HYGIENE_PY

hygiene: ## Verify git config hygiene, public lockfile origins, and zero internal leaks
	@if git ls-files --error-unmatch cloudbank/gecx-config.json >/dev/null 2>&1; then \
		echo "error: cloudbank/gecx-config.json must not be tracked in Git" >&2; exit 1; \
	fi
	@git ls-files --error-unmatch cloudbank/gecx-config.example.json >/dev/null
	@python3 -c "$$HYGIENE_PY"

check: lint test build hygiene ## Run all local lint, test, build, and hygiene verification gates
