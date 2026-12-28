const ALLOWED_HREF_PROTOCOLS = new Set(['http:', 'https:', 'mailto:'])
const ALLOWED_HTTP_PROTOCOLS = new Set(['http:', 'https:'])
const SAFE_DATA_IMAGE_RE = /^data:image\/(png|jpe?g|gif|webp|avif);base64,[a-z0-9+/=]+$/i
const SAFE_DATA_AUDIO_RE = /^data:audio\/(mpeg|mp3|wav|ogg|webm|aac|flac);base64,[a-z0-9+/=]+$/i

function hasControlOrInvalidScheme(value: string): boolean {
  // Strip ASCII control characters & whitespace before scheme inspection
  const cleaned = [...value]
    .filter((ch) => {
      const code = ch.charCodeAt(0)
      return code > 31 && code !== 127 && !/\s/.test(ch)
    })
    .join('')
    .toLowerCase()
  return cleaned.startsWith('javascript:') || cleaned.startsWith('vbscript:')
}

export function isSafeHttpUrl(raw: string | null | undefined): boolean {
  const trimmed = raw?.trim()
  if (!trimmed || hasControlOrInvalidScheme(trimmed)) return false
  try {
    const parsed = new URL(trimmed, 'http://localhost')
    return (
      ALLOWED_HTTP_PROTOCOLS.has(parsed.protocol) &&
      (trimmed.startsWith('http://') || trimmed.startsWith('https://'))
    )
  } catch {
    return false
  }
}

export function safeHref(raw: string | null | undefined): string | undefined {
  const trimmed = raw?.trim()
  if (!trimmed || hasControlOrInvalidScheme(trimmed)) return undefined
  if (
    (trimmed.startsWith('/') && !trimmed.startsWith('//')) ||
    trimmed.startsWith('./') ||
    trimmed.startsWith('../') ||
    trimmed.startsWith('#') ||
    trimmed.startsWith('?')
  ) {
    return trimmed
  }
  try {
    const parsed = new URL(trimmed)
    return ALLOWED_HREF_PROTOCOLS.has(parsed.protocol) ? parsed.toString() : undefined
  } catch {
    return undefined
  }
}

export function safeMediaSrc(raw: string | null | undefined): string | undefined {
  const trimmed = raw?.trim()
  if (!trimmed || hasControlOrInvalidScheme(trimmed)) return undefined
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return trimmed
  if (trimmed.startsWith('blob:')) return trimmed
  if (SAFE_DATA_IMAGE_RE.test(trimmed) || SAFE_DATA_AUDIO_RE.test(trimmed)) return trimmed
  try {
    const parsed = new URL(trimmed)
    return ALLOWED_HTTP_PROTOCOLS.has(parsed.protocol) ? parsed.toString() : undefined
  } catch {
    return undefined
  }
}
