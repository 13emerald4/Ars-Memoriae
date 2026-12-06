import { type CSSProperties, useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type {
  AntigravityQuotaBucket,
  AntigravityQuotaGroup,
  AntigravityTokenWindowSummary,
  AntigravityUsageResponse,
} from '../api/types'
import { getModelDisplayInfo, isAntigravityModel } from '../api/types'

export function formatCompactTokens(count: number): string {
  if (!count || count <= 0) return '0'
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(2)}M`
  if (count >= 10_000) return `${(count / 1_000).toFixed(1)}k`
  if (count >= 1_000) return `${(count / 1_000).toFixed(2)}k`
  return count.toLocaleString()
}

export function formatQuotaPct(pct: number | null | undefined): string {
  if (pct == null || Number.isNaN(pct)) return '0%'
  if (pct <= 0) return '0%'
  if (pct < 0.01) return '<0.01%'
  if (pct < 1) return `${pct.toFixed(2)}%`
  return `${pct.toFixed(1)}%`
}

function quotaTone(remainingPct: number): {
  fillHex: string
  badgeLabel: string
  badgeClass: string
  pctClass: string
} {
  if (remainingPct <= 5) {
    return {
      fillHex: '#f43f5e',
      badgeLabel: 'Critical',
      badgeClass: 'border-rose-500/50 bg-rose-500/15 text-rose-200',
      pctClass: 'text-rose-200',
    }
  }
  if (remainingPct <= 20) {
    return {
      fillHex: '#fb7185',
      badgeLabel: 'Low',
      badgeClass: 'border-rose-500/40 bg-rose-500/10 text-rose-300',
      pctClass: 'text-rose-300',
    }
  }
  if (remainingPct <= 45) {
    return {
      fillHex: '#fbbf24',
      badgeLabel: 'Moderate',
      badgeClass: 'border-amber-500/40 bg-amber-500/10 text-amber-200',
      pctClass: 'text-amber-200',
    }
  }
  return {
    fillHex: '#34d399',
    badgeLabel: 'Healthy',
    badgeClass: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
    pctClass: 'text-emerald-200',
  }
}

function pickActiveQuotaGroup(
  groups: AntigravityQuotaGroup[],
  activeModel?: string | null,
): AntigravityQuotaGroup | null {
  if (!groups || groups.length === 0) return null
  const explicit = groups.find((g) => g.matches_active_model)
  if (explicit) return explicit
  if (activeModel && isAntigravityModel(activeModel)) {
    const lower = activeModel.toLowerCase()
    if (lower.includes('claude') || lower.includes('gpt')) {
      const thirdParty = groups.find(
        (g) => g.name.toLowerCase().includes('claude') || g.name.toLowerCase().includes('gpt'),
      )
      if (thirdParty) return thirdParty
    }
  }
  return groups[0]
}

function QuotaBucketMeter({
  bucket,
  groupName,
  compact = false,
}: {
  bucket: AntigravityQuotaBucket
  groupName: string
  compact?: boolean
}) {
  const tone = quotaTone(bucket.remaining_pct)
  const shortWindow =
    bucket.window === '5h'
      ? '5-Hour Limit'
      : bucket.window === 'weekly'
      ? 'Weekly Limit'
      : bucket.name
  const progressStyle = {
    '--quota-fill': tone.fillHex,
  } as CSSProperties

  return (
    <div className={compact ? 'space-y-1' : 'space-y-1.5'}>
      <div className="flex items-center justify-between gap-2 text-[0.6875rem]">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="font-semibold text-slate-200 truncate">
            {compact ? shortWindow : bucket.name}
          </span>
          {!compact && (
            <span className={`rounded px-1.5 py-0.2 text-[0.5625rem] font-semibold border ${tone.badgeClass}`}>
              {tone.badgeLabel}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5 shrink-0 font-mono">
          <span className={`font-bold ${tone.pctClass}`}>
            {Math.round(bucket.remaining_pct)}% left
          </span>
          {!compact && (
            <span className="text-[0.625rem] text-slate-400">
              ({bucket.used_pct.toFixed(1)}% used)
            </span>
          )}
        </div>
      </div>

      <progress
        className="quota-progress"
        value={bucket.remaining_pct}
        max={100}
        aria-label={`${groupName} ${bucket.name}: ${Math.round(bucket.remaining_pct)}% remaining`}
        style={progressStyle}
      />

      <div className="flex flex-wrap items-center justify-between gap-2 text-[0.625rem] text-slate-400">
        <span>
          {bucket.window_started
            ? `Refreshes in ${bucket.reset_in}`
            : bucket.reset_in}
        </span>
        {bucket.in_app_used_pct != null ? (
          <span className="font-mono text-indigo-300">
            In-app: ~{formatQuotaPct(bucket.in_app_used_pct)}
            {!compact && bucket.in_app_calls ? ` (${bucket.in_app_calls} calls)` : ''}
          </span>
        ) : compact ? (
          <span className="font-mono text-slate-500">
            {tone.badgeLabel}
          </span>
        ) : bucket.in_app_calls ? (
          <span className="font-mono text-slate-500">
            In-app: {bucket.in_app_calls} calls
          </span>
        ) : null}
      </div>
    </div>
  )
}

export interface AntigravityCompactTelemetryProps {
  activeModel: string
  usage: AntigravityUsageResponse | null
  loading: boolean
  onRefresh: () => void
}

/** Compact Antigravity subscription & app token telemetry card for DiscreteModelSelector popover. */
export function AntigravityCompactTelemetry({
  activeModel,
  usage,
  loading,
  onRefresh,
}: AntigravityCompactTelemetryProps) {
  const groups = usage?.subscription.groups ?? []
  const activeGroup = pickActiveQuotaGroup(groups, activeModel)
  const win5h = usage?.tokens.windows.last_5h
  const win7d = usage?.tokens.windows.last_7d
  const winAll = usage?.tokens.windows.all_time

  // Display 5h first, then weekly for fast operational glance during review
  const sortedBuckets = activeGroup
    ? [...activeGroup.buckets].sort((a, b) => (a.window === '5h' ? -1 : b.window === '5h' ? 1 : 0))
    : []

  return (
    <div className="my-2 rounded-lg border border-indigo-500/30 bg-slate-950/85 p-2.5 space-y-2">
      <div className="flex items-center justify-between gap-2 text-[0.6875rem]">
        <span className="text-indigo-200 font-semibold flex items-center gap-1.5">
          <svg
            aria-hidden="true"
            className="w-3.5 h-3.5 text-indigo-400 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <path d="M12 2L2 7l10 5 10-5-10-5z" />
            <path d="M2 17l10 5 10-5" />
            <path d="M2 12l10 5 10-5" />
          </svg>
          <span>Antigravity Subscription</span>
        </span>
        <div className="flex items-center gap-1.5">
          {activeGroup && (
            <span className="rounded px-1.5 py-0.2 text-[0.5625rem] font-mono border border-indigo-400/30 bg-indigo-500/10 text-indigo-200 truncate max-w-[110px]">
              {activeGroup.name.replace(' Models', '').replace(' models', '')}
            </span>
          )}
          <button
            type="button"
            disabled={loading}
            onClick={(e) => {
              e.stopPropagation()
              onRefresh()
            }}
            aria-label="Refresh Antigravity subscription quota"
            className="rounded px-1.5 py-0.5 text-[0.625rem] font-mono border border-slate-700 bg-slate-900 text-slate-300 hover:border-indigo-400 hover:text-white disabled:opacity-50"
          >
            {loading ? '…' : '↻'}
          </button>
        </div>
      </div>

      {activeGroup && sortedBuckets.length > 0 ? (
        <div className="space-y-2">
          {sortedBuckets.map((b) => (
            <QuotaBucketMeter key={b.id} bucket={b} groupName={activeGroup.name} compact />
          ))}
        </div>
      ) : loading && !usage ? (
        <div className="text-[0.625rem] text-slate-400 py-1">
          Reading live <code className="font-mono">agy usage</code> quota…
        </div>
      ) : usage?.subscription.error ? (
        <div className="text-[0.625rem] text-amber-300/90 leading-snug">
          {usage.subscription.error}
        </div>
      ) : null}

      {usage && (
        <div className="grid grid-cols-3 gap-1.5 pt-1 border-t border-slate-800/80 text-center font-mono">
          <div className="rounded bg-slate-900/80 p-1 border border-slate-800/60">
            <div className="text-[0.5625rem] uppercase text-slate-400">App 5h</div>
            <div className="font-bold text-indigo-200 text-[0.6875rem]">
              {formatCompactTokens(win5h?.total_tokens ?? 0)}
            </div>
            <div className="text-[0.5625rem] text-slate-500">{win5h?.calls ?? 0} calls</div>
          </div>
          <div className="rounded bg-indigo-950/35 p-1 border border-indigo-500/25">
            <div className="text-[0.5625rem] uppercase text-indigo-300">App 7d</div>
            <div className="font-bold text-indigo-100 text-[0.6875rem]">
              {formatCompactTokens(win7d?.total_tokens ?? 0)}
            </div>
            <div className="text-[0.5625rem] text-indigo-300/70">{win7d?.calls ?? 0} calls</div>
          </div>
          <div className="rounded bg-slate-900/80 p-1 border border-slate-800/60">
            <div className="text-[0.5625rem] uppercase text-slate-400">All-Time</div>
            <div className="font-bold text-slate-100 text-[0.6875rem]">
              {formatCompactTokens(winAll?.total_tokens ?? 0)}
            </div>
            <div className="text-[0.5625rem] text-slate-500">{winAll?.calls ?? 0} calls</div>
          </div>
        </div>
      )}
    </div>
  )
}

function TokenWindowCard({
  title,
  subtitle,
  summary,
  highlight = false,
}: {
  title: string
  subtitle: string
  summary: AntigravityTokenWindowSummary
  highlight?: boolean
}) {
  return (
    <div
      className={`rounded-lg border p-3 space-y-1.5 ${
        highlight
          ? 'border-indigo-500/40 bg-indigo-950/25'
          : 'border-slate-800 bg-slate-900/60'
      }`}
    >
      <div className="flex items-center justify-between gap-1.5">
        <span
          className={`text-[0.625rem] uppercase font-bold tracking-wider ${
            highlight ? 'text-indigo-300' : 'text-slate-400'
          }`}
        >
          {title}
        </span>
        <span className="text-[0.625rem] font-mono text-slate-400">
          {summary.calls} {summary.calls === 1 ? 'call' : 'calls'}
        </span>
      </div>

      <div className="flex items-baseline gap-1.5">
        <span className="text-lg font-bold font-mono text-slate-100">
          {formatCompactTokens(summary.total_tokens)}
        </span>
        <span className="text-[0.625rem] font-mono text-slate-400">tokens</span>
      </div>

      <div className="text-[0.625rem] font-mono text-slate-400 flex flex-wrap gap-x-2 gap-y-0.5">
        <span>In: {formatCompactTokens(summary.input_tokens)}</span>
        <span>Out: {formatCompactTokens(summary.output_tokens)}</span>
        {summary.thinking_tokens > 0 && (
          <span className="text-indigo-300">Think: {formatCompactTokens(summary.thinking_tokens)}</span>
        )}
        {summary.cache_read_tokens > 0 && (
          <span className="text-emerald-300">Cache: {formatCompactTokens(summary.cache_read_tokens)}</span>
        )}
      </div>

      {(summary.quota_measured_calls ?? 0) > 0 && (
        <div className="text-[0.625rem] font-mono text-indigo-300">
          In-app quota: ~{formatQuotaPct(summary.quota_5h_delta_pct)} 5h · ~
          {formatQuotaPct(summary.quota_weekly_delta_pct)} wk
        </div>
      )}

      <p className="text-[0.625rem] text-slate-500">
        {subtitle}
        {summary.avg_duration_ms > 0
          ? ` · avg ${(summary.avg_duration_ms / 1000).toFixed(1)}s`
          : ''}
      </p>
    </div>
  )
}

export interface AntigravityUsagePanelProps {
  activeModel: string
  compact?: boolean
}

/** Full Antigravity subscription quota (`agy usage`) & Ars Memoriae token ledger panel. */
export function AntigravityUsagePanel({
  activeModel,
  compact = false,
}: AntigravityUsagePanelProps) {
  const [data, setData] = useState<AntigravityUsageResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async (forceRefresh = false) => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.antigravityUsage(forceRefresh)
      setData(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(false)
  }, [load, activeModel])

  const handleClearLogs = async () => {
    setClearing(true)
    try {
      await api.clearAntigravityUsageLogs()
      setConfirmClear(false)
      await load(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setClearing(false)
    }
  }

  const groups = data?.subscription.groups ?? []
  const tokens = data?.tokens
  const maxDailyTokens = Math.max(
    1,
    ...(tokens?.daily_series.map((d) => d.total_tokens) ?? [1]),
  )

  return (
    <div className="mt-4 pt-3 border-t border-ink-line space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
              <svg
                aria-hidden="true"
                className="w-3.5 h-3.5 text-indigo-400 shrink-0"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <path d="M12 2L2 7l10 5 10-5-10-5z" />
                <path d="M2 17l10 5 10-5" />
                <path d="M2 12l10 5 10-5" />
              </svg>
              <span>Antigravity Subscription Quota &amp; App Token Tracker</span>
            </span>
            {data?.subscription.available ? (
              <span className="chip text-[0.625rem] font-semibold border-emerald-500/40 text-emerald-300 bg-emerald-500/10">
                Live via agy usage
              </span>
            ) : data ? (
              <span className="chip text-[0.625rem] font-semibold border-amber-500/40 text-amber-300 bg-amber-500/10">
                Quota Unavailable
              </span>
            ) : null}
          </div>
          <p className="text-[0.6875rem] text-slate-400">
            Account limits reflect your shared Antigravity plan (IDE + CLI + Ars Memoriae); token counters track exact <code className="font-mono text-slate-300">agy -p</code> calls made inside Ars Memoriae.
          </p>
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => void load(true)}
          className="btn text-xs py-1 px-2.5 border-indigo-500/40 text-indigo-200 hover:bg-indigo-500/15"
        >
          {loading ? 'Refreshing…' : '↻ Refresh Quota'}
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* 1. Live Subscription Quota Groups (`agy usage --json`) */}
      {groups.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {groups.map((group) => {
            const orderedBuckets = [...group.buckets].sort((a, b) =>
              a.window === '5h' ? -1 : b.window === '5h' ? 1 : 0,
            )
            return (
              <div
                key={group.id}
                className={`rounded-xl border p-3.5 space-y-3 ${
                  group.matches_active_model
                    ? 'border-indigo-400/60 bg-indigo-950/25 ring-1 ring-indigo-500/20'
                    : 'border-slate-800 bg-slate-900/50'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-bold text-slate-100">{group.name}</h4>
                    {group.description && (
                      <p className="text-[0.625rem] text-slate-400 mt-0.5 leading-snug">
                        {group.description}
                      </p>
                    )}
                  </div>
                  {group.matches_active_model && (
                    <span className="chip text-[0.5625rem] shrink-0 font-bold border-indigo-400/50 text-indigo-200 bg-indigo-500/15">
                      Active Pool
                    </span>
                  )}
                </div>

                <div className="space-y-3">
                  {orderedBuckets.map((bucket) => (
                    <QuotaBucketMeter
                      key={bucket.id}
                      bucket={bucket}
                      groupName={group.name}
                    />
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      ) : data?.subscription.error ? (
        <div className="rounded-lg border border-amber-500/30 bg-amber-950/25 px-3 py-2.5 text-xs text-amber-200">
          Could not read live subscription limits: {data.subscription.error}
        </div>
      ) : loading && !data ? (
        <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-3 text-xs text-slate-400">
          Querying <code className="font-mono text-slate-300">agy usage --json</code>…
        </div>
      ) : null}

      {/* 2. Ars Memoriae Local `agy` Token Ledger */}
      {tokens && (
        <div className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
            <TokenWindowCard
              title="Last 5 Hours"
              subtitle="Matches 5h quota window"
              summary={tokens.windows.last_5h}
              highlight
            />
            <TokenWindowCard
              title="Last 24 Hours"
              subtitle="Rolling 24h study usage"
              summary={tokens.windows.last_24h}
            />
            <TokenWindowCard
              title="Last 7 Days"
              subtitle="Matches weekly quota window"
              summary={tokens.windows.last_7d}
              highlight
            />
            <TokenWindowCard
              title="All-Time in App"
              subtitle="Recorded Ars Memoriae calls"
              summary={tokens.windows.all_time}
            />
          </div>

          {/* 14-Day Daily Token Bar Strip */}
          {!compact && tokens.windows.all_time.calls > 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-3 space-y-2">
              <div className="flex items-center justify-between text-[0.6875rem]">
                <span className="font-semibold text-slate-300">
                  Daily <code className="font-mono">agy</code> Tokens in Ars Memoriae (14 Days)
                </span>
                <span className="font-mono text-[0.625rem] text-slate-400">
                  Peak: {formatCompactTokens(maxDailyTokens)} / day
                </span>
              </div>
              <div className="grid grid-cols-14 gap-1 items-end h-14 pt-1">
                {tokens.daily_series.map((pt) => {
                  const pct = pt.total_tokens > 0 ? Math.max(8, Math.round((pt.total_tokens / maxDailyTokens) * 100)) : 3
                  return (
                    <div key={pt.date} className="flex flex-col items-center gap-1 h-full justify-end">
                      <div
                        className={`w-full rounded-t transition-all ${
                          pt.total_tokens > 0 ? 'bg-indigo-400/80' : 'bg-slate-800/80'
                        }`}
                        style={{ height: `${pct}%` }}
                        aria-label={`${pt.date}: ${pt.total_tokens.toLocaleString()} tokens across ${pt.calls} calls`}
                      />
                    </div>
                  )
                })}
              </div>
              <div className="flex items-center justify-between text-[0.5625rem] font-mono text-slate-500">
                <span>{tokens.daily_series[0]?.date.slice(5)}</span>
                <span>{tokens.daily_series[tokens.daily_series.length - 1]?.date.slice(5)} (UTC)</span>
              </div>
            </div>
          )}

          {/* Breakdown Disclosures */}
          {!compact && tokens.windows.all_time.calls > 0 && (
            <div className="space-y-2">
              <details className="rounded-xl border border-slate-800 bg-slate-900/40 px-3.5 py-2.5 text-xs">
                <summary className="cursor-pointer font-semibold text-slate-200 select-none">
                  Token Breakdown by Model ({tokens.by_model.length}) &amp; App Feature ({tokens.by_feature.length})
                </summary>
                <div className="mt-3 grid grid-cols-1 lg:grid-cols-2 gap-3 pt-2 border-t border-slate-800">
                  {/* By Model */}
                  <div className="space-y-1.5">
                    <div className="text-[0.6875rem] font-semibold uppercase tracking-wide text-slate-400">
                      By Subscription Model
                    </div>
                    <div className="divide-y divide-slate-800/80 rounded-lg border border-slate-800 bg-slate-950/60">
                      {tokens.by_model.map((row) => (
                        <div key={row.model} className="px-3 py-2 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-semibold text-slate-200 truncate">
                              {getModelDisplayInfo(row.model).label}
                            </div>
                            <div className="text-[0.625rem] font-mono text-slate-400">
                              {row.calls} calls · avg {(row.avg_duration_ms / 1000).toFixed(1)}s
                            </div>
                          </div>
                          <div className="text-right font-mono shrink-0">
                            <div className="font-bold text-indigo-200">
                              {formatCompactTokens(row.total_tokens)}
                            </div>
                            <div className="text-[0.5625rem] text-slate-400">
                              {formatCompactTokens(row.input_tokens)} in / {formatCompactTokens(row.output_tokens)} out
                              {row.thinking_tokens > 0 ? ` / ${formatCompactTokens(row.thinking_tokens)} think` : ''}
                            </div>
                            {((row.quota_5h_delta_pct ?? 0) > 0 || (row.quota_weekly_delta_pct ?? 0) > 0) && (
                              <div className="text-[0.5625rem] text-indigo-300">
                                ~{formatQuotaPct(row.quota_5h_delta_pct)} 5h · ~{formatQuotaPct(row.quota_weekly_delta_pct)} wk
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* By Feature */}
                  <div className="space-y-1.5">
                    <div className="text-[0.6875rem] font-semibold uppercase tracking-wide text-slate-400">
                      By Ars Memoriae Feature
                    </div>
                    <div className="divide-y divide-slate-800/80 rounded-lg border border-slate-800 bg-slate-950/60">
                      {tokens.by_feature.map((row) => (
                        <div key={row.feature} className="px-3 py-2 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-semibold text-slate-200 truncate">{row.label}</div>
                            <div className="text-[0.625rem] font-mono text-slate-400">
                              {row.calls} {row.calls === 1 ? 'call' : 'calls'}
                            </div>
                          </div>
                          <div className="text-right font-mono shrink-0">
                            <div className="font-bold text-sky-200">
                              {formatCompactTokens(row.total_tokens)}
                            </div>
                            <div className="text-[0.5625rem] text-slate-400">
                              {formatCompactTokens(row.input_tokens)} in / {formatCompactTokens(row.output_tokens)} out
                            </div>
                            {((row.quota_5h_delta_pct ?? 0) > 0 || (row.quota_weekly_delta_pct ?? 0) > 0) && (
                              <div className="text-[0.5625rem] text-indigo-300">
                                ~{formatQuotaPct(row.quota_5h_delta_pct)} 5h · ~{formatQuotaPct(row.quota_weekly_delta_pct)} wk
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </details>

              <details className="rounded-xl border border-slate-800 bg-slate-900/40 px-3.5 py-2.5 text-xs">
                <summary className="cursor-pointer font-semibold text-slate-200 select-none">
                  Recent <code className="font-mono">agy</code> Invocations ({tokens.recent_calls.length})
                </summary>
                <div className="mt-3 pt-2 border-t border-slate-800 space-y-2.5">
                  <div className="divide-y divide-slate-800/80 rounded-lg border border-slate-800 bg-slate-950/60 max-h-64 overflow-y-auto">
                    {tokens.recent_calls.map((call) => (
                      <div
                        key={call.id}
                        className="px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-[0.6875rem]"
                      >
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          <span
                            className={`rounded px-1.5 py-0.2 text-[0.5625rem] font-mono uppercase font-bold border ${
                              call.status === 'error'
                                ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                                : 'border-indigo-500/30 bg-indigo-500/10 text-indigo-200'
                            }`}
                          >
                            {call.label}
                          </span>
                          <span className="font-mono text-slate-300 truncate">
                            {getModelDisplayInfo(call.model).short}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-3 font-mono text-[0.625rem] text-slate-400">
                          <span className="text-slate-200 font-semibold">
                            {call.total_tokens.toLocaleString()} tok
                          </span>
                          {(call.quota_5h_delta_pct != null || call.quota_weekly_delta_pct != null) && (
                            <span className="text-indigo-300">
                              ~{formatQuotaPct(call.quota_5h_delta_pct)} 5h · ~{formatQuotaPct(call.quota_weekly_delta_pct)} wk
                            </span>
                          )}
                          <span>
                            ({call.input_tokens} in · {call.output_tokens} out
                            {call.thinking_tokens > 0 ? ` · ${call.thinking_tokens} think` : ''})
                          </span>
                          <span>{(call.duration_ms / 1000).toFixed(1)}s</span>
                          <span className="text-slate-500">
                            {new Date(call.created_at).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="flex items-center justify-end gap-2">
                    {confirmClear ? (
                      <>
                        <span className="text-[0.6875rem] text-amber-300">
                          Clear local Ars Memoriae token log?
                        </span>
                        <button
                          type="button"
                          disabled={clearing}
                          onClick={() => void handleClearLogs()}
                          className="btn btn-danger text-[0.6875rem] py-1 px-2.5"
                        >
                          {clearing ? 'Clearing…' : 'Confirm Clear'}
                        </button>
                        <button
                          type="button"
                          disabled={clearing}
                          onClick={() => setConfirmClear(false)}
                          className="btn text-[0.6875rem] py-1 px-2.5"
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmClear(true)}
                        className="text-[0.6875rem] text-slate-400 hover:text-rose-300 underline"
                      >
                        Clear local token history
                      </button>
                    )}
                  </div>
                </div>
              </details>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
