import { describe, it, expect } from 'vitest'
import {
  formatBps,
  formatGBPFromPence,
  formatPence,
  parsePoundsInputToPence,
} from '../util/currency'

describe('currency & basis-point formatters', () => {
  it('formats integer pence without floating-point drift', () => {
    expect(formatPence(0)).toBe('0.00')
    expect(formatPence(500)).toBe('5.00')
    expect(formatPence(4500)).toBe('45.00')
    expect(formatPence(201864)).toBe('2,018.64')
    expect(formatPence(21450000)).toBe('214,500.00')
    expect(formatGBPFromPence(425075)).toBe('£4,250.75')
    expect(formatGBPFromPence(-3454)).toBe('-£34.54')
  })

  it('formats integer basis points as X.XX%', () => {
    expect(formatBps(450)).toBe('4.50%')
    expect(formatBps(441)).toBe('4.41%')
    expect(formatBps(389)).toBe('3.89%')
    expect(formatBps(4057)).toBe('40.57%')
  })

  it('parses pounds strings into clamped non-negative integer pence with exact half-up rounding', () => {
    expect(parsePoundsInputToPence('45.50')).toBe(4550)
    expect(parsePoundsInputToPence('0')).toBe(0)
    expect(parsePoundsInputToPence('-10')).toBe(0)
    expect(parsePoundsInputToPence('0.0049')).toBe(0)
    expect(parsePoundsInputToPence('0.005')).toBe(1)
    expect(parsePoundsInputToPence('5e-3')).toBe(1)
    expect(parsePoundsInputToPence('1.005')).toBe(101)
    expect(parsePoundsInputToPence('10.075')).toBe(1008)
    expect(parsePoundsInputToPence('19.995')).toBe(2000)
    expect(parsePoundsInputToPence('not-a-number')).toBe(0)
    expect(parsePoundsInputToPence('NaN')).toBe(0)
    expect(parsePoundsInputToPence('Infinity')).toBe(0)
    expect(parsePoundsInputToPence('99999999')).toBe(1_000_000_000)
  })
})
