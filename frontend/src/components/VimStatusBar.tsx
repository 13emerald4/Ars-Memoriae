import React from 'react'
import { getPendingKeysLabel, type VimState } from '../utils/vimEngine'

export interface VimStatusBarProps {
  vimState: VimState
  readOnly?: boolean
  relativeLineNumbers: boolean
  onToggleRelativeLineNumbers: () => void
  coachVisible: boolean
  onToggleCoach: () => void
  onDisableVim: () => void
  onOpenInNvim?: () => void
  onSyncFromNvim?: () => void
  nvimAvailable?: boolean
  nvimBusy?: boolean
  hasActiveNvimSession?: boolean
  compact?: boolean
}

const MODE_BADGE_CLASSES: Record<VimState['mode'], string> = {
  NORMAL: 'bg-[#2cbb5d] text-[#05210e] border-[#3cd470]',
  INSERT: 'bg-sky-400 text-[#041d2e] border-sky-300',
  VISUAL: 'bg-amber-400 text-[#291902] border-amber-300',
  'V-LINE': 'bg-orange-400 text-[#2b1402] border-orange-300',
  COMMAND: 'bg-purple-400 text-[#1d082d] border-purple-300',
}

function getCoachTips(mode: VimState['mode']): Array<{ key: string; desc: string }> {
  if (mode === 'INSERT') {
    return [
      { key: 'Esc', desc: 'normal' },
      { key: 'Ctrl+[', desc: 'normal' },
      { key: 'Ctrl+↵', desc: 'run' },
    ]
  }
  if (mode === 'VISUAL' || mode === 'V-LINE') {
    return [
      { key: 'd', desc: 'del' },
      { key: 'y', desc: 'yank' },
      { key: 'c', desc: 'change' },
      { key: '>/<', desc: 'indent' },
      { key: 'iw/i"', desc: 'obj' },
      { key: 'o', desc: 'swap' },
      { key: 'Esc', desc: 'cancel' },
    ]
  }
  if (mode === 'COMMAND') {
    return [
      { key: ':w', desc: 'run' },
      { key: ':42', desc: 'line' },
      { key: ':set nornu', desc: 'abs #' },
      { key: ':nvim', desc: 'local' },
      { key: ':q', desc: 'exit vim' },
      { key: 'Esc', desc: 'cancel' },
    ]
  }
  return [
    { key: 'hjkl', desc: 'move' },
    { key: 'w/b/e', desc: 'word' },
    { key: '0/^/$', desc: 'line' },
    { key: 'gg/G', desc: 'top/end' },
    { key: 'f{c}', desc: 'find' },
    { key: 'i/a/o/O', desc: 'insert' },
    { key: 'dd/yy/p', desc: 'line' },
    { key: 'ci"/iw', desc: 'text obj' },
    { key: 'u/^r', desc: 'undo/redo' },
    { key: '/', desc: 'search' },
    { key: ':w', desc: 'run' },
  ]
}

