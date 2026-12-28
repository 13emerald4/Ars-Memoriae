/**
 * Pure, zero-dependency Neovim / Vim modal editing state machine for CodeEditor.
 *
 * Designed to preserve every existing Ars-Memoriae editor overlay (syntax
 * highlighting, diff segments, Logic Guard, Socratic line hints, floating
 * Ask LLM/Define pill, popout portals) while faithfully teaching daily-driver
 * Vim motions, operators, counts, text objects, visual modes, search, and ex commands.
 */

export type VimMode = 'NORMAL' | 'INSERT' | 'VISUAL' | 'V-LINE' | 'COMMAND'
export type VimOperator = 'd' | 'c' | 'y' | '>' | '<' | null
export type VimCommandKind = ':' | '/' | '?'

export interface VimRegister {
  text: string
  linewise: boolean
}

export interface VimHistoryEntry {
  text: string
  cursor: number
}

export interface VimFindChar {
  kind: 'f' | 'F' | 't' | 'T'
  char: string
}

export interface VimKeyEventInput {
  key: string
  ctrlKey?: boolean
  metaKey?: boolean
  altKey?: boolean
  shiftKey?: boolean
}

export interface VimSideEffect {
  type: 'write' | 'quit' | 'write_quit' | 'set_rnu' | 'toggle_coach' | 'open_nvim' | 'clear_search' | 'copy_register'
  value?: boolean | string
}

export interface VimState {
  mode: VimMode
  pendingOperator: VimOperator
  pendingPrefix: 'g' | 'r' | 'f' | 'F' | 't' | 'T' | 'i' | 'a' | null
  countBuffer: string
  commandKind: VimCommandKind
  commandBuffer: string
  searchQuery: string
  searchDirection: 1 | -1
  searchHighlightActive: boolean
  visualAnchor: number
  desiredCol: number | null
  register: VimRegister
  undoStack: VimHistoryEntry[]
  redoStack: VimHistoryEntry[]
  lastFind: VimFindChar | null
  statusMessage: string
  lastActionHint: string
  insertUndoPushed: boolean
  lastRepeatKeys: VimKeyEventInput[] | null
  recordingKeys: VimKeyEventInput[] | null
}

export interface VimStepResult {
  handled: boolean
  state: VimState
  text: string
  cursor: number
  selectionEnd: number
  sideEffects: VimSideEffect[]
}

const MAX_UNDO_HISTORY = 200
const INDENT_STR = '    '

export function createInitialVimState(): VimState {
  return {
    mode: 'NORMAL',
    pendingOperator: null,
    pendingPrefix: null,
    countBuffer: '',
    commandKind: ':',
    commandBuffer: '',
    searchQuery: '',
    searchDirection: 1,
    searchHighlightActive: false,
    visualAnchor: 0,
    desiredCol: null,
    register: { text: '', linewise: false },
    undoStack: [],
    redoStack: [],
    lastFind: null,
    statusMessage: '-- NORMAL --  Press i to insert, :help for keys',
    lastActionHint: '',
    insertUndoPushed: false,
    lastRepeatKeys: null,
    recordingKeys: null,
  }
}

export function getPendingKeysLabel(state: VimState): string {
  const op = state.pendingOperator ?? ''
  const pre = state.pendingPrefix ?? ''
  return `${state.countBuffer}${op}${pre}`
}

export function getLineBounds(text: string, offset: number): { start: number; end: number } {
  const safe = clamp(offset, 0, text.length)
  const start = text.lastIndexOf('\n', safe - 1) + 1
  const nl = text.indexOf('\n', safe)
  const end = nl === -1 ? text.length : nl
  return { start, end }
}

export function offsetToLineCol(text: string, offset: number): { line: number; col: number } {
  const safe = clamp(offset, 0, text.length)
  let line = 0
  let lastNl = -1
  for (let i = 0; i < safe; i++) {
    if (text.charCodeAt(i) === 10) {
      line++
      lastNl = i
    }
  }
  return { line, col: safe - lastNl - 1 }
}

export function lineColToOffset(text: string, targetLine: number, targetCol: number): number {
  const lines = text.split('\n')
  const lineIdx = clamp(targetLine, 0, lines.length - 1)
  let offset = 0
  for (let i = 0; i < lineIdx; i++) {
    offset += lines[i].length + 1
  }
  const maxCol = Math.max(0, lines[lineIdx].length)
  return offset + clamp(targetCol, 0, maxCol)
}

function clamp(v: number, min: number, max: number): number {
  return v < min ? min : v > max ? max : v
}

function clampNormalCursor(text: string, offset: number): number {
  if (text.length === 0) return 0
  const safe = clamp(offset, 0, text.length)
  const { start, end } = getLineBounds(text, safe)
  if (end === start) return start
  return Math.min(safe, end - 1)
}

function pushUndo(state: VimState, text: string, cursor: number): VimState {
  const top = state.undoStack[state.undoStack.length - 1]
  if (top && top.text === text) {
    return { ...state, redoStack: [] }
  }
  const nextStack =
    state.undoStack.length >= MAX_UNDO_HISTORY
      ? [...state.undoStack.slice(state.undoStack.length - MAX_UNDO_HISTORY + 1), { text, cursor }]
      : [...state.undoStack, { text, cursor }]
  return { ...state, undoStack: nextStack, redoStack: [] }
}

function isKeywordChar(ch: string): boolean {
  return /[a-zA-Z0-9_]/.test(ch)
}

function isWhitespace(ch: string): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r'
}

function charClass(ch: string, bigWord: boolean): 0 | 1 | 2 {
  if (isWhitespace(ch)) return 0
  if (bigWord) return 1
  return isKeywordChar(ch) ? 1 : 2
}

function findNextWordStart(text: string, pos: number, bigWord: boolean): number {
  const len = text.length
  if (pos >= len) return len
  let i = pos
  const startCls = charClass(text[i], bigWord)
  if (startCls !== 0) {
    while (i < len && charClass(text[i], bigWord) === startCls) i++
  }
  while (i < len && isWhitespace(text[i])) i++
  return i >= len ? Math.max(0, len - 1) : i
}

function findPrevWordStart(text: string, pos: number, bigWord: boolean): number {
  if (pos <= 0) return 0
  let i = pos - 1
  while (i > 0 && isWhitespace(text[i])) i--
  const cls = charClass(text[i], bigWord)
  while (i > 0 && charClass(text[i - 1], bigWord) === cls) i--
  return i
}

