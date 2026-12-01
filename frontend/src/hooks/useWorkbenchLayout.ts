import { useCallback, useEffect, useState } from 'react'
import { storage } from '../utils/storage'

export const WORKBENCH_BOUNDS = {
  leftWidthPercent: { min: 8, max: 92 },
  tiledLeftWidthPercent: { min: 8, max: 92 },
  editorHeight: { min: 140, max: 1600 },
  consoleHeight: { min: 80, max: 1000 },
  consoleWidthPercent: { min: 10, max: 85 },
  problemHeight: { min: 160, max: 2400 },
  lexiconWidth: { min: 160, max: 1400 },
  lexiconHeight: { min: 180, max: 1600 },
  popoutProblemWidth: { min: 180, max: 1400 },
  classicCardWidth: { min: 320, max: 2400 },
  classicCardHeight: { min: 260, max: 2400 },
} as const

export interface WorkbenchLayoutState {
  leftWidthPercent: number
  tiledLeftWidthPercent: number
  editorHeight: number
  consoleHeight: number
  columnsSwapped: boolean
  isStacked: boolean
  leftCollapsed: boolean
  consoleCollapsed: boolean
  consoleDockPosition: 'bottom' | 'right'
  consoleWidthPercent: number
  problemHeight: number | null
  lexiconWidth: number
  lexiconHeight: number | null
  // Dragged off the right edge: not even the collapsed rail is shown.
  lexiconHidden: boolean
  popoutProblemWidth: number
  classicCardWidth: number | null
  classicCardHeight: number | null
}

const STORAGE_KEY = 'memorization.reviewWorkbenchLayout'

