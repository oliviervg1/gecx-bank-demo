import { chmodSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  buildContentSecurityPolicy,
  buildDeployManifest,
  CI_SYNTHETIC_ENV,
  DEPLOY_MANIFEST_NAME,
  renderHostingConfig,
  validateBuildEnv,
  verifyDeployDistManifest,
  writePrivateFile,
} from '../../scripts/auth_ui_cli.mjs'

const VALID_DEPLOY_ENV = {
  VITE_AUTH_API_KEY: 'AIzaSyExampleKey0123456789abcdefghij',
  VITE_AUTH_DOMAIN: 'cloudbank-auth-preview.web.app',
  VITE_AUTH_PROJECT_ID: 'demo-bank-prod',
  VITE_AUTH_TENANT_ID: 'cloudbank-ExtDemo-AbC12',
  VITE_AUTH_APP_URL: 'https://cloudbank-123456789012.europe-west1.run.app/',
  VITE_AUTH_ALLOWED_PROVIDERS: 'password,google.com',
}

describe('auth_ui deploy guards and Hosting config renderer', () => {
  it('accepts valid deploy config and synthetic CI values only in their matching mode', () => {
    const validated = validateBuildEnv(VALID_DEPLOY_ENV, { mode: 'deploy' })
    expect(validated.appOrigin).toBe('https://cloudbank-123456789012.europe-west1.run.app')
    expect(validated.allowedProviders).toEqual(['password', 'google.com'])

    expect(() => validateBuildEnv(CI_SYNTHETIC_ENV, { mode: 'ci' })).not.toThrow()
    expect(() => validateBuildEnv(CI_SYNTHETIC_ENV, { mode: 'deploy' })).toThrow(/synthetic CI/)
  })

  it.each([
    ['missing VITE_AUTH_API_KEY', { VITE_AUTH_API_KEY: undefined }, /VITE_AUTH_API_KEY/],
    ['short 1-char API key', { VITE_AUTH_API_KEY: 'a' }, /VITE_AUTH_API_KEY/],
    ['ci- prefixed API key', { VITE_AUTH_API_KEY: 'ci-01234567890123456789' }, /synthetic CI/],
    ['-ci suffixed API key', { VITE_AUTH_API_KEY: '01234567890123456789-ci' }, /synthetic CI/],
    ['missing VITE_AUTH_DOMAIN', { VITE_AUTH_DOMAIN: undefined }, /VITE_AUTH_DOMAIN/],
    ['ci- prefixed domain', { VITE_AUTH_DOMAIN: 'ci-auth.web.app' }, /synthetic CI/],
    ['missing VITE_AUTH_PROJECT_ID', { VITE_AUTH_PROJECT_ID: undefined }, /VITE_AUTH_PROJECT_ID/],
    ['ci- prefixed project', { VITE_AUTH_PROJECT_ID: 'ci-demo-bank' }, /synthetic CI/],
    ['missing VITE_AUTH_TENANT_ID', { VITE_AUTH_TENANT_ID: undefined }, /VITE_AUTH_TENANT_ID/],
    ['-ci suffixed tenant', { VITE_AUTH_TENANT_ID: 'tenant-ci' }, /synthetic CI/],
    ['missing VITE_AUTH_APP_URL', { VITE_AUTH_APP_URL: undefined }, /VITE_AUTH_APP_URL/],
    ['wildcard app URL', { VITE_AUTH_APP_URL: 'https://*.run.app/' }, /wildcards/],
    ['HTTP app URL', { VITE_AUTH_APP_URL: 'http://cloudbank.example.com/' }, /https:\/\//],
    ['omitted VITE_AUTH_ALLOWED_PROVIDERS', { VITE_AUTH_ALLOWED_PROVIDERS: undefined }, /VITE_AUTH_ALLOWED_PROVIDERS is required/],
    ['trailing comma in providers', { VITE_AUTH_ALLOWED_PROVIDERS: 'password,' }, /empty comma-separated/],
    ['unsupported provider', { VITE_AUTH_ALLOWED_PROVIDERS: 'password,anonymous' }, /unsupported provider/],
  ])('rejects bad deploy config field: %s', (_label, override, pattern) => {
    expect(() =>
      validateBuildEnv({ ...VALID_DEPLOY_ENV, ...override }, { mode: 'deploy' }),
    ).toThrow(pattern)
  })

  it('renders strict firebase.json headers for dual-provider and password-only modes', () => {
    const config = renderHostingConfig({
      siteId: 'cloudbank-auth-preview',
      projectId: 'demo-bank-prod',
      targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app/',
      authDomain: 'cloudbank-auth-preview.web.app',
      allowedProviders: ['password', 'google.com'],
    })

    expect(config.hosting.site).toBe('cloudbank-auth-preview')
    const globalHeaders = Object.fromEntries(
      (config.hosting.headers[0]?.headers ?? []).map((h) => [h.key, h.value]),
    )
    expect(globalHeaders['Cross-Origin-Opener-Policy']).toBe('same-origin-allow-popups')
    expect(globalHeaders['X-Frame-Options']).toBe('DENY')
    expect(globalHeaders['Content-Security-Policy']).toContain("default-src 'none'")
    expect(globalHeaders['Content-Security-Policy']).toContain(
      "script-src 'self' https://apis.google.com",
    )
    expect(globalHeaders['Content-Security-Policy']).toContain("frame-ancestors 'none'")
    expect(globalHeaders['Content-Security-Policy']).toContain(
      'https://cloudbank-123456789012.europe-west1.run.app',
    )
    expect(globalHeaders['Content-Security-Policy']).toContain('https://iap.googleapis.com')
    expect(globalHeaders['Content-Security-Policy']).not.toContain('*.run.app')

    const passwordOnlyCsp = buildContentSecurityPolicy({
      targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
      authDomain: 'cloudbank-auth-preview.web.app',
      allowedProviders: ['password'],
    })
    expect(passwordOnlyCsp).toContain("script-src 'self';")
    expect(passwordOnlyCsp).not.toContain('apis.google.com')
    expect(passwordOnlyCsp).toContain("frame-src 'none'")
  })

  it('rejects default-site collision, ci- prefix/-ci suffix sites, and wildcard origins', () => {
    expect(() =>
      renderHostingConfig({
        siteId: 'demo-bank-prod',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'cloudbank-auth-preview.web.app',
        allowedProviders: ['password'],
      }),
    ).toThrow(/dedicated secondary Hosting site/)

    expect(() =>
      renderHostingConfig({
        siteId: 'cloudbank-auth-preview',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'demo-bank-prod.web.app',
        allowedProviders: ['password'],
      }),
    ).toThrow(/default Hosting domain/)

    expect(() =>
      renderHostingConfig({
        siteId: 'cloudbank-auth-preview',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'stale-other-site.web.app',
        allowedProviders: ['password'],
      }),
    ).toThrow(/does not match FIREBASE_HOSTING_SITE/)

    expect(() =>
      renderHostingConfig({
        siteId: 'cloudbank-auth-preview',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'stale-other-site.firebaseapp.com',
        allowedProviders: ['password'],
      }),
    ).toThrow(/does not match FIREBASE_HOSTING_SITE/)

    // Matching .firebaseapp.com and explicit custom domains are accepted
    expect(() =>
      renderHostingConfig({
        siteId: 'cloudbank-auth-preview',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'cloudbank-auth-preview.firebaseapp.com',
        allowedProviders: ['password'],
      }),
    ).not.toThrow()
    expect(() =>
      renderHostingConfig({
        siteId: 'cloudbank-auth-preview',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'auth.cloudbank.example',
        allowedProviders: ['password'],
      }),
    ).not.toThrow()

    expect(() =>
      renderHostingConfig({
        siteId: 'ci-cloudbank-auth',
        projectId: 'demo-bank-prod',
        targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
        authDomain: 'cloudbank-auth-preview.web.app',
        allowedProviders: ['password'],
      }),
    ).toThrow(/synthetic CI/)

    expect(() =>
      buildContentSecurityPolicy({
        targetOrigin: 'https://*.run.app',
        authDomain: 'cloudbank-auth-preview.web.app',
        allowedProviders: ['password'],
      }),
    ).toThrow(/wildcards/)

    // SITE_ID_RE parity with deploy_gcip_iap.py: 4-63 chars, no trailing hyphen
    for (const badSite of ['abc', 'cloudbank-auth-', 'a'.repeat(64)]) {
      expect(() =>
        renderHostingConfig({
          siteId: badSite,
          projectId: 'demo-bank-prod',
          targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
          authDomain: 'auth.cloudbank.example',
          allowedProviders: ['password'],
        }),
      ).toThrow(/FIREBASE_HOSTING_SITE/)
    }
    for (const goodSite of ['abcd', 'a'.repeat(63)]) {
      expect(() =>
        renderHostingConfig({
          siteId: goodSite,
          projectId: 'demo-bank-prod',
          targetOrigin: 'https://cloudbank-123456789012.europe-west1.run.app',
          authDomain: 'auth.cloudbank.example',
          allowedProviders: ['password'],
        }),
      ).not.toThrow()
    }
  })

  it('atomically enforces 0600 permissions when overwriting looser files and refuses symlinks (B-09)', () => {
    const tempDir = mkdtempSync(join(tmpdir(), 'auth-ui-priv-'))
    try {
      const target = join(tempDir, 'firebase.json')
      writeFileSync(target, '{"old": true}\n', 'utf-8')
      chmodSync(target, 0o644)
      expect(statSync(target).mode & 0o777).toBe(0o644)

      writePrivateFile(target, '{"new": true}\n')
      expect(statSync(target).mode & 0o777).toBe(0o600)
      expect(readFileSync(target, 'utf-8')).toBe('{"new": true}\n')
      expect(readdirSync(tempDir)).toEqual(['firebase.json'])

      const linkPath = join(tempDir, 'link.json')
      symlinkSync(target, linkPath)
      expect(() => writePrivateFile(linkPath, '{"clobbered": true}\n')).toThrow(/symlink/)
      expect(readFileSync(target, 'utf-8')).toBe('{"new": true}\n')
      expect(statSync(target).mode & 0o777).toBe(0o600)
    } finally {
      rmSync(tempDir, { recursive: true, force: true })
    }
  })

  it('verifies dist/.build-manifest.json matches the active deploy configuration', () => {
    const validated = validateBuildEnv(VALID_DEPLOY_ENV, { mode: 'deploy' })
    const tempDist = mkdtempSync(join(tmpdir(), 'auth-ui-dist-'))
    try {
      expect(() => verifyDeployDistManifest(tempDist, validated)).toThrow(/Missing deploy bundle/)

      writeFileSync(join(tempDist, 'index.html'), '<!doctype html>', 'utf-8')
      expect(() => verifyDeployDistManifest(tempDist, validated)).toThrow(/Missing deploy manifest/)

      writeFileSync(
        join(tempDist, DEPLOY_MANIFEST_NAME),
        JSON.stringify(buildDeployManifest(validated)),
        'utf-8',
      )
      expect(() => verifyDeployDistManifest(tempDist, validated)).not.toThrow()

      // Mismatched provider policy fails closed
      const passwordOnlyValidated = validateBuildEnv(
        { ...VALID_DEPLOY_ENV, VITE_AUTH_ALLOWED_PROVIDERS: 'password' },
        { mode: 'deploy' },
      )
      expect(() => verifyDeployDistManifest(tempDist, passwordOnlyValidated)).toThrow(
        /does not match/,
      )

      // Rotated public Web API key fails closed
      const rotatedKeyValidated = validateBuildEnv(
        {
          ...VALID_DEPLOY_ENV,
          VITE_AUTH_API_KEY: 'AIzaSyRotatedKey9876543210abcdefghij',
        },
        { mode: 'deploy' },
      )
      expect(() => verifyDeployDistManifest(tempDist, rotatedKeyValidated)).toThrow(
        /does not match/,
      )

      // Changed return URL path (same origin) fails closed
      const changedPathValidated = validateBuildEnv(
        {
          ...VALID_DEPLOY_ENV,
          VITE_AUTH_APP_URL: 'https://cloudbank-123456789012.europe-west1.run.app/portal',
        },
        { mode: 'deploy' },
      )
      expect(() => verifyDeployDistManifest(tempDist, changedPathValidated)).toThrow(
        /does not match/,
      )
    } finally {
      rmSync(tempDist, { recursive: true, force: true })
    }
  })
})
