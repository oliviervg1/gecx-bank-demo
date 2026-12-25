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

lint: ## Run CXAS lint, sync_shared check, Ruff, Pyright, tsc, and ESLint
	cd cloudbank && uv run --locked cxas lint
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

hygiene: ## Verify git config hygiene, public lockfile origins, and zero internal leaks
	@python3 cloudbank/scripts/check_hygiene.py

check: lint test build hygiene ## Run all local lint, test, build, and hygiene verification gates