export const DEFAULT_WORKBENCH_LAYOUT: WorkbenchLayoutState = {
  leftWidthPercent: 38,
  tiledLeftWidthPercent: 50,
  editorHeight: 460,
  consoleHeight: 220,
  columnsSwapped: false,
  isStacked: false,
  leftCollapsed: false,
  consoleCollapsed: false,
  consoleDockPosition: 'bottom',
  consoleWidthPercent: 38,
  problemHeight: null,
  lexiconWidth: 300,
  lexiconHeight: null,
  lexiconHidden: false,
  popoutProblemWidth: 390,
  classicCardWidth: null,
  classicCardHeight: null,
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

function clampNullable(
  v: unknown,
  bounds: { min: number; max: number },
  fallback: number | null,
): number | null {
  if (v === null) return null
  if (isFiniteNumber(v)) return Math.round(clamp(v, bounds.min, bounds.max))
  return fallback
}

export function parseLayoutState(raw: string | null): WorkbenchLayoutState {
  if (!raw) return DEFAULT_WORKBENCH_LAYOUT
  try {
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return DEFAULT_WORKBENCH_LAYOUT
    const p = parsed as Record<string, unknown>
    return {
      leftWidthPercent: clamp(
        isFiniteNumber(p.leftWidthPercent) ? p.leftWidthPercent : DEFAULT_WORKBENCH_LAYOUT.leftWidthPercent,
        WORKBENCH_BOUNDS.leftWidthPercent.min,
        WORKBENCH_BOUNDS.leftWidthPercent.max,
      ),
      tiledLeftWidthPercent: clamp(
        isFiniteNumber(p.tiledLeftWidthPercent)
          ? p.tiledLeftWidthPercent
          : DEFAULT_WORKBENCH_LAYOUT.tiledLeftWidthPercent,
        WORKBENCH_BOUNDS.tiledLeftWidthPercent.min,
        WORKBENCH_BOUNDS.tiledLeftWidthPercent.max,
      ),
      editorHeight: Math.round(
        clamp(
          isFiniteNumber(p.editorHeight) ? p.editorHeight : DEFAULT_WORKBENCH_LAYOUT.editorHeight,
          WORKBENCH_BOUNDS.editorHeight.min,
          WORKBENCH_BOUNDS.editorHeight.max,
        ),
      ),
      consoleHeight: Math.round(
        clamp(
          isFiniteNumber(p.consoleHeight) ? p.consoleHeight : DEFAULT_WORKBENCH_LAYOUT.consoleHeight,
          WORKBENCH_BOUNDS.consoleHeight.min,
          WORKBENCH_BOUNDS.consoleHeight.max,
        ),
      ),
      columnsSwapped: Boolean(p.columnsSwapped),
      isStacked: Boolean(p.isStacked),
      leftCollapsed: Boolean(p.leftCollapsed),
      consoleCollapsed: Boolean(p.consoleCollapsed),
      consoleDockPosition: p.consoleDockPosition === 'right' ? 'right' : 'bottom',
      consoleWidthPercent: clamp(
        isFiniteNumber(p.consoleWidthPercent)
          ? p.consoleWidthPercent
          : DEFAULT_WORKBENCH_LAYOUT.consoleWidthPercent,
        WORKBENCH_BOUNDS.consoleWidthPercent.min,
        WORKBENCH_BOUNDS.consoleWidthPercent.max,
      ),
      problemHeight: clampNullable(
        p.problemHeight,
        WORKBENCH_BOUNDS.problemHeight,
        DEFAULT_WORKBENCH_LAYOUT.problemHeight,
      ),
      lexiconWidth: Math.round(
        clamp(
          isFiniteNumber(p.lexiconWidth) ? p.lexiconWidth : DEFAULT_WORKBENCH_LAYOUT.lexiconWidth,
          WORKBENCH_BOUNDS.lexiconWidth.min,
          WORKBENCH_BOUNDS.lexiconWidth.max,
        ),
      ),
      lexiconHeight: clampNullable(
        p.lexiconHeight,
        WORKBENCH_BOUNDS.lexiconHeight,
        DEFAULT_WORKBENCH_LAYOUT.lexiconHeight,
      ),
      lexiconHidden: p.lexiconHidden === true,
      popoutProblemWidth: Math.round(
        clamp(
          isFiniteNumber(p.popoutProblemWidth)
            ? p.popoutProblemWidth
            : DEFAULT_WORKBENCH_LAYOUT.popoutProblemWidth,
          WORKBENCH_BOUNDS.popoutProblemWidth.min,
          WORKBENCH_BOUNDS.popoutProblemWidth.max,
        ),
      ),
      classicCardWidth: clampNullable(
        p.classicCardWidth,
        WORKBENCH_BOUNDS.classicCardWidth,
        DEFAULT_WORKBENCH_LAYOUT.classicCardWidth,
      ),
      classicCardHeight: clampNullable(
        p.classicCardHeight,
        WORKBENCH_BOUNDS.classicCardHeight,
        DEFAULT_WORKBENCH_LAYOUT.classicCardHeight,
      ),
    }
  } catch {
    return DEFAULT_WORKBENCH_LAYOUT
  }
}

function loadLayoutState(): WorkbenchLayoutState {
  return parseLayoutState(storage.get(STORAGE_KEY))
}

export function applyMainResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  containerWidthPx: number,
): WorkbenchLayoutState {
  if (!containerWidthPx || containerWidthPx <= 0) return prev
  const deltaPercent = (deltaPx / containerWidthPx) * 100
  // If columns are swapped: left is workbench, right is problem
  const change = prev.columnsSwapped ? -deltaPercent : deltaPercent
  const nextPercent = clamp(
    prev.leftWidthPercent + change,
    WORKBENCH_BOUNDS.leftWidthPercent.min,
    WORKBENCH_BOUNDS.leftWidthPercent.max,
  )
  return { ...prev, leftWidthPercent: Math.round(nextPercent * 10) / 10, leftCollapsed: false }
}

export function applyTiledResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  containerWidthPx: number,
): WorkbenchLayoutState {
  if (!containerWidthPx || containerWidthPx <= 0) return prev
  const deltaPercent = (deltaPx / containerWidthPx) * 100
  const nextPercent = clamp(
    prev.tiledLeftWidthPercent + deltaPercent,
    WORKBENCH_BOUNDS.tiledLeftWidthPercent.min,
    WORKBENCH_BOUNDS.tiledLeftWidthPercent.max,
  )
  return { ...prev, tiledLeftWidthPercent: Math.round(nextPercent * 10) / 10 }
}

export function applyEditorHeightResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
): WorkbenchLayoutState {
  const nextHeight = clamp(
    prev.editorHeight + deltaPx,
    WORKBENCH_BOUNDS.editorHeight.min,
    WORKBENCH_BOUNDS.editorHeight.max,
  )
  return { ...prev, editorHeight: Math.round(nextHeight) }
}

