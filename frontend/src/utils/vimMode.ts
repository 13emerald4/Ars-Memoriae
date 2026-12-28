import { storage } from './storage'

export const VIM_MODE_STORAGE_KEY = 'ars.vimMode.v1'
export const VIM_RELATIVE_LN_STORAGE_KEY = 'ars.vimRelativeLn.v1'
export const VIM_COACH_STORAGE_KEY = 'ars.vimCoach.v1'
export const VIM_MODE_EVENT = 'ars:vim-mode-change'

function emitVimEvent() {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    try {
      window.dispatchEvent(new CustomEvent(VIM_MODE_EVENT))
    } catch {
      // ignore in restricted environments
    }
  }
}

export function getVimMode(): boolean {
  return storage.get(VIM_MODE_STORAGE_KEY) === '1'
}

export function setVimMode(enabled: boolean): boolean {
  storage.set(VIM_MODE_STORAGE_KEY, enabled ? '1' : '0')
  emitVimEvent()
  return enabled
}

export function toggleVimMode(): boolean {
  return setVimMode(!getVimMode())
}

/** Relative line numbers default ON when Vim mode is enabled (great for learning count motions like 5j / 3d). */
export function getVimRelativeLineNumbers(): boolean {
  const raw = storage.get(VIM_RELATIVE_LN_STORAGE_KEY)
  return raw === null ? true : raw === '1'
}

export function setVimRelativeLineNumbers(enabled: boolean): boolean {
  storage.set(VIM_RELATIVE_LN_STORAGE_KEY, enabled ? '1' : '0')
  emitVimEvent()
  return enabled
}

export function toggleVimRelativeLineNumbers(): boolean {
  return setVimRelativeLineNumbers(!getVimRelativeLineNumbers())
}

/** Compact contextual Neovim coach strip defaults ON while learning. */
export function getVimCoachVisible(): boolean {
  const raw = storage.get(VIM_COACH_STORAGE_KEY)
  return raw === null ? true : raw === '1'
}

export function setVimCoachVisible(visible: boolean): boolean {
  storage.set(VIM_COACH_STORAGE_KEY, visible ? '1' : '0')
  emitVimEvent()
  return visible
}

export function toggleVimCoachVisible(): boolean {
  return setVimCoachVisible(!getVimCoachVisible())
}

export function subscribeVimPrefs(listener: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') {
    return () => {}
  }
  const onCustom = () => listener()
  const onStorage = (e: StorageEvent) => {
    if (
      e.key === VIM_MODE_STORAGE_KEY ||
      e.key === VIM_RELATIVE_LN_STORAGE_KEY ||
      e.key === VIM_COACH_STORAGE_KEY
    ) {
      listener()
    }
  }
  window.addEventListener(VIM_MODE_EVENT, onCustom)
  window.addEventListener('storage', onStorage)
  return () => {
    window.removeEventListener(VIM_MODE_EVENT, onCustom)
    window.removeEventListener('storage', onStorage)
  }
}
