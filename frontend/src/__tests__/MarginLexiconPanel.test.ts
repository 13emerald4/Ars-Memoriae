import { describe, expect, it } from 'vitest'
import {
  resolveInitialLexiconCollapsed,
  shouldAutoExpandForGlosses,
} from '../components/MarginLexiconPanel'

describe('MarginLexiconPanel collapse helpers', () => {
  it('resolveInitialLexiconCollapsed respects explicit persisted collapse state', () => {
    expect(resolveInitialLexiconCollapsed('true')).toBe(true)
    expect(resolveInitialLexiconCollapsed('false')).toBe(false)
    expect(resolveInitialLexiconCollapsed(null)).toBe(false)
    expect(resolveInitialLexiconCollapsed(undefined)).toBe(false)
  })

  it('shouldAutoExpandForGlosses does not override an explicit collapsed preference', () => {
    expect(shouldAutoExpandForGlosses('true', 2, 0, true)).toBe(false)
    expect(shouldAutoExpandForGlosses('true', 2, 0, false)).toBe(false)
    expect(shouldAutoExpandForGlosses('true', 3, 2, false)).toBe(false)
  })

  it('shouldAutoExpandForGlosses expands when not explicitly collapsed and glosses arrive', () => {
    expect(shouldAutoExpandForGlosses(null, 2, 0, true)).toBe(true)
    expect(shouldAutoExpandForGlosses('false', 2, 0, true)).toBe(true)
    expect(shouldAutoExpandForGlosses(null, 0, 2, true)).toBe(false)
    expect(shouldAutoExpandForGlosses(null, 2, 0, false)).toBe(true)
    expect(shouldAutoExpandForGlosses('false', 3, 2, false)).toBe(false)
  })
})
