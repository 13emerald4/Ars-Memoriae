import { useEffect, useRef, useState, useCallback } from 'react'
import { api } from '../api/client'
import {
  ALL_GENERATION_MODEL_OPTIONS,
  isAllowedGradingModel,
  isAntigravityModel,
  type LexiconEntry,
  type LexiconGlossItem,
  type RecentLexiconItem,
} from '../api/types'
import { useAuth } from '../hooks/useAuth'
import { AddToDefinitionsPrompt } from './AddToDefinitionsPrompt'
import { isTermInGlosses, looksLikeCodeTerm } from '../utils/lexiconExtractor'
import { AllSidesResizeHandles } from './PanelEdgeHandles'
import { storage } from '../utils/storage'

const POPOVER_SIZE_KEY = 'memorization.lexiconPopoverSize'
const DEFAULT_POPOVER_WIDTH = 420
const DEFAULT_POPOVER_HEIGHT = 460
const MIN_POPOVER_WIDTH = 280
const MIN_POPOVER_HEIGHT = 260
const VIEWPORT_PAD = 8

function clamp(v: number, min: number, max: number): number {
  return Math.min(Math.max(v, min), Math.max(min, max))
}

function loadSavedPopoverSize(): { width: number; height: number } {
  const maxW = Math.max(MIN_POPOVER_WIDTH, window.innerWidth - VIEWPORT_PAD * 2)
  const maxH = Math.max(MIN_POPOVER_HEIGHT, window.innerHeight - VIEWPORT_PAD * 2)
  try {
    const raw = storage.get(POPOVER_SIZE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as { width?: number; height?: number }
      if (typeof parsed.width === 'number' && typeof parsed.height === 'number') {
        return {
          width: Math.round(clamp(parsed.width, MIN_POPOVER_WIDTH, maxW)),
          height: Math.round(clamp(parsed.height, MIN_POPOVER_HEIGHT, maxH)),
        }
      }
    }
  } catch {
    // ignore storage errors
  }
  return {
    width: Math.min(DEFAULT_POPOVER_WIDTH, maxW),
    height: Math.min(DEFAULT_POPOVER_HEIGHT, maxH),
  }
}

interface LexiconPopoverProps {
  term: string | null
  context?: string | null
  cardId?: string | null
  deckName?: string | null
  thematicNature?: string | null
  existingGlosses?: LexiconGlossItem[]
  onAddedToCard?: (updatedGlosses: LexiconGlossItem[]) => void
  onPopulateCardGlosses?: (
    entries: LexiconGlossItem[],
    serverUpdatedGlosses?: LexiconGlossItem[] | null,
  ) => void
  position?: { x: number; y: number } | null
  onClose: () => void
  onLookupNewTerm?: (newTerm: string) => void
}

