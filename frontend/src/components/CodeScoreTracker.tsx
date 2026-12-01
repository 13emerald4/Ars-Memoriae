import type { CodeScoreAxisSummary, CodeScoreHistory } from '../api/types'

type Axis = 'solution' | 'tests'

const TONE: Record<Axis, { line: string; dot: string; text: string }> = {
  solution: { line: 'stroke-sky-400', dot: 'fill-sky-300', text: 'text-sky-300' },
  tests: { line: 'stroke-indigo-400', dot: 'fill-indigo-300', text: 'text-indigo-300' },
}

/** One part's scores across attempts, oldest first, skipping attempts where
 *  the part did not exist. */
export function axisSeries(history: CodeScoreHistory, axis: Axis): number[] {
  const key = axis === 'solution' ? 'solution_score' : 'tests_score'
  return history.attempts
    .map((a) => a[key])
    .filter((v): v is number => typeof v === 'number')
}

function Sparkline({ values, axis }: { values: number[]; axis: Axis }) {
  const w = 120
  const h = 28
  const pad = 3
  if (values.length === 0) return null
  const x = (i: number) =>
    values.length === 1 ? w / 2 : pad + (i * (w - 2 * pad)) / (values.length - 1)
  const y = (v: number) => pad + ((100 - Math.max(0, Math.min(100, v))) * (h - 2 * pad)) / 100
  const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const last = values.length - 1
  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      className="h-7 w-full max-w-[140px]"
      role="img"
      aria-label={`${axis} scores: ${values.map((v) => `${Math.round(v)}%`).join(', ')}`}
    >
      {/* 70% line: where a part reaches "good" */}
      <line x1={0} x2={w} y1={y(70)} y2={y(70)} className="stroke-slate-600/60" strokeDasharray="2 3" strokeWidth={1} />
      {values.length > 1 && (
        <polyline points={points} fill="none" className={TONE[axis].line} strokeWidth={1.5} strokeLinejoin="round" />
      )}
      <circle cx={x(last)} cy={y(values[last])} r={2.5} className={TONE[axis].dot} />
    </svg>
  )
}

/** A compact record of one part (Solution or Tests): latest, change since the
 *  previous attempt, best, and the trend. Never blended with the other part. */
export function CodeScoreTracker({
  axis,
  summary,
  values,
}: {
  axis: Axis
  summary: CodeScoreAxisSummary
  values: number[]
}) {
  if (summary.attempts === 0 || summary.latest === null) {
    return <p className="text-[0.625rem] italic text-slate-500">No attempts recorded yet.</p>
  }
  const delta = summary.previous !== null ? Math.round(summary.latest - summary.previous) : null
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[0.625rem] text-slate-400">
        <span>
          Best <span className={`font-semibold ${TONE[axis].text}`}>{Math.round(summary.best ?? summary.latest)}%</span>
        </span>
        {delta !== null && (
          <span
            className={delta > 0 ? 'text-emerald-300' : delta < 0 ? 'text-rose-300' : 'text-slate-400'}
            title="Change since the previous attempt"
          >
            {delta > 0 ? '▲' : delta < 0 ? '▼' : '='} {Math.abs(delta)} vs last
          </span>
        )}
        <span>
          {summary.attempts} attempt{summary.attempts === 1 ? '' : 's'}
        </span>
      </div>
      <Sparkline values={values} axis={axis} />
    </div>
  )
}
