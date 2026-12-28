import { useCallback, useSyncExternalStore } from 'react'
import {
  getVimCoachVisible,
  getVimMode,
  getVimRelativeLineNumbers,
  setVimCoachVisible,
  setVimMode,
  setVimRelativeLineNumbers,
  subscribeVimPrefs,
  toggleVimCoachVisible,
  toggleVimMode,
  toggleVimRelativeLineNumbers,
} from '../utils/vimMode'

/** Global preference hook for practicing Neovim/Vim modal editing inside CodeEditor. */
export function useVimMode(): [boolean, (enabled: boolean) => void, () => void] {
  const enabled = useSyncExternalStore(subscribeVimPrefs, getVimMode, () => false)

  const setEnabled = useCallback((next: boolean) => {
    setVimMode(next)
  }, [])

  const toggle = useCallback(() => {
    toggleVimMode()
  }, [])

  return [enabled, setEnabled, toggle]
}

export function useVimRelativeLineNumbers(): [boolean, (enabled: boolean) => void, () => void] {
  const enabled = useSyncExternalStore(subscribeVimPrefs, getVimRelativeLineNumbers, () => true)

  const setEnabled = useCallback((next: boolean) => {
    setVimRelativeLineNumbers(next)
  }, [])

  const toggle = useCallback(() => {
    toggleVimRelativeLineNumbers()
  }, [])

  return [enabled, setEnabled, toggle]
}

export function useVimCoachVisible(): [boolean, (visible: boolean) => void, () => void] {
  const visible = useSyncExternalStore(subscribeVimPrefs, getVimCoachVisible, () => true)

  const setVisible = useCallback((next: boolean) => {
    setVimCoachVisible(next)
  }, [])

  const toggle = useCallback(() => {
    toggleVimCoachVisible()
  }, [])

  return [visible, setVisible, toggle]
}
