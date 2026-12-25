# Cloudbank IAP External Identities Sign-In UI (`cloudbank/auth_ui`)

Standalone static authentication page built with React, TypeScript, Vite, the modular `firebase` SDK (`firebase/app` + `firebase/auth`), and `gcip-iap` v2 (`2.0.1`) for hosting on an isolated, publicly accessible Firebase Hosting site used by [Cloud Run Direct IAP External Identities](https://docs.cloud.google.com/iap/docs/authenticate-users-external-identities). See the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](../../docs/guides/cloud_run_iap_deployment_guide.md) for the full tenant setup, cutover, and teardown workflow.

This sign-in page is intentionally **publicly accessible** on its own secondary Firebase Hosting site (unauthenticated browsers are redirected here by IAP to sign in before IAP sets the session cookie on the protected Cloud Run origin). It is excluded from the Cloud Run container build context (`cloudbank/.dockerignore` and `cloudbank/.gcloudignore`) so the authentication page remains decoupled from the banking SPA.

## Security Model

- Single-tenant binding: `createCloudbankAuthHandler` verifies both the `apiKey` and exact case-sensitive `tenantId` passed by IAP, initializes a named Firebase app, and explicitly assigns and verifies `auth.tenantId`.
- Provider-scoped SDK & CSP: `initializeAuth` only registers `browserPopupRedirectResolver` when `google.com` is in `VITE_AUTH_ALLOWED_PROVIDERS`. Password-only deployments omit the popup resolver completely and render `script-src 'self'` with `frame-src 'none'`; Google Sign-In deployments add only `https://apis.google.com` to `script-src` and the exact auth domain plus `https://accounts.google.com` to `frame-src`.
- No self-registration: the UI offers Email/Password sign-in, password reset (`sendPasswordResetEmail`), and optional Google Sign-In (`signInWithPopup`), with no sign-up controls. End-user self-signup must also be disabled on the Identity Platform tenant (`client.permissions.disabledUserSignup: true`).
- Separate CI and Hosting outputs: `scripts/auth_ui_cli.mjs` drives `npm run build`, `npm run build:ci`, and `npm run render:hosting-config`. `npm run build:ci` writes synthetic bundles to `dist-ci/` and `dist-ci-password-only/` and never overwrites `dist/`. `npm run build` requires all six non-synthetic `VITE_AUTH_*` variables and atomically writes `0600` `dist/.build-manifest.json` (excluded from Hosting via `**/.*`, refusing symlinks) with a SHA-256 digest covering all six normalized fields (including `VITE_AUTH_API_KEY` and the full `VITE_AUTH_APP_URL`), which `npm run render:hosting-config` verifies before atomically writing `0600` gitignored `firebase.json` and `.firebaserc` for a dedicated secondary site (`FIREBASE_HOSTING_SITE` must be 4-63 lowercase alphanumerics/hyphens without a trailing hyphen and differ from `VITE_AUTH_PROJECT_ID`, and any `.web.app`/`.firebaseapp.com` `VITE_AUTH_DOMAIN` must match `FIREBASE_HOSTING_SITE`; custom domains require separate domain-ownership and SSL verification on that secondary site before cutover).
- Firebase SDK peer override: `gcip-iap@2.0.1` declares an upstream peer range of `firebase@^9.8.3`, whose legacy Firestore/RTDB transitive packages trigger high/critical `npm audit` advisories. `package.json` intentionally selects `firebase@^13.5.1` via an npm `overrides` block so `npm ci` installs cleanly without `--legacy-peer-deps` and passes `npm audit --audit-level=high` with zero vulnerabilities, while using the modular `firebase/auth` `initializeAuth` API to omit `popupRedirectResolver` in password-only mode. Compatibility with `gcip-iap@2.0.1` is verified continuously in offline Playwright E2E tests.

## Build and Hosting Config

- **Offline CI build (synthetic `.invalid` placeholders in `dist-ci/`):**
  ```bash
  npm ci
  npm run build:ci
  ```
- **Configured Firebase Hosting deploy build + Hosting config (fails closed on missing, mismatched, or synthetic values):**
  Export all six `VITE_AUTH_*` variables plus `FIREBASE_HOSTING_SITE` in your shell so both `build` and `render:hosting-config` validate the exact same configuration:
  ```bash
  export VITE_AUTH_API_KEY="<firebase-public-web-api-key>"
  export VITE_AUTH_DOMAIN="<isolated-site>.web.app"
  export VITE_AUTH_PROJECT_ID="<gcp-project-id>"
  export VITE_AUTH_TENANT_ID="<identity-platform-tenant-id>"
  export VITE_AUTH_APP_URL="https://<cloud-run-host>/"
  export VITE_AUTH_ALLOWED_PROVIDERS="password,google.com"
  export FIREBASE_HOSTING_SITE="<isolated-site>"

  npm run build
  npm run render:hosting-config
  ```

## Local Verification

Install the Playwright Chromium browser once on a fresh checkout:

```bash
npx playwright install chromium
```

Then run the full verification suite:

```bash
npm run typecheck
npm run lint
npm test
npm run build:ci
npm run test:e2e
npm audit --audit-level=high
```
