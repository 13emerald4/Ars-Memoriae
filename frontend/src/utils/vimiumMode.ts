import { storage } from './storage'

export const VIMIUM_MODE_STORAGE_KEY = 'ars.vimiumMode.v1'
export const VIMIUM_MODE_EVENT = 'ars:vimium-mode-change'

export function getVimiumMode(): boolean {
  return storage.get(VIMIUM_MODE_STORAGE_KEY) === '1'
}

export function setVimiumMode(enabled: boolean): boolean {
  storage.set(VIMIUM_MODE_STORAGE_KEY, enabled ? '1' : '0')
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    try {
      window.dispatchEvent(new CustomEvent(VIMIUM_MODE_EVENT, { detail: enabled }))
    } catch {
      // ignore in restricted environments
    }
  }
  return enabled
}

export function toggleVimiumMode(): boolean {
  return setVimiumMode(!getVimiumMode())
}

export function subscribeVimiumMode(listener: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') {
    return () => {}
  }
  const onCustom = () => listener()
  const onStorage = (e: StorageEvent) => {
    if (e.key === VIMIUM_MODE_STORAGE_KEY) listener()
  }
  window.addEventListener(VIMIUM_MODE_EVENT, onCustom)
  window.addEventListener('storage', onStorage)
  return () => {
    window.removeEventListener(VIMIUM_MODE_EVENT, onCustom)
    window.removeEventListener('storage', onStorage)
  }
}
