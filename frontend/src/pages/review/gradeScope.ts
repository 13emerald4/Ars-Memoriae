export type GradeTarget = 'solution' | 'tests' | 'both'

export type CodeBufferStatus = 'written' | 'starter' | 'empty'

export interface CodeGradingContext {
  solutionStatus: CodeBufferStatus
  solutionLines: number
  testsStatus: CodeBufferStatus
  testsLines: number
  hasReferenceTests: boolean
  isPureTestTask: boolean
  recommendedTarget: GradeTarget
  canGradeSolution: boolean
  canGradeTests: boolean
  canGradeBoth: boolean
  shouldPrompt: boolean
}

function countNonEmptyLines(text: string): number {
  const trimmed = text.trim()
  if (!trimmed) return 0
  return trimmed.split('\n').filter((line) => line.trim().length > 0).length
}

function classifyBuffer(current: string, starter?: string | null): CodeBufferStatus {
  const cur = current.trim()
  if (!cur) return 'empty'
  const st = (starter || '').trim()
  if (st && cur === st) return 'starter'
  return 'written'
}

export function analyzeCodeGradingContext({
  isCodeCard,
  answer,
  starterCode,
  testCode,
  starterTests,
  referenceTests,
  cardBack,
  preferredTab,
}: {
  isCodeCard: boolean
  answer: string
  starterCode?: string | null
  testCode: string
  starterTests?: string | null
  referenceTests?: string | null
  cardBack?: string | null
  preferredTab?: 'solution' | 'tests'
}): CodeGradingContext {
  const solutionStatus = classifyBuffer(answer, starterCode)
  const testsStatus = classifyBuffer(testCode, starterTests)
  const solutionLines = countNonEmptyLines(answer)
  const testsLines = countNonEmptyLines(testCode)
  const hasReferenceTests = Boolean((referenceTests || '').trim())
  const isPureTestTask = Boolean(
    cardBack &&
      (cardBack.includes('See the Tests Solution tab') ||
        cardBack.includes('See the Ref Tests tab')),
  )

  const canGradeSolution = !isPureTestTask && answer.trim().length > 0
  const canGradeTests = testCode.trim().length > 0
  const canGradeBoth = canGradeSolution || canGradeTests

  let recommendedTarget: GradeTarget = 'both'
  if (isPureTestTask) {
    recommendedTarget = 'tests'
  } else if (preferredTab === 'tests' && canGradeTests) {
    recommendedTarget = 'tests'
  } else if (solutionStatus === 'written' && testsStatus === 'written') {
    recommendedTarget = 'both'
  } else if (testsStatus === 'written' && !canGradeSolution) {
    recommendedTarget = 'tests'
  } else if (canGradeSolution && testsStatus !== 'written') {
    recommendedTarget = 'solution'
  } else if (canGradeTests && !canGradeSolution) {
    recommendedTarget = 'tests'
  }

  return {
    solutionStatus,
    solutionLines,
    testsStatus,
    testsLines,
    hasReferenceTests,
    isPureTestTask,
    recommendedTarget,
    canGradeSolution,
    canGradeTests,
    canGradeBoth,
    shouldPrompt: Boolean(isCodeCard),
  }
}

export function describeGradeTarget(target: GradeTarget): {
  shortLabel: string
  statusLabel: string
  detail: string
} {
  switch (target) {
    case 'solution':
      return {
        shortLabel: 'Solution Only',
        statusLabel: 'Grading Solution Code only',
        detail: 'Evaluates only Your Answer against the reference solution & hidden tests.',
      }
    case 'tests':
      return {
        shortLabel: 'Tests Only',
        statusLabel: 'Grading Unit Tests only',
        detail: 'Evaluates only your Tests tab for assertion & edge-case coverage.',
      }
    case 'both':
      return {
        shortLabel: 'Solution + Tests (50/50)',
        statusLabel: 'Grading Solution + Unit Tests (2 separate passes)',
        detail: 'Grades Solution and Tests independently, then averages both scores 50/50 for FSRS.',
      }
  }
}
