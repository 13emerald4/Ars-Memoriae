import { describe, expect, it } from 'vitest'
import { parseMarkdownSegments } from '../components/RichText'

describe('parseMarkdownSegments', () => {
  it('unwraps 4-backtick markdown fences without splitting on inner 3-backtick code blocks', () => {
    const sample = [
      '## 2. Workspace README.md',
      '',
      '````markdown',
      '# Activity Tasks',
      '',
      '> As an instructor, I want grades clamped.',
      '',
      '```ts',
      'gradeToLetter(88) -> "A"',
      'gradeToLetter(35) -> "F"',
      '```',
      '',
      '**Done when:** all boundaries pass.',
      '````',
      '',
      '## 3. Starter file',
      '',
      '```ts',
      'export function gradeToLetter(grade: number): string {',
      '  return ""',
      '}',
      '```',
    ].join('\n')

    const segments = parseMarkdownSegments(sample, 'typescript')

    expect(segments).toEqual([
      {
        type: 'prose',
        content: [
          '## 2. Workspace README.md',
          '',
          '# Activity Tasks',
          '',
          '> As an instructor, I want grades clamped.',
        ].join('\n'),
      },
      {
        type: 'code',
        lang: 'typescript',
        rawLang: 'ts',
        content: 'gradeToLetter(88) -> "A"\ngradeToLetter(35) -> "F"',
      },
      {
        type: 'prose',
        content: '**Done when:** all boundaries pass.\n\n## 3. Starter file',
      },
      {
        type: 'code',
        lang: 'typescript',
        rawLang: 'ts',
        content: 'export function gradeToLetter(grade: number): string {\n  return ""\n}',
      },
    ])
  })

  it('keeps non-markdown fenced blocks intact even when they contain inner 3-backtick strings', () => {
    const sample = [
      '````ts',
      'const doc = `',
      '```',
      'inner',
      '```',
      '`',
      '````',
    ].join('\n')

    const segments = parseMarkdownSegments(sample)
    expect(segments).toHaveLength(1)
    expect(segments[0]).toEqual({
      type: 'code',
      lang: 'typescript',
      rawLang: 'ts',
      content: 'const doc = `\n```\ninner\n```\n`',
    })
  })

  it('handles unclosed fences gracefully without dropping trailing code', () => {
    const sample = 'Intro\n\n```py\ndef f(x):\n    return x + 1'
    const segments = parseMarkdownSegments(sample)
    expect(segments).toEqual([
      { type: 'prose', content: 'Intro' },
      { type: 'code', lang: 'python', rawLang: 'py', content: 'def f(x):\n    return x + 1' },
    ])
  })
})
