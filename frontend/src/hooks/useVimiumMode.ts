import { useCallback, useSyncExternalStore } from 'react'
import {
  getVimiumMode,
  setVimiumMode,
  subscribeVimiumMode,
  toggleVimiumMode,
} from '../utils/vimiumMode'

/** Preference flag that prevents passive autofocus and bare 1-4 / Space hotkeys
 *  so Vimium navigation (j/k/3j/f/gi) works immediately without fighting focus. */
export function useVimiumMode(): [boolean, (enabled: boolean) => void, () => void] {
  const enabled = useSyncExternalStore(subscribeVimiumMode, getVimiumMode, () => false)

  const setEnabled = useCallback((next: boolean) => {
    setVimiumMode(next)
  }, [])

  const toggle = useCallback(() => {
    toggleVimiumMode()
  }, [])

  return [enabled, setEnabled, toggle]
}