export function applyConsoleHeightResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
): WorkbenchLayoutState {
  const nextHeight = clamp(
    prev.consoleHeight - deltaPx,
    WORKBENCH_BOUNDS.consoleHeight.min,
    WORKBENCH_BOUNDS.consoleHeight.max,
  )
  return { ...prev, consoleHeight: Math.round(nextHeight), consoleCollapsed: false }
}

export function applyConsoleBottomResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
): WorkbenchLayoutState {
  const nextHeight = clamp(
    prev.consoleHeight + deltaPx,
    WORKBENCH_BOUNDS.consoleHeight.min,
    WORKBENCH_BOUNDS.consoleHeight.max,
  )
  return { ...prev, consoleHeight: Math.round(nextHeight), consoleCollapsed: false }
}

export function applyConsoleWidthResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  containerWidthPx: number,
): WorkbenchLayoutState {
  if (!containerWidthPx || containerWidthPx <= 0) return prev
  const deltaPercent = (deltaPx / containerWidthPx) * 100
  const nextPercent = clamp(
    prev.consoleWidthPercent - deltaPercent,
    WORKBENCH_BOUNDS.consoleWidthPercent.min,
    WORKBENCH_BOUNDS.consoleWidthPercent.max,
  )
  return { ...prev, consoleWidthPercent: Math.round(nextPercent * 10) / 10, consoleCollapsed: false }
}

export function applyProblemHeightResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  fallbackCurrentPx: number,
): WorkbenchLayoutState {
  const base = prev.problemHeight ?? fallbackCurrentPx
  const nextHeight = clamp(
    base + deltaPx,
    WORKBENCH_BOUNDS.problemHeight.min,
    WORKBENCH_BOUNDS.problemHeight.max,
  )
  return { ...prev, problemHeight: Math.round(nextHeight) }
}

export function applyLexiconWidthResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  dockSide: 'left' | 'right' = 'right',
): WorkbenchLayoutState {
  const change = dockSide === 'right' ? -deltaPx : deltaPx
  const nextWidth = clamp(
    prev.lexiconWidth + change,
    WORKBENCH_BOUNDS.lexiconWidth.min,
    WORKBENCH_BOUNDS.lexiconWidth.max,
  )
  return { ...prev, lexiconWidth: Math.round(nextWidth) }
}

export function applyLexiconWidthDelta(
  prev: WorkbenchLayoutState,
  deltaWidthPx: number,
): WorkbenchLayoutState {
  const nextWidth = clamp(
    prev.lexiconWidth + deltaWidthPx,
    WORKBENCH_BOUNDS.lexiconWidth.min,
    WORKBENCH_BOUNDS.lexiconWidth.max,
  )
  return { ...prev, lexiconWidth: Math.round(nextWidth) }
}

export function applyLexiconHeightResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  fallbackCurrentPx: number,
): WorkbenchLayoutState {
  const base = prev.lexiconHeight ?? fallbackCurrentPx
  const nextHeight = clamp(
    base + deltaPx,
    WORKBENCH_BOUNDS.lexiconHeight.min,
    WORKBENCH_BOUNDS.lexiconHeight.max,
  )
  return { ...prev, lexiconHeight: Math.round(nextHeight) }
}

export function applyPopoutProblemWidthResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
): WorkbenchLayoutState {
  const nextWidth = clamp(
    prev.popoutProblemWidth + deltaPx,
    WORKBENCH_BOUNDS.popoutProblemWidth.min,
    WORKBENCH_BOUNDS.popoutProblemWidth.max,
  )
  return { ...prev, popoutProblemWidth: Math.round(nextWidth) }
}

export function applyClassicCardWidthResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  fallbackCurrentPx: number,
): WorkbenchLayoutState {
  const base = prev.classicCardWidth ?? fallbackCurrentPx
  const nextWidth = clamp(
    base + deltaPx,
    WORKBENCH_BOUNDS.classicCardWidth.min,
    WORKBENCH_BOUNDS.classicCardWidth.max,
  )
  return { ...prev, classicCardWidth: Math.round(nextWidth) }
}

