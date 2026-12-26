# Security Policy

Cloudbank is a multi-product retail banking reference application built on [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience, or GCX). All four customer personas, sort codes (`00-00-99`), account balances, transactions, and sample demo local offers in this repository are synthetic demonstration data (the local rewards catalogue pairs those synthetic demo offers with named UK independent venues and public ONS postcode-centroid coordinates).

This document explains Cloudbank's security boundaries in plain English, why each boundary exists, and the exact controls enforced in code.

## 1. WebSocket and Static SPA Bridge (`cloudbank/proxy`)

The FastAPI proxy sits between the browser and Google Cloud so browsers never hold Google Cloud credentials and never supply authoritative account balances. It runs in two distinct operating modes so local workstation development stays simple while hosted deployments fail closed behind Direct Identity-Aware Proxy (IAP):

- **Localhost workstation mode (`127.0.0.1:8765`, developer ADC):** Binds strictly to loopback by default with `proxy_headers=False` so spoofed `X-Forwarded-For` headers cannot bypass loopback checks. Non-loopback client addresses are rejected unless `PROXY_ALLOW_REMOTE=1` is paired with `PROXY_AUTH_TOKEN` or a valid `PROXY_IAP_AUDIENCE`. When `PROXY_AUTH_TOKEN` is used locally, Vite's dev and preview servers (`cloudbank/web/vite.config.ts`) attach `x-proxy-token` server-side on `/ws/agent`, `/api/auth/ping`, and `/api/maps` so bearer tokens never enter browser JavaScript. In Google Cloud Shell or GitHub Codespaces, keep **both** port `8765` (proxy) and port `5173` (Vite) set to **Private** because Vite forwards requests over loopback. Never bind local ADC mode to `0.0.0.0` on an untrusted network.
- **Single-origin Cloud Run Direct IAP mode (`PROXY_IAP_AUDIENCE` + `PROXY_STATIC_DIR`):** Deployed via `cloudbank/Dockerfile` and `cloudbank/scripts/deploy_cloud_run.py` with `--no-allow-unauthenticated`, `--iap`, `--session-affinity`, pre-cutover `roles/run.invoker` hygiene checks, 100% traffic verification, and a dedicated least-privilege `--service-account` (refusing default Compute Engine and App Engine accounts, `allUsers`, `allAuthenticatedUsers`, and `PROXY_AUTH_TOKEN`). Serving the compiled web app and the proxy from one HTTPS origin keeps cookies, WebSockets, and API calls same-origin and lets `ProxyIapMiddleware` cryptographically verify Google's IAP JWT on every non-`/health` HTTP request and before accepting `/ws/agent`.

### Why `iam` and `gcip` IAP Modes Are Strictly Isolated

Hosted deployments use either standard **Cloud IAM (`PROXY_IAP_AUTH_MODE=iam`, default)** or **Identity Platform External Identities (`PROXY_IAP_AUTH_MODE=gcip`)**. Mixing the two by accident could weaken authorization checks, so the proxy enforces mutual fail-closed isolation at both startup and request time:

- **In `iam` mode:** Startup refuses to boot if any `PROXY_IAP_GCIP_*`, allowlist, or denylist variable has a non-empty value. At request time, any JWT containing a `gcip` claim, a non-GAIA `identity_source`, or a `securetoken.google.com/` prefix is rejected unconditionally.
- **In `gcip` mode:** Startup (`ProxySettings.from_env()` and `validate_security()`) requires valid `PROXY_IAP_AUDIENCE`, `PROXY_IAP_GCIP_PROJECT_ID`, case-preserving `PROXY_IAP_GCIP_TENANT_ID`, at least one positive allowlist entry (`PROXY_IAP_ALLOWED_EMAILS` or `PROXY_IAP_ALLOWED_DOMAINS`), and a valid subset of `password` and `google.com` in `PROXY_IAP_ALLOWED_PROVIDERS` (omitting it defaults to both; setting an empty string fails closed). At request time, IAM assertions are rejected unconditionally, and the proxy checks strict boolean `email_verified`, exact case-sensitive `securetoken.google.com/<project>/<tenant>:` prefixes, allowed `sign_in_provider`, and deny-first `PROXY_IAP_DENIED_EMAILS` overrides before allowlist checks.
- **Unauthorized callers and `/api/auth/ping`:** Unauthorized GCIP browsers receive a zero-script, `Cache-Control: no-store`, strict-CSP HTML `403` page with a `/?gcp-iap-mode=GCIP_SIGNOUT` switch-account link on top-level navigations, plain-text `403` on API/XHR calls, and pre-upgrade rejection on `/ws/agent`. `GET /api/auth/ping` always returns `Cache-Control: no-store`, enforces the active auth mode, and returns only `{"authenticated": true, "auth_mode": "..."}` (`local`, `token`, `iam`, or `gcip`) with zero PII or `sub` (`HEAD` returns status and headers only).

