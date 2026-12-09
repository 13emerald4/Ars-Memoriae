import { describe, expect, it } from 'vitest'
import {
  clampVideoSpeedPct,
  DEFAULT_VIDEO_SPEED,
  formatVideoSpeed,
  MAX_VIDEO_SPEED,
  MAX_VIDEO_SPEED_PCT,
  MIN_VIDEO_SPEED,
  MIN_VIDEO_SPEED_PCT,
  normalizeVideoSpeed,
  parseVideoSpeedInput,
  percentToSpeed,
  speedToPercent,
  stepVideoSpeed,
} from '../utils/videoSpeed'

describe('videoSpeed helpers', () => {
  it('clamps percentage values to 50%..250% in integer 1% increments', () => {
    expect(MIN_VIDEO_SPEED_PCT).toBe(50)
    expect(MAX_VIDEO_SPEED_PCT).toBe(250)
    expect(MIN_VIDEO_SPEED).toBe(0.5)
    expect(MAX_VIDEO_SPEED).toBe(2.5)
    expect(DEFAULT_VIDEO_SPEED).toBe(1)

    expect(clampVideoSpeedPct(10)).toBe(50)
    expect(clampVideoSpeedPct(50)).toBe(50)
    expect(clampVideoSpeedPct(137.4)).toBe(137)
    expect(clampVideoSpeedPct(137.6)).toBe(138)
    expect(clampVideoSpeedPct(250)).toBe(250)
    expect(clampVideoSpeedPct(400)).toBe(250)
    expect(clampVideoSpeedPct(Number.NaN)).toBe(100)
  })

  it('converts cleanly between multiplier and integer percent without float drift', () => {
    for (let pct = 50; pct <= 250; pct += 1) {
      const speed = percentToSpeed(pct)
      expect(speedToPercent(speed)).toBe(pct)
      expect(normalizeVideoSpeed(speed)).toBe(pct / 100)
    }
  })

  it('steps speed by 1% increments and respects 0.50x..2.50x boundaries', () => {
    expect(stepVideoSpeed(1, 1)).toBe(1.01)
    expect(stepVideoSpeed(1, -1)).toBe(0.99)
    expect(stepVideoSpeed(0.5, -1)).toBe(0.5)
    expect(stepVideoSpeed(0.51, -1)).toBe(0.5)
    expect(stepVideoSpeed(2.49, 1)).toBe(2.5)
    expect(stepVideoSpeed(2.5, 1)).toBe(2.5)
    expect(stepVideoSpeed(0.57, 1)).toBe(0.58)
  })

  it('formats speed with fixed two decimals', () => {
    expect(formatVideoSpeed(0.5)).toBe('0.50x')
    expect(formatVideoSpeed(1)).toBe('1.00x')
    expect(formatVideoSpeed(1.37)).toBe('1.37x')
    expect(formatVideoSpeed(2.5)).toBe('2.50x')
    expect(formatVideoSpeed(3.9)).toBe('2.50x')
    expect(formatVideoSpeed(0.1)).toBe('0.50x')
  })

  it('parses multipliers, percentages, and bare percentage integers', () => {
    expect(parseVideoSpeedInput('0.5')).toBe(0.5)
    expect(parseVideoSpeedInput('0.50x')).toBe(0.5)
    expect(parseVideoSpeedInput('1.37')).toBe(1.37)
    expect(parseVideoSpeedInput('1.37x')).toBe(1.37)
    expect(parseVideoSpeedInput('2.5X')).toBe(2.5)
    expect(parseVideoSpeedInput('137%')).toBe(1.37)
    expect(parseVideoSpeedInput('50%')).toBe(0.5)
    expect(parseVideoSpeedInput('250%')).toBe(2.5)
    expect(parseVideoSpeedInput('137')).toBe(1.37)
    expect(parseVideoSpeedInput('1.234')).toBe(1.23)
    expect(parseVideoSpeedInput('3')).toBe(2.5)
    expect(parseVideoSpeedInput('3x')).toBe(2.5)
    expect(parseVideoSpeedInput('0.1')).toBe(0.5)
    expect(parseVideoSpeedInput('20%')).toBe(0.5)
    expect(parseVideoSpeedInput('300%')).toBe(2.5)
    expect(parseVideoSpeedInput('')).toBeNull()
    expect(parseVideoSpeedInput('   ')).toBeNull()
    expect(parseVideoSpeedInput('abc')).toBeNull()
    expect(parseVideoSpeedInput('1.2abc')).toBeNull()
  })
})
