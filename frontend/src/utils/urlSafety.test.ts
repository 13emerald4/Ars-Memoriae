import { describe, expect, it } from 'vitest'
import { isSafeHttpUrl, safeHref, safeMediaSrc } from './urlSafety'

describe('urlSafety', () => {
  it('allows http, https, mailto, and safe relative hrefs', () => {
    expect(safeHref('https://example.com/docs?q=1')).toBe('https://example.com/docs?q=1')
    expect(safeHref('http://localhost:8000/read')).toBe('http://localhost:8000/read')
    expect(safeHref('mailto:user@example.com')).toBe('mailto:user@example.com')
    expect(safeHref('/review?deck=123')).toBe('/review?deck=123')
    expect(safeHref('./section#top')).toBe('./section#top')
  })

  it('rejects javascript, vbscript, data, and protocol-relative hrefs', () => {
    expect(safeHref('javascript:alert(1)')).toBeUndefined()
    expect(safeHref('  JaVaScRiPt:alert(1)')).toBeUndefined()
    expect(safeHref('java\nscript:alert(1)')).toBeUndefined()
    expect(safeHref('vbscript:msgbox(1)')).toBeUndefined()
    expect(safeHref('data:text/html,<script>alert(1)</script>')).toBeUndefined()
    expect(safeHref('//evil.example/phish')).toBeUndefined()
  })

  it('validates strict http/https URLs in isSafeHttpUrl', () => {
    expect(isSafeHttpUrl('https://ars.local:8000')).toBe(true)
    expect(isSafeHttpUrl('http://192.168.1.40:8000')).toBe(true)
    expect(isSafeHttpUrl('/relative/path')).toBe(false)
    expect(isSafeHttpUrl('javascript:alert(1)')).toBe(false)
  })

  it('allows raster data URLs and /media paths while blocking SVG and script data URLs', () => {
    expect(safeMediaSrc('/media/user/img.png')).toBe('/media/user/img.png')
    expect(safeMediaSrc('blob:http://localhost:3000/abc')).toBe('blob:http://localhost:3000/abc')
    expect(safeMediaSrc('data:image/png;base64,iVBORw0KGgo=')).toBe('data:image/png;base64,iVBORw0KGgo=')
    expect(safeMediaSrc('data:image/svg+xml;base64,PHN2Zz4=')).toBeUndefined()
    expect(safeMediaSrc('javascript:alert(1)')).toBeUndefined()
  })
})
