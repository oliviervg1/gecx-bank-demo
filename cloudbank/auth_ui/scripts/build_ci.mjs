#!/usr/bin/env node
/**
 * Credential-free offline CI build for `cloudbank/auth_ui`.
 *
 * Writes into isolated CI directories (`dist-ci/` and `dist-ci-password-only/`)
 * so CI and Playwright runs NEVER overwrite a publishable Hosting deploy bundle
 * in `dist/`. Live Hosting deploys MUST use `npm run build` with real project
 * configuration.
 */
import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'
import { isMainModule, validateBuildEnv } from './validate_build_env.mjs'

const pkgDir = dirname(dirname(fileURLToPath(import.meta.url)))

export const CI_OUT_DIR = 'dist-ci'
export const CI_PASSWORD_ONLY_OUT_DIR = 'dist-ci-password-only'

export const CI_SYNTHETIC_ENV = {
  VITE_AUTH_API_KEY: 'ci-test-api-key-0000000000',
  VITE_AUTH_DOMAIN: 'cloudbank-auth-ci.web.app',
  VITE_AUTH_PROJECT_ID: 'cloudbank-ci-project',
  VITE_AUTH_TENANT_ID: 'cloudbank-CiTenant-01',
  VITE_AUTH_APP_URL: 'https://cloudbank-ci.example.invalid/',
  VITE_AUTH_ALLOWED_PROVIDERS: 'password,google.com',
}

export const CI_PASSWORD_ONLY_ENV = {
  ...CI_SYNTHETIC_ENV,
  VITE_AUTH_ALLOWED_PROVIDERS: 'password',
}

function runCommand(cmd, args, env) {
  const result = spawnSync(cmd, args, {
    cwd: pkgDir,
    env,
    stdio: 'inherit',
  })
  if (result.status !== 0) {
    process.exit(result.status ?? 1)
  }
}

if (isMainModule(import.meta.url)) {
  const tscBin = resolve(pkgDir, 'node_modules/.bin/tsc')
  const viteBin = resolve(pkgDir, 'node_modules/.bin/vite')

  validateBuildEnv(CI_SYNTHETIC_ENV, { mode: 'ci' })
  validateBuildEnv(CI_PASSWORD_ONLY_ENV, { mode: 'ci' })

  runCommand(tscBin, ['-b'], { ...process.env, ...CI_SYNTHETIC_ENV })
  runCommand(viteBin, ['build'], {
    ...process.env,
    ...CI_SYNTHETIC_ENV,
    CLOUDBANK_AUTH_UI_OUT_DIR: CI_OUT_DIR,
  })
  runCommand(viteBin, ['build'], {
    ...process.env,
    ...CI_PASSWORD_ONLY_ENV,
    CLOUDBANK_AUTH_UI_OUT_DIR: CI_PASSWORD_ONLY_OUT_DIR,
  })
}
