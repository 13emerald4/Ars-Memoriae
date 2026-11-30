import { describe, expect, it } from 'vitest'
import { analyzeCodeGradingContext, describeGradeTarget } from '../pages/review/gradeScope'

describe('analyzeCodeGradingContext', () => {
  it('never prompts for non-code flashcards', () => {
    const ctx = analyzeCodeGradingContext({
      isCodeCard: false,
      answer: 'Some conceptual recall answer',
      testCode: '',
    })
    expect(ctx.shouldPrompt).toBe(false)
  })

  it('recommends both when both solution and unit tests are written', () => {
    const ctx = analyzeCodeGradingContext({
      isCodeCard: true,
      answer: 'export function percentage(p: number, t: number) {\n  return (p * 100) / t;\n}',
      starterCode: 'export function percentage(p: number, t: number) {}',
      testCode: 'test("asym", checkExpect(() => percentage(35, 50), 70));',
      starterTests: 'import { checkExpect, test } from "@ubccpsc/210-toolkit";',
      referenceTests: 'test("ref", checkExpect(() => percentage(1, 8), 12.5));',
    })
    expect(ctx.shouldPrompt).toBe(true)
    expect(ctx.solutionStatus).toBe('written')
    expect(ctx.solutionLines).toBe(3)
    expect(ctx.testsStatus).toBe('written')
    expect(ctx.testsLines).toBe(1)
    expect(ctx.canGradeSolution).toBe(true)
    expect(ctx.canGradeTests).toBe(true)
    expect(ctx.canGradeBoth).toBe(true)
    expect(ctx.recommendedTarget).toBe('both')
  })

  it('recommends solution when tests match unchanged starter template', () => {
    const starterTests = 'import { checkExpect, test } from "@ubccpsc/210-toolkit";'
    const ctx = analyzeCodeGradingContext({
      isCodeCard: true,
      answer: 'export function add(a: number, b: number) { return a + b; }',
      starterCode: 'export function add(a: number, b: number) {}',
      testCode: starterTests,
      starterTests,
    })
    expect(ctx.solutionStatus).toBe('written')
    expect(ctx.testsStatus).toBe('starter')
    expect(ctx.canGradeSolution).toBe(true)
    expect(ctx.canGradeTests).toBe(true)
    expect(ctx.recommendedTarget).toBe('solution')
  })

  it('recommends tests when only unit tests are written and solution is empty', () => {
    const ctx = analyzeCodeGradingContext({
      isCodeCard: true,
      answer: '   ',
      testCode: 'test("case 1", checkExpect(() => percentage(0, 20), 0));',
      starterTests: '',
    })
    expect(ctx.solutionStatus).toBe('empty')
    expect(ctx.testsStatus).toBe('written')
    expect(ctx.canGradeSolution).toBe(false)
    expect(ctx.canGradeTests).toBe(true)
    expect(ctx.canGradeBoth).toBe(true)
    expect(ctx.recommendedTarget).toBe('tests')
  })

  it('prefers tests when clicked from the Tests tab and tests are present', () => {
    const ctx = analyzeCodeGradingContext({
      isCodeCard: true,
      answer: 'export function percentage(p: number, t: number) { return (p * 100) / t; }',
      testCode: 'test("case 1", checkExpect(() => percentage(0, 20), 0));',
      preferredTab: 'tests',
    })
    expect(ctx.recommendedTarget).toBe('tests')
  })

  it('marks pure test authoring cards as tests-only and disables solution grading', () => {
    const ctx = analyzeCodeGradingContext({
      isCodeCard: true,
      answer: '// provided starter code',
      testCode: 'test("handles edge", checkExpect(() => fn(0), 0));',
      cardBack: '// Implementation is provided unmodified.\n// See the Tests Solution tab for the completed unit tests.',
    })
    expect(ctx.isPureTestTask).toBe(true)
    expect(ctx.canGradeSolution).toBe(false)
    expect(ctx.canGradeTests).toBe(true)
    expect(ctx.recommendedTarget).toBe('tests')
  })
})

describe('describeGradeTarget', () => {
  it('returns clear labels for solution, tests, and both', () => {
    expect(describeGradeTarget('solution').statusLabel).toBe('Grading Solution Code only')
    expect(describeGradeTarget('tests').statusLabel).toBe('Grading Unit Tests only')
    expect(describeGradeTarget('both').statusLabel).toContain('2 separate passes')
  })
})
