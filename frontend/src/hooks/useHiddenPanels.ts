import { useSyncExternalStore } from 'react'
import { storage } from '../utils/storage'

/** Panels the user can remove from the Review workbench entirely.
 *
 *  A removed panel is not collapsed to a rail or a bar: it is not rendered at
 *  all. The choice persists across reloads, and the app header shows a
 *  restore button (left of Search) for as long as anything is removed. The
 *  state lives in a tiny external store, not in the Review page, because the
 *  header that restores panels is rendered outside the page. */
export type RemovablePanelId = 'lexicon' | 'console'

export type HiddenPanelsState = Record<RemovablePanelId, boolean>

export const REMOVABLE_PANELS: ReadonlyArray<{ id: RemovablePanelId; label: string }> = [
  { id: 'lexicon', label: 'Lexicon' },
  { id: 'console', label: 'Testcases Console' },
]

export const HIDDEN_PANELS_STORAGE_KEY = 'memorization.hiddenPanels'
// Older builds hid the lexicon via a flag inside the workbench layout blob.
const LEGACY_LAYOUT_KEY = 'memorization.reviewWorkbenchLayout'

const DEFAULT_STATE: HiddenPanelsState = { lexicon: false, console: false }

export function parseHiddenPanels(raw: string | null, legacyLayoutRaw: string | null = null): HiddenPanelsState {
  if (raw !== null) {
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown> | null
      if (parsed && typeof parsed === 'object') {
        return { lexicon: parsed.lexicon === true, console: parsed.console === true }
      }
    } catch {
      /* fall through to the legacy flag / defaults */
    }
  }
  if (legacyLayoutRaw) {
    try {
      const legacy = JSON.parse(legacyLayoutRaw) as Record<string, unknown> | null
      if (legacy && legacy.lexiconHidden === true) return { ...DEFAULT_STATE, lexicon: true }
    } catch {
      /* ignore */
    }
  }
  return DEFAULT_STATE
}

let state: HiddenPanelsState = parseHiddenPanels(
  storage.get(HIDDEN_PANELS_STORAGE_KEY),
  storage.get(LEGACY_LAYOUT_KEY),
)
const listeners = new Set<() => void>()

function emit(next: HiddenPanelsState) {
  if (next.lexicon === state.lexicon && next.console === state.console) return
  state = next
  storage.setJson(HIDDEN_PANELS_STORAGE_KEY, state)
  listeners.forEach((fn) => fn())
}

function onStorage(e: StorageEvent) {
  if (e.key !== HIDDEN_PANELS_STORAGE_KEY) return
  const next = parseHiddenPanels(e.newValue)
  if (next.lexicon !== state.lexicon || next.console !== state.console) {
    state = next
    listeners.forEach((fn) => fn())
  }
}

function subscribe(listener: () => void) {
  const wasEmpty = listeners.size === 0
  listeners.add(listener)
  if (wasEmpty && typeof window !== 'undefined') {
    // Keep several open tabs in agreement with a single shared listener.
    window.addEventListener('storage', onStorage)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0 && typeof window !== 'undefined') {
      window.removeEventListener('storage', onStorage)
    }
  }
}

const getSnapshot = () => state

export const hiddenPanels = {
  get: getSnapshot,
  hide(id: RemovablePanelId) {
    emit({ ...state, [id]: true })
  },
  show(id: RemovablePanelId) {
    emit({ ...state, [id]: false })
  },
  showAll() {
    emit(DEFAULT_STATE)
  },
}

export function useHiddenPanels() {
  const current = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  const hiddenList = REMOVABLE_PANELS.filter((p) => current[p.id])
  return {
    hidden: current,
    hiddenList,
    hide: hiddenPanels.hide,
    show: hiddenPanels.show,
    showAll: hiddenPanels.showAll,
  }
}
