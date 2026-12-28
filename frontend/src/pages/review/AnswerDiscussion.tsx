import { useCallback, useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react'
import type { AnswerDiscussTurn, CardMemorySnapshot, SubmitAnswerResponse } from '../../api/types'
import { RichText } from '../../components/RichText'
import { storage } from '../../utils/storage'

const PANEL_HEIGHT_STORAGE_KEY = 'ars.answerDiscussion.panelHeight'
const MIN_PANEL_HEIGHT = 240
const DEFAULT_EXPANDED_HEIGHT = 620
const KEYBOARD_STEP_PX = 28

function getMaxPanelHeight(): number {
  if (typeof window === 'undefined') return 900
  return Math.max(560, Math.round(window.innerHeight * 0.85))
}

function clampPanelHeight(value: number): number {
  return Math.round(Math.min(getMaxPanelHeight(), Math.max(MIN_PANEL_HEIGHT, value)))
}

function readStoredPanelHeight(): number | null {
  const raw = storage.get(PANEL_HEIGHT_STORAGE_KEY)
  if (!raw) return null
  const parsed = Number(raw)
  return Number.isFinite(parsed) && parsed >= MIN_PANEL_HEIGHT ? clampPanelHeight(parsed) : null
}

export function AnswerDiscussion({
  history,
  input,
  loading,
  error,
  modelName,
  isCodeCard,
  result,
  hasTestCode,
  codeLanguage,
  deckId,
  onInputChange,
  onAsk,
  onUndoMemoryEdit,
  onClear,
}: {
  history: AnswerDiscussTurn[]
  input: string
  loading: boolean
  error: string | null
  modelName?: string | null
  isCodeCard: boolean
  result: SubmitAnswerResponse
  hasTestCode: boolean
  codeLanguage?: string
  deckId?: string | null
  onInputChange: (v: string) => void
  onAsk: (question: string, opts?: { allowMemoryEdit?: boolean }) => void
  onUndoMemoryEdit?: (turnIndex: number, previous: CardMemorySnapshot) => void | Promise<void>
  onClear: () => void
}) {
  const inputId = useId()
  const cardRef = useRef<HTMLDivElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const dragStateRef = useRef<{ startY: number; startHeight: number; pointerId: number } | null>(null)
  const announcementTimerRef = useRef<number | null>(null)

  const [panelHeight, setPanelHeight] = useState<number | null>(() => readStoredPanelHeight())
  const [isResizing, setIsResizing] = useState(false)
  const [liveAnnouncement, setLiveAnnouncement] = useState('')
  // Per-request explicit permission toggle: always resets to false after sending.
  const [allowMemoryEdit, setAllowMemoryEdit] = useState(false)
  const [revertingTurnIdx, setRevertingTurnIdx] = useState<number | null>(null)

  const looksLikeMemoryEditRequest = (text: string) =>
    /\b(memory|remember|save|store|persist|hint|hints|mistake|mistakes|future review|add to card|edit.*card)\b/i.test(text)

  const socraticFollowup = result.socratic_followup?.trim() || ''

  const announce = useCallback((msg: string) => {
    setLiveAnnouncement(msg)
    if (announcementTimerRef.current !== null) {
      window.clearTimeout(announcementTimerRef.current)
    }
    announcementTimerRef.current = window.setTimeout(() => {
      setLiveAnnouncement('')
      announcementTimerRef.current = null
    }, 1000)
  }, [])

  useEffect(() => {
    return () => {
      if (announcementTimerRef.current !== null) {
        window.clearTimeout(announcementTimerRef.current)
      }
    }
  }, [])

  useEffect(() => {
    const handleViewportResize = () => {
      setPanelHeight((prev) => (prev === null ? null : clampPanelHeight(prev)))
    }
    window.addEventListener('resize', handleViewportResize)
    return () => window.removeEventListener('resize', handleViewportResize)
  }, [])

  useEffect(() => {
    const el = threadRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [history.length, loading])

  const commitHeight = useCallback((next: number | null, message?: string) => {
    if (next === null) {
      setPanelHeight(null)
      storage.remove(PANEL_HEIGHT_STORAGE_KEY)
    } else {
      const clamped = clampPanelHeight(next)
      setPanelHeight(clamped)
      storage.set(PANEL_HEIGHT_STORAGE_KEY, String(clamped))
    }
    if (message) announce(message)
  }, [announce])

  const handleResizePointerDown = useCallback((e: PointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0) return
    e.preventDefault()
    const currentHeight = panelHeight ?? cardRef.current?.getBoundingClientRect().height ?? 360
    dragStateRef.current = {
      startY: e.clientY,
      startHeight: currentHeight,
      pointerId: e.pointerId,
    }
    setIsResizing(true)
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {
      // Fallback safely when pointer capture is unavailable
    }
  }, [panelHeight])

  const handleResizePointerMove = useCallback((e: PointerEvent<HTMLButtonElement>) => {
    const state = dragStateRef.current
    if (!state || !e.currentTarget.hasPointerCapture(state.pointerId)) return
    const nextHeight = clampPanelHeight(state.startHeight + (e.clientY - state.startY))
    setPanelHeight(nextHeight)
  }, [])

  const finishResize = useCallback((announceMsg?: string) => {
    if (!dragStateRef.current) return
    dragStateRef.current = null
    setIsResizing(false)
    setPanelHeight((current) => {
      if (current !== null) {
        storage.set(PANEL_HEIGHT_STORAGE_KEY, String(current))
      }
      return current
    })
    if (announceMsg) announce(announceMsg)
  }, [announce])

  const handleResizeKeyDown = useCallback((e: KeyboardEvent<HTMLButtonElement>) => {
    const baseHeight = panelHeight ?? cardRef.current?.getBoundingClientRect().height ?? 360
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      commitHeight(baseHeight + KEYBOARD_STEP_PX, 'Answer discussion panel resized taller')
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      commitHeight(baseHeight - KEYBOARD_STEP_PX, 'Answer discussion panel resized shorter')
    } else if (e.key === 'Home') {
      e.preventDefault()
      commitHeight(null, 'Answer discussion panel reset to default height')
    } else if (e.key === 'End') {
      e.preventDefault()
      commitHeight(getMaxPanelHeight(), 'Answer discussion panel expanded to maximum height')
    }
  }, [commitHeight, panelHeight])

  const isExpanded = panelHeight !== null && panelHeight >= 520

  const quickPrompts: string[] = [
    'Why did I get this score?',
    'Compare my answer to the reference',
  ]
  if ((result.missed_points?.length ?? 0) > 0 || (result.weaknesses?.length ?? 0) > 0) {
    quickPrompts.push('Explain what I missed')
  }
  if (isCodeCard && (result.tests_score != null || hasTestCode)) {
    quickPrompts.push("What's wrong with my unit tests?")
  }
  if (isCodeCard) {
    quickPrompts.push('Walk through a failing example')
  }

  const textareaStyle = {
    fieldSizing: 'content',
    width: '100%',
    height: 'auto',
    minBlockSize: '2.25rem',
    maxBlockSize: '8lh',
    alignSelf: 'start',
  } as CSSProperties

  const handleStyle: CSSProperties = {
    cursor: 'row-resize',
    touchAction: 'none',
    WebkitUserSelect: 'none',
    userSelect: 'none',
  }

  const hasThread = history.length > 0 || loading

  return (
    <div
      ref={cardRef}
      style={panelHeight !== null ? { blockSize: `${panelHeight}px` } : undefined}
      className="relative flex flex-col min-w-0 rounded-lg border border-sky-500/30 bg-[#0d1522] p-4 pb-2 gap-3"
    >
      <div className="sr-only" aria-live="polite">
        {liveAnnouncement}
      </div>

      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-bold uppercase tracking-wider text-sky-300">
            Ask about your answer
          </span>
          {modelName && (
            <span className="chip text-[0.625rem] border-sky-500/30 bg-sky-500/10 text-sky-200">
              {modelName}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() =>
              isExpanded
                ? commitHeight(null, 'Answer discussion panel restored to default height')
                : commitHeight(DEFAULT_EXPANDED_HEIGHT, 'Answer discussion panel expanded')
            }
            title={isExpanded ? 'Restore default panel height' : 'Expand panel height for easier reading'}
            className="rounded border border-sky-500/25 bg-sky-500/10 px-2 py-0.5 text-[0.6875rem] font-medium text-sky-200 hover:bg-sky-500/20 hover:border-sky-400/40 transition cursor-pointer"
          >
            {isExpanded ? 'Compact' : 'Expand'}
          </button>
          {history.length > 0 && (
            <button
              type="button"
              disabled={loading}
              onClick={onClear}
              className="text-[0.6875rem] text-slate-400 hover:text-slate-200 transition cursor-pointer disabled:opacity-40"
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {socraticFollowup && history.length === 0 && (
        <div className="shrink-0 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[0.6875rem] font-bold uppercase tracking-wider text-amber-300">
              Socratic Challenge
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={loading}
                onClick={() => textareaRef.current?.focus()}
                className="rounded border border-amber-400/40 bg-amber-500/15 px-2 py-0.5 text-[0.6875rem] font-medium text-amber-100 hover:bg-amber-500/25 transition cursor-pointer disabled:opacity-40"
              >
                Answer challenge
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={() =>
                  onAsk(`Walk me through this Socratic challenge: ${socraticFollowup}`)
                }
                className="rounded border border-sky-400/35 bg-sky-500/10 px-2 py-0.5 text-[0.6875rem] font-medium text-sky-200 hover:bg-sky-500/20 transition cursor-pointer disabled:opacity-40"
              >
                Unpack this challenge
              </button>
            </div>
          </div>
          <p className="text-xs leading-relaxed text-amber-100/95">{socraticFollowup}</p>
        </div>
      )}

      {history.length === 0 && (
        <div className="shrink-0 flex flex-wrap gap-1.5">
          {quickPrompts.map((prompt) => (
            <button
              key={prompt}
              type="button"
              disabled={loading}
              onClick={() => onAsk(prompt)}
              className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-[0.6875rem] text-sky-200 hover:bg-sky-500/20 hover:border-sky-400/50 transition cursor-pointer disabled:opacity-40"
            >
              {prompt}
            </button>
          ))}
        </div>
      )}

      {hasThread && (
        <div
          ref={threadRef}
          style={{
            ...(panelHeight === null ? { maxBlockSize: '420px' } : {}),
            scrollbarGutter: 'stable',
            overscrollBehavior: 'contain',
          }}
          className={`min-w-0 overflow-y-auto space-y-2.5 pr-1 ${
            panelHeight !== null ? 'flex-1 min-h-0' : ''
          }`}
          aria-live="polite"
        >
          {history.map((turn, idx) => {
            const isLastStudentWithoutPerm =
              turn.role === 'student' &&
              !turn.memory_edit_allowed &&
              looksLikeMemoryEditRequest(turn.text) &&
              idx >= history.length - 2
            return (
            <div
              key={idx}
              className={`min-w-0 rounded-lg px-3 py-2 text-xs leading-relaxed ${
                turn.role === 'student'
                  ? 'border border-slate-700/60 bg-slate-800/70 text-slate-200 ml-4'
                  : 'border border-sky-500/25 bg-sky-950/40 text-slate-200 mr-2'
              }`}
            >
              <div className="mb-1 flex items-center justify-between gap-2 text-[0.625rem] font-semibold uppercase tracking-wider text-slate-400">
                <span>{turn.role === 'student' ? 'You' : 'Instructor'}</span>
                {turn.memory_edit_allowed && (
                  <span className="rounded bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.2 text-[0.5625rem] font-semibold text-emerald-300 normal-case tracking-normal">
                    Memory edit granted
                  </span>
                )}
              </div>
              {turn.role === 'student' ? (
                <>
                  <p className="whitespace-pre-wrap break-words">{turn.text}</p>
                  {isLastStudentWithoutPerm && (
                    <div className="mt-1.5 pt-1.5 border-t border-slate-700/50 flex items-center justify-end">
                      <button
                        type="button"
                        disabled={loading}
                        onClick={() => onAsk(turn.text, { allowMemoryEdit: true })}
                        className="rounded border border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20 px-2 py-0.5 text-[0.625rem] font-medium text-emerald-300 transition cursor-pointer disabled:opacity-40"
                        title="Re-send this single request with permission to update this card's stored memory"
                      >
                        Grant memory edit &amp; re-send
                      </button>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <RichText
                    text={turn.text}
                    codeLanguage={codeLanguage}
                    deckId={deckId}
                    codeBlockLabel="Code Example"
                    className="text-xs leading-relaxed text-slate-200"
                  />
                  {turn.memory_updates && turn.memory_updates.length > 0 && (
                    <div className="mt-2 pt-1.5 border-t border-emerald-500/25 flex flex-wrap items-center justify-between gap-2 text-[0.6875rem]">
                      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                        <span className="font-semibold text-emerald-300">
                          {turn.memory_reverted ? 'Memory edit reverted:' : 'Saved to card memory:'}
                        </span>
                        {turn.memory_updates.map((u, uIdx) => (
                          <span
                            key={uIdx}
                            className={`rounded px-1.5 py-0.2 text-[0.625rem] border ${
                              turn.memory_reverted
                                ? 'bg-slate-800/70 border-slate-600/50 text-slate-400 line-through'
                                : 'bg-emerald-500/15 border-emerald-500/35 text-emerald-200'
                            }`}
                          >
                            {u.summary}
                          </span>
                        ))}
                      </div>
                      {!turn.memory_reverted && turn.memory_previous && onUndoMemoryEdit && (
                        <button
                          type="button"
                          disabled={loading || revertingTurnIdx === idx}
                          onClick={async () => {
                            setRevertingTurnIdx(idx)
                            try {
                              await onUndoMemoryEdit(idx, turn.memory_previous!)
                            } finally {
                              setRevertingTurnIdx(null)
                            }
                          }}
                          className="rounded border border-amber-500/35 bg-amber-500/10 hover:bg-amber-500/20 px-2 py-0.5 text-[0.625rem] font-medium text-amber-200 transition cursor-pointer disabled:opacity-40 shrink-0"
                          title="Undo this memory edit and restore previous card hints"
                        >
                          {revertingTurnIdx === idx ? 'Undoing…' : 'Undo'}
                        </button>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
            )
          })}
          {loading && (
            <div className="rounded-lg border border-sky-500/20 bg-sky-950/25 px-3 py-2 text-xs text-sky-300/80 mr-2">
              Thinking…
            </div>
          )}
        </div>
      )}

      {!hasThread && panelHeight !== null && <div className="flex-1 min-h-0" />}

      {error && (
        <div className="shrink-0 rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      <form
        className="shrink-0 space-y-1.5 pt-0.5"
        onSubmit={(e) => {
          e.preventDefault()
          const trimmed = input.trim()
          if (!trimmed || loading) return
          const grantThisRequest = allowMemoryEdit
          setAllowMemoryEdit(false)
          onAsk(trimmed, { allowMemoryEdit: grantThisRequest })
        }}
      >
        <div className="flex items-end gap-2">
          <label htmlFor={inputId} className="sr-only">
            Ask a question about your answer
          </label>
          <textarea
            ref={textareaRef}
            id={inputId}
            rows={1}
            style={textareaStyle}
            className="input flex-1 resize-none py-1.5 px-2.5 text-xs leading-relaxed"
            placeholder={
              allowMemoryEdit
                ? 'Memory edit enabled for this request — describe the hints or edits to save…'
                : 'Ask a follow-up about your answer, score, or tests…'
            }
            value={input}
            disabled={loading}
            onChange={(e) => onInputChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                if (e.nativeEvent.isComposing || e.keyCode === 229) {
                  return
                }
                if (!loading && input.trim()) {
                  e.currentTarget.form?.requestSubmit()
                }
              }
            }}
          />
          <button
            type="button"
            disabled={loading}
            aria-pressed={allowMemoryEdit}
            onClick={() => setAllowMemoryEdit((prev) => !prev)}
            className={`shrink-0 rounded-md border px-2 py-1.5 text-[0.6875rem] font-medium transition cursor-pointer whitespace-nowrap disabled:opacity-40 ${
              allowMemoryEdit
                ? 'border-emerald-400/70 bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-500/30'
                : 'border-slate-700/70 bg-slate-900/60 text-slate-400 hover:border-emerald-500/40 hover:text-emerald-200'
            }`}
            title="Grant permission for this single request to add, update, or remove hints/mistakes in this card's stored memory (resets OFF after sending)"
          >
            {allowMemoryEdit ? 'Memory edit: ON' : 'Allow memory edit'}
          </button>
          <button
            type="submit"
            className="btn btn-primary shrink-0 px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-40"
            disabled={loading || !input.trim()}
          >
            Ask
          </button>
        </div>
        {allowMemoryEdit && (
          <div className="text-[0.625rem] text-emerald-300/90 px-0.5">
            One-time permission: this request can edit this card&apos;s stored review hints, recall cue, or notes (you can Undo right after).
          </div>
        )}
      </form>

      {/* Bottom vertical resize handle */}
      <button
        type="button"
        style={handleStyle}
        aria-label="Resize Ask about your answer panel. Drag vertically or use Up and Down arrow keys. Press Home to reset."
        title="Drag to resize vertically · Double-click to reset height"
        onPointerDown={handleResizePointerDown}
        onPointerMove={handleResizePointerMove}
        onPointerUp={() => finishResize('Answer discussion panel resized')}
        onLostPointerCapture={() => finishResize()}
        onDoubleClick={() => commitHeight(null, 'Answer discussion panel reset to default height')}
        onKeyDown={handleResizeKeyDown}
        className={`group shrink-0 -mx-2 flex h-3.5 items-center justify-center rounded-b focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-400/70 transition ${
          isResizing ? 'bg-sky-500/15' : 'hover:bg-sky-500/10'
        }`}
      >
        <span
          className={`h-1 w-14 rounded-full transition-colors ${
            isResizing ? 'bg-sky-400' : 'bg-sky-400/35 group-hover:bg-sky-400/80'
          }`}
        />
      </button>
    </div>
  )
}