function findWordEnd(text: string, pos: number, bigWord: boolean): number {
  const len = text.length
  if (len === 0) return 0
  let i = Math.min(pos + 1, len - 1)
  while (i < len - 1 && isWhitespace(text[i])) i++
  const cls = charClass(text[i], bigWord)
  while (i < len - 1 && charClass(text[i + 1], bigWord) === cls) i++
  return i
}

function firstNonBlankOffset(text: string, offset: number): number {
  const { start, end } = getLineBounds(text, offset)
  let i = start
  while (i < end && (text[i] === ' ' || text[i] === '\t')) i++
  return i < end ? i : start
}

function findMatchingBracket(text: string, offset: number): number | null {
  const pairs: Record<string, string> = { '(': ')', '[': ']', '{': '}', ')': '(', ']': '[', '}': '{' }
  const openSet = new Set(['(', '[', '{'])
  const { end } = getLineBounds(text, offset)
  let idx = offset
  while (idx < end && !pairs[text[idx]]) idx++
  if (idx >= end) return null
  const ch = text[idx]
  const match = pairs[ch]
  const dir = openSet.has(ch) ? 1 : -1
  let depth = 0
  for (let i = idx; i >= 0 && i < text.length; i += dir) {
    if (text[i] === ch) depth++
    else if (text[i] === match) {
      depth--
      if (depth === 0) return i
    }
  }
  return null
}

function findCharOnLine(
  text: string,
  offset: number,
  target: string,
  kind: 'f' | 'F' | 't' | 'T',
  count: number,
): number | null {
  const { start, end } = getLineBounds(text, offset)
  const dir = kind === 'f' || kind === 't' ? 1 : -1
  let foundCount = 0
  let pos = offset + dir
  while (pos >= start && pos < end) {
    if (text[pos] === target) {
      foundCount++
      if (foundCount === count) {
        if (kind === 't') return Math.max(offset, pos - 1)
        if (kind === 'T') return Math.min(offset, pos + 1)
        return pos
      }
    }
    pos += dir
  }
  return null
}

function findParagraphOffset(text: string, offset: number, dir: 1 | -1, count: number): number {
  const lines = text.split('\n')
  let { line } = offsetToLineCol(text, offset)
  for (let c = 0; c < count; c++) {
    let i = line + dir
    while (i >= 0 && i < lines.length && lines[i].trim() === '') i += dir
    while (i >= 0 && i < lines.length && lines[i].trim() !== '') i += dir
    line = clamp(i, 0, lines.length - 1)
  }
  return lineColToOffset(text, line, 0)
}

function resolveTextObjectRange(
  text: string,
  offset: number,
  obj: string,
  around: boolean,
): { start: number; end: number } | null {
  if (obj === 'w' || obj === 'W') {
    const big = obj === 'W'
    if (text.length === 0) return null
    const idx = clamp(offset, 0, text.length - 1)
    const cls = charClass(text[idx], big)
    let start = idx
    let end = idx + 1
    while (start > 0 && charClass(text[start - 1], big) === cls) start--
    while (end < text.length && charClass(text[end], big) === cls) end++
    if (around) {
      if (cls !== 0) {
        let trailing = end
        while (trailing < text.length && (text[trailing] === ' ' || text[trailing] === '\t')) trailing++
        if (trailing > end) {
          end = trailing
        } else {
          while (start > 0 && (text[start - 1] === ' ' || text[start - 1] === '\t')) start--
        }
      }
    }
    return { start, end }
  }

  // Quote text objects on current line
  if (obj === '"' || obj === "'" || obj === '`') {
    const lineBounds = getLineBounds(text, offset)
    const line = text.slice(lineBounds.start, lineBounds.end)
    const rel = clamp(offset - lineBounds.start, 0, line.length)
    const positions: number[] = []
    for (let i = 0; i < line.length; i++) {
      if (line[i] === obj && (i === 0 || line[i - 1] !== '\\')) {
        positions.push(i)
      }
    }
    for (let p = 0; p + 1 < positions.length; p += 2) {
      const q1 = positions[p]
      const q2 = positions[p + 1]
      if (q2 >= rel) {
        return around
          ? { start: lineBounds.start + q1, end: lineBounds.start + q2 + 1 }
          : { start: lineBounds.start + q1 + 1, end: lineBounds.start + q2 }
      }
    }
    return null
  }

  // Delimiter pair text objects
  const pairMap: Record<string, [string, string]> = {
    '(': ['(', ')'],
    ')': ['(', ')'],
    b: ['(', ')'],
    '[': ['[', ']'],
    ']': ['[', ']'],
    '{': ['{', '}'],
    '}': ['{', '}'],
    B: ['{', '}'],
    '<': ['<', '>'],
    '>': ['<', '>'],
  }
  const pair = pairMap[obj]
  if (!pair) return null
  const [open, close] = pair

  let openIdx = -1
  let depth = 0
  for (let i = clamp(offset, 0, Math.max(0, text.length - 1)); i >= 0; i--) {
    const ch = text[i]
    if (ch === close && i !== offset) depth++
    else if (ch === open) {
      if (depth === 0) {
        openIdx = i
        break
      }
      depth--
    }
  }
  if (openIdx === -1) return null

  depth = 0
  let closeIdx = -1
  for (let i = openIdx + 1; i < text.length; i++) {
    const ch = text[i]
    if (ch === open) depth++
    else if (ch === close) {
      if (depth === 0) {
        closeIdx = i
        break
      }
      depth--
    }
  }
  if (closeIdx === -1) return null

  return around
    ? { start: openIdx, end: closeIdx + 1 }
    : { start: openIdx + 1, end: closeIdx }
}

function getLineSpan(text: string, startLine: number, lineCount: number): { start: number; end: number; includesTrailingNewline: boolean } {
  const lines = text.split('\n')
  const sLine = clamp(startLine, 0, lines.length - 1)
  const eLine = clamp(sLine + Math.max(1, lineCount) - 1, sLine, lines.length - 1)
  const start = lineColToOffset(text, sLine, 0)
  const endNoNl = lineColToOffset(text, eLine, lines[eLine].length)
  if (eLine < lines.length - 1) {
    return { start, end: endNoNl + 1, includesTrailingNewline: true }
  }
  if (sLine > 0) {
    return { start: start - 1, end: endNoNl, includesTrailingNewline: false }
  }
  return { start: 0, end: endNoNl, includesTrailingNewline: false }
}

