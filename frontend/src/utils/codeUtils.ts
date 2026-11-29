/** Utility functions for detecting, cleaning, and formatting code in cards */

const CODE_FENCE_REGEX = /```(?:[a-zA-Z0-9_-]+)?\r?\n([\s\S]*?)\r?\n```/

export function looksLikeCode(text?: string | null): boolean {
  if (!text || typeof text !== 'string') return false
  const trimmed = text.trim()
  if (!trimmed) return false

  // Direct markdown fence
  if (trimmed.includes('```')) return true

  // Definition keywords with code punctuation
  const hasDefPattern = /(?:^|\n)\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\b|class\b|def\b|const\b|let\b|var\b|import\b|from\s+[\w.]+\s+import)/m.test(
    trimmed
  )
  if (hasDefPattern) {
    if (
      trimmed.includes('{') ||
      trimmed.includes('}') ||
      trimmed.includes('=>') ||
      trimmed.includes(';') ||
      trimmed.includes('return ') ||
      trimmed.includes('():') ||
      trimmed.includes('->') ||
      trimmed.includes('//') ||
      trimmed.includes('#')
    ) {
      return true
    }
  }

  // Arrow function with block or return
  if (/(?:\w+|\([^)]*\))\s*=>\s*[{]/.test(trimmed)) {
    return true
  }

  // Python function definition: def foo(...):
  if (/(?:^|\n)\s*def\s+\w+\s*\([^)]*\)\s*:/m.test(trimmed)) {
    return true
  }

  // Multi-line code indentation with return / control flow
  if (/(?:^|\n)\s{2,}(?:return\b|yield\b|raise\b|throw\b)/m.test(trimmed) && (trimmed.includes('{') || trimmed.includes(':'))) {
    return true
  }

  return false
}

export function isCodeCard(
  item?: {
    grading_profile?: string | null
    starter_code?: string | null
    starter_tests?: string | null
    reference_tests?: string | null
    test_cases?: unknown[] | null
    time_complexity?: string | null
    space_complexity?: string | null
    back?: string | null
    template_kind?: string | null
    card_type?: string | null
    category?: string | null
    tags?: string[] | null
  } | null
): boolean {
  if (!item) return false
  return Boolean(
    item.grading_profile === 'math_code' ||
      item.template_kind === 'code' ||
      item.card_type === 'code' ||
      (item.starter_code && item.starter_code.trim()) ||
      (item.starter_tests && item.starter_tests.trim()) ||
      (item.reference_tests && item.reference_tests.trim()) ||
      (item.test_cases && item.test_cases.length > 0) ||
      (item.time_complexity && item.time_complexity.trim()) ||
      (item.space_complexity && item.space_complexity.trim()) ||
      (item.tags && (item.tags.includes('code') || item.tags.includes('coding'))) ||
      looksLikeCode(item.back)
  )
}