export const VimStatusBar: React.FC<VimStatusBarProps> = ({
  vimState,
  readOnly = false,
  relativeLineNumbers,
  onToggleRelativeLineNumbers,
  coachVisible,
  onToggleCoach,
  onDisableVim,
  onOpenInNvim,
  onSyncFromNvim,
  nvimAvailable = false,
  nvimBusy = false,
  hasActiveNvimSession = false,
  compact = false,
}) => {
  const pending = getPendingKeysLabel(vimState)
  const tips = getCoachTips(vimState.mode)

  return (
    <div className="shrink-0 border-t border-[#2cbb5d]/30 bg-[#111914] text-[#d4f5df] font-mono select-none">
      {/* Contextual Neovim Coach Strip */}
      {coachVisible && (
        <div className="flex items-center gap-x-2.5 gap-y-0.5 flex-wrap px-2.5 py-1 border-b border-[#2cbb5d]/15 bg-[#0c140f] text-[0.625rem] leading-tight text-emerald-200/80">
          <span className="font-bold text-[#2cbb5d] uppercase tracking-wider shrink-0">
            Learn
          </span>
          {tips.map((tip) => (
            <span key={tip.key} className="inline-flex items-center gap-1 whitespace-nowrap">
              <kbd className="rounded bg-[#1a2920] border border-[#2cbb5d]/30 px-1 py-0.2 text-emerald-200 font-semibold">
                {tip.key}
              </kbd>
              <span className="text-slate-400">{tip.desc}</span>
            </span>
          ))}
        </div>
      )}

      {/* Main Neovim Mode / Command Line */}
      <div
        className={`flex items-center justify-between gap-2 px-2 ${
          compact ? 'h-6 text-[0.6875rem]' : 'h-7 text-xs'
        }`}
      >
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <span
            className={`px-1.5 py-0.5 rounded-sm border text-[0.625rem] font-extrabold tracking-wider leading-none shrink-0 ${MODE_BADGE_CLASSES[vimState.mode]}`}
          >
            {vimState.mode}
          </span>

          {vimState.mode === 'COMMAND' ? (
            <span className="font-mono text-emerald-100 truncate">
              <span className="text-[#2cbb5d] font-bold">{vimState.commandKind}</span>
              <span>{vimState.commandBuffer}</span>
              <span className="inline-block w-1.5 h-3 bg-emerald-300 ml-0.5 align-middle animate-pulse" />
            </span>
          ) : (
            <span className="text-[0.6875rem] text-emerald-100/80 truncate">
              {vimState.statusMessage}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {pending && (
            <span
              className="rounded bg-amber-500/20 border border-amber-400/40 px-1.5 py-0.5 text-[0.625rem] font-bold text-amber-200 leading-none"
              title="Pending operator / count"
            >
              {pending}
            </span>
          )}

          {onOpenInNvim && !readOnly && (
            <button
              type="button"
              onClick={onOpenInNvim}
              disabled={nvimBusy}
              title={
                nvimAvailable
                  ? 'Open this buffer in your real local nvim.exe (Windows Terminal)'
                  : 'Try opening this buffer in local nvim.exe (localhost only)'
              }
              className="rounded px-1.5 py-0.5 text-[0.625rem] font-semibold bg-[#18291f] hover:bg-[#223a2c] text-emerald-300 border border-[#2cbb5d]/35 transition cursor-pointer disabled:opacity-50 whitespace-nowrap leading-none"
            >
              {nvimBusy ? 'Opening…' : '↗ nvim'}
            </button>
          )}

          {hasActiveNvimSession && onSyncFromNvim && !readOnly && (
            <button
              type="button"
              onClick={onSyncFromNvim}
              disabled={nvimBusy}
              title="Pull latest saved buffer from your local nvim.exe session back into this editor"
              className="rounded px-1.5 py-0.5 text-[0.625rem] font-semibold bg-sky-900/50 hover:bg-sky-800/70 text-sky-200 border border-sky-400/40 transition cursor-pointer disabled:opacity-50 whitespace-nowrap leading-none"
            >
              ↙ Sync
            </button>
          )}

          <button
            type="button"
            onClick={onToggleRelativeLineNumbers}
            title="Toggle relative line numbers (:set rnu / :set nornu)"
            className={`rounded px-1.5 py-0.5 text-[0.625rem] font-semibold border transition cursor-pointer whitespace-nowrap leading-none ${
              relativeLineNumbers
                ? 'bg-[#2cbb5d]/20 text-emerald-200 border-[#2cbb5d]/45'
                : 'bg-transparent text-slate-400 border-white/10 hover:text-slate-200'
            }`}
          >
            rnu
          </button>

          <button
            type="button"
            onClick={onToggleCoach}
            title={coachVisible ? 'Hide Neovim cheat sheet' : 'Show Neovim cheat sheet (:help)'}
            className={`rounded px-1.5 py-0.5 text-[0.625rem] font-semibold border transition cursor-pointer whitespace-nowrap leading-none ${
              coachVisible
                ? 'bg-[#2cbb5d]/20 text-emerald-200 border-[#2cbb5d]/45'
                : 'bg-transparent text-slate-400 border-white/10 hover:text-slate-200'
            }`}
          >
            ?
          </button>

          <button
            type="button"
            onClick={onDisableVim}
            title="Turn off Neovim/Vim mode (Alt+V)"
            className="rounded px-1 py-0.5 text-[0.625rem] text-slate-400 hover:text-rose-200 hover:bg-rose-500/20 transition cursor-pointer leading-none"
          >
            ✕
          </button>
        </div>
      </div>
    </div>
  )
}
