import { describe, expect, it } from 'vitest'
import {
  DEFAULT_WORKBENCH_LAYOUT,
  WORKBENCH_BOUNDS,
  applyClassicCardHeightResize,
  applyClassicCardWidthResize,
  applyConsoleBottomResize,
  applyConsoleHeightResize,
  applyConsoleWidthResize,
  applyEditorHeightResize,
  applyLexiconHeightResize,
  applyLexiconWidthDelta,
  applyLexiconWidthResize,
  applyMainResize,
  applyPopoutProblemWidthResize,
  applyProblemHeightResize,
  applyTiledResize,
  LEXICON_COLLAPSE_OVERSHOOT_PX,
  lexiconRightEdgeDragCollapses,
  parseLayoutState,
} from '../hooks/useWorkbenchLayout'

describe('lexicon right-edge drag', () => {
  it('narrows first and folds only after overshooting the minimum width', () => {
    const min = WORKBENCH_BOUNDS.lexiconWidth.min
    // 300px wide: 140px of narrowing room before the overshoot counts.
    expect(lexiconRightEdgeDragCollapses(300, 100)).toBe(false)
    expect(lexiconRightEdgeDragCollapses(300, 300 - min + LEXICON_COLLAPSE_OVERSHOOT_PX)).toBe(false)
    expect(lexiconRightEdgeDragCollapses(300, 300 - min + LEXICON_COLLAPSE_OVERSHOOT_PX + 1)).toBe(true)
    // Already at minimum: only the overshoot is needed.
    expect(lexiconRightEdgeDragCollapses(min, LEXICON_COLLAPSE_OVERSHOOT_PX + 1)).toBe(true)
    // Dragging left never folds it.
    expect(lexiconRightEdgeDragCollapses(300, -500)).toBe(false)
  })

  it('persists the hidden flag and defaults it to visible', () => {
    expect(DEFAULT_WORKBENCH_LAYOUT.lexiconHidden).toBe(false)
    expect(parseLayoutState(JSON.stringify({ lexiconHidden: true })).lexiconHidden).toBe(true)
    expect(parseLayoutState(JSON.stringify({ lexiconHidden: 'yes' })).lexiconHidden).toBe(false)
    expect(parseLayoutState(JSON.stringify({})).lexiconHidden).toBe(false)
  })
})
import {
  DEFAULT_SPLIT_PANE_LAYOUT,
  SPLIT_PANE_BOUNDS,
  parseSplitPaneLayout,
} from '../hooks/useSplitPaneLayout'