function indentLines(text: string, startLine: number, endLine: number, direction: 1 | -1): { text: string; cursor: number } {
  const lines = text.split('\n')
  const s = clamp(startLine, 0, lines.length - 1)
  const e = clamp(endLine, s, lines.length - 1)
  for (let i = s; i <= e; i++) {
    if (direction === 1) {
      lines[i] = INDENT_STR + lines[i]
    } else if (lines[i].startsWith(INDENT_STR)) {
      lines[i] = lines[i].slice(INDENT_STR.length)
    } else {
      lines[i] = lines[i].replace(/^ {1,4}|\t/, '')
    }
  }
  const nextText = lines.join('\n')
  const cursor = firstNonBlankOffset(nextText, lineColToOffset(nextText, s, 0))
  return { text: nextText, cursor }
}

function findNextSearchMatch(text: string, query: string, fromOffset: number, direction: 1 | -1): number | null {
  if (!query) return null
  const hay = text.toLowerCase()
  const needle = query.toLowerCase()
  if (direction === 1) {
    let idx = hay.indexOf(needle, clamp(fromOffset + 1, 0, hay.length))
    if (idx === -1) idx = hay.indexOf(needle, 0)
    return idx === -1 ? null : idx
  }
  const before = hay.lastIndexOf(needle, Math.max(0, fromOffset - 1))
  if (before !== -1) return before
  const wrapped = hay.lastIndexOf(needle)
  return wrapped === -1 ? null : wrapped
}

function applyOperatorRange(
  state: VimState,
  text: string,
  cursor: number,
  operator: VimOperator,
  start: number,
  end: number,
  linewise: boolean,
  readOnly: boolean,
): VimStepResult {
  const lo = clamp(Math.min(start, end), 0, text.length)
  const hi = clamp(Math.max(start, end), 0, text.length)
  const sideEffects: VimSideEffect[] = []

  if (operator === 'y') {
    const yanked = text.slice(lo, hi)
    const lineNumCount = linewise ? Math.max(1, yanked.split('\n').length - (yanked.endsWith('\n') ? 1 : 0)) : 0
    const nextState: VimState = {
      ...state,
      mode: 'NORMAL',
      pendingOperator: null,
      pendingPrefix: null,
      countBuffer: '',
      register: { text: yanked, linewise },
      statusMessage: linewise
        ? `${lineNumCount} line${lineNumCount === 1 ? '' : 's'} yanked`
        : `${yanked.length} char${yanked.length === 1 ? '' : 's'} yanked`,
      lastActionHint: 'Press p to paste after, P to paste before',
    }
    sideEffects.push({ type: 'copy_register', value: yanked })
    const nextCursor = clampNormalCursor(text, lo)
    return { handled: true, state: nextState, text, cursor: nextCursor, selectionEnd: nextCursor, sideEffects }
  }

  if (readOnly) {
    return {
      handled: true,
      state: { ...state, mode: 'NORMAL', pendingOperator: null, pendingPrefix: null, countBuffer: '', statusMessage: 'Read-only buffer (motions/yank still work)' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects,
    }
  }

  if (operator === '>' || operator === '<') {
    const l1 = offsetToLineCol(text, lo).line
    const l2 = offsetToLineCol(text, Math.max(lo, hi - (linewise ? 1 : 0))).line
    const pushed = pushUndo(state, text, cursor)
    const indented = indentLines(text, l1, l2, operator === '>' ? 1 : -1)
    return {
      handled: true,
      state: {
        ...pushed,
        mode: 'NORMAL',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        desiredCol: null,
        statusMessage: `${operator === '>' ? 'Indented' : 'Dedented'} ${l2 - l1 + 1} line${l2 === l1 ? '' : 's'}`,
      },
      text: indented.text,
      cursor: indented.cursor,
      selectionEnd: indented.cursor,
      sideEffects,
    }
  }

  // Delete or Change
  const pushed = pushUndo(state, text, cursor)
  const deleted = text.slice(lo, hi)

  if (operator === 'c') {
    let nextText: string
    let nextCursor: number
    if (linewise) {
      const sLine = offsetToLineCol(text, lo).line
      const lines = text.split('\n')
      const eLine = offsetToLineCol(text, Math.max(lo, hi - 1)).line
      const indent = (lines[sLine] || '').match(/^\s*/)?.[0] ?? ''
      lines.splice(sLine, eLine - sLine + 1, indent)
      nextText = lines.join('\n')
      nextCursor = lineColToOffset(nextText, sLine, indent.length)
    } else {
      nextText = text.slice(0, lo) + text.slice(hi)
      nextCursor = lo
    }
    return {
      handled: true,
      state: {
        ...pushed,
        mode: 'INSERT',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        desiredCol: null,
        insertUndoPushed: true,
        register: { text: deleted, linewise },
        statusMessage: '-- INSERT --',
        lastActionHint: 'Press Esc to return to NORMAL',
      },
      text: nextText,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects,
    }
  }

  // operator === 'd'
  const nextText = text.slice(0, lo) + text.slice(hi)
  const nextCursor = linewise
    ? firstNonBlankOffset(nextText, clamp(lo, 0, nextText.length))
    : clampNormalCursor(nextText, lo)
  return {
    handled: true,
    state: {
      ...pushed,
      mode: 'NORMAL',
      pendingOperator: null,
      pendingPrefix: null,
      countBuffer: '',
      desiredCol: null,
      register: { text: deleted, linewise },
      statusMessage: linewise
        ? `Deleted line${deleted.includes('\n') ? 's' : ''}`
        : `Deleted ${deleted.length} char${deleted.length === 1 ? '' : 's'}`,
      lastActionHint: 'u to undo · p to put back',
    },
    text: nextText,
    cursor: nextCursor,
    selectionEnd: nextCursor,
    sideEffects,
  }
}

function getSelectionRange(mode: VimMode, text: string, anchor: number, cursor: number): { start: number; end: number; linewise: boolean } {
  if (mode === 'V-LINE') {
    const aLine = offsetToLineCol(text, anchor).line
    const cLine = offsetToLineCol(text, cursor).line
    const lo = Math.min(aLine, cLine)
    const hi = Math.max(aLine, cLine)
    const span = getLineSpan(text, lo, hi - lo + 1)
    return { start: span.start, end: span.end, linewise: true }
  }
  const lo = Math.min(anchor, cursor)
  const hi = Math.min(text.length, Math.max(anchor, cursor) + 1)
  return { start: lo, end: hi, linewise: false }
}

function executeExCommand(
  state: VimState,
  text: string,
  cursor: number,
  rawCmd: string,
  readOnly: boolean,
): VimStepResult {
  const cmd = rawCmd.trim()
  const base: VimState = {
    ...state,
    mode: 'NORMAL',
    commandBuffer: '',
    pendingOperator: null,
    pendingPrefix: null,
    countBuffer: '',
  }

  if (!cmd) {
    return { handled: true, state: { ...base, statusMessage: '-- NORMAL --' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
  }

  // :123 jump to line number
  if (/^\d+$/.test(cmd)) {
    const target = Math.max(1, parseInt(cmd, 10)) - 1
    const nextCursor = firstNonBlankOffset(text, lineColToOffset(text, target, 0))
    return {
      handled: true,
      state: { ...base, statusMessage: `Line ${target + 1}` },
      text,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  if (cmd === 'w' || cmd === 'write') {
    return {
      handled: true,
      state: { ...base, statusMessage: readOnly ? 'Read-only buffer' : 'Written & running tests…' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: readOnly ? [] : [{ type: 'write' }],
    }
  }
  if (cmd === 'q' || cmd === 'quit' || cmd === 'q!') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Vim mode turned off' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'quit' }],
    }
  }
  if (cmd === 'wq' || cmd === 'x') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Saved & exiting Vim mode' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'write_quit' }],
    }
  }
  if (cmd === 'noh' || cmd === 'nohlsearch') {
    return {
      handled: true,
      state: { ...base, searchHighlightActive: false, statusMessage: 'Search highlight cleared' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'clear_search' }],
    }
  }
  if (cmd === 'set rnu' || cmd === 'set relativenumber') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Relative line numbers ON' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'set_rnu', value: true }],
    }
  }
  if (cmd === 'set nornu' || cmd === 'set norelativenumber') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Relative line numbers OFF' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'set_rnu', value: false }],
    }
  }
  if (cmd === 'help' || cmd === 'h') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Cheat sheet toggled' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'toggle_coach', value: true }],
    }
  }
  if (cmd === 'nvim') {
    return {
      handled: true,
      state: { ...base, statusMessage: 'Opening current buffer in local nvim.exe…' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [{ type: 'open_nvim' }],
    }
  }

  return {
    handled: true,
    state: { ...base, statusMessage: `E492: Not an editor command: :${cmd}` },
    text,
    cursor,
    selectionEnd: cursor,
    sideEffects: [],
  }
}

