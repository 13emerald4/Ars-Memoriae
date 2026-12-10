import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  VIMIUM_MODE_EVENT,
  VIMIUM_MODE_STORAGE_KEY,
  getVimiumMode,
  setVimiumMode,
  subscribeVimiumMode,
  toggleVimiumMode,
} from '../utils/vimiumMode'

function memoryStorage(): Storage {
  const data = new Map<string, string>()
  return {
    getItem: (k) => (data.has(k) ? data.get(k)! : null),
    setItem: (k, v) => void data.set(k, String(v)),
    removeItem: (k) => void data.delete(k),
    clear: () => data.clear(),
    key: (i) => [...data.keys()][i] ?? null,
    get length() {
      return data.size
    },
  }
}

describe('vimiumMode utility', () => {
  let local: Storage
  let listeners: Map<string, Set<(ev: unknown) => void>>

  beforeEach(() => {
    local = memoryStorage()
    listeners = new Map()
    vi.stubGlobal('window', {
      localStorage: local,
      addEventListener: (type: string, fn: (ev: unknown) => void) => {
        if (!listeners.has(type)) listeners.set(type, new Set())
        listeners.get(type)!.add(fn)
      },
      removeEventListener: (type: string, fn: (ev: unknown) => void) => {
        listeners.get(type)?.delete(fn)
      },
      dispatchEvent: (ev: { type: string }) => {
        listeners.get(ev.type)?.forEach((fn) => fn(ev))
        return true
      },
    })
    vi.stubGlobal('CustomEvent', class {
      type: string
      detail: unknown
      constructor(type: string, init?: { detail?: unknown }) {
        this.type = type
        this.detail = init?.detail
      }
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('defaults to false when storage is unset', () => {
    expect(getVimiumMode()).toBe(false)
  })

  it('persists enabled state via storage and toggles cleanly', () => {
    expect(setVimiumMode(true)).toBe(true)
    expect(getVimiumMode()).toBe(true)
    expect(local.getItem(VIMIUM_MODE_STORAGE_KEY)).toBe('1')

    expect(toggleVimiumMode()).toBe(false)
    expect(getVimiumMode()).toBe(false)
    expect(local.getItem(VIMIUM_MODE_STORAGE_KEY)).toBe('0')
  })

  it('notifies subscribers on local change and storage events, and unsubscribes cleanly', () => {
    const spy = vi.fn()
    const unsub = subscribeVimiumMode(spy)

    setVimiumMode(true)
    expect(spy).toHaveBeenCalledTimes(1)

    // Cross-tab storage event
    listeners.get('storage')?.forEach((fn) => fn({ key: VIMIUM_MODE_STORAGE_KEY }))
    expect(spy).toHaveBeenCalledTimes(2)

    // Unrelated storage key should not fire
    listeners.get('storage')?.forEach((fn) => fn({ key: 'other.key' }))
    expect(spy).toHaveBeenCalledTimes(2)

    unsub()
    expect(listeners.get(VIMIUM_MODE_EVENT)?.size ?? 0).toBe(0)
    expect(listeners.get('storage')?.size ?? 0).toBe(0)
    setVimiumMode(false)
    expect(spy).toHaveBeenCalledTimes(2)
  })
})
