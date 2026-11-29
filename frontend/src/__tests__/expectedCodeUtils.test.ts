import { describe, expect, it } from 'vitest'
import { computeExpectedLines } from '../utils/expectedCodeUtils'
import { extractCleanCode, extractReferenceTestsFromBack } from '../utils/codeUtils'

describe('computeExpectedLines', () => {
  it('highlights only required executable code lines and never comments or blank lines', () => {
    const starter = [
      'export function gradeToLetter(grade: number): string {',
      '  return "";',
      '}',
    ].join('\n')

    const reference = [
      '/**',
      ' * Exhaustive assignment instructions.',
      ' */',
      'export function gradeToLetter(grade: number): string {',
      '  // helper comment',
      '  if (grade >= 80) {',
      '    return "A";',
      '  }',
      '  return "F";',
      '}',
      '',
      'export function clamp(v: number, min: number, max: number): number {',
      '  return Math.min(max, Math.max(min, v));',
      '}',
    ].join('\n')

    const lines = computeExpectedLines(starter, reference)

    // JSDoc lines (1-3), single-line comment (5), blank line (11), and unchanged starter signature (4) / brace (10)
    expect(lines.has(1)).toBe(false)
    expect(lines.has(2)).toBe(false)
    expect(lines.has(3)).toBe(false)
    expect(lines.has(4)).toBe(false)
    expect(lines.has(5)).toBe(false)
    expect(lines.has(10)).toBe(false)
    expect(lines.has(11)).toBe(false)

    // Required code lines the student must write
    expect(lines.has(6)).toBe(true)
    expect(lines.has(7)).toBe(true)
    expect(lines.has(8)).toBe(true)
    expect(lines.has(9)).toBe(true)
    expect(lines.has(12)).toBe(true)
    expect(lines.has(13)).toBe(true)
    expect(lines.has(14)).toBe(true)
  })

  it('skips comment lines even when starterCode is absent', () => {
    const reference = [
      '// === src/index.ts ===',
      '/* block comment */',
      '# python comment',
      '',
      'export const x = 42;',
    ].join('\n')

    const lines = computeExpectedLines(null, reference)
    expect(Array.from(lines)).toEqual([5])
  })
})

describe('extractCleanCode & extractReferenceTestsFromBack', () => {
  it('separates implementation blocks from test blocks even in legacy markdown backs', () => {
    const legacyBack = [
      '# Solution',
      '',
      '## `src/math.ts`',
      '~~~~ts',
      'export function add(a: number, b: number): number {',
      '  return a + b;',
      '}',
      '~~~~',
      '',
      '## `test/math.test.ts`',
      '~~~~ts',
      'import { checkExpect, test } from "@ubccpsc/210-toolkit";',
      'test("adds", checkExpect(() => add(1, 2), 3));',
      '~~~~',
    ].join('\n')

    const sol = extractCleanCode(legacyBack)
    const tests = extractReferenceTestsFromBack(legacyBack)

    expect(sol).toContain('export function add')
    expect(sol).not.toContain('checkExpect')
    expect(tests).toContain('test("adds"')
    expect(tests).not.toContain('export function add')
  })
})
