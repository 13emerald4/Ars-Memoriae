import React, { useCallback, useEffect, useRef, useState } from 'react'

export type PanelEdge = 'left' | 'right' | 'top' | 'bottom' | 'bottom-right' | 'bottom-left'

export interface PanelEdgeHandleProps {
  edge: PanelEdge
  onResize: (deltaX: number, deltaY: number) => void
  onResizeStart?: () => void
  onResizeEnd?: () => void
  onDoubleClick?: () => void
  ariaLabel: string
  tooltip?: string
  liveReadout?: string
  className?: string
  disabled?: boolean
}

const CURSOR_FOR_EDGE: Record<PanelEdge, string> = {
  left: 'col-resize',
  right: 'col-resize',
  top: 'row-resize',
  bottom: 'row-resize',
  'bottom-right': 'nwse-resize',
  'bottom-left': 'nesw-resize',
}

export function PanelEdgeHandle({
  edge,
  onResize,
  onResizeStart,
  onResizeEnd,
  onDoubleClick,
  ariaLabel,
  tooltip,
  liveReadout,
  className = '',
  disabled = false,
}: PanelEdgeHandleProps) {
  const [isDragging, setIsDragging] = useState(false)
  const isDraggingRef = useRef(false)
  const startPosRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 })
  const cleanupRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    return () => {
      cleanupRef.current?.()
      cleanupRef.current = null
    }
  }, [])

  const handlePointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (disabled || e.button !== 0) return
      e.preventDefault()
      e.stopPropagation()

      const el = e.currentTarget
      const pointerId = e.pointerId
      try {
        el.setPointerCapture(pointerId)
      } catch {
        // Ignore if capture is unsupported
      }

      isDraggingRef.current = true
      setIsDragging(true)
      startPosRef.current = { x: e.clientX, y: e.clientY }
      onResizeStart?.()

      const targetDoc = el.ownerDocument || document
      const targetWin = targetDoc.defaultView || window

      const handlePointerMove = (moveEvent: PointerEvent) => {
        if (!isDraggingRef.current) return
        moveEvent.preventDefault()

        const dx = moveEvent.clientX - startPosRef.current.x
        const dy = moveEvent.clientY - startPosRef.current.y
        startPosRef.current = { x: moveEvent.clientX, y: moveEvent.clientY }

        if (dx !== 0 || dy !== 0) {
          onResize(dx, dy)
        }
      }

      const teardown = (notifyEnd: boolean) => {
        if (!isDraggingRef.current) return
        isDraggingRef.current = false
        setIsDragging(false)
        targetWin.removeEventListener('pointermove', handlePointerMove)
        targetWin.removeEventListener('pointerup', handlePointerUp)
        targetWin.removeEventListener('pointercancel', handlePointerUp)
        targetDoc.body.style.removeProperty('user-select')
        targetDoc.body.style.removeProperty('cursor')
        try {
          if (el.hasPointerCapture(pointerId)) {
            el.releasePointerCapture(pointerId)
          }
        } catch {
          // Ignore
        }
        cleanupRef.current = null
        if (notifyEnd) {
          onResizeEnd?.()
        }
      }

      const handlePointerUp = () => teardown(true)

      cleanupRef.current = () => teardown(false)
      targetDoc.body.style.userSelect = 'none'
      targetDoc.body.style.cursor = CURSOR_FOR_EDGE[edge]

      targetWin.addEventListener('pointermove', handlePointerMove, { passive: false })
      targetWin.addEventListener('pointerup', handlePointerUp)
      targetWin.addEventListener('pointercancel', handlePointerUp)
    },
    [disabled, edge, onResize, onResizeStart, onResizeEnd],
  )

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (disabled) return
      const step = e.shiftKey ? 40 : 12
      if (e.key === 'Enter' || e.key === '0') {
        if (onDoubleClick) {
          e.preventDefault()
          onDoubleClick()
        }
        return
      }
      const isRow = edge === 'bottom' || edge === 'top'
      if (e.key === 'ArrowLeft' && !isRow) {
        e.preventDefault()
        onResize(-step, 0)
        onResizeEnd?.()
      } else if (e.key === 'ArrowRight' && !isRow) {
        e.preventDefault()
        onResize(step, 0)
        onResizeEnd?.()
      } else if (e.key === 'ArrowUp' && edge !== 'left' && edge !== 'right') {
        e.preventDefault()
        onResize(0, -step)
        onResizeEnd?.()
      } else if (e.key === 'ArrowDown' && edge !== 'left' && edge !== 'right') {
        e.preventDefault()
        onResize(0, step)
        onResizeEnd?.()
      }
    },
    [disabled, edge, onResize, onResizeEnd, onDoubleClick],
  )

  const isCorner = edge === 'bottom-right' || edge === 'bottom-left'
  const isSide = edge === 'left' || edge === 'right'
  // Top and bottom edges share the horizontal grip.
  const isBottom = edge === 'bottom' || edge === 'top'

  const positionClass =
    edge === 'left'
      ? 'resize-edge-hit-x top-2 bottom-2 -left-1.5 cursor-col-resize touch-pan-y flex items-center justify-center'
      : edge === 'right'
        ? 'resize-edge-hit-x top-2 bottom-2 -right-1.5 cursor-col-resize touch-pan-y flex items-center justify-center'
        : edge === 'top'
          ? 'resize-edge-hit-y left-3 right-3 -top-1.5 cursor-row-resize touch-pan-x flex items-center justify-center'
          : edge === 'bottom'
          ? 'resize-edge-hit-y left-3 right-3 -bottom-1.5 cursor-row-resize touch-pan-x flex items-center justify-center'
          : edge === 'bottom-right'
            ? 'resize-corner-hit -bottom-0.5 -right-0.5 cursor-nwse-resize touch-none flex items-end justify-end p-0.5'
            : 'resize-corner-hit -bottom-0.5 -left-0.5 cursor-nesw-resize touch-none flex items-end justify-start p-0.5'

  const ariaOrientation = isSide ? 'vertical' : 'horizontal'

  return (
    <div
      role="separator"
      tabIndex={disabled ? -1 : 0}
      aria-label={ariaLabel}
      aria-orientation={ariaOrientation}
      onPointerDown={handlePointerDown}
      onDoubleClick={(e) => {
        e.stopPropagation()
        onDoubleClick?.()
      }}
      onKeyDown={handleKeyDown}
      title={tooltip || `${ariaLabel} (Double-click to reset)`}
      className={`resize-separator group absolute z-20 select-none transition-colors ${positionClass} ${className}`}
    >
      {isSide && (
        <span
          aria-hidden="true"
          className={`pointer-events-none h-full w-[2px] rounded-full transition-colors ${
            isDragging
              ? 'bg-sky-400 shadow-[0_0_8px_rgba(56,189,248,0.8)]'
              : 'bg-transparent group-hover:bg-sky-400/70'
          }`}
        />
      )}

      {isBottom && (
        <>
          <span
            aria-hidden="true"
            className={`pointer-events-none w-full h-[2px] rounded-full transition-colors ${
              isDragging
                ? 'bg-sky-400 shadow-[0_0_8px_rgba(56,189,248,0.8)]'
                : 'bg-transparent group-hover:bg-sky-400/70'
            }`}
          />
          {/* Always-visible grip, so the edge can be found without hunting for it. */}
          <span
            aria-hidden="true"
            className={`pointer-events-none absolute h-[5px] w-16 rounded-full border transition-colors ${
              isDragging
                ? 'border-sky-200 bg-sky-300'
                : 'border-slate-300/30 bg-slate-400/70 group-hover:border-sky-200/60 group-hover:bg-sky-400'
            }`}
          />
        </>
      )}

      {isCorner && (
        <svg
          aria-hidden="true"
          viewBox="0 0 12 12"
          className={`pointer-events-none h-3 w-3 transition-colors ${
            edge === 'bottom-left' ? 'scale-x-[-1]' : ''
          } ${
            isDragging
              ? 'text-sky-300'
              : 'text-slate-500/60 group-hover:text-sky-400'
          }`}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        >
          <path d="M10.5 3.5L3.5 10.5" />
          <path d="M10.5 7.5L7.5 10.5" />
        </svg>
      )}

      {isDragging && liveReadout && (
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute z-40 rounded-md border border-sky-400/60 bg-slate-950/95 px-2 py-0.5 font-mono text-[0.625rem] font-semibold text-sky-200 shadow-lg whitespace-nowrap ${
            edge === 'left'
              ? 'left-3 top-2'
              : edge === 'right'
                ? 'right-3 top-2'
                : edge === 'bottom-left'
                  ? 'left-2 -top-7'
                  : edge === 'bottom-right'
                    ? 'right-2 -top-7'
                    : edge === 'top'
                      ? 'left-1/2 -translate-x-1/2 top-4'
                      : 'left-1/2 -translate-x-1/2 -top-7'
          }`}
        >
          {liveReadout}
        </div>
      )}
    </div>
  )
}

export default PanelEdgeHandle
