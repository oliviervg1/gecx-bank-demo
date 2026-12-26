# Cloudbank IAP External Identities Sign-In UI (`cloudbank/auth_ui`)

`cloudbank/auth_ui` is a small, standalone React and TypeScript sign-in page built with Vite, the modular Firebase SDK (`firebase/app` and `firebase/auth`), and `gcip-iap` v2 (`2.0.1`). It is used only when Cloudbank is hosted on Cloud Run behind [Direct IAP External Identities](https://docs.cloud.google.com/iap/docs/authenticate-users-external-identities) (`--iap-auth-mode gcip`).

For the complete tenant setup, deployment, revocation, and teardown workflow, see the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](../../docs/guides/cloud_run_iap_deployment_guide.md).

## Why This App Lives Outside Cloud Run

When Direct IAP protects Cloudbank in `gcip` mode, Cloud Run rejects every unauthenticated request before the banking app can load. An invited external reviewer therefore needs a **publicly accessible** sign-in page sitting outside that IAP perimeter where they can enter their email and password (or click Google Sign-In) so IAP can issue a verified session cookie and send them back to Cloudbank.

Keeping `cloudbank/auth_ui` on its own secondary Firebase Hosting site (distinct from the project's default Hosting site) and excluding it from the Cloud Run container build context (`cloudbank/.dockerignore` and `cloudbank/.gcloudignore`) cleanly separates public sign-in code from the protected banking application.

## Security Design

- **Single-tenant binding:** `createCloudbankAuthHandler` checks both the `apiKey` and the exact case-sensitive `tenantId` passed by IAP, initializes a named Firebase app, and verifies `auth.tenantId` explicitly before accepting sign-in.
- **Provider-scoped SDK and Content Security Policy:** `initializeAuth` loads `browserPopupRedirectResolver` only when `google.com` is listed in `VITE_AUTH_ALLOWED_PROVIDERS`. In password-only deployments, the popup resolver is omitted altogether and Firebase Hosting serves `script-src 'self'` with `frame-src 'none'`. Enabling Google Sign-In adds only `https://apis.google.com` to `script-src` and the exact auth domain plus `https://accounts.google.com` to `frame-src`.
- **No self-registration:** The page supports Email and Password sign-in, password reset (`sendPasswordResetEmail`), and optional Google Sign-In (`signInWithPopup`), with zero sign-up controls. On the Identity Platform tenant itself, self-signup must stay disabled (`client.permissions.disabledUserSignup: true`).
- **Separate CI and production outputs ([`scripts/auth_ui_cli.mjs`](scripts/auth_ui_cli.mjs)):**
  - `npm run build:ci` writes offline synthetic bundles to `dist-ci/` and `dist-ci-password-only/` without touching `dist/`.
  - `npm run build` requires all six real `VITE_AUTH_*` values, builds into `dist/`, and atomically writes a `0600` `dist/.build-manifest.json` file (excluded from Hosting via `**/.*`, refusing symlinks) containing a SHA-256 digest of all six normalized inputs (including `VITE_AUTH_API_KEY` and the full `VITE_AUTH_APP_URL`).
  - `npm run render:hosting-config` verifies that SHA-256 digest against the six `VITE_AUTH_*` build inputs before atomically writing gitignored `0600` `firebase.json` and `.firebaserc` files, and separately validates the dedicated secondary `FIREBASE_HOSTING_SITE` (4–63 lowercase letters, digits, or hyphens without a trailing hyphen, distinct from `VITE_AUTH_PROJECT_ID`, and matching any Firebase-managed `.web.app` or `.firebaseapp.com` `VITE_AUTH_DOMAIN`; custom domains require separate ownership and SSL verification on that secondary site before cutover). That digest check prevents accidentally deploying Hosting CSP headers that disagree with the compiled JavaScript bundle.
- **Why `package.json` overrides the `firebase` SDK version:** `gcip-iap@2.0.1` declares an older peer dependency range (`firebase@^9.8.3`) whose legacy Firestore and Realtime Database transitive packages trigger high and critical `npm audit` findings. `package.json` intentionally overrides `firebase` to `^13.5.1` so `npm ci` works cleanly without `--legacy-peer-deps`, clears high and critical advisories under `npm audit --audit-level=high`, and supports modular `initializeAuth` without the popup resolver in password-only mode. Compatibility with `gcip-iap@2.0.1` is checked continuously in offline Playwright E2E tests.
- **Locked Firebase CLI (`firebase-tools`):** `firebase-tools` lives in `devDependencies` (never bundled into `dist/` and excluded from the Cloud Run image) so Dependabot tracks updates weekly, CI runs `npm audit --audit-level=high` across its dependency tree, and `deploy_gcip_iap.py` executes `node_modules/.bin/firebase` directly without downloading packages through `npx` into `~/.npm/_npx`. The `overrides` entries for `color-string`, `compression`, `fast-uri`, `form-data`, `glob`, `is-url`, `semver@^7`, `tar`, and `thenify` keep transitive dependencies at patched versions (and collapse legacy `glob@10`/`minimatch@9` subtrees onto `glob@14`/`minimatch@11`) even when a registry mirror serves stale `latest` dist-tags.

## Building and Rendering Hosting Config

Run all commands below from `cloudbank/auth_ui/`, and install locked dependencies once first (`npm ci`) before running either workflow.

**Offline CI build** (writes synthetic `.invalid` bundles to `dist-ci/` and `dist-ci-password-only/`):

```bash
npm run build:ci
```

**Production Firebase Hosting build and config** (fails closed on missing, mismatched, or synthetic values). Export all six `VITE_AUTH_*` variables plus `FIREBASE_HOSTING_SITE` in the same shell so `build` and `render:hosting-config` verify the exact same values:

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

Install Chromium once on a fresh checkout:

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
