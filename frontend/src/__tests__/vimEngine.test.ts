import { describe, expect, it } from 'vitest'
import { createInitialVimState, stepVimKey, type VimState } from '../utils/vimEngine'

function runKeys(
  text: string,
  cursor: number,
  keys: Array<string | { key: string; ctrlKey?: boolean; altKey?: boolean; metaKey?: boolean; shiftKey?: boolean }>,
  opts: { readOnly?: boolean; state?: VimState } = {},
) {
  let state = opts.state ?? createInitialVimState()
  let curText = text
  let curPos = cursor
  let selEnd = cursor
  const sideEffects: Array<{ type: string; value?: boolean | string }> = []
  let lastHandled = false

  for (const k of keys) {
    const ev = typeof k === 'string' ? { key: k } : k
    const res = stepVimKey(state, curText, curPos, selEnd, ev, { readOnly: opts.readOnly })
    lastHandled = res.handled
    state = res.state
    curText = res.text
    curPos = res.cursor
    selEnd = res.selectionEnd
    sideEffects.push(...res.sideEffects)
  }
  return { state, text: curText, cursor: curPos, selectionEnd: selEnd, sideEffects, lastHandled }
}

describe('vimEngine', () => {
  it('supports basic hjkl, w/b/e, 0/^/$, gg/G and numeric counts', () => {
    const doc = '  alpha beta\ngamma delta\nomega'
    expect(runKeys(doc, 2, ['w']).cursor).toBe(8) // 'beta'
    expect(runKeys(doc, 8, ['b']).cursor).toBe(2) // 'alpha'
    expect(runKeys(doc, 2, ['e']).cursor).toBe(6) // end of 'alpha'
    expect(runKeys(doc, 8, ['0']).cursor).toBe(0)
    expect(runKeys(doc, 0, ['^']).cursor).toBe(2)
    expect(runKeys(doc, 2, ['$']).cursor).toBe(11)
    expect(runKeys(doc, 0, ['2', 'j']).cursor).toBe(25) // line 3 'omega'
    expect(runKeys(doc, 26, ['g', 'g']).cursor).toBe(2) // first non-blank on line 1
    expect(runKeys(doc, 0, ['G']).cursor).toBe(25) // line 3 start
    expect(runKeys(doc, 0, ['2', 'G']).cursor).toBe(13) // line 2 start
  })

  it('handles dd, yy, p, P, undo, and redo cleanly', () => {
    const doc = 'line1\nline2\nline3'
    const del = runKeys(doc, 6, ['d', 'd'])
    expect(del.text).toBe('line1\nline3')
    expect(del.state.register).toEqual({ text: 'line2\n', linewise: true })

    const pasted = runKeys(del.text, del.cursor, ['p'], { state: del.state })
    expect(pasted.text).toBe('line1\nline3\nline2')

    const undone = runKeys(pasted.text, pasted.cursor, ['u'], { state: pasted.state })
    expect(undone.text).toBe('line1\nline3')

    const redone = runKeys(undone.text, undone.cursor, [{ key: 'r', ctrlKey: true }], { state: undone.state })
    expect(redone.text).toBe('line1\nline3\nline2')
  })

  it('supports text objects ci", diw, and ya(', () => {
    const quoted = 'const msg = "hello world"'
    const ci = runKeys(quoted, 15, ['c', 'i', '"'])
    expect(ci.text).toBe('const msg = ""')
    expect(ci.cursor).toBe(13)
    expect(ci.state.mode).toBe('INSERT')

    const diw = runKeys('foo bar baz', 5, ['d', 'i', 'w'])
    expect(diw.text).toBe('foo  baz')

    const ya = runKeys('fn(a, b)', 4, ['y', 'a', '('])
    expect(ya.state.register.text).toBe('(a, b)')
    expect(ya.sideEffects.some((s) => s.type === 'copy_register')).toBe(true)
  })

  it('supports f/t character search, ; repeat, and % bracket matching', () => {
    const line = 'arr[i] = fn(x, y)'
    const f1 = runKeys(line, 0, ['f', 'x'])
    expect(f1.cursor).toBe(12)
    expect(runKeys(line, 0, ['t', '(']).cursor).toBe(10)
    expect(runKeys(line, 11, ['%']).cursor).toBe(16)
    expect(runKeys(line, 16, ['%']).cursor).toBe(11)

    const rep = runKeys('a,b,c', 0, ['f', ',', ';'])
    expect(rep.cursor).toBe(3)
  })

  it('supports VISUAL and V-LINE selection deletion/yanking', () => {
    const doc = 'one two\nthree four'
    const vis = runKeys(doc, 0, ['v', 'e', 'd'])
    expect(vis.text).toBe(' two\nthree four')

    const vline = runKeys(doc, 0, ['V', 'y'])
    expect(vline.state.register).toEqual({ text: 'one two\n', linewise: true })
  })

  it('executes ex commands (:w, :q, :set nornu, :2, :nvim) and /search', () => {
    const doc = 'alpha\nbeta\ngamma\nbeta2'
    const w = runKeys(doc, 0, [':', 'w', 'Enter'])
    expect(w.sideEffects).toEqual([{ type: 'write' }])

    const q = runKeys(doc, 0, [':', 'q', 'Enter'])
    expect(q.sideEffects).toEqual([{ type: 'quit' }])

    const rnu = runKeys(doc, 0, [':', 's', 'e', 't', ' ', 'n', 'o', 'r', 'n', 'u', 'Enter'])
    expect(rnu.sideEffects).toEqual([{ type: 'set_rnu', value: false }])

    const jump = runKeys(doc, 0, [':', '3', 'Enter'])
    expect(jump.cursor).toBe(11) // 'gamma'

    const nvim = runKeys(doc, 0, [':', 'n', 'v', 'i', 'm', 'Enter'])
    expect(nvim.sideEffects).toEqual([{ type: 'open_nvim' }])

    const search = runKeys(doc, 0, ['/', 'b', 'e', 't', 'a', 'Enter'])
    expect(search.cursor).toBe(6)
    const next = runKeys(doc, search.cursor, ['n'], { state: search.state })
    expect(next.cursor).toBe(17)
  })

  it('blocks mutations in readOnly mode while keeping motions and yank working', () => {
    const doc = 'def solve(x):\n    return x'
    const del = runKeys(doc, 0, ['d', 'd'], { readOnly: true })
    expect(del.text).toBe(doc)
    const yank = runKeys(doc, 0, ['y', 'y'], { readOnly: true })
    expect(yank.state.register.text).toBe('def solve(x):\n')
  })

  it('passes Alt+*, Meta+*, and Ctrl+Enter straight through to Ars-Memoriae', () => {
    expect(runKeys('abc', 0, [{ key: 'h', altKey: true }]).lastHandled).toBe(false)
    expect(runKeys('abc', 0, [{ key: 'Enter', ctrlKey: true }]).lastHandled).toBe(false)
    expect(runKeys('abc', 0, [{ key: 'v', metaKey: true }]).lastHandled).toBe(false)
  })
})
