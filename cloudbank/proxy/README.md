# Cloudbank BidiRunSession and Static SPA Proxy

`cloudbank/proxy` is the FastAPI server that bridges the Cloudbank React workbench and CX Agent Studio's live `BidiRunSession` WebSocket (`wss://ces.googleapis.com/ws/google.cloud.ces.v1.SessionService/BidiRunSession/locations/<location>`).

## Why This Proxy Exists

Instead of letting browser code connect straight to Google Cloud, routing traffic through `cloudbank/proxy` solves five practical engineering and security problems at once:

1. **Keeps credentials off the browser:** Locally it uses your Google Cloud Application Default Credentials (`ADC`), and on Cloud Run it uses a dedicated least-privilege service account.
2. **Owns the authoritative customer snapshot:** When a session starts, the proxy loads the persona fixture on the server rather than trusting financial data from browser WebSocket frames.
3. **Cleans streamed text in one place:** `TurnTextSanitizer` strips inline voice tags, prosody tags, and internal diagnosis notes across chunk boundaries before text reaches the React UI.
4. **Enforces Direct IAP and location privacy:** On Cloud Run, it verifies `ES256` IAP JWTs on every non-`/health` HTTP request and during the `/ws/agent` WebSocket upgrade handshake, enforces `iam` vs. `gcip` mode isolation, rounds browser GPS coordinates to ~110 m, and builds optionally signed Google Static Maps URLs without proxying image bytes.
5. **Single-origin hosted delivery:** On Cloud Run (`PROXY_STATIC_DIR`), it serves the compiled React SPA alongside `/api/*` and `/ws/agent` from one HTTPS origin with server-owned security headers.

## Running Locally

Start the proxy from `cloudbank/proxy/` using the package entrypoint, which binds strictly to loopback (`127.0.0.1:8765`) with `proxy_headers=False` and a `1 MiB` WebSocket frame cap (`ws_max_size=1048576`):

```bash
cd cloudbank/proxy
uv run --locked python -m proxy
```

Override the local port with `PROXY_PORT` (`PORT` is honored as a fallback only when `PROXY_PORT` is unset and Cloud Run's `K_SERVICE` is set). If you want automatic reload while editing proxy code, launch Uvicorn directly on loopback with the same port and frame cap:

```bash
cd cloudbank/proxy
uv run --locked uvicorn proxy.main:app --reload --host 127.0.0.1 --port 8765 --ws-max-size 1048576
```

## Operating Modes

For full trust boundaries, JWT verification details, revocation semantics, and location-privacy rules, see [SECURITY.md](../../SECURITY.md). For Cloud Run deployment walkthroughs, see the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](../../docs/guides/cloud_run_iap_deployment_guide.md).