export function stepVimKey(
  state: VimState,
  text: string,
  cursor: number,
  selectionEnd: number,
  event: VimKeyEventInput,
  options: { readOnly?: boolean } = {},
): VimStepResult {
  const readOnly = Boolean(options.readOnly)
  const key = event.key
  const ctrl = Boolean(event.ctrlKey)
  const meta = Boolean(event.metaKey)
  const alt = Boolean(event.altKey)

  // Always let Alt+* / Meta+* / Ctrl+Enter pass through so Ars-Memoriae shortcuts keep working.
  if (alt || meta || (ctrl && key === 'Enter')) {
    return { handled: false, state, text, cursor, selectionEnd, sideEffects: [] }
  }

  const isEscape = key === 'Escape' || (ctrl && key === '[')

  // ── INSERT MODE ──────────────────────────────────────────────────────────
  if (state.mode === 'INSERT') {
    if (isEscape) {
      const nextCursor = clampNormalCursor(text, Math.max(0, cursor - 1))
      const nextState: VimState = {
        ...state,
        mode: 'NORMAL',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        desiredCol: null,
        insertUndoPushed: false,
        statusMessage: '-- NORMAL --',
        lastActionHint: 'Motions: hjkl · w/b/e · 0/$ · gg/G · Edit: x/dd/ci"/u',
      }
      return { handled: true, state: nextState, text, cursor: nextCursor, selectionEnd: nextCursor, sideEffects: [] }
    }
    // Let normal typing, Tab, Enter, Backspace, arrows run natively in CodeEditor
    return { handled: false, state, text, cursor, selectionEnd, sideEffects: [] }
  }

  // ── COMMAND / SEARCH MODE ────────────────────────────────────────────────
  if (state.mode === 'COMMAND') {
    if (isEscape) {
      const nextCursor = clampNormalCursor(text, cursor)
      return {
        handled: true,
        state: { ...state, mode: 'NORMAL', commandBuffer: '', statusMessage: '-- NORMAL --' },
        text,
        cursor: nextCursor,
        selectionEnd: nextCursor,
        sideEffects: [],
      }
    }
    if (key === 'Backspace') {
      if (state.commandBuffer.length === 0) {
        return {
          handled: true,
          state: { ...state, mode: 'NORMAL', commandBuffer: '', statusMessage: '-- NORMAL --' },
          text,
          cursor,
          selectionEnd: cursor,
          sideEffects: [],
        }
      }
      return {
        handled: true,
        state: { ...state, commandBuffer: state.commandBuffer.slice(0, -1) },
        text,
        cursor,
        selectionEnd: cursor,
        sideEffects: [],
      }
    }
    if (key === 'Enter') {
      if (state.commandKind === ':') {
        return executeExCommand(state, text, cursor, state.commandBuffer, readOnly)
      }
      const query = state.commandBuffer
      const dir: 1 | -1 = state.commandKind === '/' ? 1 : -1
      const nextState: VimState = {
        ...state,
        mode: 'NORMAL',
        commandBuffer: '',
        searchQuery: query,
        searchDirection: dir,
        searchHighlightActive: Boolean(query),
      }
      if (!query) {
        return { handled: true, state: { ...nextState, statusMessage: '-- NORMAL --' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
      }
      const matchIdx = findNextSearchMatch(text, query, dir === 1 ? cursor - 1 : cursor + 1, dir)
      if (matchIdx === null) {
        return {
          handled: true,
          state: { ...nextState, statusMessage: `Pattern not found: ${query}` },
          text,
          cursor,
          selectionEnd: cursor,
          sideEffects: [],
        }
      }
      return {
        handled: true,
        state: { ...nextState, statusMessage: `${state.commandKind}${query}  (n next, N prev)` },
        text,
        cursor: matchIdx,
        selectionEnd: matchIdx,
        sideEffects: [],
      }
    }
    if (key.length === 1 && !ctrl) {
      return {
        handled: true,
        state: { ...state, commandBuffer: state.commandBuffer + key },
        text,
        cursor,
        selectionEnd: cursor,
        sideEffects: [],
      }
    }
    return { handled: true, state, text, cursor, selectionEnd: cursor, sideEffects: [] }
  }

  // ── IGNORE PURE MODIFIER KEYS ────────────────────────────────────────────
  if (key === 'Shift' || key === 'Control' || key === 'Alt' || key === 'Meta' || key === 'CapsLock') {
    return { handled: true, state, text, cursor, selectionEnd, sideEffects: [] }
  }

  // ── ESCAPE IN NORMAL / VISUAL ────────────────────────────────────────────
  if (isEscape) {
    const nextCursor = clampNormalCursor(text, cursor)
    return {
      handled: true,
      state: {
        ...state,
        mode: 'NORMAL',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        statusMessage: '-- NORMAL --',
      },
      text,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  // ── PENDING CHAR PREFIXES: r{c}, f{c}, F{c}, t{c}, T{c} ──────────────────
  if (state.pendingPrefix === 'r') {
    if (key.length !== 1) {
      return { handled: true, state: { ...state, pendingPrefix: null, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    if (readOnly) {
      return { handled: true, state: { ...state, pendingPrefix: null, countBuffer: '', statusMessage: 'Read-only buffer' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const count = state.countBuffer ? Math.max(1, parseInt(state.countBuffer, 10)) : 1
    const { end } = getLineBounds(text, cursor)
    const replaceLen = Math.min(count, Math.max(0, end - cursor))
    if (replaceLen === 0) {
      return { handled: true, state: { ...state, pendingPrefix: null, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const pushed = pushUndo(state, text, cursor)
    const nextText = text.slice(0, cursor) + key.repeat(replaceLen) + text.slice(cursor + replaceLen)
    const nextCursor = clampNormalCursor(nextText, cursor + replaceLen - 1)
    return {
      handled: true,
      state: { ...pushed, pendingPrefix: null, countBuffer: '', statusMessage: `Replaced ${replaceLen} char${replaceLen === 1 ? '' : 's'}` },
      text: nextText,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  if (state.pendingPrefix === 'f' || state.pendingPrefix === 'F' || state.pendingPrefix === 't' || state.pendingPrefix === 'T') {
    const kind = state.pendingPrefix
    if (key.length !== 1) {
      return { handled: true, state: { ...state, pendingPrefix: null, pendingOperator: null, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const count = state.countBuffer ? Math.max(1, parseInt(state.countBuffer, 10)) : 1
    const hit = findCharOnLine(text, cursor, key, kind, count)
    const nextStateBase: VimState = { ...state, pendingPrefix: null, lastFind: { kind, char: key } }
    if (hit === null) {
      return {
        handled: true,
        state: { ...nextStateBase, pendingOperator: null, countBuffer: '', statusMessage: `No '${key}' on line` },
        text,
        cursor,
        selectionEnd: cursor,
        sideEffects: [],
      }
    }
    if (state.pendingOperator) {
      const start = Math.min(cursor, hit)
      const end = kind === 'f' || kind === 't' ? Math.max(cursor, hit) + 1 : Math.max(cursor, hit)
      return applyOperatorRange(nextStateBase, text, cursor, state.pendingOperator, start, end, false, readOnly)
    }
    const selEnd = state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : hit
    return {
      handled: true,
      state: { ...nextStateBase, countBuffer: '', desiredCol: offsetToLineCol(text, hit).col, statusMessage: `${kind}${key}  (; repeat, , reverse)` },
      text,
      cursor: hit,
      selectionEnd: selEnd,
      sideEffects: [],
    }
  }

  // ── PENDING TEXT OBJECT PREFIX: i{obj} / a{obj} ──────────────────────────
  if (state.pendingPrefix === 'i' || state.pendingPrefix === 'a') {
    const around = state.pendingPrefix === 'a'
    const op = state.pendingOperator
    const range = resolveTextObjectRange(text, cursor, key, around)
    if (!range) {
      return {
        handled: true,
        state: { ...state, pendingPrefix: null, pendingOperator: null, countBuffer: '', statusMessage: `No '${around ? 'a' : 'i'}${key}' object at cursor` },
        text,
        cursor,
        selectionEnd: cursor,
        sideEffects: [],
      }
    }
    if (op) {
      return applyOperatorRange(state, text, cursor, op, range.start, range.end, false, readOnly)
    }
    // In Visual mode, select the text object
    const nextCursor = Math.max(range.start, range.end - 1)
    return {
      handled: true,
      state: {
        ...state,
        mode: 'VISUAL',
        visualAnchor: range.start,
        pendingPrefix: null,
        countBuffer: '',
        statusMessage: `-- VISUAL --  (${around ? 'a' : 'i'}${key})`,
      },
      text,
      cursor: nextCursor,
      selectionEnd: range.start,
      sideEffects: [],
    }
  }

  // ── PENDING 'g' PREFIX (gg) ──────────────────────────────────────────────
  if (state.pendingPrefix === 'g') {
    const op = state.pendingOperator
    const explicitCount = state.countBuffer ? Math.max(1, parseInt(state.countBuffer, 10)) : null
    if (key === 'g') {
      const targetLine = explicitCount ? explicitCount - 1 : 0
      const targetOffset = firstNonBlankOffset(text, lineColToOffset(text, targetLine, 0))
      if (op) {
        const l1 = offsetToLineCol(text, cursor).line
        const l2 = offsetToLineCol(text, targetOffset).line
        const span = getLineSpan(text, Math.min(l1, l2), Math.abs(l2 - l1) + 1)
        return applyOperatorRange(state, text, cursor, op, span.start, span.end, true, readOnly)
      }
      const selEnd = state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : targetOffset
      return {
        handled: true,
        state: { ...state, pendingPrefix: null, countBuffer: '', desiredCol: null, statusMessage: explicitCount ? `Line ${targetLine + 1}` : 'Top of file' },
        text,
        cursor: targetOffset,
        selectionEnd: selEnd,
        sideEffects: [],
      }
    }
    return {
      handled: true,
      state: { ...state, pendingPrefix: null, pendingOperator: null, countBuffer: '' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── CTRL+R (Redo), CTRL+D / CTRL+U (Half-page), CTRL+F / CTRL+B ──────────
  if (ctrl && key.toLowerCase() === 'r') {
    if (readOnly || state.redoStack.length === 0) {
      return { handled: true, state: { ...state, statusMessage: readOnly ? 'Read-only buffer' : 'Already at newest change' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const next = state.redoStack[state.redoStack.length - 1]
    const nextCursor = clampNormalCursor(next.text, next.cursor)
    return {
      handled: true,
      state: {
        ...state,
        undoStack: [...state.undoStack, { text, cursor }],
        redoStack: state.redoStack.slice(0, -1),
        statusMessage: 'Redone',
      },
      text: next.text,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  if (ctrl && (key === 'd' || key === 'u')) {
    const dir = key === 'd' ? 1 : -1
    const lines = text.split('\n')
    const { line, col } = offsetToLineCol(text, cursor)
    const nextLine = clamp(line + dir * 10, 0, lines.length - 1)
    const nextCursor = clampNormalCursor(text, lineColToOffset(text, nextLine, state.desiredCol ?? col))
    return {
      handled: true,
      state: { ...state, countBuffer: '', statusMessage: `Line ${nextLine + 1}` },
      text,
      cursor: nextCursor,
      selectionEnd: state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : nextCursor,
      sideEffects: [],
    }
  }

  // ── NUMERIC COUNT PREFIX (1-9, or 0 when countBuffer non-empty) ──────────
  if (/^[1-9]$/.test(key) || (key === '0' && state.countBuffer.length > 0)) {
    return {
      handled: true,
      state: { ...state, countBuffer: state.countBuffer + key },
      text,
      cursor,
      selectionEnd: state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : cursor,
      sideEffects: [],
    }
  }

  const count = state.countBuffer ? Math.max(1, parseInt(state.countBuffer, 10)) : 1
  const hasExplicitCount = state.countBuffer.length > 0

  // ── VISUAL MODE ACTIONS ──────────────────────────────────────────────────
  if ((state.mode === 'VISUAL' || state.mode === 'V-LINE') && !state.pendingOperator) {
    if (key === 'd' || key === 'x' || key === 'c' || key === 'y' || key === '>' || key === '<') {
      const op: VimOperator = key === 'x' ? 'd' : key
      const sel = getSelectionRange(state.mode, text, state.visualAnchor, cursor)
      return applyOperatorRange(state, text, cursor, op, sel.start, sel.end, sel.linewise, readOnly)
    }
    if (key === 'v' && state.mode === 'VISUAL') {
      return { handled: true, state: { ...state, mode: 'NORMAL', countBuffer: '', statusMessage: '-- NORMAL --' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    if (key === 'V' && state.mode === 'V-LINE') {
      return { handled: true, state: { ...state, mode: 'NORMAL', countBuffer: '', statusMessage: '-- NORMAL --' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    if (key === 'v') {
      return { handled: true, state: { ...state, mode: 'VISUAL', countBuffer: '', statusMessage: '-- VISUAL --' }, text, cursor, selectionEnd: state.visualAnchor, sideEffects: [] }
    }
    if (key === 'V') {
      return { handled: true, state: { ...state, mode: 'V-LINE', countBuffer: '', statusMessage: '-- VISUAL LINE --' }, text, cursor, selectionEnd: state.visualAnchor, sideEffects: [] }
    }
    if (key === 'i' || key === 'a') {
      return {
        handled: true,
        state: { ...state, pendingPrefix: key, statusMessage: `${key}_` },
        text,
        cursor,
        selectionEnd: state.visualAnchor,
        sideEffects: [],
      }
    }
    if (key === 'o') {
      return {
        handled: true,
        state: { ...state, visualAnchor: cursor, countBuffer: '' },
        text,
        cursor: state.visualAnchor,
        selectionEnd: cursor,
        sideEffects: [],
      }
    }
  }

  // ── DOUBLE OPERATOR: dd, yy, cc, >>, << ──────────────────────────────────
  if (state.pendingOperator && key === state.pendingOperator) {
    const curLine = offsetToLineCol(text, cursor).line
    const span = getLineSpan(text, curLine, count)
    return applyOperatorRange(state, text, cursor, state.pendingOperator, span.start, span.end, true, readOnly)
  }

  // ── OPERATOR + TEXT OBJECT PREFIX: diw, ci", ya(, etc. ───────────────────
  if (state.pendingOperator && (key === 'i' || key === 'a')) {
    return {
      handled: true,
      state: { ...state, pendingPrefix: key },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── MOTIONS (used standalone, in Visual mode, or with Pending Operator) ──
  const resolveMotion = (): { target: number; inclusive: boolean; linewise: boolean } | null => {
    const { line, col } = offsetToLineCol(text, cursor)
    const lines = text.split('\n')

    switch (key) {
      case 'h':
      case 'ArrowLeft': {
        const { start } = getLineBounds(text, cursor)
        return { target: Math.max(start, cursor - count), inclusive: false, linewise: false }
      }
      case 'l':
      case 'ArrowRight': {
        const { end } = getLineBounds(text, cursor)
        const maxPos = state.pendingOperator ? end : Math.max(0, end - 1)
        return { target: Math.min(maxPos, cursor + count), inclusive: false, linewise: false }
      }
      case 'j':
      case 'ArrowDown': {
        const nextLine = clamp(line + count, 0, lines.length - 1)
        const dc = state.desiredCol ?? col
        const target = lineColToOffset(text, nextLine, dc)
        return { target: state.pendingOperator ? target : clampNormalCursor(text, target), inclusive: true, linewise: true }
      }
      case 'k':
      case 'ArrowUp': {
        const nextLine = clamp(line - count, 0, lines.length - 1)
        const dc = state.desiredCol ?? col
        const target = lineColToOffset(text, nextLine, dc)
        return { target: state.pendingOperator ? target : clampNormalCursor(text, target), inclusive: true, linewise: true }
      }
      case 'w':
      case 'W': {
        let p = cursor
        for (let i = 0; i < count; i++) p = findNextWordStart(text, p, key === 'W')
        return { target: p, inclusive: false, linewise: false }
      }
      case 'b':
      case 'B': {
        let p = cursor
        for (let i = 0; i < count; i++) p = findPrevWordStart(text, p, key === 'B')
        return { target: p, inclusive: false, linewise: false }
      }
      case 'e':
      case 'E': {
        let p = cursor
        for (let i = 0; i < count; i++) p = findWordEnd(text, p, key === 'E')
        return { target: p, inclusive: true, linewise: false }
      }
      case '0': {
        return { target: getLineBounds(text, cursor).start, inclusive: false, linewise: false }
      }
      case '^':
      case '_': {
        return { target: firstNonBlankOffset(text, cursor), inclusive: false, linewise: false }
      }
      case '$': {
        const { end } = getLineBounds(text, cursor)
        return { target: state.pendingOperator ? end : Math.max(getLineBounds(text, cursor).start, end - 1), inclusive: false, linewise: false }
      }
      case 'G': {
        const targetLine = hasExplicitCount ? clamp(count - 1, 0, lines.length - 1) : lines.length - 1
        return { target: firstNonBlankOffset(text, lineColToOffset(text, targetLine, 0)), inclusive: true, linewise: true }
      }
      case '{': {
        return { target: findParagraphOffset(text, cursor, -1, count), inclusive: true, linewise: true }
      }
      case '}': {
        return { target: findParagraphOffset(text, cursor, 1, count), inclusive: true, linewise: true }
      }
      case '%': {
        const m = findMatchingBracket(text, cursor)
        return m === null ? null : { target: m, inclusive: true, linewise: false }
      }
      case ';':
      case ',': {
        if (!state.lastFind) return null
        const revMap: Record<'f' | 'F' | 't' | 'T', 'f' | 'F' | 't' | 'T'> = { f: 'F', F: 'f', t: 'T', T: 't' }
        const kind = key === ';' ? state.lastFind.kind : revMap[state.lastFind.kind]
        const hit = findCharOnLine(text, cursor, state.lastFind.char, kind, count)
        return hit === null ? null : { target: hit, inclusive: true, linewise: false }
      }
      case 'n':
      case 'N': {
        if (!state.searchQuery) return null
        const dir: 1 | -1 = key === 'n' ? state.searchDirection : (state.searchDirection === 1 ? -1 : 1)
        const hit = findNextSearchMatch(text, state.searchQuery, cursor, dir)
        return hit === null ? null : { target: hit, inclusive: false, linewise: false }
      }
      default:
        return null
    }
  }

  const motion = resolveMotion()
  if (motion) {
    if (state.pendingOperator) {
      if (motion.linewise) {
        const l1 = offsetToLineCol(text, cursor).line
        const l2 = offsetToLineCol(text, motion.target).line
        const span = getLineSpan(text, Math.min(l1, l2), Math.abs(l2 - l1) + 1)
        return applyOperatorRange(state, text, cursor, state.pendingOperator, span.start, span.end, true, readOnly)
      }
      const lo = Math.min(cursor, motion.target)
      const hi = Math.max(cursor, motion.target) + (motion.inclusive ? 1 : 0)
      return applyOperatorRange(state, text, cursor, state.pendingOperator, lo, hi, false, readOnly)
    }

    const preserveDesired = key === 'j' || key === 'k' || key === 'ArrowDown' || key === 'ArrowUp'
    const nextDesired = preserveDesired
      ? (state.desiredCol ?? offsetToLineCol(text, cursor).col)
      : key === '$'
      ? 999999
      : offsetToLineCol(text, motion.target).col

    const selEnd = state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : motion.target
    return {
      handled: true,
      state: { ...state, countBuffer: '', desiredCol: nextDesired },
      text,
      cursor: motion.target,
      selectionEnd: selEnd,
      sideEffects: [],
    }
  }

  // ── PREFIXES: g, f, F, t, T, r ───────────────────────────────────────────
  if (key === 'g' || key === 'f' || key === 'F' || key === 't' || key === 'T') {
    return {
      handled: true,
      state: { ...state, pendingPrefix: key },
      text,
      cursor,
      selectionEnd: state.mode === 'VISUAL' || state.mode === 'V-LINE' ? state.visualAnchor : cursor,
      sideEffects: [],
    }
  }
  if (key === 'r' && !state.pendingOperator) {
    return {
      handled: true,
      state: { ...state, pendingPrefix: 'r' },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── OPERATORS: d, c, y, >, < ─────────────────────────────────────────────
  if (key === 'd' || key === 'c' || key === 'y' || key === '>' || key === '<') {
    return {
      handled: true,
      state: { ...state, pendingOperator: key },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── COMMAND & SEARCH ENTRY ───────────────────────────────────────────────
  if (key === ':' || key === '/' || key === '?') {
    return {
      handled: true,
      state: {
        ...state,
        mode: 'COMMAND',
        commandKind: key,
        commandBuffer: '',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
      },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── VISUAL MODE ENTRY ────────────────────────────────────────────────────
  if (key === 'v' || key === 'V') {
    return {
      handled: true,
      state: {
        ...state,
        mode: key === 'v' ? 'VISUAL' : 'V-LINE',
        visualAnchor: cursor,
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        statusMessage: key === 'v' ? '-- VISUAL --  (d/y/c/i"/iw/Esc)' : '-- VISUAL LINE --  (d/y/</>/Esc)',
      },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  // ── INSERT ENTRY: i, a, I, A, o, O ───────────────────────────────────────
  if (key === 'i' || key === 'a' || key === 'I' || key === 'A' || key === 'o' || key === 'O') {
    if (readOnly) {
      return { handled: true, state: { ...state, statusMessage: 'Read-only buffer (motions/yank still work)' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const pushed = pushUndo(state, text, cursor)
    const { start, end } = getLineBounds(text, cursor)
    let nextText = text
    let nextCursor = cursor
    if (key === 'a') {
      nextCursor = Math.min(end, cursor + 1)
    } else if (key === 'I') {
      nextCursor = firstNonBlankOffset(text, cursor)
    } else if (key === 'A') {
      nextCursor = end
    } else if (key === 'o') {
      const curLine = text.slice(start, end)
      let indent = curLine.match(/^\s*/)?.[0] ?? ''
      if (curLine.trimEnd().endsWith(':') || curLine.trimEnd().endsWith('{')) indent += INDENT_STR
      nextText = text.slice(0, end) + '\n' + indent + text.slice(end)
      nextCursor = end + 1 + indent.length
    } else if (key === 'O') {
      const curLine = text.slice(start, end)
      const indent = curLine.match(/^\s*/)?.[0] ?? ''
      nextText = text.slice(0, start) + indent + '\n' + text.slice(start)
      nextCursor = start + indent.length
    }
    return {
      handled: true,
      state: {
        ...pushed,
        mode: 'INSERT',
        pendingOperator: null,
        pendingPrefix: null,
        countBuffer: '',
        desiredCol: null,
        insertUndoPushed: true,
        statusMessage: '-- INSERT --',
        lastActionHint: 'Press Esc to return to NORMAL',
      },
      text: nextText,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  // ── SINGLE-KEY EDITS: x, X, s, S, D, C, Y, J, ~, p, P, u ─────────────────
  if (key === 'u') {
    if (readOnly || state.undoStack.length === 0) {
      return { handled: true, state: { ...state, statusMessage: readOnly ? 'Read-only buffer' : 'Already at oldest change' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    }
    const prev = state.undoStack[state.undoStack.length - 1]
    const nextCursor = clampNormalCursor(prev.text, prev.cursor)
    return {
      handled: true,
      state: {
        ...state,
        undoStack: state.undoStack.slice(0, -1),
        redoStack: [...state.redoStack, { text, cursor }],
        countBuffer: '',
        statusMessage: 'Undone',
      },
      text: prev.text,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  if (key === 'Y') {
    const curLine = offsetToLineCol(text, cursor).line
    const span = getLineSpan(text, curLine, count)
    return applyOperatorRange(state, text, cursor, 'y', span.start, span.end, true, readOnly)
  }

  if (key === 'D') {
    const { end } = getLineBounds(text, cursor)
    return applyOperatorRange(state, text, cursor, 'd', cursor, end, false, readOnly)
  }

  if (key === 'C') {
    const { end } = getLineBounds(text, cursor)
    return applyOperatorRange(state, text, cursor, 'c', cursor, end, false, readOnly)
  }

  if (key === 'x') {
    const { end } = getLineBounds(text, cursor)
    if (end <= cursor) return { handled: true, state: { ...state, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    return applyOperatorRange(state, text, cursor, 'd', cursor, Math.min(end, cursor + count), false, readOnly)
  }

  if (key === 'X') {
    const { start } = getLineBounds(text, cursor)
    if (cursor <= start) return { handled: true, state: { ...state, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    return applyOperatorRange(state, text, cursor, 'd', Math.max(start, cursor - count), cursor, false, readOnly)
  }

  if (key === 's') {
    const { end } = getLineBounds(text, cursor)
    return applyOperatorRange(state, text, cursor, 'c', cursor, Math.min(end, cursor + count), false, readOnly)
  }

  if (key === 'S') {
    const curLine = offsetToLineCol(text, cursor).line
    const span = getLineSpan(text, curLine, count)
    return applyOperatorRange(state, text, cursor, 'c', span.start, span.end, true, readOnly)
  }

  if (key === '~') {
    if (readOnly) return { handled: true, state: { ...state, statusMessage: 'Read-only buffer' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    const { end } = getLineBounds(text, cursor)
    const len = Math.min(count, Math.max(0, end - cursor))
    if (len === 0) return { handled: true, state, text, cursor, selectionEnd: cursor, sideEffects: [] }
    const flipped = text
      .slice(cursor, cursor + len)
      .split('')
      .map((ch) => (ch === ch.toLowerCase() ? ch.toUpperCase() : ch.toLowerCase()))
      .join('')
    const pushed = pushUndo(state, text, cursor)
    const nextText = text.slice(0, cursor) + flipped + text.slice(cursor + len)
    const nextCursor = clampNormalCursor(nextText, cursor + len)
    return {
      handled: true,
      state: { ...pushed, countBuffer: '' },
      text: nextText,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  if (key === 'J') {
    if (readOnly) return { handled: true, state: { ...state, statusMessage: 'Read-only buffer' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    const { end } = getLineBounds(text, cursor)
    if (end >= text.length) return { handled: true, state: { ...state, countBuffer: '' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    const nextLineBounds = getLineBounds(text, end + 1)
    const nextTrimmed = text.slice(nextLineBounds.start, nextLineBounds.end).trimStart()
    const pushed = pushUndo(state, text, cursor)
    const glue = text[end - 1] === ' ' || nextTrimmed.length === 0 ? '' : ' '
    const nextText = text.slice(0, end) + glue + nextTrimmed + text.slice(nextLineBounds.end)
    return {
      handled: true,
      state: { ...pushed, countBuffer: '', statusMessage: 'Joined lines' },
      text: nextText,
      cursor: end,
      selectionEnd: end,
      sideEffects: [],
    }
  }

  if (key === 'p' || key === 'P') {
    if (readOnly) return { handled: true, state: { ...state, statusMessage: 'Read-only buffer' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    if (!state.register.text) return { handled: true, state: { ...state, statusMessage: 'Register empty' }, text, cursor, selectionEnd: cursor, sideEffects: [] }
    const pushed = pushUndo(state, text, cursor)
    const payload = state.register.text.repeat(count)
    if (state.register.linewise) {
      const cleanLines = payload.replace(/^\n/, '').replace(/\n$/, '')
      const { start, end } = getLineBounds(text, cursor)
      if (key === 'p') {
        const nextText = text.slice(0, end) + '\n' + cleanLines + text.slice(end)
        const nextCursor = firstNonBlankOffset(nextText, end + 1)
        return { handled: true, state: { ...pushed, countBuffer: '', statusMessage: 'Pasted below' }, text: nextText, cursor: nextCursor, selectionEnd: nextCursor, sideEffects: [] }
      }
      const nextText = text.slice(0, start) + cleanLines + '\n' + text.slice(start)
      const nextCursor = firstNonBlankOffset(nextText, start)
      return { handled: true, state: { ...pushed, countBuffer: '', statusMessage: 'Pasted above' }, text: nextText, cursor: nextCursor, selectionEnd: nextCursor, sideEffects: [] }
    }
    const { end } = getLineBounds(text, cursor)
    const insertAt = key === 'p' ? Math.min(end, cursor + 1) : cursor
    const nextText = text.slice(0, insertAt) + payload + text.slice(insertAt)
    const nextCursor = clampNormalCursor(nextText, insertAt + payload.length - 1)
    return {
      handled: true,
      state: { ...pushed, countBuffer: '', statusMessage: 'Pasted' },
      text: nextText,
      cursor: nextCursor,
      selectionEnd: nextCursor,
      sideEffects: [],
    }
  }

  // Swallow stray unmodified printable keys in NORMAL mode so you don't accidentally type letters while practicing!
  if (!ctrl && key.length === 1) {
    return {
      handled: true,
      state: { ...state, pendingOperator: null, pendingPrefix: null, countBuffer: '', statusMessage: `Unmapped in NORMAL: '${key}'` },
      text,
      cursor,
      selectionEnd: cursor,
      sideEffects: [],
    }
  }

  return { handled: false, state, text, cursor, selectionEnd, sideEffects: [] }
}
