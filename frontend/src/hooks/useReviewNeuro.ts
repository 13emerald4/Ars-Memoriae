import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { PretestPredictionResponse, SpreadingActivationNode } from '../api/types'

interface UseReviewNeuroParams {
  itemId: string | undefined
  itemState: string | null | undefined
  itemMnemonicVignette: string | null | undefined
  enablePredictionMode: boolean | undefined
}

/** Manages mnemonic vignettes, counterfactual prompt mutation, spreading-activation links,
 *  and pre-test prediction state for the active review card. */
export function useReviewNeuro({
  itemId,
  itemState,
  itemMnemonicVignette,
  enablePredictionMode,
}: UseReviewNeuroParams) {
  const [showMnemonic, setShowMnemonic] = useState(false)
  const [mnemonicLoading, setMnemonicLoading] = useState(false)
  const [mnemonicText, setMnemonicText] = useState<string | null>(null)

  const [mutatedPrompt, setMutatedPrompt] = useState<string | null>(null)
  const [mutationType, setMutationType] = useState<string>('counterfactual')
  const [mutationLoading, setMutationLoading] = useState(false)

  const [showAssociative, setShowAssociative] = useState(false)
  const [associativeLoading, setAssociativeLoading] = useState(false)
  const [relatedNodes, setRelatedNodes] = useState<SpreadingActivationNode[]>([])

  const [showPretest, setShowPretest] = useState(false)
  const [pretestPrediction, setPretestPrediction] = useState('')
  const [pretestConfidence, setPretestConfidence] = useState(2)
  const [pretestResult, setPretestResult] = useState<PretestPredictionResponse | null>(null)
  const [pretestSubmitting, setPretestSubmitting] = useState(false)

  useEffect(() => {
    setShowMnemonic(false)
    setMnemonicText(itemMnemonicVignette || null)
    setMutatedPrompt(null)
    setShowAssociative(false)
    setRelatedNodes([])
    setPretestPrediction('')
    setPretestResult(null)
    setShowPretest(Boolean(enablePredictionMode && itemState === 'new'))
  }, [itemId, itemState, itemMnemonicVignette, enablePredictionMode])

  const handleToggleMnemonic = useCallback(async () => {
    if (showMnemonic) {
      setShowMnemonic(false)
      return
    }
    setShowMnemonic(true)
    if (!mnemonicText && itemId) {
      setMnemonicLoading(true)
      try {
        const res = await api.generateMnemonic(itemId)
        setMnemonicText(res.mnemonic_vignette)
      } catch (err) {
        console.error('Failed to generate mnemonic:', err)
      } finally {
        setMnemonicLoading(false)
      }
    }
  }, [showMnemonic, mnemonicText, itemId])

  const handleRegenerateMnemonic = useCallback(async () => {
    if (!itemId) return
    setMnemonicLoading(true)
    try {
      const res = await api.generateMnemonic(itemId)
      setMnemonicText(res.mnemonic_vignette)
    } catch (err) {
      console.error('Failed to regenerate mnemonic:', err)
    } finally {
      setMnemonicLoading(false)
    }
  }, [itemId])

  const handleMutatePrompt = useCallback(
    async (mType?: string) => {
      if (!itemId) return
      const targetType = mType || mutationType
      setMutationLoading(true)
      try {
        const res = await api.mutatePrompt(itemId, targetType)
        setMutatedPrompt(res.mutated_prompt)
        setMutationType(targetType)
      } catch (err) {
        console.error('Failed to mutate prompt:', err)
      } finally {
        setMutationLoading(false)
      }
    },
    [itemId, mutationType],
  )

  const handleToggleAssociative = useCallback(async () => {
    if (showAssociative) {
      setShowAssociative(false)
      return
    }
    setShowAssociative(true)
    if (relatedNodes.length === 0 && itemId) {
      setAssociativeLoading(true)
      try {
        const res = await api.getRelatedCards(itemId)
        setRelatedNodes(res.activated_nodes)
      } catch (err) {
        console.error('Failed to get related cards:', err)
      } finally {
        setAssociativeLoading(false)
      }
    }
  }, [showAssociative, relatedNodes.length, itemId])

  const handleSubmitPretest = useCallback(async () => {
    if (!itemId || !pretestPrediction.trim()) return
    setPretestSubmitting(true)
    try {
      const res = await api.submitPrediction(itemId, pretestPrediction.trim(), pretestConfidence)
      setPretestResult(res)
    } catch (err) {
      console.error('Failed to submit pretest prediction:', err)
    } finally {
      setPretestSubmitting(false)
    }
  }, [itemId, pretestPrediction, pretestConfidence])

  return {
    showMnemonic,
    setShowMnemonic,
    mnemonicLoading,
    mnemonicText,
    mutatedPrompt,
    setMutatedPrompt,
    mutationType,
    mutationLoading,
    showAssociative,
    setShowAssociative,
    associativeLoading,
    relatedNodes,
    showPretest,
    setShowPretest,
    pretestPrediction,
    setPretestPrediction,
    pretestConfidence,
    setPretestConfidence,
    pretestResult,
    pretestSubmitting,
    handleToggleMnemonic,
    handleRegenerateMnemonic,
    handleMutatePrompt,
    handleToggleAssociative,
    handleSubmitPretest,
  }
}
