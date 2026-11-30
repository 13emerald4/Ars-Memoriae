import { useCallback, useEffect, useMemo, useState } from 'react'
import { storage } from '../utils/storage'

export const SPLIT_PANE_BOUNDS = {
  leftWidthPercent: { min: 8, max: 92 },
  leftHeight: { min: 160, max: 2000 },
  editorHeight: { min: 140, max: 1600 },
  consoleHeight: { min: 80, max: 1000 },
} as const

export interface SplitPaneLayoutState {
  leftWidthPercent: number
  leftHeight: number | null
  editorHeight: number
  consoleHeight: number
}

export const DEFAULT_SPLIT_PANE_LAYOUT: SplitPaneLayoutState = {
  leftWidthPercent: 50,
  leftHeight: null,
  editorHeight: 420,
  consoleHeight: 220,
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

export function parseSplitPaneLayout(
  raw: string | null,
  defaults: Partial<SplitPaneLayoutState> = {},
): SplitPaneLayoutState {
  const mergedDefaults: SplitPaneLayoutState = {
    ...DEFAULT_SPLIT_PANE_LAYOUT,
    ...defaults,
  }
  if (!raw) return mergedDefaults
  try {
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return mergedDefaults
    const p = parsed as Record<string, unknown>
    return {
      leftWidthPercent: clamp(
        isFiniteNumber(p.leftWidthPercent) ? p.leftWidthPercent : mergedDefaults.leftWidthPercent,
        SPLIT_PANE_BOUNDS.leftWidthPercent.min,
        SPLIT_PANE_BOUNDS.leftWidthPercent.max,
      ),
      leftHeight:
        p.leftHeight === null
          ? null
          : isFiniteNumber(p.leftHeight)
            ? Math.round(clamp(p.leftHeight, SPLIT_PANE_BOUNDS.leftHeight.min, SPLIT_PANE_BOUNDS.leftHeight.max))
            : mergedDefaults.leftHeight,
      editorHeight: Math.round(
        clamp(
          isFiniteNumber(p.editorHeight) ? p.editorHeight : mergedDefaults.editorHeight,
          SPLIT_PANE_BOUNDS.editorHeight.min,
          SPLIT_PANE_BOUNDS.editorHeight.max,
        ),
      ),
      consoleHeight: Math.round(
        clamp(
          isFiniteNumber(p.consoleHeight) ? p.consoleHeight : mergedDefaults.consoleHeight,
          SPLIT_PANE_BOUNDS.consoleHeight.min,
          SPLIT_PANE_BOUNDS.consoleHeight.max,
        ),
      ),
    }
  } catch {
    return mergedDefaults
  }
}

export function useSplitPaneLayout(
  storageKey: string,
  defaults: Partial<SplitPaneLayoutState> = {},
) {
  const defaultLeftWidth = defaults.leftWidthPercent ?? DEFAULT_SPLIT_PANE_LAYOUT.leftWidthPercent
  const defaultLeftHeight =
    defaults.leftHeight !== undefined ? defaults.leftHeight : DEFAULT_SPLIT_PANE_LAYOUT.leftHeight
  const defaultEditorHeight = defaults.editorHeight ?? DEFAULT_SPLIT_PANE_LAYOUT.editorHeight
  const defaultConsoleHeight = defaults.consoleHeight ?? DEFAULT_SPLIT_PANE_LAYOUT.consoleHeight

  const initialDefaults = useMemo<SplitPaneLayoutState>(
    () => ({
      leftWidthPercent: defaultLeftWidth,
      leftHeight: defaultLeftHeight,
      editorHeight: defaultEditorHeight,
      consoleHeight: defaultConsoleHeight,
    }),
    [defaultLeftWidth, defaultLeftHeight, defaultEditorHeight, defaultConsoleHeight],
  )

  const [layout, setLayout] = useState<SplitPaneLayoutState>(() =>
    parseSplitPaneLayout(storage.get(storageKey), initialDefaults),
  )

  useEffect(() => {
    try {
      storage.set(storageKey, JSON.stringify(layout))
    } catch {
      // Ignore quota errors
    }
  }, [storageKey, layout])

  const handleHorizontalResize = useCallback((deltaPx: number, containerWidthPx: number) => {
    if (!containerWidthPx || containerWidthPx <= 0) return
    const deltaPercent = (deltaPx / containerWidthPx) * 100
    setLayout((prev) => {
      const nextPercent = clamp(
        prev.leftWidthPercent + deltaPercent,
        SPLIT_PANE_BOUNDS.leftWidthPercent.min,
        SPLIT_PANE_BOUNDS.leftWidthPercent.max,
      )
      return { ...prev, leftWidthPercent: Math.round(nextPercent * 10) / 10 }
    })
  }, [])

  const handleLeftHeightResize = useCallback((deltaPx: number, fallbackCurrentPx: number) => {
    setLayout((prev) => {
      const base = prev.leftHeight ?? fallbackCurrentPx
      const nextHeight = clamp(
        base + deltaPx,
        SPLIT_PANE_BOUNDS.leftHeight.min,
        SPLIT_PANE_BOUNDS.leftHeight.max,
      )
      return { ...prev, leftHeight: Math.round(nextHeight) }
    })
  }, [])

  const handleEditorHeightResize = useCallback((deltaPx: number) => {
    setLayout((prev) => {
      const nextHeight = clamp(
        prev.editorHeight + deltaPx,
        SPLIT_PANE_BOUNDS.editorHeight.min,
        SPLIT_PANE_BOUNDS.editorHeight.max,
      )
      return { ...prev, editorHeight: Math.round(nextHeight) }
    })
  }, [])

  const handleConsoleBottomResize = useCallback((deltaPx: number) => {
    setLayout((prev) => {
      const nextHeight = clamp(
        prev.consoleHeight + deltaPx,
        SPLIT_PANE_BOUNDS.consoleHeight.min,
        SPLIT_PANE_BOUNDS.consoleHeight.max,
      )
      return { ...prev, consoleHeight: Math.round(nextHeight) }
    })
  }, [])

  const resetHorizontal = useCallback(() => {
    setLayout((prev) => ({ ...prev, leftWidthPercent: initialDefaults.leftWidthPercent }))
  }, [initialDefaults.leftWidthPercent])

  const resetLeftHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, leftHeight: initialDefaults.leftHeight }))
  }, [initialDefaults.leftHeight])

  const resetEditorHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, editorHeight: initialDefaults.editorHeight }))
  }, [initialDefaults.editorHeight])

  const resetConsoleHeight = useCallback(() => {
    setLayout((prev) => ({ ...prev, consoleHeight: initialDefaults.consoleHeight }))
  }, [initialDefaults.consoleHeight])

  const resetAll = useCallback(() => {
    setLayout(initialDefaults)
    try {
      storage.remove(storageKey)
    } catch {
      // Ignore
    }
  }, [initialDefaults, storageKey])

  return {
    ...layout,
    handleHorizontalResize,
    handleLeftHeightResize,
    handleEditorHeightResize,
    handleConsoleBottomResize,
    resetHorizontal,
    resetLeftHeight,
    resetEditorHeight,
    resetConsoleHeight,
    resetAll,
  }
}

export default useSplitPaneLayout