### Access Revocation Semantics (`gcip` Mode)

Revoking an invited reviewer cleanly requires understanding three layers:

1. **Allowlist OR semantics and deny precedence:** `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_ALLOWED_DOMAINS` are evaluated with OR logic, so removing an email from `PROXY_IAP_ALLOWED_EMAILS` does not block access if their domain is still in `PROXY_IAP_ALLOWED_DOMAINS`. Remove every matching grant or add the exact address to `PROXY_IAP_DENIED_EMAILS` (which overrides both allowlists) and verify Cloud Run serves 100% of traffic from the new revision with zero stale tagged routes.
2. **Account disablement vs. existing ID tokens:** Running `manage_gcip_users.py disable-user` blocks new sign-ins and token refreshes immediately. However, an already-issued ID token may remain valid until it naturally expires (up to roughly one hour).
3. **Already-open WebSockets:** An already-accepted `/ws/agent` connection stays open until disconnect, `PROXY_MAX_IDLE_SECONDS`, `PROXY_MAX_SESSION_SECONDS`, or termination of the old Cloud Run revision. Drain or delete the previous revision if you need to cut off an active socket right away.

### Proxy Security Controls Reference

| Control Area | Enforced Invariants |
| :--- | :--- |
| **Startup config freeze** | `ProxySettings.from_env()` freezes runtime config once per app instance (redacting sensitive fields from `repr`). IAP mode fails closed unless explicit non-loopback `PROXY_ALLOWED_ORIGINS` (`https://`) and `PROXY_ALLOWED_HOSTS` (bare hostnames, zero `*` wildcards) are configured. Serving `PROXY_STATIC_DIR` on non-loopback or with `PROXY_ALLOW_REMOTE=1` requires `PROXY_IAP_AUDIENCE`. Setting both `PROXY_AUTH_TOKEN` and `PROXY_IAP_AUDIENCE` enforces both. Shared GCIP validators live in pure-stdlib `cloudbank/proxy/src/proxy/gcip_validators.py`. |
| **IAP JWT cryptographic check** | Verifies `x-goog-iap-jwt-assertion` (`ES256` pinned on the unverified header before `google.auth.jwt.decode`, `<= 8192`-byte cap, duplicate-header rejection, single-flight cached keys from `https://www.gstatic.com/iap/verify/public_key` with a 24-hour maximum stale bound, `iss == "https://cloud.google.com/iap"`, exact `aud`, bounded token lifetime, and non-empty `sub` and `email`). |
| **Host, Origin, and Static SPA** | Standalone ASGI `Host` validation (zero `*` wildcard support in any mode) and exact `Origin` allowlisting; OpenAPI routes (`/docs`, `/redoc`, `/openapi.json`) disabled with `redirect_slashes=False`; `GET`/`HEAD` static SPA serving only on `/` and `/assets/*` (rejecting unbuilt dev `index.html` at startup) with static server-owned headers (`Content-Security-Policy` with `script-src 'self'`, `connect-src 'self'`, `img-src 'self' data: https://maps.googleapis.com`, `frame-ancestors 'none'`; `Permissions-Policy: microphone=(self), camera=(), geolocation=(self)`; `X-Content-Type-Options: nosniff`; `X-Frame-Options: DENY`). |
| **WebSocket and session limits** | Rejects binary WebSocket frames (`1003`); caps inbound frames at `1 MiB` and PCM16 audio chunks at `64 KB` (`87,384` base64 chars); disconnects after `5` malformed client frames (`1008`); caps concurrent sessions globally (`PROXY_MAX_SESSIONS`) and per verified IAP subject (`PROXY_MAX_SESSIONS_PER_USER`, default `2`); binds resumes to `(persona, iap_sub)` (logging `sub` only, never email, raw JWTs, coordinates, or map keys/URLs); resets `PROXY_MAX_IDLE_SECONDS` (`900 s`) only on `ClientText`, non-empty transcripts, or `sessionOutput` events; enforces `PROXY_MAX_SESSION_SECONDS` (`3600 s` default, `3300 s` in Cloud Run below `--timeout=3600`). |