export function LexiconPopover({
  term: initialTerm,
  context,
  cardId,
  deckName,
  thematicNature,
  existingGlosses,
  onAddedToCard,
  onPopulateCardGlosses,
  position,
  onClose,
  onLookupNewTerm,
}: LexiconPopoverProps) {
  const { user, refresh } = useAuth()
  const canUseAntigravity = Boolean(user?.can_use_antigravity)
  const lexiconModelOptions = ALL_GENERATION_MODEL_OPTIONS.filter(
    (m) => canUseAntigravity || m.provider !== 'antigravity',
  )
  const [selectedModel, setSelectedModel] = useState<string>(() =>
    user?.grading_model &&
    isAllowedGradingModel(user.grading_model) &&
    (canUseAntigravity || !isAntigravityModel(user.grading_model))
      ? user.grading_model
      : 'qwen3.5:4b',
  )
  const selectedModelRef = useRef(selectedModel)
  selectedModelRef.current = selectedModel
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [entry, setEntry] = useState<LexiconEntry | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [recentTerms, setRecentTerms] = useState<RecentLexiconItem[]>([])
  const [showRecent, setShowRecent] = useState(!initialTerm || !initialTerm.trim())
  const [addingToCard, setAddingToCard] = useState(false)
  const [addedTerms, setAddedTerms] = useState<Record<string, boolean>>({})
  const [dismissedTerms, setDismissedTerms] = useState<Record<string, boolean>>({})
  const [addError, setAddError] = useState<string | null>(null)
  const popoverRef = useRef<HTMLDivElement>(null)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const lookupAbortRef = useRef<AbortController | null>(null)
  const [box, setBox] = useState<{ left: number; top: number; width: number; height: number }>(() => {
    const { width, height } = loadSavedPopoverSize()
    const rawTop = position ? position.y + 12 : Math.floor(window.innerHeight / 2 - height / 2)
    const rawLeft = position ? position.x - 180 : Math.floor(window.innerWidth / 2 - width / 2)
    return {
      left: Math.round(clamp(rawLeft, VIEWPORT_PAD, window.innerWidth - width - VIEWPORT_PAD)),
      top: Math.round(clamp(rawTop, VIEWPORT_PAD, window.innerHeight - height - VIEWPORT_PAD)),
      width,
      height,
    }
  })

  useEffect(() => {
    try {
      storage.set(POPOVER_SIZE_KEY, JSON.stringify({ width: box.width, height: box.height }))
    } catch {
      // ignore storage errors
    }
  }, [box.width, box.height])

  useEffect(() => {
    const onWinResize = () => {
      setBox((prev) => {
        const maxW = Math.max(MIN_POPOVER_WIDTH, window.innerWidth - VIEWPORT_PAD * 2)
        const maxH = Math.max(MIN_POPOVER_HEIGHT, window.innerHeight - VIEWPORT_PAD * 2)
        const width = Math.round(clamp(prev.width, MIN_POPOVER_WIDTH, maxW))
        const height = Math.round(clamp(prev.height, MIN_POPOVER_HEIGHT, maxH))
        const left = Math.round(clamp(prev.left, VIEWPORT_PAD, window.innerWidth - width - VIEWPORT_PAD))
        const top = Math.round(clamp(prev.top, VIEWPORT_PAD, window.innerHeight - height - VIEWPORT_PAD))
        return { left, top, width, height }
      })
    }
    window.addEventListener('resize', onWinResize)
    return () => window.removeEventListener('resize', onWinResize)
  }, [])

  const doLookup = useCallback(
    async (lookupWord: string, modelOverride?: string) => {
      if (!lookupWord.trim()) return
      lookupAbortRef.current?.abort()
      const controller = new AbortController()
      lookupAbortRef.current = controller
      const targetModel = modelOverride || selectedModelRef.current
      setLoading(true)
      setError(null)
      setAddError(null)
      setShowRecent(false)
      try {
        const res = await api.lookupLexicon(lookupWord.trim(), context, cardId, {
          deckName,
          thematicNature,
          model: targetModel,
          signal: controller.signal,
        })
        if (controller.signal.aborted) return
        setEntry(res)
      } catch (err) {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
          return
        }
        setError(err instanceof Error ? err.message : 'Lookup failed')
        setEntry(null)
      } finally {
        if (lookupAbortRef.current === controller) {
          lookupAbortRef.current = null
          setLoading(false)
        }
      }
    },
    [context, cardId, deckName, thematicNature],
  )

  useEffect(() => {
    return () => {
      lookupAbortRef.current?.abort()
      lookupAbortRef.current = null
    }
  }, [])

  useEffect(() => {
    if (initialTerm) {
      void doLookup(initialTerm)
    }
  }, [initialTerm, doLookup])

  useEffect(() => {
    let cancelled = false
    api
      .getRecentLexicon()
      .then((items) => {
        if (!cancelled) setRecentTerms(items)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [entry])

  const entryKey = entry?.term?.toLowerCase().trim() || ''
  const isEntryInCardList =
    Boolean(entry) &&
    (Boolean(addedTerms[entryKey]) || isTermInGlosses(existingGlosses, entry?.term))

  const handleAddToCard = useCallback(async () => {
    if (!cardId || !entry || addingToCard) return
    setAddingToCard(true)
    setAddError(null)
    const newGloss: LexiconGlossItem = {
      term: entry.term,
      definition: entry.definition,
      domain: entry.domain || undefined,
      context_explanation: entry.context_explanation || undefined,
      example: entry.example || undefined,
      source: 'AI Lexicon',
      pinned_at: new Date().toISOString(),
    }
    try {
      const updatedCard = await api.addCardLexiconGloss(cardId, newGloss)
      setAddedTerms((prev) => ({ ...prev, [entry.term.toLowerCase().trim()]: true }))
      const merged = updatedCard.lexicon_glosses || [newGloss]
      onAddedToCard?.(merged)
      onPopulateCardGlosses?.([newGloss], updatedCard.lexicon_glosses)
    } catch (err) {
      setAddError(err instanceof Error ? err.message : 'Failed to save to card definitions list')
    } finally {
      setAddingToCard(false)
    }
  }, [cardId, entry, addingToCard, onAddedToCard, onPopulateCardGlosses])

  // Move focus inside dialog on mount and restore focus on close; handle outside click & escape key
  useEffect(() => {
    const previouslyFocused =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    const focusTarget = searchInputRef.current ?? popoverRef.current
    focusTarget?.focus({ preventScroll: true })

    let ready = false
    const timer = setTimeout(() => {
      ready = true
    }, 150)

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    function handleClickOutside(e: MouseEvent) {
      if (!ready) return
      const target = e.target as HTMLElement | null
      if (target && target.closest('[data-lexicon-trigger="true"]')) {
        return
      }
      if (popoverRef.current && !popoverRef.current.contains(target as Node)) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    document.addEventListener('mousedown', handleClickOutside)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('keydown', handleKeyDown)
      document.removeEventListener('mousedown', handleClickOutside)
      if (previouslyFocused && document.contains(previouslyFocused)) {
        previouslyFocused.focus({ preventScroll: true })
      }
    }
  }, [onClose])

  const handleResizeWidth = useCallback((deltaW: number, edge: 'left' | 'right') => {
    setBox((prev) => {
      if (edge === 'left') {
        const maxWidth = prev.left + prev.width - VIEWPORT_PAD
        const nextWidth = Math.round(clamp(prev.width + deltaW, MIN_POPOVER_WIDTH, maxWidth))
        const applied = nextWidth - prev.width
        return { ...prev, left: prev.left - applied, width: nextWidth }
      }
      const maxWidth = window.innerWidth - prev.left - VIEWPORT_PAD
      const nextWidth = Math.round(clamp(prev.width + deltaW, MIN_POPOVER_WIDTH, maxWidth))
      return { ...prev, width: nextWidth }
    })
  }, [])

  const handleResizeHeight = useCallback((deltaH: number, edge: 'top' | 'bottom') => {
    setBox((prev) => {
      if (edge === 'top') {
        const maxHeight = prev.top + prev.height - VIEWPORT_PAD
        const nextHeight = Math.round(clamp(prev.height + deltaH, MIN_POPOVER_HEIGHT, maxHeight))
        const applied = nextHeight - prev.height
        return { ...prev, top: prev.top - applied, height: nextHeight }
      }
      const maxHeight = window.innerHeight - prev.top - VIEWPORT_PAD
      const nextHeight = Math.round(clamp(prev.height + deltaH, MIN_POPOVER_HEIGHT, maxHeight))
      return { ...prev, height: nextHeight }
    })
  }, [])

  const resetPopoverSize = useCallback(() => {
    setBox((prev) => {
      const maxW = Math.max(MIN_POPOVER_WIDTH, window.innerWidth - VIEWPORT_PAD * 2)
      const maxH = Math.max(MIN_POPOVER_HEIGHT, window.innerHeight - VIEWPORT_PAD * 2)
      const width = Math.min(DEFAULT_POPOVER_WIDTH, maxW)
      const height = Math.min(DEFAULT_POPOVER_HEIGHT, maxH)
      return {
        left: Math.round(clamp(prev.left, VIEWPORT_PAD, window.innerWidth - width - VIEWPORT_PAD)),
        top: Math.round(clamp(prev.top, VIEWPORT_PAD, window.innerHeight - height - VIEWPORT_PAD)),
        width,
        height,
      }
    })
  }, [])

  return (
    <div
      ref={popoverRef}
      role="dialog"
      aria-modal="false"
      aria-label="Concordance and Lexicon"
      tabIndex={-1}
      style={{
        position: 'fixed',
        top: `${box.top}px`,
        left: `${box.left}px`,
        width: `${box.width}px`,
        height: `${box.height}px`,
        zIndex: 9999,
      }}
      className="flex flex-col rounded-2xl border border-sky-500/30 bg-[#0d131f]/95 p-4 shadow-2xl backdrop-blur-md text-slate-100 font-sans outline-none"
    >
      <AllSidesResizeHandles
        label="concordance popover"
        sideClassName="flex"
        verticalClassName="flex"
        cornerClassName="flex"
        widthReadout={`${box.width}px`}
        heightReadout={`${box.height}px`}
        onResizeWidth={handleResizeWidth}
        onResizeHeight={handleResizeHeight}
        onResetWidth={resetPopoverSize}
        onResetHeight={resetPopoverSize}
      />
      {/* Header */}
      <div className="flex items-center justify-between border-b border-ink-line/60 pb-2 mb-3">
        <div className="flex items-center gap-2">
          <span className="text-base font-bold text-sky-300 flex items-center gap-1.5">
            Concordance &amp; Lexicon
          </span>
          {entry?.domain && (
            <span className="rounded-full bg-sky-950/80 border border-sky-500/30 px-2 py-0.5 text-[0.625rem] font-medium text-sky-200">
              {entry.domain}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <select
            aria-label="Lexicon definition model"
            value={selectedModel}
            onChange={(e) => {
              const nextModel = e.target.value
              setSelectedModel(nextModel)
              void api.updateMe({ grading_model: nextModel }).then(() => refresh?.()).catch(() => {})
              const targetTerm = entry?.term || initialTerm
              if (targetTerm?.trim()) {
                void doLookup(targetTerm, nextModel)
              }
            }}
            className="max-w-[140px] truncate rounded bg-slate-900 border border-slate-700/80 px-1.5 py-0.5 text-[0.625rem] font-mono text-slate-200 cursor-pointer focus:border-sky-400 focus:outline-none"
            title="Select model for definitions & grading"
          >
            {lexiconModelOptions.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => setShowRecent(!showRecent)}
            className="text-[0.6875rem] text-slate-400 hover:text-slate-200 px-1.5 py-0.5 rounded hover:bg-slate-800 transition-colors"
            title="View recent lookups"
          >
            {showRecent ? 'Definition' : 'Recent'}
          </button>
          <button
            type="button"
            aria-label="Close lexicon"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-sm font-semibold p-1 hover:bg-slate-800/80 rounded transition-colors"
          >
            &times;
          </button>
        </div>
      </div>

      {/* Quick Search Bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (query.trim()) {
            void doLookup(query.trim())
            onLookupNewTerm?.(query.trim())
            setQuery('')
          }
        }}
        className="mb-3"
      >
        <div className="relative">
          <input
            ref={searchInputRef}
            type="text"
            aria-label="Search word or concept in lexicon"
            placeholder="Search word or concept in lexicon…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full rounded-lg border border-ink-line bg-slate-900/90 px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-400 focus:outline-none focus:ring-1 focus:ring-sky-400"
          />
          <button
            type="submit"
            className="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-sky-300 text-xs px-2 py-0.5"
          >
            ↵
          </button>
        </div>
      </form>

      {/* Main Content Area */}
      {showRecent ? (
        <div className="space-y-2 flex-1 min-h-0 overflow-y-auto scroll-stable pr-1">
          <p className="text-[0.6875rem] font-semibold text-slate-400 uppercase tracking-wider">
            Recently Looked Up Terms
          </p>
          {recentTerms.length === 0 ? (
            <p className="text-xs text-slate-500 italic py-4 text-center">No recent terms yet.</p>
          ) : (
            recentTerms.map((rt, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => doLookup(rt.term)}
                className="w-full text-left rounded-lg border border-ink-line/40 bg-slate-900/50 p-2 hover:bg-slate-800/80 hover:border-sky-500/40 transition-colors group"
              >
                <div className="flex items-center justify-between text-xs font-semibold text-sky-200 group-hover:text-sky-300">
                  <span>{rt.term}</span>
                  {rt.domain && <span className="text-[0.625rem] text-slate-400">{rt.domain}</span>}
                </div>
                <p className="text-[0.6875rem] text-slate-400 line-clamp-1 mt-0.5">{rt.definition}</p>
              </button>
            ))
          )}
        </div>
      ) : loading ? (
        <div className="flex-1 flex flex-col items-center justify-center py-8 text-center space-y-2">
          <div className="inline-block h-6 w-6 animate-spin rounded-full border-2 border-sky-400 border-t-transparent" />
          <p className="text-xs text-slate-400">Consulting AI technical concordance…</p>
        </div>
      ) : error ? (
        <div className="flex-1 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
          <p className="font-semibold">Unable to fetch definition</p>
          <p className="text-[0.6875rem] text-rose-300/80 mt-1">{error}</p>
        </div>
      ) : entry ? (
        <div className="space-y-3 flex-1 min-h-0 overflow-y-auto scroll-stable pr-1">
          {/* Term Title & Cache Chip */}
          <div className="flex items-baseline justify-between gap-2">
            <h3
              className={`text-base font-bold text-sky-200 tracking-tight truncate ${
                looksLikeCodeTerm(entry.term) ? 'font-mono' : 'capitalize'
              }`}
            >
              {entry.term}
            </h3>
            <div className="flex items-center gap-1.5 shrink-0">
              {entry.cached && (
                <span className="text-[0.625rem] text-emerald-400 bg-emerald-950/60 px-1.5 py-0.5 rounded border border-emerald-500/30">
                  instant cache
                </span>
              )}
              {cardId && dismissedTerms[entryKey] && !isEntryInCardList && (
                <button
                  type="button"
                  disabled={addingToCard}
                  onClick={() => void handleAddToCard()}
                  className="rounded border border-sky-400/40 bg-sky-950/70 px-2 py-0.5 text-[0.625rem] font-semibold text-sky-200 hover:bg-sky-900 cursor-pointer"
                >
                  + Add to Card
                </button>
              )}
            </div>
          </div>

          {/* Ask user whether to add this LLM definition to the card's definitions list */}
          {cardId && (isEntryInCardList || !dismissedTerms[entryKey]) && (
            <AddToDefinitionsPrompt
              term={entry.term}
              alreadyAdded={isEntryInCardList}
              saving={addingToCard}
              error={addError}
              onConfirm={() => void handleAddToCard()}
              onDismiss={() => setDismissedTerms((prev) => ({ ...prev, [entryKey]: true }))}
              compact={true}
            />
          )}

          {/* Core Definition */}
          <div className="rounded-lg border border-sky-500/20 bg-sky-950/30 p-2.5">
            <p className="text-[0.625rem] font-semibold text-sky-300 uppercase tracking-wider mb-1">
              Definition
            </p>
            <p className="text-xs leading-relaxed text-slate-200 font-medium">
              {entry.definition}
            </p>
          </div>

          {/* Context Explanation */}
          {entry.context_explanation && (
            <div className="space-y-1">
              <p className="text-[0.625rem] font-semibold text-slate-400 uppercase tracking-wider">
                Why It Matters Here
              </p>
              <p className="text-xs leading-relaxed text-slate-300">
                {entry.context_explanation}
              </p>
            </div>
          )}

          {/* Code / Concrete Example */}
          {entry.example && (
            <div className="rounded-lg border border-ink-line bg-slate-950/80 p-2 text-xs">
              <p className="text-[0.625rem] font-semibold text-amber-300/90 uppercase tracking-wider mb-1">
                Concrete Example
              </p>
              <code className="block font-mono text-[0.6875rem] text-emerald-300 bg-slate-900 px-2 py-1.5 rounded overflow-x-auto whitespace-pre-wrap">
                {entry.example}
              </code>
            </div>
          )}

          {/* Related Terms / Concordance Navigation */}
          {entry.related_terms && entry.related_terms.length > 0 && (
            <div className="pt-2 border-t border-ink-line/50">
              <p className="text-[0.625rem] font-semibold text-slate-400 uppercase tracking-wider mb-1.5">
                Related Concepts (Click to explore)
              </p>
              <div className="flex flex-wrap gap-1.5">
                {entry.related_terms.map((rt, i) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() => {
                      void doLookup(rt)
                      onLookupNewTerm?.(rt)
                    }}
                    className="rounded-md border border-slate-700/60 bg-slate-800/60 px-2 py-0.5 text-[0.6875rem] text-sky-200 hover:border-sky-400 hover:bg-sky-900/40 transition-colors"
                  >
                    + {rt}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="flex-1 flex items-center justify-center py-4 text-center text-xs text-slate-400">
          Click any word or type in the search bar above to look up its definition.
        </div>
      )}

      {/* Footer hint */}
      <div className="mt-3 pt-2 border-t border-ink-line/40 flex items-center justify-between text-[0.625rem] text-slate-500">
        <span>Tip: Highlight any phrase in text to define it</span>
        <span>Esc to close</span>
      </div>
    </div>
  )
}
