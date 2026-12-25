// Exact integer-pence and basis-point formatters without floating-point rounding drift.

function groupThousands(digits: string): string {
  let out = ''
  for (let i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 === 0) out += ','
    out += digits.charAt(i)
  }
  return out
}

/**
 * Format integer pence as a 2-decimal string without currency symbol (e.g. 124550 -> '1,245.50').
 */
export function formatPence(amountPence: number): string {
  const truncated = Math.trunc(amountPence)
  const sign = truncated < 0 ? '-' : ''
  const absPence = Math.abs(truncated)
  const pence = absPence % 100
  const pounds = (absPence - pence) / 100
  const penceStr = pence < 10 ? `0${pence}` : `${pence}`
  return `${sign}${groupThousands(String(pounds))}.${penceStr}`
}

/**
 * Format integer pence with leading sign before £ (e.g. 425075 -> '£4,250.75', -320000 -> '-£3,200.00').
 */
export function formatGBPFromPence(amountPence: number): string {
  const truncated = Math.trunc(amountPence)
  const sign = truncated < 0 ? '-' : ''
  return `${sign}£${formatPence(Math.abs(truncated))}`
}

/**
 * Format integer basis points as X.XX% (e.g. 450 -> '4.50%', 389 -> '3.89%').
 */
export function formatBps(rateBps: number): string {
  const absBps = Math.abs(Math.trunc(rateBps))
  const frac = absBps % 100
  const whole = (absBps - frac) / 100
  const fracStr = frac < 10 ? `0${frac}` : `${frac}`
  return `${rateBps < 0 ? '-' : ''}${whole}.${fracStr}%`
}

/**
 * Parse a user-entered pounds string into bounded non-negative integer pence using exact decimal half-up rounding.
 */
export function parsePoundsInputToPence(raw: string): number {
  const num = Number(raw)
  if (!Number.isFinite(num) || num < 0.005) return 0
  const clamped = Math.min(num, 10_000_000)
  // For finite numbers in [0.005, 10_000_000], ECMAScript String() is guaranteed non-exponential.
  const [wholeStr, fracStr = ''] = String(clamped).split('.')
  const padded = fracStr.padEnd(3, '0')
  const wholePence = Number(wholeStr) * 100 + Number(padded.slice(0, 2))
  return Number(padded[2]) >= 5 ? wholePence + 1 : wholePence
}
