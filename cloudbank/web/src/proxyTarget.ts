export const DEFAULT_PROXY_TARGET = 'ws://127.0.0.1:8765'

export function resolveProxyTargets(
  rawTarget: string | undefined,
  defaultTarget: string = DEFAULT_PROXY_TARGET,
): {
  wsTarget: string
  httpTarget: string
} {
  let candidate: string
  if (rawTarget === undefined) {
    candidate = defaultTarget
  } else {
    candidate = rawTarget.trim()
    if (!candidate) {
      throw new Error('VITE_PROXY_TARGET must not be empty when explicitly set')
    }
  }

  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    throw new Error(
      'Invalid VITE_PROXY_TARGET: expected an origin such as ws://127.0.0.1:8765',
    )
  }
  if (
    parsed.protocol !== 'ws:' &&
    parsed.protocol !== 'wss:' &&
    parsed.protocol !== 'http:' &&
    parsed.protocol !== 'https:'
  ) {
    throw new Error('Unsupported VITE_PROXY_TARGET protocol: expected ws:, wss:, http:, or https:')
  }
  if (parsed.username || parsed.password) {
    throw new Error('VITE_PROXY_TARGET must not contain userinfo credentials')
  }
  if (
    (parsed.pathname !== '' && parsed.pathname !== '/') ||
    parsed.search !== '' ||
    parsed.hash !== ''
  ) {
    throw new Error('VITE_PROXY_TARGET must be an origin without a base path, query, or fragment')
  }

  const secure = parsed.protocol === 'wss:' || parsed.protocol === 'https:'
  return {
    wsTarget: `${secure ? 'wss:' : 'ws:'}//${parsed.host}`,
    httpTarget: `${secure ? 'https:' : 'http:'}//${parsed.host}`,
  }
}
