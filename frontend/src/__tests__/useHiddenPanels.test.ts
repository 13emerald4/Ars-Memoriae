import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  HIDDEN_PANELS_STORAGE_KEY,
  hiddenPanels,
  parseHiddenPanels,
} from '../hooks/useHiddenPanels'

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

describe('parseHiddenPanels', () => {
  it('defaults to both panels visible when storage is empty or malformed', () => {
    expect(parseHiddenPanels(null)).toEqual({ lexicon: false, console: false })
    expect(parseHiddenPanels('{not json')).toEqual({ lexicon: false, console: false })
    expect(parseHiddenPanels('null')).toEqual({ lexicon: false, console: false })
  })

  it('parses explicit boolean flags and rejects non-boolean values', () => {
    expect(parseHiddenPanels(JSON.stringify({ lexicon: true }))).toEqual({
      lexicon: true,
      console: false,
    })
    expect(parseHiddenPanels(JSON.stringify({ console: true }))).toEqual({
      lexicon: false,
      console: true,
    })
    expect(parseHiddenPanels(JSON.stringify({ lexicon: true, console: true }))).toEqual({
      lexicon: true,
      console: true,
    })
    expect(parseHiddenPanels(JSON.stringify({ lexicon: 'yes', console: 1 }))).toEqual({
      lexicon: false,
      console: false,
    })
  })

  it('migrates legacy lexiconHidden flag when hiddenPanels is unset or corrupt', () => {
    expect(parseHiddenPanels(null, JSON.stringify({ lexiconHidden: true }))).toEqual({
      lexicon: true,
      console: false,
    })
    expect(parseHiddenPanels('{bad', JSON.stringify({ lexiconHidden: true }))).toEqual({
      lexicon: true,
      console: false,
    })
    expect(parseHiddenPanels(null, JSON.stringify({ lexiconHidden: false }))).toEqual({
      lexicon: false,
      console: false,
    })
  })

  it('prefers explicit hiddenPanels over legacy lexiconHidden flag', () => {
    expect(
      parseHiddenPanels(
        JSON.stringify({ lexicon: false, console: true }),
        JSON.stringify({ lexiconHidden: true }),
      ),
    ).toEqual({
      lexicon: false,
      console: true,
    })
  })
})

describe('hiddenPanels store', () => {
  let local: Storage

  beforeEach(() => {
    local = memoryStorage()
    vi.stubGlobal('window', { localStorage: local })
    hiddenPanels.showAll()
  })

  afterEach(() => {
    hiddenPanels.showAll()
    vi.unstubAllGlobals()
  })

  it('hides, shows, and persists panel state', () => {
    expect(hiddenPanels.get()).toEqual({ lexicon: false, console: false })

    hiddenPanels.hide('lexicon')
    expect(hiddenPanels.get()).toEqual({ lexicon: true, console: false })
    expect(JSON.parse(local.getItem(HIDDEN_PANELS_STORAGE_KEY)!)).toEqual({
      lexicon: true,
      console: false,
    })

    hiddenPanels.hide('console')
    expect(hiddenPanels.get()).toEqual({ lexicon: true, console: true })
    expect(JSON.parse(local.getItem(HIDDEN_PANELS_STORAGE_KEY)!)).toEqual({
      lexicon: true,
      console: true,
    })

    hiddenPanels.show('lexicon')
    expect(hiddenPanels.get()).toEqual({ lexicon: false, console: true })

    hiddenPanels.showAll()
    expect(hiddenPanels.get()).toEqual({ lexicon: false, console: false })
    expect(JSON.parse(local.getItem(HIDDEN_PANELS_STORAGE_KEY)!)).toEqual({
      lexicon: false,
      console: false,
    })
  })
})