- **Localhost workstation mode (`127.0.0.1:8765`, developer ADC):** Never bind local ADC mode to `0.0.0.0` on an untrusted network. Vite (`cloudbank/web/vite.config.ts`) proxies `/ws/agent`, `/api/auth/ping`, and `/api/maps` to `127.0.0.1:8765` over loopback (override Vite's server-side target via `VITE_PROXY_TARGET`) and injects `x-proxy-token` server-side when `PROXY_AUTH_TOKEN` is set. In Google Cloud Shell or GitHub Codespaces, keep both port `8765` and port `5173` **Private**.
- **Single-origin Cloud Run Direct IAP mode (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`):** Deployed via [`../Dockerfile`](../Dockerfile) and [`../scripts/deploy_cloud_run.py`](../scripts/deploy_cloud_run.py), serving the built SPA, `/api/auth/ping`, `/api/maps/static-url`, and `/ws/agent` from one HTTPS origin with cryptographic `ES256` verification of `x-goog-iap-jwt-assertion` ([IAP signed headers](https://docs.cloud.google.com/iap/docs/signed-headers-howto)) and mutually isolated `iam` vs. `gcip` modes.

## Module Layout (`src/proxy/`)

| Module | Responsibility |
| :--- | :--- |
| [main.py](src/proxy/main.py) | FastAPI app factory (`create_app`), startup asset warming, `/health`, `/api/auth/ping`, `POST /api/maps/static-url`, and `/ws/agent`. |
| [config.py](src/proxy/config.py) | Startup-frozen `ProxySettings.from_env()` (redacting sensitive fields from `repr`), `validate_security()`, GCP app config resolution, and server-side persona loading (`../shared/personas/*.json`). |
| [middleware.py](src/proxy/middleware.py) | `ProxyTrustedHostMiddleware`, `ProxyIapMiddleware`, `authorize_http_request`, and `authorize_ws_request`. |
| [iap.py](src/proxy/iap.py) & [gcip_validators.py](src/proxy/gcip_validators.py) | `ES256` IAP JWT verification and pure-stdlib GCIP project/tenant/email/domain/provider validators shared with `cloudbank/scripts/gcip_common.py`. |
| [sessions.py](src/proxy/sessions.py) | `SessionRegistry` tracking `(persona, iap_sub)` resume bindings plus global and per-user session caps. |
| [relay.py](src/proxy/relay.py) & [protocol.py](src/proxy/protocol.py) | `BidiRunSession` relay with per-turn `TurnTextSanitizer`, finite `Struct` number normalization + Draft-7 validation, and Pydantic WebSocket frame models (`ws_protocol.schema.json`). |
| [maps_static_url.py](src/proxy/maps_static_url.py) & [polyline_utils.py](src/proxy/polyline_utils.py) | Stateless Google Static Maps URL builder (optional HMAC-SHA1 signing) and bounded-error Ramer-Douglas-Peucker polyline compaction. |
| [static_spa.py](src/proxy/static_spa.py), [auth.py](src/proxy/auth.py), [__main__.py](src/proxy/__main__.py) | Server-owned `PRODUCTION_CSP` and strict `GET`/`HEAD` SPA serving for `/` and `/assets/*`, `GoogleTokenProvider`, and Uvicorn CLI entrypoint. |

## Environment Variables Reference

| Control Area | What It Controls | Environment Variables |
| :--- | :--- | :--- |
| **Remote exposure and auth** | Loopback-only unless `PROXY_ALLOW_REMOTE=1` is paired with `PROXY_AUTH_TOKEN` or `PROXY_IAP_AUDIENCE` (`PROXY_STATIC_DIR` on non-loopback requires `PROXY_IAP_AUDIENCE`; if both token and IAP are set, both are enforced). | `PROXY_HOST`, `PROXY_PORT`, `PROXY_ALLOW_REMOTE`, `PROXY_AUTH_TOKEN`, `PROXY_IAP_AUDIENCE` |
| **Direct IAP mode and policy** | `iam` (default, rejects GCIP env vars and claims) vs. `gcip` (rejects IAM assertions, enforces verified email, case-sensitive tenant prefix, allowed providers, and deny-first allowlist). `GET /api/auth/ping` returns `Cache-Control: no-store` and `auth_mode` (`local`, `token`, `iam`, `gcip`) with zero PII (`HEAD` returns status and headers only). | `PROXY_IAP_AUTH_MODE`, `PROXY_IAP_GCIP_PROJECT_ID`, `PROXY_IAP_GCIP_TENANT_ID`, `PROXY_IAP_ALLOWED_EMAILS`, `PROXY_IAP_ALLOWED_DOMAINS`, `PROXY_IAP_DENIED_EMAILS`, `PROXY_IAP_ALLOWED_PROVIDERS` |
| **Host, Origin, and Static SPA** | Exact `Host` (zero `*` wildcards) and exact `Origin` checks (include `http://127.0.0.1:4173` for manual `vite preview`), OpenAPI disabled (`redirect_slashes=False`), static server-owned `PRODUCTION_CSP`, and unbuilt dev-index rejection at startup. | `PROXY_ALLOWED_HOSTS`, `PROXY_ALLOWED_ORIGINS`, `PROXY_STATIC_DIR` |
| **Sessions, frames, and timeouts** | Server-owned personas, `(persona, iap_sub)` resume binding, binary WS rejection (`1003`), `64 KB` PCM16 audio cap, 5-strike malformed-frame disconnect (`1008`), 10 s keepalive, speech/text/output-only idle reset (`900 s`), and max session lifetime (`3600 s` default, `3300 s` on Cloud Run). | `PROXY_MAX_SESSIONS`, `PROXY_MAX_SESSIONS_PER_USER`, `PROXY_START_TIMEOUT_SECONDS`, `PROXY_KEEPALIVE_SECONDS`, `PROXY_MAX_IDLE_SECONDS`, `PROXY_MAX_SESSION_SECONDS` |
| **Location and Static Maps** | Rounds browser `ClientLocation` to 3 decimal places (~110 m); `POST /api/maps/static-url` validates `merchantIds` (1–6) against `../shared/rewards_merchants.json`, compacts up to 6 polylines within `8,192` chars, supports optional HMAC-SHA1 signing, and returns `{"url": null}` when unconfigured. | `PROXY_MAPS_STATIC_API_KEY`, `PROXY_MAPS_STATIC_SIGNING_SECRET` |
| **Outbound filtering and GCP target** | `relay.py` filters `SessionOutput.citations` against `../shared/official_help_hosts.json`, validates `ui_view_state` against `../shared/ui_view_state.schema.json`, and strips audio/prosody/diagnosis/snippet tags per turn. Env vars override `../gecx-config.json`. | `CLOUDBANK_GCP_PROJECT_ID`, `CLOUDBANK_LOCATION`, `CLOUDBANK_APP_ID`, `GECX_CONFIG` |

## Tests, Typecheck, Lint, and Dependency Audit

```bash
cd cloudbank/proxy
uv run --locked ruff check .
uv run --locked pyright
uv run --locked pytest -v
uv run --locked pip-audit
```