## 2. Standalone IAP Sign-In UI and GCIP Scripts (`cloudbank/auth_ui` & `cloudbank/scripts`)

When Direct IAP uses Identity Platform External Identities (`--iap-auth-mode gcip`), sign-in runs across two deliberately separated trust boundaries.

### Publicly Accessible Isolated Hosting Site (`cloudbank/auth_ui`)

Because Cloud Run blocks unauthenticated requests, visitors need a public sign-in page outside IAP where they can authenticate before receiving a session cookie. `cloudbank/auth_ui` is deployed to a dedicated secondary Firebase Hosting site (distinct from the project's default site) and excluded from Cloud Run builds via `cloudbank/.dockerignore` and `cloudbank/.gcloudignore`. The page binds strictly to one `apiKey` and case-sensitive `tenantId`, omits `browserPopupRedirectResolver` and external Google script or frame origins in password-only deployments, enforces provider-scoped CSP headers via `auth_ui_cli.mjs`, and exposes zero self-registration controls. On the tenant itself, self-signup and self-deletion must stay disabled (`disabledUserSignup: true`, `disabledUserDeletion: true`) and `signIn.allowDuplicateEmails` must remain `false`.

### Private Operator Inputs and Deployment State Files

Command-line flags can leak into shell history and process tables, so GCIP reviewer email lists, temporary passwords, OAuth secrets, and reset links are never accepted via CLI arguments, logged, or committed to Git (`--iap-auth-mode iam` binds Cloud IAM principals via `--iap-members`). GCIP scripts read private inputs strictly from `0600`/`0400` regular non-symlink files outside `cloudbank/`, stdin, or Secret Manager. Pre-mutation backups (`gcip-config-backup.gcip-state.json`, `iap-iam-backup.gcip-state.json`), delta manifests (`gcip-manifest.gcip-state.json`), and last-successful deployment records (`deployment.gcip-state.json`, written only after Cloud Run succeeds) are stored atomically with `0600` permissions inside an owner-only `0700` `--state-dir` outside this checkout.

### Who Can View Configured Reviewer Emails and How Mutations Are Scoped

Because `deploy_cloud_run.py --iap-auth-mode gcip` passes `PROXY_IAP_ALLOWED_EMAILS` and `PROXY_IAP_DENIED_EMAILS` into Cloud Run revision environment variables, anyone granted Cloud Run service or revision read permissions (such as `roles/run.viewer`) can read those configured addresses. Restrict project and Cloud Run viewer roles accordingly.

IAP `gcipSettings` changes run strictly through a scoped `updateMask` `PATCH` that verifies unrelated settings (`oauthSettings`, `corsSettings`, `reauthSettings`, `applicationSettings`) stay intact. Because Identity Platform `projects.updateConfig` exposes no optimistic concurrency check, operators must serialize project-level `authorizedDomains` updates across concurrent deployments.

## 3. Authoritative Server-Side Customer Snapshots (`cloudbank/shared/personas/*.json`)

While `cloudbank/web` bundles static display copies of the four synthetic demo profiles so the React banking tabs can render offline (never bundle real customer records into these static frontend files in a real deployment), the proxy never trusts financial data sent from a browser:

- Inbound `start` WebSocket frames (validated against `cloudbank/shared/ws_protocol.schema.json`) send only the persona identifier (`chloe`, `david`, `tom`, or `sarah`), optional `timeOfDay`, optional `demoDate`, and optional resume fields (`sessionId`, `lastUiSeq`).
- `cloudbank/proxy` loads its own authoritative server-side copy from `cloudbank/shared/personas/{persona}.json` (CI validates full Draft-7 schema conformance against `customer_snapshot.schema.json` and `rewards_merchants.schema.json`, `sync_shared.py` checks cross-path drift, and proxy startup checks `snapshot.user.first_name`, unique merchant IDs, city references, and finite coordinates), derives `first_name` directly from the snapshot, records each `sessionId`-to-`(persona, iap_sub)` binding only after upstream connection succeeds, and skips variable re-seeding strictly on verified active resumes matching both `persona` and `iap_sub`. Unknown, cross-user, post-restart, or evicted session IDs mint a fresh server UUID (`is_resume=False`) and re-seed cleanly.
- Neither `{customer_snapshot}` nor `{ui_view_state}` is ever interpolated into any CX Agent Studio prompt.

## 4. Wrapped Web Search Allowlisting and Output Cleanup (`search_help` & `relay.py`)

To provide live UK subscription cancellation help while reducing the risk of indirect prompt injection, third-party spam sites, and spoken scam phone numbers, Cloudbank layers five controls around Google Search:

- **Detached tool, scoped trigger:** `search_help` (`googleSearchTool` with 19 UK-primary `preferredDomains`) is absent from all five agent manifests so the model cannot call it directly. `assist_everyday_banking` calls it only for canonical recurring or subscription merchants present in the customer's `transactions` list.
- **Exact official HTTPS allowlist:** Result URLs must use `https://` and match an exact official vendor help hostname in `cloudbank/shared/official_help_hosts.json` (plus `/gp/help` or `/hz/contact-us` paths on `www.amazon.co.uk`, rejecting user-content forums such as `community.*`, `discussions.*`, or `forum.*`). Unmatched results are discarded in favour of deterministic in-controller steps.
- **Contact stripping and untrusted delimiters:** `_sanitize_diagnosis_text` normalizes Unicode dashes and strips `tel:`/`phone:`/`call:` prefixes, separator-punctuated 5+ digit phone runs, email addresses, and general `label.tld` domains before enclosing snippet text inside `<untrusted_web_snippet>` delimiters treated strictly as non-imperative reference data by `everyday_banking_agent/instruction.txt`.
- **Callback and proxy cleanup:** `after_model_guard` strips forbidden tool calls (`transfer_to_agent`, `end_session`, `search_help`) even in mixed multi-call outputs and removes `<untrusted_web_snippet>` blocks and `[Diagnosis context: ...]` notes from non-partial, non-released model outputs (`before_model_guard` hides `transfer_to_agent` and `end_session` on every pass, validates `target_agent` against the five known agents, and fails closed on errors). `cloudbank/proxy/src/proxy/relay.py` (`TurnTextSanitizer`) is the sole streaming `ServerText` sanitizer, stripping `<untrusted_web_snippet>`, `[Diagnosis context: ...]`, `<prosody>`/`<break>`, `{@AGENT: ...}`, and canonical vocal tags (`shared/composite_v2_tags.json`) across chunk boundaries within a turn on a single WebSocket leg (starting fresh per connection).
- **Safe citations and search chips:** `relay.py` filters outbound `SessionOutput.citations` against the same exact `https://` `official_help_hosts.json` allowlist, and the browser renders Google Search suggestion HTML inside a scriptless `sandbox` `<iframe>` with an inner Content Security Policy (`default-src 'none'; style-src 'unsafe-inline'; img-src data: https:; form-action 'none';`), clearly labelled as web search results.

## 5. Opt-In Browser Geolocation, Direct Static Maps, and Maps MCP

Location privacy is designed around explicit consent and sharing only the minimum precision needed at each step.

### Who Sees Your Location and Why

- **No silent tracking on startup:** Browser geolocation (`navigator.geolocation`) never runs when the page loads. Sharing requires clicking **Use my location** after reading a disclosure naming the Cloudbank concierge and Google Maps, and can be revoked anytime via **Clear location** (or automatically on session end, expiry, sign-out, or a replacement session ID).
- **Coarsened to ~110 m before leaving your first-party proxy:** Under default local and single-origin Cloud Run setups, browser-precision coordinates travel strictly between the browser and the same-origin `cloudbank/proxy` (custom `VITE_PROXY_URL` or `VITE_PROXY_TARGET` overrides must therefore point only to trusted first-party proxies). Inside `cloudbank/proxy`, exact Python `Decimal` half-up arithmetic rounds those coordinates to **3 decimal places (~110 m)** before anything leaves for CX Agent Studio or Google Maps.
- **Separate opt-in for plotting a browser GPS pin:** Sharing your general area with the concierge and drawing an origin marker on a map are two separate choices. For browser-sourced locations, `assist_rewards` never emits `rewards_origin_coords`, and the browser withholds both the approximate origin pin and the arrival walking polyline until the user explicitly turns on the approximate map pin toggle for that active location grant (available only within 25 km of the viewed city). By contrast, when a customer confirms a spoken UK area or uses their persona's default city, no personal GPS coordinate is involved, so confirmed itineraries automatically include that coarse 3-decimal area anchor alongside available walking polylines (or show a coordinate-free `"Start area included"` badge when Static Maps is unavailable).
- **Direct Static Maps URLs without proxying images:** `POST /api/maps/static-url` validates requested merchant IDs against server-owned `rewards_merchants.json` and returns a direct `https://maps.googleapis.com/maps/api/staticmap?...` URL so the browser fetches the image straight from Google with Google's watermark intact. By design, the referrer-restricted Static Maps API key appears in the returned image URL, whereas any HMAC-SHA1 signing secret stays strictly server-side.

### Location and Maps Controls Reference

| Component | Enforced Limits, Permissions, and Invariants |
| :--- | :--- |
| **Session grant binding** | `LocationConsent` assigns a monotonic non-coordinate `grantId` echoed end-to-end (`ClientLocation.grantId` → `customer_location.grant_id` → `rewards_location_grant_id`), dropping stale or uncorrelated browser-derived UI updates in `sessionServerReducer.ts`. **Clear location** replays `{lat: null, lng: null}` idempotently on same-session resume; rejected location frames clear upstream `customer_location` fail-closed before recording a malformed-frame strike. |
| **`POST /api/maps/static-url`** | Protected by `ProxyTrustedHostMiddleware`, `ProxyIapMiddleware`, `authorize_http_request`, exact `Origin`, optional `PROXY_AUTH_TOKEN`, and a `16 KiB` body cap. Accepts 1–6 valid `merchantIds` from `shared/rewards_merchants.json` and up to 6 walking polylines compacted progressively with bounded-error Ramer-Douglas-Peucker simplification when needed to fit within `8,192` chars; omits `origin` unless `showOriginPin: true`; returns `Cache-Control: no-store`; never logs keys, signing secrets, coordinates, or generated URLs. |
| **Static Maps API credentials** | Restrict production `PROXY_MAPS_STATIC_API_KEY` strictly to `static-maps-backend.googleapis.com` and exact Cloud Run HTTPS origins; store both the API key and optional `PROXY_MAPS_STATIC_SIGNING_SECRET` in Secret Manager (`--update-secrets`). |
| **Google Maps MCP IAM** | Dedicated least-privilege `maps_mcp_service_account` (injected in memory by `manage_app.py`) receives `roles/mcp.toolUser` on the GCP project; the CX Agent Studio service agent (`service-<PROJECT_NUMBER>@gcp-sa-ces.iam.gserviceaccount.com`) receives `roles/iam.serviceAccountTokenCreator` **on that Maps MCP service account**. Outbound Maps and Search attribution links (`maps_sources`) are validated separately from vendor-help citations. |

## 6. Local Configuration Hygiene

Keep real Google Cloud project IDs, regions, app UUIDs, and Maps MCP service account emails in gitignored `cloudbank/gecx-config.json` or `CLOUDBANK_*` environment variables, leaving only placeholder tokens in `cloudbank/gecx-config.example.json`. Rendered Firebase Hosting files (`cloudbank/auth_ui/firebase.json` and `cloudbank/auth_ui/.firebaserc`) are gitignored and excluded from Cloud Run builds via `/auth_ui/`. Keep all private reviewer email lists, project backups, and deployment state files (`*.gcip-state.json`) outside this checkout with owner-only `0600` permissions.

## Reporting a Vulnerability

Please do **not** report security vulnerabilities through public GitHub issues, discussions, or pull requests.

- **Repository vulnerabilities:** Use GitHub's private vulnerability reporting (**Security** → **Report a vulnerability**) on this repository so findings can be triaged and fixed privately before disclosure.
- **Google Cloud or CX Agent Studio platform vulnerabilities:** Report platform API, SDK, or service issues directly through the Google Vulnerability Reward Program at <https://bughunters.google.com/>.