describe('useWorkbenchLayout pure reducers & parsing', () => {
  it('enforces wide customization bounds across all panel axes', () => {
    const base = { ...DEFAULT_WORKBENCH_LAYOUT }

    expect(applyMainResize(base, -10000, 1000).leftWidthPercent).toBe(WORKBENCH_BOUNDS.leftWidthPercent.min)
    expect(applyMainResize(base, 10000, 1000).leftWidthPercent).toBe(WORKBENCH_BOUNDS.leftWidthPercent.max)

    expect(applyTiledResize(base, -10000, 1000).tiledLeftWidthPercent).toBe(
      WORKBENCH_BOUNDS.tiledLeftWidthPercent.min,
    )
    expect(applyTiledResize(base, 10000, 1000).tiledLeftWidthPercent).toBe(
      WORKBENCH_BOUNDS.tiledLeftWidthPercent.max,
    )

    expect(applyEditorHeightResize(base, -5000).editorHeight).toBe(WORKBENCH_BOUNDS.editorHeight.min)
    expect(applyEditorHeightResize(base, 5000).editorHeight).toBe(WORKBENCH_BOUNDS.editorHeight.max)

    expect(applyConsoleHeightResize(base, 5000).consoleHeight).toBe(WORKBENCH_BOUNDS.consoleHeight.min)
    expect(applyConsoleHeightResize(base, -5000).consoleHeight).toBe(WORKBENCH_BOUNDS.consoleHeight.max)

    expect(applyConsoleBottomResize(base, -5000).consoleHeight).toBe(WORKBENCH_BOUNDS.consoleHeight.min)
    expect(applyConsoleBottomResize(base, 5000).consoleHeight).toBe(WORKBENCH_BOUNDS.consoleHeight.max)

    expect(applyConsoleWidthResize(base, 5000, 1000).consoleWidthPercent).toBe(
      WORKBENCH_BOUNDS.consoleWidthPercent.min,
    )
    expect(applyConsoleWidthResize(base, -5000, 1000).consoleWidthPercent).toBe(
      WORKBENCH_BOUNDS.consoleWidthPercent.max,
    )

    expect(applyProblemHeightResize(base, -5000, 500).problemHeight).toBe(
      WORKBENCH_BOUNDS.problemHeight.min,
    )
    expect(applyProblemHeightResize(base, 5000, 500).problemHeight).toBe(
      WORKBENCH_BOUNDS.problemHeight.max,
    )

    expect(applyLexiconWidthResize(base, 5000, 'right').lexiconWidth).toBe(
      WORKBENCH_BOUNDS.lexiconWidth.min,
    )
    expect(applyLexiconWidthResize(base, -5000, 'right').lexiconWidth).toBe(
      WORKBENCH_BOUNDS.lexiconWidth.max,
    )

    expect(applyLexiconHeightResize(base, -5000, 480).lexiconHeight).toBe(
      WORKBENCH_BOUNDS.lexiconHeight.min,
    )
    expect(applyLexiconHeightResize(base, 5000, 480).lexiconHeight).toBe(
      WORKBENCH_BOUNDS.lexiconHeight.max,
    )

    expect(applyPopoutProblemWidthResize(base, -5000).popoutProblemWidth).toBe(
      WORKBENCH_BOUNDS.popoutProblemWidth.min,
    )
    expect(applyPopoutProblemWidthResize(base, 5000).popoutProblemWidth).toBe(
      WORKBENCH_BOUNDS.popoutProblemWidth.max,
    )

    expect(applyClassicCardWidthResize(base, -5000, 820).classicCardWidth).toBe(
      WORKBENCH_BOUNDS.classicCardWidth.min,
    )
    expect(applyClassicCardWidthResize(base, 5000, 820).classicCardWidth).toBe(
      WORKBENCH_BOUNDS.classicCardWidth.max,
    )

    expect(applyClassicCardHeightResize(base, -5000, 640).classicCardHeight).toBe(
      WORKBENCH_BOUNDS.classicCardHeight.min,
    )
    expect(applyClassicCardHeightResize(base, 5000, 640).classicCardHeight).toBe(
      WORKBENCH_BOUNDS.classicCardHeight.max,
    )
  })

  it('supports extended lexicon width up to 1400px and edge-agnostic delta resizing', () => {
    expect(WORKBENCH_BOUNDS.lexiconWidth.max).toBe(1400)
    const base = { ...DEFAULT_WORKBENCH_LAYOUT, lexiconWidth: 300 }
    // Dragging rightward on the right edge passes positive deltaW to widen further right
    expect(applyLexiconWidthDelta(base, 650).lexiconWidth).toBe(950)
    expect(applyLexiconWidthDelta(base, 5000).lexiconWidth).toBe(1400)
    expect(applyLexiconWidthDelta(base, -5000).lexiconWidth).toBe(WORKBENCH_BOUNDS.lexiconWidth.min)
  })

  it('inverts main split delta when columns are swapped', () => {
    const swapped = { ...DEFAULT_WORKBENCH_LAYOUT, leftWidthPercent: 40, columnsSwapped: true }
    const next = applyMainResize(swapped, 100, 1000)
    expect(next.leftWidthPercent).toBe(30)
  })

  it('transitions null auto heights and widths smoothly from measured fallback without jumping', () => {
    const base = { ...DEFAULT_WORKBENCH_LAYOUT }
    expect(base.problemHeight).toBeNull()
    expect(base.lexiconHeight).toBeNull()
    expect(base.classicCardWidth).toBeNull()

    expect(applyProblemHeightResize(base, 25, 520).problemHeight).toBe(545)
    expect(applyLexiconHeightResize(base, -30, 480).lexiconHeight).toBe(450)
    expect(applyClassicCardWidthResize(base, 40, 820).classicCardWidth).toBe(860)
    expect(applyClassicCardHeightResize(base, 45, 640).classicCardHeight).toBe(685)
  })

  it('preserves consoleCollapsed when resizing editor height', () => {
    const collapsed = { ...DEFAULT_WORKBENCH_LAYOUT, consoleCollapsed: true, editorHeight: 460 }
    const resized = applyEditorHeightResize(collapsed, 60)
    expect(resized.editorHeight).toBe(520)
    expect(resized.consoleCollapsed).toBe(true)
  })

  it('handles lexicon width resize directions for both right and left docks', () => {
    const base = { ...DEFAULT_WORKBENCH_LAYOUT, lexiconWidth: 300 }
    // Docked right: dragging left edge leftward (-40) widens panel
    expect(applyLexiconWidthResize(base, -40, 'right').lexiconWidth).toBe(340)
    // Docked left: dragging right edge rightward (+40) widens panel
    expect(applyLexiconWidthResize(base, 40, 'left').lexiconWidth).toBe(340)
  })

  it('parses legacy layout payloads safely and clamps out-of-range values', () => {
    const legacy = JSON.stringify({
      leftWidthPercent: 45,
      tiledLeftWidthPercent: 55,
      editorHeight: 500,
      consoleHeight: 250,
      columnsSwapped: true,
      isStacked: false,
      leftCollapsed: false,
      consoleCollapsed: true,
      consoleDockPosition: 'right',
      consoleWidthPercent: 35,
    })
    const parsedLegacy = parseLayoutState(legacy)
    expect(parsedLegacy.leftWidthPercent).toBe(45)
    expect(parsedLegacy.columnsSwapped).toBe(true)
    expect(parsedLegacy.consoleCollapsed).toBe(true)
    expect(parsedLegacy.problemHeight).toBeNull()
    expect(parsedLegacy.lexiconWidth).toBe(DEFAULT_WORKBENCH_LAYOUT.lexiconWidth)
    expect(parsedLegacy.lexiconHeight).toBeNull()
    expect(parsedLegacy.popoutProblemWidth).toBe(DEFAULT_WORKBENCH_LAYOUT.popoutProblemWidth)
    expect(parsedLegacy.classicCardWidth).toBeNull()

    const extreme = JSON.stringify({
      leftWidthPercent: 1,
      editorHeight: 99999,
      lexiconWidth: 5,
      problemHeight: 20,
      classicCardHeight: 900,
    })
    const parsedExtreme = parseLayoutState(extreme)
    expect(parsedExtreme.leftWidthPercent).toBe(WORKBENCH_BOUNDS.leftWidthPercent.min)
    expect(parsedExtreme.editorHeight).toBe(WORKBENCH_BOUNDS.editorHeight.max)
    expect(parsedExtreme.lexiconWidth).toBe(WORKBENCH_BOUNDS.lexiconWidth.min)
    expect(parsedExtreme.problemHeight).toBe(WORKBENCH_BOUNDS.problemHeight.min)
    expect(parsedExtreme.classicCardHeight).toBe(900)

    expect(parseLayoutState('not json')).toEqual(DEFAULT_WORKBENCH_LAYOUT)
    expect(parseLayoutState(null)).toEqual(DEFAULT_WORKBENCH_LAYOUT)
  })
})

describe('useSplitPaneLayout parsing', () => {
  it('merges defaults and clamps stored values cleanly', () => {
    const customDefaults = { leftWidthPercent: 48, editorHeight: 440, consoleHeight: 230 }
    expect(parseSplitPaneLayout(null, customDefaults)).toEqual({
      ...DEFAULT_SPLIT_PANE_LAYOUT,
      ...customDefaults,
    })

    const outOfRange = JSON.stringify({
      leftWidthPercent: 99,
      leftHeight: 50,
      editorHeight: 5000,
      consoleHeight: 10,
    })
    expect(parseSplitPaneLayout(outOfRange, customDefaults)).toEqual({
      leftWidthPercent: SPLIT_PANE_BOUNDS.leftWidthPercent.max,
      leftHeight: SPLIT_PANE_BOUNDS.leftHeight.min,
      editorHeight: SPLIT_PANE_BOUNDS.editorHeight.max,
      consoleHeight: SPLIT_PANE_BOUNDS.consoleHeight.min,
    })
  })
})
