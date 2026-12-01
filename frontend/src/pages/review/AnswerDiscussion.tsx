import { useEffect, useId, useRef, type CSSProperties } from 'react'
import type { AnswerDiscussTurn, SubmitAnswerResponse } from '../../api/types'
import { RichText } from '../../components/RichText'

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
  onInputChange,
  onAsk,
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
  onInputChange: (v: string) => void
  onAsk: (question: string) => void
  onClear: () => void
}) {
  const inputId = useId()
  const threadRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const socraticFollowup = result.socratic_followup?.trim() || ''

  useEffect(() => {
    const el = threadRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [history.length, loading])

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

  return (
    <div className="rounded-lg border border-sky-500/30 bg-[#0d1522] p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold uppercase tracking-wider text-sky-300">
            Ask about your answer
          </span>
          {modelName && (
            <span className="chip text-[0.625rem] border-sky-500/30 bg-sky-500/10 text-sky-200">
              {modelName}
            </span>
          )}
        </div>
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

      {socraticFollowup && history.length === 0 && (
        <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 space-y-2">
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
        <div className="flex flex-wrap gap-1.5">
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

      {(history.length > 0 || loading) && (
        <div
          ref={threadRef}
          className="max-h-72 overflow-y-auto space-y-2.5 pr-1"
          aria-live="polite"
        >
          {history.map((turn, idx) => (
            <div
              key={idx}
              className={`rounded-lg px-3 py-2 text-xs leading-relaxed ${
                turn.role === 'student'
                  ? 'border border-slate-700/60 bg-slate-800/70 text-slate-200 ml-4'
                  : 'border border-sky-500/25 bg-sky-950/40 text-slate-200 mr-2'
              }`}
            >
              <div className="mb-1 text-[0.625rem] font-semibold uppercase tracking-wider text-slate-400">
                {turn.role === 'student' ? 'You' : 'Instructor'}
              </div>
              {turn.role === 'student' ? (
                <p className="whitespace-pre-wrap break-words">{turn.text}</p>
              ) : (
                <RichText
                  text={turn.text}
                  codeLanguage={codeLanguage}
                  plainCodeBlocks
                  className="text-xs leading-relaxed text-slate-200"
                />
              )}
            </div>
          ))}
          {loading && (
            <div className="rounded-lg border border-sky-500/20 bg-sky-950/25 px-3 py-2 text-xs text-sky-300/80 mr-2">
              Thinking…
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      <form
        className="flex items-end gap-2 pt-0.5"
        onSubmit={(e) => {
          e.preventDefault()
          const trimmed = input.trim()
          if (!trimmed || loading) return
          onAsk(trimmed)
        }}
      >
        <label htmlFor={inputId} className="sr-only">
          Ask a question about your answer
        </label>
        <textarea
          ref={textareaRef}
          id={inputId}
          rows={1}
          style={textareaStyle}
          className="input flex-1 resize-none py-1.5 px-2.5 text-xs leading-relaxed"
          placeholder="Ask a follow-up about your answer, score, or tests…"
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
          type="submit"
          className="btn btn-primary shrink-0 px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-40"
          disabled={loading || !input.trim()}
        >
          Ask
        </button>
      </form>
    </div>
  )
}
