import { useEffect, useId, useRef } from 'react'
import type { CodeBufferStatus, CodeGradingContext, GradeTarget } from './gradeScope'

export interface GradeScopeModalProps {
  open: boolean
  context: CodeGradingContext
  activeModel: string
  unrecorded?: boolean
  onSelect: (target: GradeTarget) => void
  onClose: () => void
}

function bufferStatusBadge(status: CodeBufferStatus, lines: number) {
  if (status === 'written') {
    return (
      <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[0.625rem] font-semibold text-emerald-300">
        Written · {lines} {lines === 1 ? 'line' : 'lines'}
      </span>
    )
  }
  if (status === 'starter') {
    return (
      <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[0.625rem] font-medium text-amber-200">
        Unchanged starter · {lines} {lines === 1 ? 'line' : 'lines'}
      </span>
    )
  }
  return (
    <span className="rounded border border-slate-700 bg-slate-800/70 px-1.5 py-0.5 font-mono text-[0.625rem] text-slate-400">
      Empty
    </span>
  )
}

export function GradeScopeModal({
  open,
  context,
  activeModel,
  unrecorded = false,
  onSelect,
  onClose,
}: GradeScopeModalProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const solutionBtnRef = useRef<HTMLButtonElement>(null)
  const testsBtnRef = useRef<HTMLButtonElement>(null)
  const bothBtnRef = useRef<HTMLButtonElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    const el = dialogRef.current
    if (!el) return

    if (!el.open) {
      try {
        el.showModal()
      } catch {
        el.setAttribute('open', '')
      }
    }

    const preferredBtn =
      context.recommendedTarget === 'solution' && context.canGradeSolution
        ? solutionBtnRef.current
        : context.recommendedTarget === 'tests' && context.canGradeTests
          ? testsBtnRef.current
          : context.canGradeBoth
            ? bothBtnRef.current
            : null
    preferredBtn?.focus({ preventScroll: true })

    // Safari fallback for closedby="any"
    let cleanupOutside: (() => void) | undefined
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      let pressedOutside = false
      const isOutside = (e: PointerEvent) => {
        const r = el.getBoundingClientRect()
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
      }
      const onPointerDown = (e: PointerEvent) => {
        pressedOutside = isOutside(e)
      }
      const onPointerUp = (e: PointerEvent) => {
        if (pressedOutside && isOutside(e)) {
          onCloseRef.current()
        }
        pressedOutside = false
      }
      el.addEventListener('pointerdown', onPointerDown)
      el.addEventListener('pointerup', onPointerUp)
      cleanupOutside = () => {
        el.removeEventListener('pointerdown', onPointerDown)
        el.removeEventListener('pointerup', onPointerUp)
      }
    }

    return () => {
      cleanupOutside?.()
      if (el.open) {
        el.close()
      }
    }
  }, [open, context.recommendedTarget, context.canGradeSolution, context.canGradeTests, context.canGradeBoth])

  if (!open) return null

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDialogElement>) => {
    if (e.key === '1' && context.canGradeSolution) {
      e.preventDefault()
      e.stopPropagation()
      onSelect('solution')
    } else if (e.key === '2' && context.canGradeTests) {
      e.preventDefault()
      e.stopPropagation()
      onSelect('tests')
    } else if (e.key === '3' && context.canGradeBoth) {
      e.preventDefault()
      e.stopPropagation()
      onSelect('both')
    }
  }

  const bothPassNote = context.isPureTestTask
    ? 'Solution implementation is provided unmodified — only your Unit Tests will be graded.'
    : context.testsStatus !== 'written'
      ? 'Tests are currently unchanged or empty — only Solution will be graded with no penalty to your score.'
      : 'Runs two separate LLM passes and displays independent Solution & Tests scores.'

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      {...({ closedby: 'any' } as Record<string, string>)}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onCloseRef.current()
      }}
      onClose={() => onCloseRef.current()}
      onKeyDown={handleKeyDown}
      className="native-dialog w-full max-w-lg"
    >
      <div className="w-full rounded-2xl border border-sky-500/35 bg-[#121620] text-slate-100 shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="border-b border-ink-line bg-[#171c29] px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h1 id={titleId} className="text-base font-bold text-slate-100">
                What would you like to grade?
              </h1>
              <p className="mt-1 text-xs text-slate-400 leading-relaxed">
                Solution code and unit tests are graded in isolated passes — neither cross-penalizes the other.
              </p>
            </div>
            {unrecorded && (
              <span className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[0.625rem] font-semibold uppercase tracking-wider text-amber-200">
                Unrecorded
              </span>
            )}
          </div>

          {/* Current Buffer Status Strip */}
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-ink-line/80 bg-[#0d1119] px-3 py-2 text-xs">
            <div className="flex items-center gap-2">
              <span className="text-[0.6875rem] font-semibold text-sky-300">Your Answer:</span>
              {context.isPureTestTask ? (
                <span className="rounded border border-slate-700 bg-slate-800/70 px-1.5 py-0.5 font-mono text-[0.625rem] text-slate-400">
                  Provided (test-only card)
                </span>
              ) : (
                bufferStatusBadge(context.solutionStatus, context.solutionLines)
              )}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[0.6875rem] font-semibold text-indigo-300">Tests:</span>
              {bufferStatusBadge(context.testsStatus, context.testsLines)}
            </div>
          </div>
        </div>

        {/* Selectable Grading Scopes */}
        <div className="p-4 space-y-2.5">
          {/* Option 1: Solution Only */}
          <button
            ref={solutionBtnRef}
            type="button"
            disabled={!context.canGradeSolution}
            onClick={() => onSelect('solution')}
            className={`w-full rounded-xl border p-3.5 text-left transition cursor-pointer disabled:cursor-not-allowed disabled:opacity-45 ${
              context.recommendedTarget === 'solution' && context.canGradeSolution
                ? 'border-sky-400/70 bg-sky-500/15 ring-1 ring-sky-400/40 hover:bg-sky-500/20'
                : 'border-ink-line bg-[#161b26] hover:border-sky-500/50 hover:bg-sky-950/25'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <kbd className="rounded border border-slate-600 bg-slate-900 px-1.5 py-0.5 font-mono text-[0.6875rem] font-bold text-sky-300">
                  1
                </kbd>
                <span className="text-sm font-semibold text-slate-100">
                  Grade Solution Code Only
                </span>
              </div>
              {context.recommendedTarget === 'solution' && context.canGradeSolution && (
                <span className="rounded-full border border-sky-400/50 bg-sky-500/20 px-2 py-0.5 text-[0.625rem] font-semibold text-sky-200">
                  Recommended
                </span>
              )}
            </div>
            <p className="mt-1.5 pl-7 text-xs text-slate-300 leading-relaxed">
              Evaluates only <strong className="text-sky-200">Your Answer</strong> against the reference implementation &amp; hidden tests. Ignores the Tests tab.
            </p>
            {!context.canGradeSolution && (
              <p className="mt-1 pl-7 text-[0.6875rem] text-amber-300/90">
                {context.isPureTestTask
                  ? 'Unavailable: this card is a pure unit-test authoring exercise.'
                  : 'Write code in Your Answer first to grade your solution.'}
              </p>
            )}
          </button>

          {/* Option 2: Unit Tests Only */}
          <button
            ref={testsBtnRef}
            type="button"
            disabled={!context.canGradeTests}
            onClick={() => onSelect('tests')}
            className={`w-full rounded-xl border p-3.5 text-left transition cursor-pointer disabled:cursor-not-allowed disabled:opacity-45 ${
              context.recommendedTarget === 'tests' && context.canGradeTests
                ? 'border-indigo-400/70 bg-indigo-500/15 ring-1 ring-indigo-400/40 hover:bg-indigo-500/20'
                : 'border-ink-line bg-[#161b26] hover:border-indigo-500/50 hover:bg-indigo-950/25'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <kbd className="rounded border border-slate-600 bg-slate-900 px-1.5 py-0.5 font-mono text-[0.6875rem] font-bold text-indigo-300">
                  2
                </kbd>
                <span className="text-sm font-semibold text-slate-100">
                  Grade Unit Tests Only
                </span>
              </div>
              {context.recommendedTarget === 'tests' && context.canGradeTests && (
                <span className="rounded-full border border-indigo-400/50 bg-indigo-500/20 px-2 py-0.5 text-[0.625rem] font-semibold text-indigo-200">
                  Recommended
                </span>
              )}
            </div>
            <p className="mt-1.5 pl-7 text-xs text-slate-300 leading-relaxed">
              Evaluates only the <strong className="text-indigo-200">Tests</strong> tab for assertion &amp; edge-case coverage. Ignores Your Answer.
            </p>
            {context.testsStatus === 'starter' && (
              <p className="mt-1 pl-7 text-[0.6875rem] text-amber-300">
                Note: Tests tab still matches the starter template — add your own assertions or grade anyway.
              </p>
            )}
            {!context.canGradeTests && (
              <p className="mt-1 pl-7 text-[0.6875rem] text-amber-300/90">
                Write unit tests in the Tests tab first to grade them.
              </p>
            )}
          </button>

          {/* Option 3: Both Separately (50/50 Combined) */}
          <button
            ref={bothBtnRef}
            type="button"
            disabled={!context.canGradeBoth}
            onClick={() => onSelect('both')}
            className={`w-full rounded-xl border p-3.5 text-left transition cursor-pointer disabled:cursor-not-allowed disabled:opacity-45 ${
              context.recommendedTarget === 'both' && context.canGradeBoth
                ? 'border-emerald-400/70 bg-emerald-500/15 ring-1 ring-emerald-400/40 hover:bg-emerald-500/20'
                : 'border-ink-line bg-[#161b26] hover:border-emerald-500/50 hover:bg-emerald-950/25'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <kbd className="rounded border border-slate-600 bg-slate-900 px-1.5 py-0.5 font-mono text-[0.6875rem] font-bold text-emerald-300">
                  3
                </kbd>
                <span className="text-sm font-semibold text-slate-100">
                  Grade Both Separately (50/50 Combined)
                </span>
              </div>
              {context.recommendedTarget === 'both' && context.canGradeBoth && (
                <span className="rounded-full border border-emerald-400/50 bg-emerald-500/20 px-2 py-0.5 text-[0.625rem] font-semibold text-emerald-200">
                  Recommended
                </span>
              )}
            </div>
            <p className="mt-1.5 pl-7 text-xs text-slate-300 leading-relaxed">
              Grades <strong className="text-sky-200">Your Answer</strong> and <strong className="text-indigo-200">Tests</strong> in independent passes and averages both scores 50/50 for FSRS.
            </p>
            <p className="mt-1 pl-7 text-[0.6875rem] text-slate-400">{bothPassNote}</p>
          </button>
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-ink-line bg-[#0e121a] px-5 py-3 text-xs text-slate-400">
          <div className="flex items-center gap-2 min-w-0">
            <span className="font-mono text-[0.6875rem] text-slate-500">1 / 2 / 3 · Enter · Esc</span>
            <span aria-hidden="true" className="text-slate-700">·</span>
            <span className="truncate font-mono text-[0.6875rem] text-slate-400">{activeModel}</span>
          </div>
          <button
            type="button"
            onClick={() => onCloseRef.current()}
            className="btn px-3 py-1 text-xs"
          >
            Cancel
          </button>
        </div>
      </div>
    </dialog>
  )
}

export default GradeScopeModal
