export type IdeHighlightSource = 'code_editor' | 'prose' | 'popout' | 'other'

export interface IdeSelectionSnapshot {
  text: string
  context: string | null
  source: IdeHighlightSource
  updatedAt: number
}

type SelectionListener = (selection: IdeSelectionSnapshot | null) => void
type RequestListener = (prompt: string, selection: IdeSelectionSnapshot | null) => void

let latestSelection: IdeSelectionSnapshot | null = null
const selectionListeners = new Set<SelectionListener>()
const requestListeners = new Set<RequestListener>()

export function reportIdeSelection(
  text: string,
  context?: string | null,
  source: IdeHighlightSource = 'other',
): void {
  const trimmed = text.trim()
  if (!trimmed) return
  latestSelection = {
    text: trimmed,
    context: context ? context.slice(0, 4000) : null,
    source,
    updatedAt: Date.now(),
  }
  selectionListeners.forEach((fn) => fn(latestSelection))
}

export function clearIdeSelection(): void {
  if (!latestSelection) return
  latestSelection = null
  selectionListeners.forEach((fn) => fn(null))
}

export function getLatestIdeSelection(): IdeSelectionSnapshot | null {
  return latestSelection
}

export function subscribeIdeSelection(listener: SelectionListener): () => void {
  selectionListeners.add(listener)
  return () => {
    selectionListeners.delete(listener)
  }
}

export function triggerIdeRequest(
  prompt: string,
  selectionOverride?: { text: string; context?: string | null; source?: IdeHighlightSource },
): void {
  if (selectionOverride?.text.trim()) {
    reportIdeSelection(
      selectionOverride.text,
      selectionOverride.context ?? null,
      selectionOverride.source ?? 'other',
    )
  }
  requestListeners.forEach((fn) => fn(prompt, latestSelection))
}

export function subscribeIdeRequest(listener: RequestListener): () => void {
  requestListeners.add(listener)
  return () => {
    requestListeners.delete(listener)
  }
}
