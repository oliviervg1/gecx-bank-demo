import { describe, expect, it } from 'vitest'
import { resolveProxyTargets } from '../proxyTarget'

describe('resolveProxyTargets', () => {
  it('defaults to loopback 8765 when unset and derives paired WS/HTTP origins', () => {
    expect(resolveProxyTargets(undefined)).toEqual({
      wsTarget: 'ws://127.0.0.1:8765',
      httpTarget: 'http://127.0.0.1:8765',
    })
    expect(resolveProxyTargets('wss://proxy.example.com:9443')).toEqual({
      wsTarget: 'wss://proxy.example.com:9443',
      httpTarget: 'https://proxy.example.com:9443',
    })
    expect(resolveProxyTargets('http://127.0.0.1:9000/')).toEqual({
      wsTarget: 'ws://127.0.0.1:9000',
      httpTarget: 'http://127.0.0.1:9000',
    })
  })

  it('fails closed on explicit blanks, userinfo credentials, malformed targets, unsupported protocols, or non-root paths', () => {
    expect(() => resolveProxyTargets('')).toThrow(/must not be empty/)
    expect(() => resolveProxyTargets('   ')).toThrow(/must not be empty/)
    expect(() => resolveProxyTargets('ws://user:secret@127.0.0.1:8765')).toThrow(
      /userinfo credentials/,
    )
    expect(() => resolveProxyTargets('not-a-url')).toThrow(/Invalid VITE_PROXY_TARGET/)
    expect(() => resolveProxyTargets('secret-invalid-value')).not.toThrow(/secret-invalid-value/)
    expect(() => resolveProxyTargets('ftp://127.0.0.1:8765')).toThrow(/Unsupported/)
    expect(() => resolveProxyTargets('ws://127.0.0.1:8765/prefix')).toThrow(/without a base path/)
  })
})