const TEST_HEADING_PATTERN = /(?:test\/|tests\/|\.test\.|\.spec\.|\bunit tests?\b|\breference tests?\b|\btest suite\b)/i
const TEST_CODE_PATTERN =
  /(?:from\s+['"](?:vitest|@ubccpsc\/210-toolkit|@jest\/globals)['"]|^\s*(?:describe|test|it)\s*\(|\bcheckExpect\s*\(|\bcheckError\s*\(|^\s*import\s+(?:unittest|pytest)\b|^\s*def\s+test_[a-zA-Z0-9_]+\s*\()/m

function parseFencedBlocksWithHeadings(text: string): Array<{ heading: string; code: string }> {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const blocks: Array<{ heading: string; code: string }> = []
  let lastHeading = ''
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    if (/^\s*#{1,6}\s+\S/.test(line)) {
      const stripped = line.replace(/^\s*#{1,6}\s+/, '').trim()
      const bt = stripped.match(/`([^`]+)`/)
      lastHeading = bt ? bt[1].trim() : stripped
      i++
      continue
    }
    const open = line.match(/^[ \t]*(`{3,}|~{3,})([a-zA-Z0-9_+#.-]*)[ \t]*$/)
    if (!open) {
      i++
      continue
    }
    const fenceChar = open[1][0]
    const fenceLen = open[1].length
    const lang = (open[2] || '').trim().toLowerCase()
    const codeLines: string[] = []
    i++
    while (i < lines.length) {
      const close = lines[i].match(/^[ \t]*(`{3,}|~{3,})[ \t]*$/)
      if (close && close[1][0] === fenceChar && close[1].length >= fenceLen) {
        i++
        break
      }
      codeLines.push(lines[i])
      i++
    }
    if (lang === 'markdown' || lang === 'md') continue
    const code = codeLines.join('\n').trim()
    if (code) blocks.push({ heading: lastHeading, code })
  }

  return blocks
}

export function extractReferenceTestsFromBack(raw?: string | null): string {
  if (!raw) return ''
  const blocks = parseFencedBlocksWithHeadings(raw)
  const testBlocks = blocks.filter(
    (b) => (b.heading && TEST_HEADING_PATTERN.test(b.heading)) || TEST_CODE_PATTERN.test(b.code)
  )
  if (testBlocks.length === 0) return ''
  if (testBlocks.length === 1) return testBlocks[0].code
  return testBlocks
    .map((b) => (b.heading ? `// === ${b.heading} ===\n${b.code}` : b.code))
    .join('\n\n')
}

export function extractCleanCode(raw?: string | null): string {
  if (!raw) return ''
  const trimmed = raw.trim()

  // Full-string code fence: ```lang\n<code>\n```
  const fenceMatch = trimmed.match(/^```(?:[a-zA-Z0-9_-]+)?\r?\n([\s\S]*?)\r?\n```$/)
  if (fenceMatch) {
    return fenceMatch[1].trim()
  }

  // Multi-block markdown (legacy cards): extract ONLY non-test implementation blocks
  const blocks = parseFencedBlocksWithHeadings(trimmed)
  if (blocks.length > 0) {
    const solBlocks = blocks.filter(
      (b) => !(b.heading && TEST_HEADING_PATTERN.test(b.heading)) && !TEST_CODE_PATTERN.test(b.code)
    )
    if (solBlocks.length === 1) return solBlocks[0].code
    if (solBlocks.length > 1) {
      return solBlocks
        .map((b) => (b.heading ? `// === ${b.heading} ===\n${b.code}` : b.code))
        .join('\n\n')
    }
    // Pure test-authoring card where every fenced block in back was tests
    if (blocks.length > 0 && solBlocks.length === 0) {
      return '// Implementation is provided unmodified.\n// See the Ref Tests tab for the completed reference test suite.'
    }
  }

  // Fallback for single embedded fence
  const embeddedMatch = trimmed.match(CODE_FENCE_REGEX)
  if (embeddedMatch && embeddedMatch[1].trim().length > trimmed.length * 0.4) {
    return embeddedMatch[1].trim()
  }

  return trimmed
}

export function detectCodeLanguage(
  code?: string | null,
  fallback: string = 'typescript'
): string {
  if (!code) return fallback
  const text = code.trim()

  // Markdown fence language hint
  const fenceMatch = text.match(/```([a-zA-Z0-9_-]+)/)
  if (fenceMatch) {
    const lang = fenceMatch[1].toLowerCase()
    if (lang === 'py' || lang === 'python' || lang === 'python3') return 'python'
    if (lang === 'ts' || lang === 'typescript') return 'typescript'
    if (lang === 'js' || lang === 'javascript') return 'javascript'
  }

  // Python heuristics
  if (
    /(?:^|\n)\s*def\s+\w+\s*\(/.test(text) ||
    /\b(elif|lambda|self)\b/.test(text) ||
    /(?:^|\n)\s*import\s+(?:math|collections|heapq|sys|os)\b/.test(text) ||
    /\bprint\(/.test(text)
  ) {
    return 'python'
  }

  // TypeScript heuristics
  if (
    /:\s*(?:number|string|boolean|void|any|Record<|Array<|Map<|Promise<)/.test(text) ||
    /\b(interface|type\s+\w+\s*=)/.test(text) ||
    /as\s+(?:const|string|number)/.test(text)
  ) {
    return 'typescript'
  }

  // JavaScript heuristics
  if (/\b(function|const|let|var)\b/.test(text)) {
    return fallback === 'python' ? 'typescript' : fallback
  }

  return fallback
}

export function calcEditorHeight(
  code: string,
  minH: number = 140,
  maxH: number = 460
): string {
  const lineCount = Math.max(code.split('\n').length, 1)
  return `${Math.max(minH, Math.min(maxH, lineCount * 24 + 32))}px`
}
