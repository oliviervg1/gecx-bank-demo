#!/usr/bin/env node
/**
 * Fail-closed deploy build for `cloudbank/auth_ui`.
 *
 * Validates all 6 required deploy variables via `validateBuildEnv`, compiles
 * TypeScript and the Vite bundle into `dist/`, and stamps `dist/.build-manifest.json`
 * (excluded from Hosting serving by the dotfile ignore rule) with a SHA-256 digest
 * of all six normalized fields so `render_hosting_config.mjs` detects any mismatch
 * (including API key rotation or return-path edits) before writing Hosting config.
 */
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'
import { isMainModule, validateBuildEnv } from './validate_build_env.mjs'

const pkgDir = dirname(dirname(fileURLToPath(import.meta.url)))
export const DEPLOY_MANIFEST_NAME = '.build-manifest.json'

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

export function computeDeployConfigDigest(validated) {
  const canonical = JSON.stringify({
    apiKey: validated.apiKey,
    authDomain: validated.authDomain,
    projectId: validated.projectId,
    tenantId: validated.tenantId,
    appUrl: validated.appUrl,
    allowedProviders: [...validated.allowedProviders],
  })
  return createHash('sha256').update(canonical).digest('hex')
}

export function buildDeployManifest(validated) {
  return {
    mode: 'deploy',
    configSha256: computeDeployConfigDigest(validated),
    projectId: validated.projectId,
    authDomain: validated.authDomain,
    tenantId: validated.tenantId,
    appOrigin: validated.appOrigin,
    appUrl: validated.appUrl,
    allowedProviders: [...validated.allowedProviders],
    builtAt: new Date().toISOString(),
  }
}

if (isMainModule(import.meta.url)) {
  let validated
  try {
    validated = validateBuildEnv(process.env, { mode: 'deploy' })
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err))
    process.exit(1)
  }

  const env = { ...process.env, CLOUDBANK_AUTH_UI_OUT_DIR: 'dist' }
  const tscBin = resolve(pkgDir, 'node_modules/.bin/tsc')
  const viteBin = resolve(pkgDir, 'node_modules/.bin/vite')
  runCommand(tscBin, ['-b'], env)
  runCommand(viteBin, ['build'], env)

  const manifestPath = resolve(pkgDir, 'dist', DEPLOY_MANIFEST_NAME)
  writeFileSync(manifestPath, `${JSON.stringify(buildDeployManifest(validated), null, 2)}\n`, {
    encoding: 'utf-8',
    mode: 0o600,
  })
  console.log(`Built deploy bundle in dist/ and wrote ${DEPLOY_MANIFEST_NAME}.`)
}
