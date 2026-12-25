# Cloudbank BidiRunSession & Static SPA Proxy

Relays WebSocket frames between the browser workbench and CX Agent Studio (GECX) `BidiRunSession` (`wss://ces.googleapis.com/ws/google.cloud.ces.v1.SessionService/BidiRunSession/locations/<location>`), supporting both localhost workstation development (`ADC` on `127.0.0.1:8765`) and single-origin Google Cloud Run Direct IAP hosting (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`).

```bash
cd cloudbank/proxy
uv run --locked python -m proxy
```

By default, `python -m proxy` binds Uvicorn strictly to `127.0.0.1:8765` (override port with `PROXY_PORT`; `PORT` is honored as a fallback only when `PROXY_PORT` is unset and `K_SERVICE` is non-empty) with `proxy_headers=False` and `ws_max_size=1048576` (`1 MiB`). When launching `uvicorn` directly for auto-reload, pass `--host 127.0.0.1 --port 8765 --ws-max-size 1048576`:

```bash
cd cloudbank/proxy
uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576
```

## Module Layout (`src/proxy/`)

- `config.py`: Frozen `ProxySettings.from_env()` snapshot (sensitive credentials redacted from `repr`, startup security validation via `validate_security()`), GCP app configuration, and server-side persona snapshot loading (`shared/personas/*.json`).
- `sessions.py`: `SessionRegistry` tracking `(persona, iap_sub)` bindings plus global and per-user session caps.
- `middleware.py`: `ProxyTrustedHostMiddleware`, `ProxyIapMiddleware`, `authorize_http_request`, and `authorize_ws_request`.
- `static_spa.py`: Static server-owned security headers (`PRODUCTION_CSP`) and strict `GET`/`HEAD` SPA serving for `/` and `/assets/*`.
- `gcip_validators.py`: Pure-stdlib GCIP project/tenant/email/domain/provider validators shared with `cloudbank/scripts/gcip_common.py`.
- `main.py`: FastAPI app factory (`create_app(..., settings=..., iap_verifier=..., token_provider=...)`), startup asset warming, `/health`, `/api/auth/ping`, `POST /api/maps/static-url`, and `/ws/agent`.
- `auth.py`, `protocol.py`, `relay.py`, `iap.py`, `maps_static_url.py`, `polyline_utils.py`, `__main__.py`: `GoogleTokenProvider`, Pydantic WebSocket frame models (`ws_protocol.schema.json`) with shared finite coordinate aliases, `BidiRunSession` relay with bounded per-turn `TurnTextSanitizer` and finite `Struct` number normalization + Draft-7 validation, `ES256` IAP JWT verifier, Static Maps URL builder, bounded-error RDP polyline compaction, and Uvicorn entrypoint.

## Operating Modes & Configuration

For full trust boundaries, JWT verification rules, revocation semantics, and location-privacy invariants, see [SECURITY.md](../../SECURITY.md). For Cloud Run Direct IAP deployment (`iam` and `gcip` modes), see the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](../../docs/guides/cloud_run_iap_deployment_guide.md).

1. **Localhost workstation mode (`127.0.0.1:8765`, developer `ADC`):** Never bind local `ADC` mode to `0.0.0.0` on an untrusted network. Vite (`cloudbank/web/vite.config.ts`) proxies `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `127.0.0.1:8765` over loopback (`VITE_PROXY_TARGET` overrides the server-side target) and injects `x-proxy-token` server-side when `PROXY_AUTH_TOKEN` is set. In Google Cloud Shell or GitHub Codespaces, keep both port `8765` and port `5173` **Private**.
2. **Single-origin Cloud Run Direct IAP mode (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`):** Deployed via [`../Dockerfile`](../Dockerfile) and [`../scripts/deploy_cloud_run.py`](../scripts/deploy_cloud_run.py), serving the compiled SPA, `/api/auth/ping`, `/api/maps/static-url`, and `/ws/agent` from one HTTPS origin with `ES256` `x-goog-iap-jwt-assertion` verification ([IAP signed headers](https://docs.cloud.google.com/iap/docs/signed-headers-howto)) and mutually isolated `iam` vs. `gcip` modes.

| Control | Summary | Environment Variables |
| :--- | :--- | :--- |
| Remote exposure & auth | Loopback-only unless `PROXY_ALLOW_REMOTE=1` is paired with `PROXY_AUTH_TOKEN` or `PROXY_IAP_AUDIENCE` (`PROXY_STATIC_DIR` on non-loopback requires `PROXY_IAP_AUDIENCE`; if both token and IAP are set, both are enforced). | `PROXY_HOST`, `PROXY_PORT`, `PROXY_ALLOW_REMOTE`, `PROXY_AUTH_TOKEN`, `PROXY_IAP_AUDIENCE` |
| Direct IAP mode & authorization | `iam` (default, rejects any GCIP env vars or claims) vs. `gcip` (rejects IAM assertions, enforces verified email, case-sensitive tenant prefix, allowed providers, and deny-first allowlist). `GET`/`HEAD /api/auth/ping` returns `Cache-Control: no-store` and `auth_mode` (`local`, `token`, `iam`, `gcip`) with zero PII. | `PROXY_IAP_AUTH_MODE`, `PROXY_IAP_GCIP_PROJECT_ID`, `PROXY_IAP_GCIP_TENANT_ID`, `PROXY_IAP_ALLOWED_EMAILS`, `PROXY_IAP_ALLOWED_DOMAINS`, `PROXY_IAP_DENIED_EMAILS`, `PROXY_IAP_ALLOWED_PROVIDERS` |
| Host, Origin & static SPA | Exact `Host` (zero `*` wildcards) and exact `Origin` checks (include `http://127.0.0.1:4173` for manual `vite preview`), OpenAPI disabled (`redirect_slashes=False`), static server-owned `PRODUCTION_CSP` (`frame-ancestors 'none'`), and unbuilt dev-index rejection at startup. | `PROXY_ALLOWED_HOSTS`, `PROXY_ALLOWED_ORIGINS`, `PROXY_STATIC_DIR` |
| Sessions, frames & timeouts | Server-owned personas (`../shared/personas/`), `(persona, iap_sub)` resume binding, binary WS rejection (`1003`), `64 KB` PCM16 audio cap, 5-strike malformed-frame disconnect (`1008`), 10 s silence keepalive, speech/text-only idle reset (`900 s`), and `3600 s` max lifetime (`3300 s` in Cloud Run). | `PROXY_MAX_SESSIONS`, `PROXY_MAX_SESSIONS_PER_USER`, `PROXY_START_TIMEOUT_SECONDS`, `PROXY_KEEPALIVE_SECONDS`, `PROXY_MAX_IDLE_SECONDS`, `PROXY_MAX_SESSION_SECONDS` |
| Location & Static Maps URL builder | Quantizes browser `ClientLocation` to 3 decimal places via Python `Decimal` half-up arithmetic; `POST /api/maps/static-url` validates `merchantIds` (1–6) against `../shared/rewards_merchants.json`, compacts up to 6 polylines via `polyline_utils.py` within the `8,192`-char URL cap, supports optional HMAC-SHA1 signing, and returns `{"url": null}` when unconfigured. | `PROXY_MAPS_STATIC_API_KEY`, `PROXY_MAPS_STATIC_SIGNING_SECRET` |
| Outbound filtering & GCP config | `relay.py` filters `SessionOutput.citations` against `../shared/official_help_hosts.json`, validates `ui_view_state` against `../shared/ui_view_state.schema.json`, and strips audio/prosody/diagnosis/snippet tags per turn via `TurnTextSanitizer`. Env vars override `../gecx-config.json`. | `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, `GECX_CONFIG` |

## Tests, Typecheck, Lint, and Dependency Audit

```bash
cd cloudbank/proxy
uv run --locked ruff check .
uv run --locked pyright
uv run --locked pytest -v
uv run --locked pip-audit
```
