#!/usr/bin/env node
/**
 * Spawns a child command with all ambient `PROXY_*` variables stripped before
 * applying explicit `--set KEY=VALUE` or `--from-env KEY=SOURCE_VAR` overrides,
 * guaranteeing Playwright's default `webServer` processes never inherit
 * shell-level `PROXY_AUTH_TOKEN` or `PROXY_IAP_*` variables while keeping
 * arbitrary filesystem paths out of shell command strings.
 */
import { spawn } from 'node:child_process'
import process from 'node:process'

const args = process.argv.slice(2)
const overrides = new Map()

let idx = 0
while (idx < args.length) {
  const token = args[idx]
  if (token === '--') {
    idx += 1
    break
  }
  if (token === '--set') {
    const pair = args[idx + 1] ?? ''
    const eq = pair.indexOf('=')
    if (eq <= 0) {
      console.error('run_isolated.mjs: --set requires KEY=VALUE')
      process.exit(2)
    }
    overrides.set(pair.slice(0, eq), pair.slice(eq + 1))
    idx += 2
    continue
  }
  if (token === '--from-env') {
    const pair = args[idx + 1] ?? ''
    const eq = pair.indexOf('=')
    if (eq <= 0 || eq === pair.length - 1) {
      console.error('run_isolated.mjs: --from-env requires KEY=SOURCE_VAR')
      process.exit(2)
    }
    const targetKey = pair.slice(0, eq)
    const sourceKey = pair.slice(eq + 1)
    const sourceVal = process.env[sourceKey]
    if (typeof sourceVal !== 'string' || sourceVal.length === 0) {
      console.error(`run_isolated.mjs: missing required source env var '${sourceKey}'`)
      process.exit(2)
    }
    overrides.set(targetKey, sourceVal)
    idx += 2
    continue
  }
  console.error(`run_isolated.mjs: unexpected argument '${token}'`)
  process.exit(2)
}

const cmd = args[idx]
const cmdArgs = args.slice(idx + 1)
if (!cmd) {
  console.error('run_isolated.mjs: missing command after --')
  process.exit(2)
}

const cleanEnv = Object.fromEntries(
  Object.entries(process.env).filter(
    ([key, val]) => typeof val === 'string' && !key.startsWith('PROXY_'),
  ),
)
for (const [key, val] of overrides.entries()) {
  cleanEnv[key] = val
}

const child = spawn(cmd, cmdArgs, {
  env: cleanEnv,
  stdio: 'inherit',
})

const forwardSignal = (sig) => {
  if (!child.killed) child.kill(sig)
}
process.on('SIGINT', () => forwardSignal('SIGINT'))
process.on('SIGTERM', () => forwardSignal('SIGTERM'))

child.on('exit', (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal)
    return
  }
  process.exit(code ?? 1)
})
