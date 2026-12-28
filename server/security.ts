import type http from 'node:http'

const LOOPBACK_ADDRS = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
const LOGIN_WINDOW_MS = 15 * 60 * 1000
const LOGIN_MAX_FAILURES = 5

export function parseAllowedOrigins(envValue: string | undefined, port: number): Set<string> {
  const origins = new Set<string>([
    `http://localhost:${port}`,
    `http://127.0.0.1:${port}`,
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    'http://localhost:5173',
    'http://127.0.0.1:5173',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
  ])
  if (envValue) {
    for (const part of envValue.split(',')) {
      const trimmed = part.trim().replace(/\/+$/, '')
      if (trimmed) origins.add(trimmed)
    }
  }
  return origins
}

export function isWsOriginAllowed(req: http.IncomingMessage, allowedOrigins: Set<string>): boolean {
  const origin = typeof req.headers.origin === 'string' ? req.headers.origin.trim() : ''
  if (!origin) return true
  if (allowedOrigins.has(origin)) return true
  try {
    const parsed = new URL(origin)
    return Boolean(req.headers.host && parsed.host === req.headers.host)
  } catch {
    return false
  }
}

export function isLoopbackIp(remoteAddress: string | undefined): boolean {
  if (!remoteAddress) return false
  return LOOPBACK_ADDRS.has(remoteAddress.trim())
}

export function isValidRetention(val: unknown): val is number {
  return typeof val === 'number' && Number.isFinite(val) && val >= 0.7 && val <= 0.99
}

export interface DetectedMedia {
  ext: string
  contentType: string
  kind: 'image' | 'audio'
}

export function detectAllowedMedia(buf: Buffer): DetectedMedia | null {
  if (buf.length < 4) return null

  // PNG: 89 50 4E 47 0D 0A 1A 0A
  if (
    buf.length >= 8 &&
    buf[0] === 0x89 &&
    buf[1] === 0x50 &&
    buf[2] === 0x4e &&
    buf[3] === 0x47 &&
    buf[4] === 0x0d &&
    buf[5] === 0x0a &&
    buf[6] === 0x1a &&
    buf[7] === 0x0a
  ) {
    return { ext: '.png', contentType: 'image/png', kind: 'image' }
  }

  // JPEG: FF D8 FF
  if (buf[0] === 0xff && buf[1] === 0xd8 && buf[2] === 0xff) {
    return { ext: '.jpg', contentType: 'image/jpeg', kind: 'image' }
  }

  // GIF: GIF87a / GIF89a
  if (
    buf.length >= 6 &&
    (buf.subarray(0, 6).toString('ascii') === 'GIF87a' ||
      buf.subarray(0, 6).toString('ascii') === 'GIF89a')
  ) {
    return { ext: '.gif', contentType: 'image/gif', kind: 'image' }
  }

  // RIFF container: WEBP or WAV
  if (buf.length >= 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF') {
    const tag = buf.subarray(8, 12).toString('ascii')
    if (tag === 'WEBP') return { ext: '.webp', contentType: 'image/webp', kind: 'image' }
    if (tag === 'WAVE') return { ext: '.wav', contentType: 'audio/wav', kind: 'audio' }
  }

  // OGG: OggS
  if (buf.subarray(0, 4).toString('ascii') === 'OggS') {
    return { ext: '.ogg', contentType: 'audio/ogg', kind: 'audio' }
  }

  // MP3: ID3 or MPEG frame sync
  if (
    buf.subarray(0, 3).toString('ascii') === 'ID3' ||
    (buf[0] === 0xff && (buf[1] === 0xfb || buf[1] === 0xf3 || buf[1] === 0xf2))
  ) {
    return { ext: '.mp3', contentType: 'audio/mpeg', kind: 'audio' }
  }

  return null
}

export class LoginThrottle {
  private readonly failures = new Map<string, { count: number; lastSeen: number; blockedUntil: number }>()

  private key(ip: string, email: string): string {
    return `${ip}|${email.trim().toLowerCase()}`
  }

  isBlocked(ip: string, email: string): boolean {
    const k = this.key(ip, email)
    const entry = this.failures.get(k)
    if (!entry) return false
    const now = Date.now()
    if (entry.blockedUntil > now) return true
    if (now - entry.lastSeen > LOGIN_WINDOW_MS) {
      this.failures.delete(k)
    }
    return false
  }

  recordFailure(ip: string, email: string): void {
    const now = Date.now()
    if (this.failures.size > 500) {
      for (const [k, rec] of this.failures.entries()) {
        if (rec.blockedUntil <= now && now - rec.lastSeen > LOGIN_WINDOW_MS) {
          this.failures.delete(k)
        }
      }
    }
    const k = this.key(ip, email)
    const prev = this.failures.get(k)
    if (!prev || now - prev.lastSeen > LOGIN_WINDOW_MS) {
      this.failures.set(k, { count: 1, lastSeen: now, blockedUntil: 0 })
      return
    }
    const count = prev.count + 1
    this.failures.set(k, {
      count,
      lastSeen: now,
      blockedUntil: count >= LOGIN_MAX_FAILURES ? now + LOGIN_WINDOW_MS : 0,
    })
  }

  clear(ip: string, email: string): void {
    this.failures.delete(this.key(ip, email))
  }
}