export function applyClassicCardHeightResize(
  prev: WorkbenchLayoutState,
  deltaPx: number,
  fallbackCurrentPx: number,
): WorkbenchLayoutState {
  const base = prev.classicCardHeight ?? fallbackCurrentPx
  const nextHeight = clamp(
    base + deltaPx,
    WORKBENCH_BOUNDS.classicCardHeight.min,
    WORKBENCH_BOUNDS.classicCardHeight.max,
  )
  return { ...prev, classicCardHeight: Math.round(nextHeight) }
}

// Dragging the lexicon's right edge rightwards first narrows it; once it is at
// its minimum width, this much further drag folds it into its rail.
export const LEXICON_COLLAPSE_OVERSHOOT_PX = 48
// Dragging the folded rail this far right hides the lexicon entirely.
export const LEXICON_HIDE_DRAG_PX = 32

export function lexiconRightEdgeDragCollapses(startWidth: number, totalDx: number): boolean {
  const room = Math.max(0, startWidth - WORKBENCH_BOUNDS.lexiconWidth.min)
  return totalDx > room + LEXICON_COLLAPSE_OVERSHOOT_PX
}

export function useWorkbenchLayout() {
  const [layout, setLayout] = useState<WorkbenchLayoutState>(loadLayoutState)

  useEffect(() => {
    try {
      storage.set(STORAGE_KEY, JSON.stringify(layout))
    } catch {
      // Ignore quota errors
    }
  }, [layout])

  const handleMainResize = useCallback((deltaPx: number, containerWidthPx: number) => {
    setLayout((prev) => applyMainResize(prev, deltaPx, containerWidthPx))
  }, [])

  const handleTiledResize = useCallback((deltaPx: number, containerWidthPx: number) => {
    setLayout((prev) => applyTiledResize(prev, deltaPx, containerWidthPx))
  }, [])

  const handleEditorHeightResize = useCallback((deltaPx: number) => {
    setLayout((prev) => applyEditorHeightResize(prev, deltaPx))
  }, [])

  const handleConsoleHeightResize = useCallback((deltaPx: number) => {
    setLayout((prev) => applyConsoleHeightResize(prev, deltaPx))
  }, [])

  const handleConsoleBottomResize = useCallback((deltaPx: number) => {
    setLayout((prev) => applyConsoleBottomResize(prev, deltaPx))
  }, [])

  const handleConsoleWidthResize = useCallback((deltaPx: number, containerWidthPx: number) => {
    setLayout((prev) => applyConsoleWidthResize(prev, deltaPx, containerWidthPx))
  }, [])

  const handleProblemHeightResize = useCallback((deltaPx: number, fallbackCurrentPx: number) => {
    setLayout((prev) => applyProblemHeightResize(prev, deltaPx, fallbackCurrentPx))
  }, [])

  const handleLexiconWidthResize = useCallback(
    (deltaPx: number, dockSide: 'left' | 'right' = 'right') => {
      setLayout((prev) => applyLexiconWidthResize(prev, deltaPx, dockSide))
    },
    [],
  )

  const handleLexiconWidthDelta = useCallback((deltaWidthPx: number) => {
    setLayout((prev) => applyLexiconWidthDelta(prev, deltaWidthPx))
  }, [])

  const handleLexiconHeightResize = useCallback((deltaPx: number, fallbackCurrentPx: number) => {
    setLayout((prev) => applyLexiconHeightResize(prev, deltaPx, fallbackCurrentPx))
  }, [])

  const handlePopoutProblemWidthResize = useCallback((deltaPx: number) => {
    setLayout((prev) => applyPopoutProblemWidthResize(prev, deltaPx))
  }, [])

  const handleClassicCardWidthResize = useCallback((deltaPx: number, fallbackCurrentPx: number) => {
    setLayout((prev) => applyClassicCardWidthResize(prev, deltaPx, fallbackCurrentPx))
  }, [])

  const handleClassicCardHeightResize = useCallback((deltaPx: number, fallbackCurrentPx: number) => {
    setLayout((prev) => applyClassicCardHeightResize(prev, deltaPx, fallbackCurrentPx))
  }, [])

  const toggleColumnsSwapped = useCallback(() => {
    setLayout((prev) => ({ ...prev, columnsSwapped: !prev.columnsSwapped }))
  }, [])

  const toggleStacked = useCallback(() => {
    setLayout((prev) => ({ ...prev, isStacked: !prev.isStacked }))
  }, [])

  const toggleLeftCollapsed = useCallback(() => {
    setLayout((prev) => ({ ...prev, leftCollapsed: !prev.leftCollapsed }))
  }, [])

  const toggleConsoleCollapsed = useCallback(() => {
    setLayout((prev) => ({ ...prev, consoleCollapsed: !prev.consoleCollapsed }))
  }, [])

  const setConsoleDockPosition = useCallback((pos: 'bottom' | 'right') => {
    setLayout((prev) => ({ ...prev, consoleDockPosition: pos, consoleCollapsed: false }))
  }, [])

  const resetLayout = useCallback(() => {
    setLayout(DEFAULT_WORKBENCH_LAYOUT)
    try {
      storage.remove(STORAGE_KEY)
    } catch {
      // Ignore
    }
  }, [])

  const resetMainSplit = useCallback(() => {
    setLayout((prev) => ({ ...prev, leftWidthPercent: DEFAULT_WORKBENCH_LAYOUT.leftWidthPercent, leftCollapsed: false }))
  }, [])

  const resetTiledSplit = useCallback(() => {
    setLayout((prev) => ({ ...prev, tiledLeftWidthPercent: DEFAULT_WORKBENCH_LAYOUT.tiledLeftWidthPercent }))
  }, [])

  const resetEditorHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, editorHeight: DEFAULT_WORKBENCH_LAYOUT.editorHeight }))
  }, [])

  const resetConsoleHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, consoleHeight: DEFAULT_WORKBENCH_LAYOUT.consoleHeight, consoleCollapsed: false }))
  }, [])

  const resetConsoleWidth = useCallback(() => {
    setLayout((prev) => ({ ...prev, consoleWidthPercent: DEFAULT_WORKBENCH_LAYOUT.consoleWidthPercent, consoleCollapsed: false }))
  }, [])

  const resetProblemHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, problemHeight: DEFAULT_WORKBENCH_LAYOUT.problemHeight }))
  }, [])

  const resetLexiconWidth = useCallback(() => {
    setLayout((prev) => ({ ...prev, lexiconWidth: DEFAULT_WORKBENCH_LAYOUT.lexiconWidth }))
  }, [])

  const setLexiconHidden = useCallback((hidden: boolean) => {
    setLayout((prev) => (prev.lexiconHidden === hidden ? prev : { ...prev, lexiconHidden: hidden }))
  }, [])

  const resetLexiconHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, lexiconHeight: DEFAULT_WORKBENCH_LAYOUT.lexiconHeight }))
  }, [])

  const resetPopoutProblemWidth = useCallback(() => {
    setLayout((prev) => ({ ...prev, popoutProblemWidth: DEFAULT_WORKBENCH_LAYOUT.popoutProblemWidth }))
  }, [])

  const resetClassicCardWidth = useCallback(() => {
    setLayout((prev) => ({ ...prev, classicCardWidth: DEFAULT_WORKBENCH_LAYOUT.classicCardWidth }))
  }, [])

  const resetClassicCardHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, classicCardHeight: DEFAULT_WORKBENCH_LAYOUT.classicCardHeight }))
  }, [])

  return {
    ...layout,
    handleMainResize,
    handleTiledResize,
    handleEditorHeightResize,
    handleConsoleHeightResize,
    handleConsoleBottomResize,
    handleConsoleWidthResize,
    handleProblemHeightResize,
    handleLexiconWidthResize,
    handleLexiconWidthDelta,
    handleLexiconHeightResize,
    handlePopoutProblemWidthResize,
    handleClassicCardWidthResize,
    handleClassicCardHeightResize,
    toggleColumnsSwapped,
    toggleStacked,
    toggleLeftCollapsed,
    toggleConsoleCollapsed,
    setConsoleDockPosition,
    resetLayout,
    resetMainSplit,
    resetTiledSplit,
    resetEditorHeight,
    resetConsoleHeight,
    resetConsoleWidth,
    resetProblemHeight,
    resetLexiconWidth,
    resetLexiconHeight,
    setLexiconHidden,
    resetPopoutProblemWidth,
    resetClassicCardWidth,
    resetClassicCardHeight,
  }
}

export default useWorkbenchLayout
