export const MIN_VIDEO_SPEED_PCT = 50
export const MAX_VIDEO_SPEED_PCT = 250
export const DEFAULT_VIDEO_SPEED_PCT = 100
export const VIDEO_SPEED_STEP_PCT = 1

export const MIN_VIDEO_SPEED = MIN_VIDEO_SPEED_PCT / 100
export const MAX_VIDEO_SPEED = MAX_VIDEO_SPEED_PCT / 100
export const DEFAULT_VIDEO_SPEED = DEFAULT_VIDEO_SPEED_PCT / 100

export function clampVideoSpeedPct(pct: number): number {
  if (!Number.isFinite(pct)) return DEFAULT_VIDEO_SPEED_PCT
  const rounded = Math.round(pct)
  return Math.min(MAX_VIDEO_SPEED_PCT, Math.max(MIN_VIDEO_SPEED_PCT, rounded))
}

export function speedToPercent(speed: number): number {
  if (!Number.isFinite(speed)) return DEFAULT_VIDEO_SPEED_PCT
  return clampVideoSpeedPct(Math.round(speed * 100))
}

export function percentToSpeed(pct: number): number {
  return clampVideoSpeedPct(pct) / 100
}

export function normalizeVideoSpeed(speed: number): number {
  return percentToSpeed(speedToPercent(speed))
}

export function stepVideoSpeed(speed: number, deltaPct: number): number {
  if (!Number.isFinite(deltaPct)) return normalizeVideoSpeed(speed)
  return percentToSpeed(speedToPercent(speed) + Math.round(deltaPct))
}

export function formatVideoSpeed(speed: number): string {
  return `${normalizeVideoSpeed(speed).toFixed(2)}x`
}

const NUMERIC_PATTERN = /^[+-]?(?:\d+\.?\d*|\.\d+)$/

/**
 * Parses user-entered playback speed strings such as:
 * - "1.37", "1.37x", "0.5", "2.5X" (multiplier)
 * - "137%", "50%", "250%" (percentage)
 * - "137" (integer 50..250 without "x" treated as percentage)
 * Returns a normalized speed in [0.5, 2.5] in 0.01x increments, or null if invalid.
 */
export function parseVideoSpeedInput(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null

  if (trimmed.endsWith('%')) {
    const body = trimmed.slice(0, -1).trim()
    if (!NUMERIC_PATTERN.test(body)) return null
    const parsed = Number(body)
    if (!Number.isFinite(parsed)) return null
    return percentToSpeed(parsed)
  }

  const hasMultiplierSuffix = /[xX]$/.test(trimmed)
  const body = hasMultiplierSuffix ? trimmed.slice(0, -1).trim() : trimmed
  if (!NUMERIC_PATTERN.test(body)) return null
  const parsed = Number(body)
  if (!Number.isFinite(parsed)) return null

  if (
    !hasMultiplierSuffix &&
    parsed >= MIN_VIDEO_SPEED_PCT &&
    parsed <= MAX_VIDEO_SPEED_PCT
  ) {
    return percentToSpeed(parsed)
  }

  return normalizeVideoSpeed(parsed)
}
