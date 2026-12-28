import { dialogs } from './dialogs'
import { useEffect, useState, useMemo, useCallback, useRef, useDeferredValue, useOptimistic, useTransition } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import type { Deck, DeckDocumentOut, DeckStats, Lesson, QueueItem } from '../api/types'
import { CodeEditor } from './CodeEditor'
import { RichText } from './RichText'
import { Spinner } from './ui'
import { SocraticLessonPanel } from '../pages/review/LessonGate'
import { isCodeCard, extractCleanCode, detectCodeLanguage } from '../utils/codeUtils'
import { CardAnalyticsModal } from './CardAnalyticsModal'
import { CompactDeckDistributionBars, CompactCardProgressionBar } from './DeckReviewStatsBar'
import { storage } from '../utils/storage'
import { NativeDialog } from './NativeDialog'
import { getErrorMessage } from '../utils/errors'
import { useReorderableSections } from '../hooks/useReorderableSections'
import { ReorderableSectionFrame } from './ReorderableSectionFrame'

export type DeckViewerPreviewSectionId = 'question' | 'neuroscience' | 'reference'

export interface CardCommentItem {
  id: string
  text: string
  createdAt: string
}

export function loadCardComments(cardId: string): CardCommentItem[] {
  try {
    const raw = storage.get(`ars_card_comments_${cardId}`)
    return raw ? JSON.parse(raw) : []
  } catch {
    return []
  }
}

export function persistCardComments(cardId: string, list: CardCommentItem[]) {
  try {
    storage.set(`ars_card_comments_${cardId}`, JSON.stringify(list))
  } catch {
    // ignore
  }
}

export interface DeckCardsViewerProps {
  isOpen: boolean
  onClose: () => void
  deckId: string | null
  deckName?: string | null
  currentCardId?: string | null
  onSelectCard?: (card: QueueItem) => void
  codeLanguage?: string
  allDecks?: Deck[]
}

interface DropdownDeckNode {
  id: string
  title: string
  parentId: string | null
  elementCount: number
  stats?: DeckStats | null
  children: DropdownDeckNode[]
}

function buildDropdownDeckTree(decks: Deck[]): DropdownDeckNode[] {
  const childrenMap = new Map<string | null, Deck[]>()
  for (const d of decks) {
    const p = d.parent_id || null
    if (!childrenMap.has(p)) childrenMap.set(p, [])
    childrenMap.get(p)!.push(d)
  }

  function nodeFor(d: Deck): DropdownDeckNode {
    const kids = (childrenMap.get(d.id) || []).map(nodeFor)
    return {
      id: d.id,
      title: d.name,
      parentId: d.parent_id,
      elementCount: d.total_card_count ?? d.card_count,
      stats: d.stats,
      children: kids,
    }
  }

  const deckIds = new Set(decks.map((d) => d.id))
  const roots = decks.filter((d) => !d.parent_id || !deckIds.has(d.parent_id))
  return roots.map(nodeFor)
}

export function DeckCardsViewer({
  isOpen,
  onClose,
  deckId,
  deckName,
  currentCardId,
  onSelectCard,
  codeLanguage = 'typescript',
  allDecks: propDecks,
}: DeckCardsViewerProps) {
  const [cards, setCards] = useState<QueueItem[]>([])
  const [optimisticCards, applyOptimisticCards] = useOptimistic<
    QueueItem[],
    (prev: QueueItem[]) => QueueItem[]
  >(cards, (state, updater) => updater(state))
  const [, startCardTransition] = useTransition()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selectedCardId, setSelectedCardId] = useState<string | null>(null)
  const [analyticsCardId, setAnalyticsCardId] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const deferredSearchQuery = useDeferredValue(searchQuery)
  const [filterType, setFilterType] = useState<'both' | 'code' | 'qa'>('both')
  const [filterDifficulty, setFilterDifficulty] = useState<'all' | 'easy' | 'medium' | 'hard'>('all')
  const [copiedCode, setCopiedCode] = useState(false)
  const [showTestsSection, setShowTestsSection] = useState(false)
  const [showLessonSection, setShowLessonSection] = useState(true)
  const [selectedLesson, setSelectedLesson] = useState<Lesson | null>(null)
  const [lessonLoading, setLessonLoading] = useState(false)
  const lessonCacheRef = useRef<Map<string, Lesson>>(new Map())

  const {
    sections: previewSections,
    draggingId: previewDraggingId,
    dragOverId: previewDragOverId,
    dropPosition: previewDropPosition,
    collapsedMap: previewCollapsedMap,
    moveSection: movePreviewSection,
    toggleCollapse: togglePreviewCollapse,
    handleDragStart: handlePreviewDragStart,
    handleDragOver: handlePreviewDragOver,
    handleDragLeave: handlePreviewDragLeave,
    handleDrop: handlePreviewDrop,
    handleDragEnd: handlePreviewDragEnd,
  } = useReorderableSections<DeckViewerPreviewSectionId>({
    storageKey: 'memorization.deckViewerPreviewSectionOrder',
    defaultOrder: ['question', 'neuroscience', 'reference'] as const,
    collapsedStorageKey: 'memorization.deckViewerCollapsedSections',
  })

  // Active deck state (supports switching decks via dropdown in viewer)
  const [activeDeckId, setActiveDeckId] = useState<string | null>(deckId)
  const [activeDeckName, setActiveDeckName] = useState<string | null>(deckName || null)
  const [allDecks, setAllDecks] = useState<Deck[]>(propDecks || [])
  const [showDeckDropdown, setShowDeckDropdown] = useState(false)
  const [deckSearchQuery, setDeckSearchQuery] = useState('')
  const deferredDeckSearchQuery = useDeferredValue(deckSearchQuery)
  const [expandedDeckIds, setExpandedDeckIds] = useState<Set<string>>(new Set())
  const dropdownRef = useRef<HTMLDivElement>(null)
  const previewScrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    setActiveDeckId(deckId)
    setActiveDeckName(deckName || null)
  }, [deckId, deckName])

  // Fetch all decks and stats when viewer is open
  useEffect(() => {
    if (!isOpen) return
    api.decks().then((data) => {
      setAllDecks(data)
      setExpandedDeckIds(new Set(data.map((d) => d.id)))
    }).catch(() => {})
  }, [isOpen])

  // Close dropdown on click outside
  useEffect(() => {
    if (!showDeckDropdown) return
    const handleMouseDown = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setShowDeckDropdown(false)
      }
    }
    window.addEventListener('mousedown', handleMouseDown)
    return () => window.removeEventListener('mousedown', handleMouseDown)
  }, [showDeckDropdown])

  const currentDeck = useMemo(() => {
    if (!activeDeckId) return null
    return allDecks.find((d) => d.id === activeDeckId) || null
  }, [allDecks, activeDeckId])

  const currentDeckStats = useMemo(() => {
    return currentDeck?.stats || null
  }, [currentDeck])

  const deckTree = useMemo(() => {
    return buildDropdownDeckTree(allDecks)
  }, [allDecks])

  // High-level short comments for cards (displayed where "Active" badge sits)
  const [shortComments, setShortComments] = useState<Record<string, string>>(() => {
    try {
      const raw = storage.get('ars_card_short_comments')
      return raw ? JSON.parse(raw) : {}
    } catch {
      return {}
    }
  })
  const [editingShortCommentCardId, setEditingShortCommentCardId] = useState<string | null>(null)
  const [editingShortCommentText, setEditingShortCommentText] = useState('')

  const handleSaveShortComment = (cardId: string, text: string) => {
    const trimmed = text.trim()
    setShortComments((prev) => {
      const next = { ...prev }
      if (trimmed) {
        next[cardId] = trimmed
      } else {
        delete next[cardId]
      }
      try {
        storage.set('ars_card_short_comments', JSON.stringify(next))
      } catch {
        // ignore
      }
      return next
    })
    setEditingShortCommentCardId(null)
    setEditingShortCommentText('')
  }

  // Deck documentation state
  const [deckDocs, setDeckDocs] = useState<DeckDocumentOut[]>([])
  const [showDocsModal, setShowDocsModal] = useState(false)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [docTitle, setDocTitle] = useState('')
  const [uploadingDoc, setUploadingDoc] = useState(false)
  const [docUploadError, setDocUploadError] = useState<string | null>(null)
  const [deletingDocId, setDeletingDocId] = useState<string | null>(null)

  // Neuroscience & Memory Palace state
  const [autoPalacing, setAutoPalacing] = useState(false)
  const [clearingPalace, setClearingPalace] = useState(false)
  const [editingLocus, setEditingLocus] = useState('')
  const [editingMnemonic, setEditingMnemonic] = useState('')
  const [savingNeuroProps, setSavingNeuroProps] = useState(false)
  const [generatingMnemonic, setGeneratingMnemonic] = useState(false)
  const hasPalaceLoci = useMemo(() => cards.some((c) => Boolean(c.spatial_locus)), [cards])

  // Fetch cards when opened
  const loadCards = useCallback(async (id: string) => {
    try {
      setLoading(true)
      setError(null)
      const data = await api.deckPersistItems(id)
      const sorted = [...data].sort((a, b) => {
        if (a.position != null && b.position != null) {
          return a.position - b.position
        }
        if (a.position != null) return -1
        if (b.position != null) return 1
        return 0
      })
      setCards(sorted)
      if (sorted.length > 0) {
        // If current card is in list, select it; otherwise select first card
        if (currentCardId && sorted.some((c) => c.id === currentCardId)) {
          setSelectedCardId(currentCardId)
        } else {
          setSelectedCardId(sorted[0].id)
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [currentCardId])

  const handleMoveCard = (e: React.MouseEvent, cardId: string, direction: 'up' | 'down') => {
    e.stopPropagation()
    const index = optimisticCards.findIndex((c) => c.id === cardId)
    if (index === -1) return
    const targetIndex = direction === 'up' ? index - 1 : index + 1
    if (targetIndex < 0 || targetIndex >= optimisticCards.length) return

    const newCards = [...optimisticCards]
    const [moved] = newCards.splice(index, 1)
    newCards.splice(targetIndex, 0, moved)

    const reorderedItems = newCards.map((c, i) => ({
      ...c,
      position: i + 1,
    }))

    startCardTransition(async () => {
      applyOptimisticCards(() => reorderedItems)
      try {
        await api.reorderCards(
          reorderedItems.map((c) => ({
            id: c.id,
            position: c.position!,
            deck_id: c.deck_or_source_id,
          })),
        )
        setCards(reorderedItems)
      } catch (err: unknown) {
        dialogs.error(err, 'Failed to reorder cards.')
      }
    })
  }

  // Fetch deck documentation
  const loadDeckDocs = useCallback(async (id: string) => {
    try {
      const res = await api.getDeckDocuments(id)
      setDeckDocs(res?.documents || [])
    } catch {
      // ignore
    }
  }, [])

  useEffect(() => {
    if (isOpen && activeDeckId) {
      void loadCards(activeDeckId)
      void loadDeckDocs(activeDeckId)
    }
  }, [isOpen, activeDeckId, loadCards, loadDeckDocs])

  const handleSelectDeckFromDropdown = (id: string, name: string) => {
    setShowDeckDropdown(false)
    startCardTransition(() => {
      setActiveDeckId(id)
      setActiveDeckName(name)
    })
    void loadCards(id)
    void loadDeckDocs(id)
  }

  const handleUploadDocument = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeDeckId || !selectedFile) return
    setUploadingDoc(true)
    setDocUploadError(null)
    try {
      const res = await api.uploadDeckDocument(activeDeckId, selectedFile, docTitle.trim() || undefined)
      setDeckDocs((prev) => [res, ...prev])
      setSelectedFile(null)
      setDocTitle('')
    } catch (err: unknown) {
      setDocUploadError(getErrorMessage(err, 'Failed to upload document.'))
    } finally {
      setUploadingDoc(false)
    }
  }

  const handleDeleteDocument = async (docId: string) => {
    if (!activeDeckId) return
    setDeletingDocId(docId)
    try {
      await api.deleteDeckDocument(activeDeckId, docId)
      setDeckDocs((prev) => prev.filter((d) => d.id !== docId && d.source_id !== docId))
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to delete document.')
    } finally {
      setDeletingDocId(null)
    }
  }

  // Filter cards based on deferred search query and filter pills
  const filteredCards = useMemo(() => {
    const q = deferredSearchQuery.toLowerCase().trim()
    return optimisticCards.filter((c) => {
      // Filter Type: Coding, Q&A, or Both
      if (filterType === 'code' && !isCodeCard(c)) return false
      if (filterType === 'qa' && isCodeCard(c)) return false

      // Filter Difficulty
      if (filterDifficulty !== 'all') {
        const diff = (c.difficulty || '').toLowerCase()
        if (diff !== filterDifficulty) return false
      }

      // Search query
      if (q) {
        const titleMatch = (c.title || '').toLowerCase().includes(q)
        const frontMatch = (c.front || '').toLowerCase().includes(q)
        const backMatch = (c.back || '').toLowerCase().includes(q)
        const catMatch = (c.category || '').toLowerCase().includes(q)
        const tcMatch = (c.time_complexity || '').toLowerCase().includes(q)
        return titleMatch || frontMatch || backMatch || catMatch || tcMatch
      }

      return true
    })
  }, [optimisticCards, deferredSearchQuery, filterType, filterDifficulty])

  const selectedCard = useMemo(() => {
    return filteredCards.find((c) => c.id === selectedCardId) || filteredCards[0] || null
  }, [selectedCardId, filteredCards])

  const selectedCardIndex = useMemo(() => {
    if (!selectedCard) return -1
    return filteredCards.findIndex((c) => c.id === selectedCard.id)
  }, [filteredCards, selectedCard])

  // Card comments state (declared before card navigation callbacks reference setShowCommentsPopover)
  const [commentsVersion, setCommentsVersion] = useState(0)
  const [showCommentsPopover, setShowCommentsPopover] = useState(false)
  const [newCommentText, setNewCommentText] = useState('')

  const hasPrevCard = selectedCardIndex > 0
  const hasNextCard = selectedCardIndex >= 0 && selectedCardIndex < filteredCards.length - 1

  const handleSelectCardByIndex = useCallback(
    (nextIndex: number) => {
      const nextCard = filteredCards[nextIndex]
      if (!nextCard) return
      startCardTransition(() => {
        setSelectedCardId(nextCard.id)
        setShowCommentsPopover(false)
      })
      previewScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
    },
    [filteredCards],
  )

  const handlePrevCard = useCallback(() => {
    if (selectedCardIndex > 0) {
      handleSelectCardByIndex(selectedCardIndex - 1)
    }
  }, [selectedCardIndex, handleSelectCardByIndex])

  const handleNextCard = useCallback(() => {
    if (selectedCardIndex >= 0 && selectedCardIndex < filteredCards.length - 1) {
      handleSelectCardByIndex(selectedCardIndex + 1)
    }
  }, [selectedCardIndex, filteredCards.length, handleSelectCardByIndex])

  // Keyboard navigation between cards with Left/Right arrows when not typing
  useEffect(() => {
    if (!isOpen || showDocsModal || Boolean(analyticsCardId)) return
    const handleArrowNav = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return
      }
      if (e.key === 'ArrowRight' && hasNextCard) {
        e.preventDefault()
        handleNextCard()
      } else if (e.key === 'ArrowLeft' && hasPrevCard) {
        e.preventDefault()
        handlePrevCard()
      }
    }
    window.addEventListener('keydown', handleArrowNav)
    return () => window.removeEventListener('keydown', handleArrowNav)
  }, [isOpen, showDocsModal, analyticsCardId, hasNextCard, hasPrevCard, handleNextCard, handlePrevCard])

  const currentCardComments = useMemo(() => {
    if (!selectedCard?.id) return []
    void commentsVersion
    return loadCardComments(selectedCard.id)
  }, [selectedCard?.id, commentsVersion])

  const handleAddComment = (e?: React.FormEvent) => {
    if (e) e.preventDefault()
    if (!selectedCard?.id || !newCommentText.trim()) return

    const newComment: CardCommentItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      text: newCommentText.trim(),
      createdAt: new Date().toISOString(),
    }
    const updated = [newComment, ...currentCardComments]
    persistCardComments(selectedCard.id, updated)
    setNewCommentText('')
    setCommentsVersion((v) => v + 1)
  }

  const handleDeleteComment = (commentId: string) => {
    if (!selectedCard?.id) return
    const updated = currentCardComments.filter((c) => c.id !== commentId)
    persistCardComments(selectedCard.id, updated)
    setCommentsVersion((v) => v + 1)
  }

  const handleCopyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code)
      setCopiedCode(true)
      setTimeout(() => setCopiedCode(false), 2000)
    } catch {
      // ignore
    }
  }

  const selectedCardIdForSync = selectedCard?.id
  const selectedCardLocus = selectedCard?.spatial_locus
  const selectedCardMnemonic = selectedCard?.mnemonic_vignette

  // Synchronize editing fields with the currently selected card
  useEffect(() => {
    if (selectedCardIdForSync) {
      setEditingLocus(selectedCardLocus || '')
      setEditingMnemonic(selectedCardMnemonic || '')
    }
  }, [selectedCardIdForSync, selectedCardLocus, selectedCardMnemonic])

  // Fetch Socratic lesson for the selected card (cached per card ID)
  useEffect(() => {
    if (!isOpen || !selectedCard?.id) {
      setSelectedLesson(null)
      setLessonLoading(false)
      return
    }
    const cardId = selectedCard.id
    const cached = lessonCacheRef.current.get(cardId)
    if (cached) {
      setSelectedLesson(cached)
      setLessonLoading(false)
      return
    }
    let cancelled = false
    setLessonLoading(true)
    setSelectedLesson(null)
    api
      .lesson(cardId)
      .then((data) => {
        if (cancelled) return
        lessonCacheRef.current.set(cardId, data)
        setSelectedLesson(data)
      })
      .catch(() => {
        if (!cancelled) setSelectedLesson(null)
      })
      .finally(() => {
        if (!cancelled) setLessonLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [isOpen, selectedCard?.id])

  const handleToggleSchemaCheckpoint = () => {
    if (!selectedCard) return
    const targetId = selectedCard.id
    const nextVal = !selectedCard.is_schema_checkpoint
    setSavingNeuroProps(true)
    startCardTransition(async () => {
      applyOptimisticCards((prev) =>
        prev.map((c) => (c.id === targetId ? { ...c, is_schema_checkpoint: nextVal } : c)),
      )
      try {
        await api.updateCardNeuroProps(targetId, { is_schema_checkpoint: nextVal })
        setCards((prev) =>
          prev.map((c) => (c.id === targetId ? { ...c, is_schema_checkpoint: nextVal } : c)),
        )
      } catch (err: unknown) {
        dialogs.error(err, 'Failed to update schema checkpoint status.')
      } finally {
        setSavingNeuroProps(false)
      }
    })
  }

  const handleSaveLocus = async () => {
    if (!selectedCard) return
    setSavingNeuroProps(true)
    try {
      const val = editingLocus.trim() || null
      await api.updateCardNeuroProps(selectedCard.id, { spatial_locus: val })
      setCards((prev) =>
        prev.map((c) => (c.id === selectedCard.id ? { ...c, spatial_locus: val || undefined } : c)),
      )
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to update spatial locus.')
    } finally {
      setSavingNeuroProps(false)
    }
  }

  const handleSaveMnemonic = async () => {
    if (!selectedCard) return
    setSavingNeuroProps(true)
    try {
      const val = editingMnemonic.trim() || null
      await api.updateCardNeuroProps(selectedCard.id, { mnemonic_vignette: val })
      setCards((prev) =>
        prev.map((c) => (c.id === selectedCard.id ? { ...c, mnemonic_vignette: val || undefined } : c)),
      )
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to update mnemonic vignette.')
    } finally {
      setSavingNeuroProps(false)
    }
  }

  const handleGenerateMnemonic = async () => {
    if (!selectedCard) return
    setGeneratingMnemonic(true)
    try {
      const res = await api.generateMnemonic(selectedCard.id)
      setEditingMnemonic(res.mnemonic_vignette)
      setCards((prev) =>
        prev.map((c) =>
          c.id === selectedCard.id ? { ...c, mnemonic_vignette: res.mnemonic_vignette } : c,
        ),
      )
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to generate mnemonic vignette.')
    } finally {
      setGeneratingMnemonic(false)
    }
  }

  const handleAutoPalace = async () => {
    if (!activeDeckId || activeDeckId === '__root__') return
    setAutoPalacing(true)
    try {
      await api.autoPalace(activeDeckId)
      await loadCards(activeDeckId)
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to auto-generate memory palace layout.')
    } finally {
      setAutoPalacing(false)
    }
  }

  const handleClearPalace = async () => {
    if (!activeDeckId || activeDeckId === '__root__') return
    const confirmed = await dialogs.confirm({
      title: 'Undo Memory Palace & Keep Sequential Order?',
      message: 'This removes all assigned memory palace rooms/loci and restores pure sequential order for this deck.',
      confirmLabel: 'Undo Palace',
    })
    if (!confirmed) return
    setClearingPalace(true)
    try {
      await api.clearPalace(activeDeckId)
      await loadCards(activeDeckId)
      dialogs.notify('Memory palace removed. Cards restored to clean sequential order.')
    } catch (err: unknown) {
      dialogs.error(err, 'Failed to clear memory palace layout.')
    } finally {
      setClearingPalace(false)
    }
  }

  const renderDropdownNode = (node: DropdownDeckNode, depth = 0): React.ReactNode => {
    const isCurrent = node.id === activeDeckId
    const hasKids = node.children && node.children.length > 0
    const isExpanded = expandedDeckIds.has(node.id)

    // Filter check: matches deferred search query or has matching descendant
    const query = deferredDeckSearchQuery.trim().toLowerCase()
    const matchesQuery = !query || node.title.toLowerCase().includes(query)
    const hasMatchingChild = (children: DropdownDeckNode[]): boolean => {
      return children.some((c) => c.title.toLowerCase().includes(query) || hasMatchingChild(c.children))
    }
    if (query && !matchesQuery && !hasMatchingChild(node.children)) {
      return null
    }

    return (
      <div key={node.id} className="space-y-0.5">
        <div
          className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl transition text-xs group ${
            isCurrent
              ? 'bg-sky-950/80 border border-sky-500/60 text-white shadow-md ring-1 ring-sky-500/30'
              : 'hover:bg-[#1a2233] text-slate-200 border border-transparent'
          }`}
          style={{ paddingLeft: `${Math.max(10, depth * 18 + 10)}px` }}
        >
          <div className="flex items-center gap-2 min-w-0 flex-1">
            {hasKids ? (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  setExpandedDeckIds((prev) => {
                    const next = new Set(prev)
                    if (next.has(node.id)) next.delete(node.id)
                    else next.add(node.id)
                    return next
                  })
                }}
                className="w-4 h-4 flex items-center justify-center rounded hover:bg-slate-700/50 text-slate-400 hover:text-sky-300 transition shrink-0"
                title={isExpanded ? 'Collapse subdecks' : 'Expand subdecks'}
                aria-label={isExpanded ? `Collapse ${node.title}` : `Expand ${node.title}`}
              >
                <span className="text-[0.625rem] select-none">{isExpanded ? '▼' : '▶'}</span>
              </button>
            ) : (
              <span className="w-4 shrink-0" />
            )}

            <button
              type="button"
              onClick={() => handleSelectDeckFromDropdown(node.id, node.title)}
              className="flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer rounded focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-400"
            >
              {/* Deck Icon [T] styled like Image 1 */}
              <span className="w-4 h-4 rounded flex items-center justify-center text-[0.625rem] font-bold border border-amber-500/50 bg-amber-500/20 text-amber-300 shrink-0 select-none">
                T
              </span>

              <span className="font-medium truncate group-hover:text-white transition select-none">
                {node.title}
              </span>

              <span className="text-[0.6875rem] font-mono text-slate-400 shrink-0">
                ({node.elementCount})
              </span>
            </button>
          </div>

          {/* Progression Bars in Dropdown Menu */}
          <div className="flex items-center gap-1.5 shrink-0">
            {node.stats && node.stats.total_cards > 0 && (
              <CompactDeckDistributionBars stats={node.stats} className="shrink-0" />
            )}
            {isCurrent && (
              <span className="text-sky-400 font-bold text-xs ml-1 select-none">✓</span>
            )}
          </div>
        </div>

        {/* Children indented with guide line */}
        {hasKids && (isExpanded || Boolean(query)) && (
          <div className="relative pl-1">
            <div
              className="absolute top-0 bottom-1 w-px bg-slate-700/50"
              style={{ left: `${depth * 18 + 18}px` }}
            />
            {node.children.map((child) => renderDropdownNode(child, depth + 1))}
          </div>
        )}
      </div>
    )
  }

  return (
    <NativeDialog
      open={isOpen}
      onClose={onClose}
      ariaLabel="Deck cards browser"
      className="w-full max-w-7xl"
    >
      <div className="flex flex-col w-full h-[92vh] max-h-[920px] rounded-2xl border border-sky-500/30 bg-[#12161f] shadow-2xl overflow-hidden text-slate-200">
        {/* ── Top Header Bar ── */}
        <div className="flex flex-wrap items-center justify-between border-b border-ink-line/80 bg-[#181e2b] px-4 py-3 gap-3">
          <div className="flex items-center gap-3">
            <div className="relative" ref={dropdownRef}>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowDeckDropdown((prev) => !prev)}
                  className="flex items-center gap-2 px-2.5 py-1 -ml-2 rounded-xl border border-sky-500/30 hover:border-sky-400/60 bg-[#151c2a] hover:bg-[#1c2436] transition cursor-pointer text-left group shadow-sm"
                  title="Click to switch deck in viewer"
                >
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="w-4 h-4 rounded flex items-center justify-center text-[0.625rem] font-bold border border-amber-500/50 bg-amber-500/20 text-amber-300 shrink-0 select-none">
                      T
                    </span>
                    <h3 className="font-bold text-white text-sm sm:text-base group-hover:text-sky-200 transition truncate max-w-[240px] sm:max-w-md">
                      {currentDeck?.name || activeDeckName || deckName || selectedCard?.deck_name || 'Cards'}
                    </h3>
                    <span className="text-[0.625rem] text-sky-400 transition ml-0.5 select-none shrink-0">
                      {showDeckDropdown ? '▲' : '▼'}
                    </span>
                  </div>

                  <span className="rounded-full bg-sky-950/90 border border-sky-500/40 px-2.5 py-0.5 text-xs font-mono text-sky-200 shrink-0">
                    {cards.length} {cards.length === 1 ? 'card' : 'cards'}
                  </span>

                  {/* Header Progression Bars for Current Deck */}
                  {currentDeckStats && currentDeckStats.total_cards > 0 && (
                    <CompactDeckDistributionBars stats={currentDeckStats} className="ml-1 shrink-0" />
                  )}
                </button>

                {loading && (
                  <span className="text-xs text-sky-400 animate-pulse">Loading…</span>
                )}
              </div>

              <p className="text-[0.6875rem] text-slate-400 mt-0.5">
                Browse cards in this deck. Click title to switch deck. <kbd className="px-1 rounded bg-[#252f42] text-[0.625rem] font-mono border border-ink-line">Esc</kbd> to close.
              </p>

              {/* ── Dropdown Menu with Decks & Progression Bars ── */}
              {showDeckDropdown && (
                <div
                  className="absolute left-0 top-full mt-2 w-[340px] sm:w-[480px] max-h-[500px] rounded-2xl bg-[#121622] border border-sky-500/40 shadow-2xl z-50 backdrop-blur-xl flex flex-col animate-in fade-in zoom-in-95 duration-150 overflow-hidden"
                >
                  {/* Dropdown Header */}
                  <div className="p-3 border-b border-ink-line/80 bg-[#161c2b] flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-sky-300">
                      <span>Decks & Progression</span>
                      <span className="rounded-full bg-sky-500/20 px-2 py-0.2 text-[0.625rem] font-mono text-sky-300">
                        {allDecks.length}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setShowDeckDropdown(false)}
                      className="text-slate-400 hover:text-slate-200 text-xs px-1.5 py-0.5 rounded hover:bg-white/10 cursor-pointer"
                    >
                      ✕
                    </button>
                  </div>

                  {allDecks.length > 5 && (
                    <div className="p-2 border-b border-ink-line/60 bg-[#141a27]">
                      <input
                        type="text"
                        value={deckSearchQuery}
                        onChange={(e) => setDeckSearchQuery(e.target.value)}
                        placeholder="Search decks…"
                        className="w-full text-xs rounded-lg bg-[#0d121c] border border-ink-line px-2.5 py-1 text-slate-100 placeholder-slate-500 focus:outline-none focus:border-sky-500"
                        autoFocus
                      />
                    </div>
                  )}

                  {/* Dropdown Items List with Tree/Hierarchy and Progression Bars */}
                  <div className="flex-1 overflow-y-auto p-2 space-y-1 divide-y divide-ink-line/20">
                    {deckTree.length === 0 ? (
                      <div className="p-4 text-center text-xs text-slate-500">
                        No decks found.
                      </div>
                    ) : (
                      deckTree.map((rootNode) => renderDropdownNode(rootNode, 0))
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {activeDeckId && (
              <>
                <Link
                  to={`/tutor/deck/${activeDeckId}`}
                  onClick={onClose}
                  className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-semibold rounded-lg border border-emerald-500/40 bg-emerald-950/40 hover:bg-emerald-900/50 text-emerald-200 transition cursor-pointer shadow-sm"
                  title="Launch Jane Street Socratic Tutor for this deck"
                >
                  <span>Deck Tutor</span>
                </Link>
                <button
                  type="button"
                  disabled={autoPalacing}
                  onClick={handleAutoPalace}
                  className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-lg border border-purple-500/40 bg-purple-950/40 hover:bg-purple-900/50 text-purple-200 transition cursor-pointer shadow-sm disabled:opacity-40"
                  title="Auto-organize deck cards into virtual memory palace rooms and loci"
                >
                  <span>{autoPalacing ? 'Palacing…' : 'Auto-Palace'}</span>
                </button>
                {hasPalaceLoci && (
                  <button
                    type="button"
                    disabled={clearingPalace}
                    onClick={handleClearPalace}
                    className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-lg border border-purple-400/50 bg-[#1e1a38] hover:bg-[#2a244d] text-purple-200 transition cursor-pointer shadow-sm disabled:opacity-40"
                    title="Undo memory palace assignment and keep cards in clean sequential order"
                  >
                    <span>{clearingPalace ? 'Clearing…' : 'Undo Palace'}</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setShowDocsModal(true)}
                  className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-lg border border-emerald-500/40 bg-emerald-950/40 hover:bg-emerald-900/50 text-emerald-200 transition cursor-pointer shadow-sm"
                  title="Manage attached reference documents for this deck"
                >
                  <span>Deck Docs</span>
                  <span className="px-1.5 py-0.2 rounded-full bg-emerald-500/20 text-[0.625rem] font-mono text-emerald-300">
                    {deckDocs.length}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    void loadCards(activeDeckId)
                    void loadDeckDocs(activeDeckId)
                    void api.decks().then((data) => setAllDecks(data)).catch(() => {})
                  }}
                  className="flex items-center gap-1 px-2.5 py-1 text-xs font-medium rounded-lg border border-ink-line bg-[#1f2637] hover:bg-[#283248] text-slate-300 transition cursor-pointer"
                  title="Refresh"
                >
                  <span>↻</span>
                  <span className="hidden sm:inline">Refresh</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={onClose}
              className="flex items-center justify-center w-7 h-7 rounded-lg text-slate-400 hover:text-white hover:bg-rose-500/20 hover:border-rose-500/30 border border-transparent transition cursor-pointer text-lg leading-none"
              title="Close (Esc)"
            >
              &times;
            </button>
          </div>
        </div>

        {/* ── Search & Filter Controls ── */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-ink-line/60 bg-[#141a26] px-4 py-2.5 text-xs">
          <div className="flex-1 min-w-[200px] max-w-md relative">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search cards..."
              className="w-full rounded-lg border border-ink-line/80 bg-[#1b2233] px-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-sky-500 focus:ring-1 focus:ring-sky-500 transition"
              data-autofocus
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="absolute right-2.5 top-1.5 text-slate-400 hover:text-slate-200 cursor-pointer"
              >
                &times;
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {/* Type filter: Coding, Q&A, or Both */}
            <div className="inline-flex rounded-lg bg-[#1a2131] p-0.5 border border-ink-line/60">
              <button
                type="button"
                onClick={() => setFilterType('both')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterType === 'both'
                    ? 'bg-sky-600/40 text-sky-100 border border-sky-500/50 shadow-sm font-semibold'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
                title="Show both Coding problems and Q&A flashcards"
              >
                Both ({cards.length})
              </button>
              <button
                type="button"
                onClick={() => setFilterType('code')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterType === 'code'
                    ? 'bg-indigo-600/40 text-indigo-100 border border-indigo-500/50 shadow-sm font-semibold'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
                title="Show only Coding problem cards"
              >
                Coding ({cards.filter(isCodeCard).length})
              </button>
              <button
                type="button"
                onClick={() => setFilterType('qa')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterType === 'qa'
                    ? 'bg-emerald-600/40 text-emerald-100 border border-emerald-500/50 shadow-sm font-semibold'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
                title="Show only Q&A flashcards"
              >
                Q&amp;A ({cards.filter((c) => !isCodeCard(c)).length})
              </button>
            </div>

            {/* Difficulty filter */}
            <div className="inline-flex rounded-lg bg-[#1a2131] p-0.5 border border-ink-line/60">
              <button
                type="button"
                onClick={() => setFilterDifficulty('all')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterDifficulty === 'all'
                    ? 'bg-slate-700/60 text-slate-100 border border-slate-500/50 font-semibold'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                All
              </button>
              <button
                type="button"
                onClick={() => setFilterDifficulty('easy')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterDifficulty === 'easy'
                    ? 'bg-emerald-600/40 text-emerald-100 border border-emerald-500/50 font-semibold'
                    : 'text-emerald-400/80 hover:text-emerald-300'
                }`}
              >
                Easy
              </button>
              <button
                type="button"
                onClick={() => setFilterDifficulty('medium')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterDifficulty === 'medium'
                    ? 'bg-amber-600/40 text-amber-100 border border-amber-500/50 font-semibold'
                    : 'text-amber-400/80 hover:text-amber-300'
                }`}
              >
                Med
              </button>
              <button
                type="button"
                onClick={() => setFilterDifficulty('hard')}
                className={`px-2 py-0.5 rounded text-[0.6875rem] font-medium transition cursor-pointer ${
                  filterDifficulty === 'hard'
                    ? 'bg-rose-600/40 text-rose-100 border border-rose-500/50 font-semibold'
                    : 'text-rose-400/80 hover:text-rose-300'
                }`}
              >
                Hard
              </button>
            </div>
          </div>
        </div>

        {/* ── Main 2-Column Split: List on Left, Preview on Right ── */}
        <div className="flex-1 grid grid-cols-1 md:grid-cols-12 min-h-0 divide-y md:divide-y-0 md:divide-x divide-ink-line/60">
          {/* ── Left Column: Cards List ── */}
          <div className="md:col-span-5 lg:col-span-4 flex flex-col h-full bg-[#10141d] min-h-0">
            <div className="p-2 border-b border-ink-line/50 text-[0.6875rem] font-medium text-slate-400 flex items-center justify-between bg-[#151a26]/70">
              <span>{filteredCards.length} of {cards.length} cards</span>
              {searchQuery && (
                <span className="text-sky-400 text-[0.625rem]">Filtered</span>
              )}
            </div>

            <div className="flex-1 overflow-y-auto scroll-stable divide-y divide-ink-line/40 p-1.5 space-y-1">
              {error && (
                <div className="p-4 text-xs text-rose-300 bg-rose-950/30 border border-rose-500/30 rounded-lg">
                  Failed to load deck cards: {error}
                </div>
              )}

              {filteredCards.length === 0 && !loading && (
                <div className="p-8 text-center text-slate-500 text-xs">
                  No cards found matching your criteria.
                </div>
              )}

              {filteredCards.map((card, idx) => {
                const isSelected = card.id === selectedCard?.id
                const isCurrent = card.id === currentCardId
                const isCode = isCodeCard(card)
                const cardTitle = card.title || (card.front ? card.front.replace(/^#+\s*/, '').slice(0, 50) : `Card #${idx + 1}`)
                const cardComments = loadCardComments(card.id)

                return (
                  <div
                    key={card.id}
                    className={`group w-full text-left p-2.5 rounded-xl transition flex flex-col gap-1.5 ${
                      isSelected
                        ? 'bg-sky-950/60 border border-sky-500/60 shadow-md ring-1 ring-sky-500/30'
                        : 'hover:bg-[#181f2e] border border-transparent text-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 min-w-0">
                      <div className="flex items-center gap-1.5 min-w-0 flex-1">
                        <span className="font-mono text-[0.625rem] text-slate-500 shrink-0">#{idx + 1}</span>
                        <div
                          className={`flex items-center gap-0.5 transition-opacity shrink-0 ${
                            isSelected
                              ? 'visible opacity-100'
                              : 'invisible opacity-0 group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100'
                          }`}
                        >
                          {idx > 0 && (
                            <button
                              type="button"
                              onClick={(e) => handleMoveCard(e, card.id, 'up')}
                              className="text-slate-400 hover:text-sky-300 px-0.5 py-0.2 text-[0.5rem] hover:bg-slate-700/60 rounded cursor-pointer leading-none select-none"
                              title="Move card up"
                              aria-label={`Move ${cardTitle} up`}
                            >
                              ▲
                            </button>
                          )}
                          {idx < filteredCards.length - 1 && (
                            <button
                              type="button"
                              onClick={(e) => handleMoveCard(e, card.id, 'down')}
                              className="text-slate-400 hover:text-sky-300 px-0.5 py-0.2 text-[0.5rem] hover:bg-slate-700/60 rounded cursor-pointer leading-none select-none"
                              title="Move card down"
                              aria-label={`Move ${cardTitle} down`}
                            >
                              ▼
                            </button>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => setSelectedCardId(card.id)}
                          className="font-semibold text-xs text-slate-100 truncate text-left flex-1 min-w-0 cursor-pointer rounded focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-400"
                        >
                          {cardTitle}
                        </button>
                        {cardComments.length > 0 && (
                          <span
                            className="shrink-0 flex items-center gap-0.5 px-1 py-0.2 rounded-full bg-sky-950/70 text-sky-300 border border-sky-500/40 text-[0.5625rem] font-mono"
                            title={`${cardComments.length} note(s)`}
                          >
                            <span>{cardComments.length}</span>
                          </span>
                        )}
                      </div>

                      {/* Right side: High level short comment & Active badge */}
                      <div className="flex items-center gap-1 shrink-0">
                        {editingShortCommentCardId === card.id ? (
                          <div className="flex items-center gap-1 z-10">
                            <input
                              type="text"
                              autoFocus
                              value={editingShortCommentText}
                              onChange={(e) => setEditingShortCommentText(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') {
                                  if (e.nativeEvent.isComposing || e.keyCode === 229) {
                                    return
                                  }
                                  e.preventDefault()
                                  handleSaveShortComment(card.id, editingShortCommentText)
                                } else if (e.key === 'Escape') {
                                  e.preventDefault()
                                  setEditingShortCommentCardId(null)
                                }
                              }}
                              placeholder="Short comment..."
                              maxLength={45}
                              className="w-24 sm:w-32 text-[0.625rem] px-1.5 py-0.5 rounded bg-[#0d131d] border border-amber-500/60 text-slate-100 placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-amber-500 font-sans"
                            />
                            <button
                              type="button"
                              onClick={() => handleSaveShortComment(card.id, editingShortCommentText)}
                              className="px-1 py-0.5 rounded bg-amber-600/80 hover:bg-amber-600 text-[0.5625rem] text-white font-medium cursor-pointer"
                              title="Save comment (Enter)"
                              aria-label="Save short comment"
                            >
                              ✓
                            </button>
                            {Boolean(shortComments[card.id]) && (
                              <button
                                type="button"
                                onClick={() => handleSaveShortComment(card.id, '')}
                                className="px-1 py-0.5 rounded bg-rose-950/60 hover:bg-rose-900 border border-rose-500/30 text-[0.5625rem] text-rose-300 cursor-pointer"
                                title="Clear comment"
                                aria-label="Clear short comment"
                              >
                                ✕
                              </button>
                            )}
                          </div>
                        ) : shortComments[card.id] ? (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingShortCommentCardId(card.id)
                              setEditingShortCommentText(shortComments[card.id] || '')
                            }}
                            className="px-1.5 py-0.5 rounded bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border border-amber-500/40 text-[0.625rem] font-medium max-w-[130px] truncate cursor-pointer transition flex items-center gap-1 shadow-sm"
                            title={`Click to edit comment: "${shortComments[card.id]}"`}
                            aria-label={`Edit short comment: ${shortComments[card.id]}`}
                          >
                            <span className="truncate">{shortComments[card.id]}</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingShortCommentCardId(card.id)
                              setEditingShortCommentText('')
                            }}
                            className={`text-slate-400 hover:text-amber-300 text-[0.625rem] px-1.5 py-0.5 rounded hover:bg-[#1f293d] border border-ink-line/60 transition cursor-pointer flex items-center gap-0.5 ${
                              isSelected
                                ? 'visible opacity-100'
                                : 'invisible opacity-0 group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100 focus-visible:visible focus-visible:opacity-100'
                            }`}
                            title="Add short comment to card"
                            aria-label={`Add short comment to ${cardTitle}`}
                          >
                           <span>+</span>
                          </button>
                        )}

                        {isCurrent && (
                          <span className="shrink-0 px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 font-bold border border-sky-500/40 text-[0.5625rem]">
                            Active
                          </span>
                        )}
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelectedCardId(card.id)}
                      className="flex items-center justify-between gap-1.5 text-[0.625rem] text-left w-full cursor-pointer rounded focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-400"
                    >
                      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                        {isCode ? (
                          <span className="px-1.5 py-0.2 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30 font-medium">
                            Coding
                          </span>
                        ) : (
                          <span className="px-1.5 py-0.2 rounded bg-slate-700/30 text-slate-300 border border-slate-600/30 font-medium">
                            Q&amp;A
                          </span>
                        )}

                        {card.difficulty && (
                          <span
                            className={`px-1.5 py-0.2 rounded border font-medium ${
                              card.difficulty.toLowerCase() === 'easy'
                                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                                : card.difficulty.toLowerCase() === 'hard'
                                ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                                : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            }`}
                          >
                            {card.difficulty}
                          </span>
                        )}

                        {card.time_complexity && (
                          <span className="px-1.5 py-0.2 rounded bg-sky-500/10 text-sky-300 border border-sky-500/30 font-mono text-[0.5625rem]">
                            {card.time_complexity}
                          </span>
                        )}

                        {card.state && (
                          <span className="text-slate-500 capitalize text-[0.625rem]">
                            • {card.state}
                          </span>
                        )}

                        {card.is_schema_checkpoint && (
                          <span
                            className="px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 font-medium text-[0.5625rem]"
                            title="Schema Checkpoint (mPFC Anchor)"
                          >
                             Checkpoint
                          </span>
                        )}

                        {card.spatial_locus && (
                          <span
                            className="px-1.5 py-0.2 rounded bg-purple-500/20 text-purple-200 border border-purple-500/40 font-mono text-[0.5625rem] truncate max-w-[110px]"
                            title={`Memory Palace Locus: ${card.spatial_locus}`}
                          >
                             {card.spatial_locus}
                          </span>
                        )}
                      </div>

                      <CompactCardProgressionBar card={card} className="shrink-0 ml-auto" />
                    </button>
                  </div>
                )
              })}
            </div>
          </div>

          {/* ── Right Column: Selected Card Detail Preview ── */}
          <div
            ref={previewScrollRef}
            className="@container md:col-span-7 lg:col-span-8 flex flex-col h-full bg-[#121620] min-h-0 overflow-y-auto scroll-stable"
          >
            {selectedCard ? (
              <div className="p-4 sm:p-6 space-y-5">
                {/* ── Preview Header & Action Bar (adapts to pane width via @container) ── */}
                <div className="flex flex-wrap @[44rem]:flex-nowrap items-center justify-between gap-3 pb-3 border-b border-ink-line/60">
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-sky-950/80 border border-sky-500/40 px-2 py-0.5 text-xs font-mono text-sky-200">
                        {isCodeCard(selectedCard) ? 'Coding' : 'Q&A'}
                      </span>
                      {selectedCard.category && (
                        <span className="rounded bg-slate-800 border border-slate-700 px-2 py-0.5 text-xs text-slate-300 truncate max-w-[180px]" title={selectedCard.category}>
                          {selectedCard.category}
                        </span>
                      )}
                      {selectedCard.difficulty && (
                        <span
                          className={`rounded px-2 py-0.5 text-xs font-medium border ${
                            selectedCard.difficulty.toLowerCase() === 'easy'
                              ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                              : selectedCard.difficulty.toLowerCase() === 'hard'
                              ? 'bg-rose-500/10 text-rose-300 border-rose-500/30'
                              : 'bg-amber-500/10 text-amber-300 border-amber-500/30'
                          }`}
                        >
                          {selectedCard.difficulty}
                        </span>
                      )}
                      {selectedCard.time_complexity && (
                        <span className="rounded bg-sky-500/10 px-2 py-0.5 text-xs font-mono text-sky-300 border border-sky-500/30">
                          {selectedCard.time_complexity}
                        </span>
                      )}
                      {selectedCard.space_complexity && (
                        <span className="rounded bg-purple-500/10 px-2 py-0.5 text-xs font-mono text-purple-300 border border-purple-500/30">
                          {selectedCard.space_complexity}
                        </span>
                      )}
                      <CompactCardProgressionBar card={selectedCard} />
                    </div>
                    <div className="flex flex-wrap items-center gap-2 relative">
                      <h2 className="text-base sm:text-lg font-bold text-white leading-snug">
                        {selectedCard.title || 'Card Preview'}
                      </h2>

                      {shortComments[selectedCard.id] && (
                        <button
                          type="button"
                          onClick={() => {
                            setEditingShortCommentCardId(selectedCard.id)
                            setEditingShortCommentText(shortComments[selectedCard.id] || '')
                          }}
                          className="px-2 py-0.5 rounded-full bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border border-amber-500/40 text-xs font-medium cursor-pointer transition flex items-center gap-1 shadow-sm"
                          title="Click to edit short comment"
                        >
                          <span>{shortComments[selectedCard.id]}</span>
                        </button>
                      )}

                      {/* Comments Trigger Button Immediately to the Right of Card Title */}
                      <div className="relative inline-flex items-center">
                        <button
                          type="button"
                          onClick={() => setShowCommentsPopover(!showCommentsPopover)}
                          className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium transition cursor-pointer ${
                            currentCardComments.length > 0
                              ? 'bg-sky-950/80 text-sky-200 border border-sky-400/50 hover:bg-sky-900 shadow-sm'
                              : 'bg-[#1e2738]/90 text-slate-400 hover:text-slate-200 border border-ink-line/80 hover:bg-[#253248]'
                          }`}
                          title={currentCardComments.length > 0 ? `${currentCardComments.length} comment(s) - Click to view or add` : 'Add comment to this card'}
                        >
                          <span className="text-[0.6875rem]">
                            {currentCardComments.length > 0
                              ? `${currentCardComments.length} ${currentCardComments.length === 1 ? 'comment' : 'comments'}`
                              : '+ Comment'}
                          </span>
                        </button>

                        {/* Comments Dropdown Popover */}
                        {showCommentsPopover && (
                          <div className="absolute left-0 top-full mt-2 w-80 sm:w-96 rounded-xl bg-[#141b27] border border-sky-500/40 shadow-2xl p-3 z-50 animate-in fade-in zoom-in-95 duration-150 backdrop-blur-md">
                            <div className="flex items-center justify-between pb-2 mb-2 border-b border-ink-line/80">
                              <div className="flex items-center gap-1.5 text-xs font-bold text-sky-300">
                                <span>Card Comments</span>
                                <span className="rounded-full bg-sky-500/20 px-1.5 py-0.2 text-[0.625rem] text-sky-300 font-mono">
                                  {currentCardComments.length}
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() => setShowCommentsPopover(false)}
                                className="text-slate-400 hover:text-slate-200 text-xs px-1 rounded hover:bg-white/10 cursor-pointer"
                              >
                                ✕
                              </button>
                            </div>

                            {/* Add Comment Input Form */}
                            <form onSubmit={handleAddComment} className="space-y-2 mb-3">
                              <textarea
                                value={newCommentText}
                                onChange={(e) => setNewCommentText(e.target.value)}
                                placeholder="Write a comment or note for this card..."
                                rows={2}
                                className="field-autosize min-h-[3.5rem] max-h-40 w-full text-xs rounded-lg bg-[#0d131d] border border-ink-line/80 text-slate-100 placeholder-slate-500 p-2 focus:outline-none focus:border-sky-500 focus:ring-1 focus:ring-sky-500 resize-none font-sans"
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                                    e.preventDefault()
                                    handleAddComment()
                                  }
                                }}
                              />
                              <div className="flex items-center justify-between">
                                <span className="text-[0.625rem] text-slate-500">Ctrl+Enter to post</span>
                                <button
                                  type="submit"
                                  disabled={!newCommentText.trim()}
                                  className="px-3 py-1 rounded-md bg-sky-700 hover:bg-sky-600 disabled:opacity-40 text-white text-xs font-medium transition cursor-pointer shadow-sm"
                                >
                                  Add Comment
                                </button>
                              </div>
                            </form>

                            {/* Comments List */}
                            <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                              {currentCardComments.length === 0 ? (
                                <p className="text-center text-xs text-slate-500 py-3 italic">
                                  No comments yet. Leave a note or mnemonic for this card!
                                </p>
                              ) : (
                                currentCardComments.map((comment) => (
                                  <div
                                    key={comment.id}
                                    className="group p-2 rounded-lg bg-[#0d131d]/90 border border-ink-line/60 flex flex-col gap-1 text-xs"
                                  >
                                    <div className="flex items-center justify-between text-[0.625rem] text-slate-400">
                                      <span>{new Date(comment.createdAt).toLocaleDateString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</span>
                                      <button
                                        type="button"
                                        onClick={() => handleDeleteComment(comment.id)}
                                        className="invisible opacity-0 group-hover:visible group-hover:opacity-100 focus-visible:visible focus-visible:opacity-100 text-rose-400 hover:text-rose-300 transition text-[0.6875rem] cursor-pointer"
                                        title="Delete comment"
                                        aria-label="Delete comment"
                                      >
                                        ✕
                                      </button>
                                    </div>
                                    <div className="text-slate-200 whitespace-pre-wrap text-[0.6875rem] leading-relaxed break-words">
                                      {comment.text}
                                    </div>
                                  </div>
                                ))
                              )}
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Action Buttons & Next Card Stepper */}
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {filteredCards.length > 0 && (
                      <div className="inline-flex items-center rounded-lg border border-sky-500/35 bg-[#161e2e] p-0.5 shadow-sm">
                        <button
                          type="button"
                          onClick={handlePrevCard}
                          disabled={!hasPrevCard}
                          aria-label="Previous card"
                          title="Previous card (←)"
                          className="px-1.5 py-1 rounded-md text-xs font-medium text-slate-300 hover:bg-slate-800/80 hover:text-white disabled:opacity-35 disabled:cursor-not-allowed transition cursor-pointer"
                        >
                          <span className="sr-only">Prev</span>
                          <span aria-hidden="true">←</span>
                        </button>
                        <span className="px-1.5 text-[0.6875rem] font-mono tabular-nums text-slate-400 select-none">
                          {selectedCardIndex + 1}/{filteredCards.length}
                        </span>
                        <button
                          type="button"
                          onClick={handleNextCard}
                          disabled={!hasNextCard}
                          title="Next card (→)"
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-sky-500/20 hover:bg-sky-500/30 text-sky-100 hover:text-white text-xs font-semibold whitespace-nowrap disabled:opacity-35 disabled:bg-transparent disabled:text-slate-500 disabled:cursor-not-allowed transition cursor-pointer"
                        >
                          <span>Next Card</span>
                          <span aria-hidden="true">→</span>
                        </button>
                      </div>
                    )}

                    <Link
                      to={`/tutor/card/${selectedCard.id}`}
                      onClick={onClose}
                      className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 text-xs font-semibold whitespace-nowrap transition cursor-pointer"
                      title="Drill this card's subskills in the Jane Street Socratic Tutor"
                    >
                      <span>Drill in Tutor</span>
                    </Link>

                    <button
                      type="button"
                      onClick={() => setAnalyticsCardId(selectedCard.id)}
                      className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 hover:bg-sky-500/25 text-sky-200 text-xs font-semibold whitespace-nowrap transition cursor-pointer"
                      title="View card analytics, memory retention dynamics, and weak points"
                    >
                      <span>Analytics</span>
                    </button>

                    {onSelectCard && (
                      <button
                        type="button"
                        onClick={() => onSelectCard(selectedCard)}
                        className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-sky-700 hover:bg-sky-600 text-white text-xs font-semibold whitespace-nowrap shadow-md transition cursor-pointer"
                        title="Study now"
                      >
                        <span>Study Now</span>
                      </button>
                    )}

                    {selectedCard.back && (
                      <button
                        type="button"
                        onClick={() => void handleCopyCode(extractCleanCode(selectedCard.back))}
                        className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-ink-line bg-[#1c2333] hover:bg-[#252f44] text-slate-200 text-xs font-medium whitespace-nowrap transition cursor-pointer"
                        title="Copy"
                      >
                        <span>{copiedCode ? 'Copied' : 'Copy'}</span>
                      </button>
                    )}
                  </div>
                </div>

                <div className="space-y-4">
                  {previewSections.map((sectionId, index) => {
                    if (sectionId === 'question') {
                      return (
                        <ReorderableSectionFrame
                          key="question"
                          id="question"
                          isCollapsed={Boolean(previewCollapsedMap.question)}
                          isFirst={index === 0}
                          isLast={index === previewSections.length - 1}
                          isDragging={previewDraggingId === 'question'}
                          isDropBefore={previewDragOverId === 'question' && previewDropPosition === 'before'}
                          isDropAfter={previewDragOverId === 'question' && previewDropPosition === 'after'}
                          onDragStart={handlePreviewDragStart}
                          onDragOver={handlePreviewDragOver}
                          onDragLeave={handlePreviewDragLeave}
                          onDrop={handlePreviewDrop}
                          onDragEnd={handlePreviewDragEnd}
                          onMoveUp={() => movePreviewSection('question', 'up')}
                          onMoveDown={() => movePreviewSection('question', 'down')}
                          onToggleCollapse={() => togglePreviewCollapse('question')}
                          className="rounded-xl border border-ink-line/80 bg-[#161c28] overflow-hidden"
                          renderHeader={({ dragHandle, moveButtons, collapseButton }) => (
                            <div className={`flex items-center justify-between p-4 ${previewCollapsedMap.question ? '' : 'border-b border-ink-line/70 pb-2.5'}`}>
                              <div className="flex items-center gap-2">
                                {dragHandle}
                                <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                                  <span>Question</span>
                                </span>
                                {previewCollapsedMap.question && (
                                  <span className="text-[0.6875rem] text-slate-500 italic truncate max-w-xs">
                                    ({selectedCard.front ? selectedCard.front.slice(0, 45) : 'Collapsed'})
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-1">
                                {moveButtons}
                                {collapseButton}
                              </div>
                            </div>
                          )}
                        >
                          <div className="p-4 pt-3 space-y-3">
                            <div className="text-xs sm:text-sm text-slate-200 leading-relaxed">
                              <RichText
                                text={selectedCard.front || 'No prompt specified'}
                                deckId={activeDeckId}
                                plainCodeBlocks
                              />
                            </div>

                            {selectedCard.edge_cases && selectedCard.edge_cases.length > 0 && (
                              <div className="pt-2 border-t border-ink-line/50 text-xs flex flex-wrap items-center gap-2">
                                <span className="text-amber-400 font-medium">Edge Cases:</span>
                                {selectedCard.edge_cases.map((ec, i) => (
                                  <span
                                    key={i}
                                    className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-200 border border-amber-500/30 text-[0.6875rem]"
                                  >
                                    <RichText text={ec} inline className="text-[0.6875rem] text-amber-200" />
                                  </span>
                                ))}
                              </div>
                            )}

                            {/* ── Socratic Lesson (Study Guide Primer) ── */}
                            <div className="rounded-xl border border-indigo-500/35 bg-[#121626] overflow-hidden">
                              <div className="flex items-center justify-between gap-2 px-4 py-2.5 border-b border-indigo-500/20 bg-[#171d31] text-xs">
                                <div className="flex flex-wrap items-center gap-2 min-w-0">
                                  <span className="font-semibold text-indigo-200">Socratic Lesson</span>
                                  {selectedLesson?.socratic?.chapter_title && (
                                    <span className="truncate text-[0.6875rem] text-slate-400">
                                      · {selectedLesson.socratic.chapter_title}
                                    </span>
                                  )}
                                </div>
                                <button
                                  type="button"
                                  onClick={() => setShowLessonSection((prev) => !prev)}
                                  aria-expanded={showLessonSection}
                                  className="shrink-0 rounded border border-ink-line/70 bg-[#111522] hover:bg-[#1c2336] px-2 py-0.5 text-[0.6875rem] text-slate-300 hover:text-white transition cursor-pointer"
                                >
                                  {showLessonSection ? 'Hide' : 'Show'}
                                </button>
                              </div>

                              {showLessonSection && (
                                <div className="p-3.5">
                                  {lessonLoading ? (
                                    <div className="py-3">
                                      <Spinner label="Loading Socratic lesson…" />
                                    </div>
                                  ) : selectedLesson && selectedLesson.available ? (
                                    <SocraticLessonPanel
                                      lesson={selectedLesson}
                                      cardId={selectedCard.id}
                                      onLessonUpdated={(updated) => {
                                        if (!updated.is_temporary) {
                                          lessonCacheRef.current.set(selectedCard.id, updated)
                                        }
                                        setSelectedLesson(updated)
                                      }}
                                      codeLanguage={detectCodeLanguage(
                                        selectedCard.back || selectedCard.starter_code || selectedCard.front || '',
                                        codeLanguage,
                                      )}
                                      deckId={activeDeckId}
                                      compact={true}
                                    />
                                  ) : (
                                    <p className="text-xs text-slate-400">
                                      No Socratic lesson is available for this card yet.
                                    </p>
                                  )}
                                </div>
                              )}
                            </div>
                          </div>
                        </ReorderableSectionFrame>
                      )
                    }

                    if (sectionId === 'neuroscience') {
                      return (
                        <ReorderableSectionFrame
                          key="neuroscience"
                          id="neuroscience"
                          isCollapsed={Boolean(previewCollapsedMap.neuroscience)}
                          isFirst={index === 0}
                          isLast={index === previewSections.length - 1}
                          isDragging={previewDraggingId === 'neuroscience'}
                          isDropBefore={previewDragOverId === 'neuroscience' && previewDropPosition === 'before'}
                          isDropAfter={previewDragOverId === 'neuroscience' && previewDropPosition === 'after'}
                          onDragStart={handlePreviewDragStart}
                          onDragOver={handlePreviewDragOver}
                          onDragLeave={handlePreviewDragLeave}
                          onDrop={handlePreviewDrop}
                          onDragEnd={handlePreviewDragEnd}
                          onMoveUp={() => movePreviewSection('neuroscience', 'up')}
                          onMoveDown={() => movePreviewSection('neuroscience', 'down')}
                          onToggleCollapse={() => togglePreviewCollapse('neuroscience')}
                          className="rounded-xl border border-purple-500/30 bg-[#141224] shadow-md overflow-hidden"
                          renderHeader={({ dragHandle, moveButtons, collapseButton }) => (
                            <div className={`flex flex-wrap items-center justify-between gap-2 p-4 ${previewCollapsedMap.neuroscience ? '' : 'border-b border-purple-500/20 pb-2.5'}`}>
                              <div className="flex items-center gap-2">
                                {dragHandle}
                                <div>
                                  <h3 className="text-xs font-bold text-purple-200">
                                    Neuroscience &amp; Memory Palace Scaffolding
                                  </h3>
                                  {!previewCollapsedMap.neuroscience && (
                                    <p className="text-[0.625rem] text-slate-400">
                                      Hippocampal cognitive mapping, mPFC schema assimilation &amp; dual coding
                                    </p>
                                  )}
                                </div>
                              </div>
                              <div className="flex items-center gap-2">
                                <button
                                  type="button"
                                  onClick={handleToggleSchemaCheckpoint}
                                  disabled={savingNeuroProps}
                                  className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium border transition cursor-pointer disabled:opacity-50 ${
                                    selectedCard.is_schema_checkpoint
                                      ? 'bg-amber-500/25 text-amber-200 border-amber-500/60 shadow-sm'
                                      : 'bg-[#1b1c2e] text-slate-400 border-ink-line/60 hover:text-slate-200 hover:border-slate-500'
                                  }`}
                                  title="Schema Checkpoints represent foundational structural concepts scheduled before leaf nodes"
                                >
                                  <span>{selectedCard.is_schema_checkpoint ? 'Schema Checkpoint (Active)' : 'Mark as Schema Checkpoint'}</span>
                                </button>
                                {moveButtons}
                                {collapseButton}
                              </div>
                            </div>
                          )}
                        >
                          <div className="p-4 pt-3 space-y-3.5">
                            {/* Memory Palace Locus Input */}
                            <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5 items-end">
                              <div className="sm:col-span-3 space-y-1">
                                <label className="text-[0.6875rem] font-semibold text-slate-300 flex items-center gap-1">
                                  <span>Memory Palace Locus (Place Cell Anchor)</span>
                                </label>
                                <input
                                  type="text"
                                  value={editingLocus}
                                  onChange={(e) => setEditingLocus(e.target.value)}
                                  placeholder="e.g. Grand Vestibule - Stanza 1"
                                  className="w-full text-xs rounded-lg bg-[#0c0d18] border border-purple-500/30 px-2.5 py-1.5 text-purple-100 placeholder-slate-600 focus:outline-none focus:border-purple-400"
                                />
                              </div>
                              <div className="flex items-center">
                                <button
                                  type="button"
                                  disabled={savingNeuroProps || editingLocus === (selectedCard.spatial_locus || '')}
                                  onClick={handleSaveLocus}
                                  className="w-full px-3 py-1.5 rounded-lg bg-purple-600/80 hover:bg-purple-600 disabled:opacity-40 text-white text-xs font-medium transition cursor-pointer shadow-sm"
                                >
                                  {savingNeuroProps ? 'Saving…' : 'Save Locus'}
                                </button>
                              </div>
                            </div>

                            {/* Mnemonic Vignette (Dual Coding & Von Restorff Bizarreness) */}
                            <div className="space-y-1.5 pt-2 border-t border-purple-500/20">
                              <div className="flex items-center justify-between">
                                <label className="text-[0.6875rem] font-semibold text-slate-300 flex items-center gap-1">
                                  <span>Bizarre Mnemonic Vignette (Dual Coding)</span>
                                </label>
                                <button
                                  type="button"
                                  disabled={generatingMnemonic}
                                  onClick={handleGenerateMnemonic}
                                  className="text-[0.6875rem] text-amber-300 hover:text-amber-200 flex items-center gap-1 transition cursor-pointer disabled:opacity-40"
                                  title="Synthesize high-vividness multi-sensory mental vignette"
                                >
                                  <span>{generatingMnemonic ? 'Synthesizing…' : 'Synthesize Vignette'}</span>
                                </button>
                              </div>
                              <textarea
                                rows={2}
                                value={editingMnemonic}
                                onChange={(e) => setEditingMnemonic(e.target.value)}
                                placeholder="Multi-sensory mental imagery anchor combining exaggerated kinetic action, sound, and spatial locus..."
                                className="field-autosize min-h-[3.5rem] max-h-48 w-full text-xs rounded-lg bg-[#0c0d18] border border-purple-500/30 p-2 text-amber-100 placeholder-slate-600 focus:outline-none focus:border-purple-400 resize-none font-sans"
                              />
                              {editingMnemonic !== (selectedCard.mnemonic_vignette || '') && (
                                <div className="flex justify-end">
                                  <button
                                    type="button"
                                    disabled={savingNeuroProps}
                                    onClick={handleSaveMnemonic}
                                    className="px-3 py-1 rounded bg-amber-600/80 hover:bg-amber-600 text-white text-[0.6875rem] font-medium transition cursor-pointer disabled:opacity-40"
                                  >
                                    {savingNeuroProps ? 'Saving…' : 'Save Vignette'}
                                  </button>
                                </div>
                              )}
                            </div>
                          </div>
                        </ReorderableSectionFrame>
                      )
                    }

                    if (sectionId === 'reference') {
                      return (
                        <ReorderableSectionFrame
                          key="reference"
                          id="reference"
                          isCollapsed={Boolean(previewCollapsedMap.reference)}
                          isFirst={index === 0}
                          isLast={index === previewSections.length - 1}
                          isDragging={previewDraggingId === 'reference'}
                          isDropBefore={previewDragOverId === 'reference' && previewDropPosition === 'before'}
                          isDropAfter={previewDragOverId === 'reference' && previewDropPosition === 'after'}
                          onDragStart={handlePreviewDragStart}
                          onDragOver={handlePreviewDragOver}
                          onDragLeave={handlePreviewDragLeave}
                          onDrop={handlePreviewDrop}
                          onDragEnd={handlePreviewDragEnd}
                          onMoveUp={() => movePreviewSection('reference', 'up')}
                          onMoveDown={() => movePreviewSection('reference', 'down')}
                          onToggleCollapse={() => togglePreviewCollapse('reference')}
                          className="rounded-xl border border-ink-line/80 bg-[#161c28] overflow-hidden"
                          renderHeader={({ dragHandle, moveButtons, collapseButton }) => (
                            <div className={`flex items-center justify-between px-4 py-2 border-b border-ink-line/70 bg-[#19202e] text-xs font-semibold text-slate-300 ${previewCollapsedMap.reference ? 'rounded-xl' : ''}`}>
                              <div className="flex items-center gap-2">
                                {dragHandle}
                                <span className="flex items-center gap-1.5">
                                  <span>Reference</span>
                                </span>
                                {selectedCard.time_complexity && (
                                  <span className="font-mono text-[0.625rem] text-sky-300">
                                    Target: {selectedCard.time_complexity}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-1">
                                {moveButtons}
                                {collapseButton}
                              </div>
                            </div>
                          )}
                        >
                          <div>
                            {isCodeCard(selectedCard) ? (
                              <CodeEditor
                                code={extractCleanCode(selectedCard.back)}
                                onChange={() => {}}
                                language={detectCodeLanguage(selectedCard.back, codeLanguage)}
                                readOnly={true}
                                height="auto"
                                hideHeader={true}
                                borderless={true}
                                placeholder="// Reference solution"
                                context={selectedCard.title || selectedCard.front}
                                deckId={activeDeckId}
                              />
                            ) : (
                              <div className="p-4 text-xs sm:text-sm text-slate-200 leading-relaxed">
                                <RichText text={selectedCard.back || 'No answer specified'} />
                              </div>
                            )}

                            {/* ── Starter Tests & Test Cases (Collapsible) ── */}
                            {isCodeCard(selectedCard) && (
                              <div className="border-t border-ink-line/80 bg-[#161c28]">
                                <button
                                  type="button"
                                  onClick={() => setShowTestsSection((prev) => !prev)}
                                  className="w-full flex items-center justify-between px-4 py-2.5 bg-[#19202e] text-xs font-semibold text-slate-300 hover:bg-[#20293a] transition cursor-pointer"
                                >
                                  <span className="flex items-center gap-1.5">
                                    <span>Unit Tests</span>
                                    {selectedCard.test_cases && selectedCard.test_cases.length > 0 && (
                                      <span className="rounded-full bg-indigo-950/80 px-2 py-0.2 text-[0.625rem] font-mono text-indigo-300 border border-indigo-500/30">
                                        {selectedCard.test_cases.length} cases
                                      </span>
                                    )}
                                  </span>
                                  <span className="text-slate-400 text-xs">
                                    {showTestsSection ? 'Hide' : 'Show'}
                                  </span>
                                </button>

                                {showTestsSection && (
                                  <div className="p-4 space-y-4 animate-in fade-in duration-150 border-t border-ink-line/60">
                                    {/* Test Cases Table */}
                                    {selectedCard.test_cases && selectedCard.test_cases.length > 0 && (
                                      <div className="space-y-1.5">
                                        <h4 className="text-[0.6875rem] font-semibold text-slate-400 uppercase tracking-wider">
                                          Test Cases
                                        </h4>
                                        <div className="overflow-x-auto rounded-lg border border-ink-line/60">
                                          <table className="w-full text-left text-xs">
                                            <thead className="bg-[#1f2637] text-slate-400 font-mono text-[0.6875rem] border-b border-ink-line/60">
                                              <tr>
                                                <th className="px-3 py-1.5">#</th>
                                                <th className="px-3 py-1.5">Input</th>
                                                <th className="px-3 py-1.5">Expected</th>
                                              </tr>
                                            </thead>
                                            <tbody className="divide-y divide-ink-line/40 font-mono text-[0.6875rem] bg-[#141924]">
                                              {selectedCard.test_cases.map((tc, idx) => (
                                                <tr key={idx} className="hover:bg-[#1a2130]">
                                                  <td className="px-3 py-1.5 text-slate-500 font-bold">{idx + 1}</td>
                                                  <td className="px-3 py-1.5 text-sky-200">
                                                    {typeof tc.input === 'object'
                                                      ? JSON.stringify(tc.input)
                                                      : String(tc.input)}
                                                  </td>
                                                  <td className="px-3 py-1.5 text-emerald-300 font-semibold">
                                                    {JSON.stringify(tc.expected)}
                                                  </td>
                                                </tr>
                                              ))}
                                            </tbody>
                                          </table>
                                        </div>
                                      </div>
                                    )}

                                    {/* Starter Code */}
                                    {selectedCard.starter_code && (
                                      <div className="space-y-1.5">
                                        <h4 className="text-[0.6875rem] font-semibold text-slate-400 uppercase tracking-wider">
                                          Starter Code
                                        </h4>
                                        <CodeEditor
                                          code={selectedCard.starter_code}
                                          onChange={() => {}}
                                          language={codeLanguage}
                                          readOnly={true}
                                          height="140px"
                                          hideHeader={true}
                                          borderless={true}
                                          context={selectedCard.title || selectedCard.front}
                                          deckId={activeDeckId}
                                        />
                                      </div>
                                    )}

                                    {/* Starter Tests */}
                                    {selectedCard.starter_tests && (
                                      <div className="space-y-1.5">
                                        <h4 className="text-[0.6875rem] font-semibold text-slate-400 uppercase tracking-wider">
                                          Starter Tests
                                        </h4>
                                        <CodeEditor
                                          code={selectedCard.starter_tests}
                                          onChange={() => {}}
                                          language={codeLanguage}
                                          readOnly={true}
                                          height="160px"
                                          hideHeader={true}
                                          borderless={true}
                                          context={selectedCard.title || selectedCard.front}
                                          deckId={activeDeckId}
                                        />
                                      </div>
                                    )}

                                    {/* Reference Tests */}
                                    {selectedCard.reference_tests && (
                                      <div className="space-y-1.5">
                                        <h4 className="text-[0.6875rem] font-semibold text-emerald-300/90 uppercase tracking-wider">
                                          Reference Tests
                                        </h4>
                                        <CodeEditor
                                          code={selectedCard.reference_tests}
                                          onChange={() => {}}
                                          language={codeLanguage}
                                          readOnly={true}
                                          height="200px"
                                          hideHeader={true}
                                          borderless={true}
                                          context={selectedCard.title || selectedCard.front}
                                          deckId={activeDeckId}
                                        />
                                      </div>
                                    )}
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        </ReorderableSectionFrame>
                      )
                    }

                    return null
                  })}
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center h-full p-8 text-center text-slate-500 space-y-2">
                <p className="text-sm">Select a card to preview.</p>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Deck Documentation Modal (nested Top Layer <dialog>) */}
      <NativeDialog
        open={showDocsModal}
        onClose={() => {
          setShowDocsModal(false)
          setDocUploadError(null)
          setSelectedFile(null)
          setDocTitle('')
        }}
        ariaLabel="Deck documentation"
        className="w-full max-w-2xl"
      >
        <div className="relative flex flex-col w-full max-h-[85vh] rounded-2xl border border-emerald-500/40 bg-[#0f1728] text-slate-100 shadow-2xl overflow-hidden">
            {/* Header */}
            <div className="flex items-center justify-between border-b border-ink-line/80 bg-[#142034] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <div>
                  <h3 className="text-sm font-bold text-emerald-200">
                    Deck Documentation · {deckName || 'Current Deck'}
                  </h3>
                  <p className="text-[0.6875rem] text-slate-400">
                    Attached documents are searched and cited by local LLMs when explaining highlighted code.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setShowDocsModal(false)
                  setDocUploadError(null)
                  setSelectedFile(null)
                  setDocTitle('')
                }}
                className="flex items-center justify-center w-7 h-7 rounded-lg text-slate-400 hover:text-white hover:bg-white/10 transition cursor-pointer text-lg leading-none"
              >
                &times;
              </button>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
              {/* Upload New Document Form */}
              <form onSubmit={handleUploadDocument} className="p-4 rounded-xl border border-emerald-500/30 bg-[#11242c]/40 space-y-3">
                <h4 className="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
                  <span>＋</span>
                  <span>Upload Reference Documentation</span>
                </h4>
                <p className="text-[0.6875rem] text-slate-400">
                  Supported formats: PDF, Markdown (.md), Plain Text (.txt), HTML, TypeScript (.ts, .tsx), JavaScript (.js), Python (.py), Java (.java), JSON.
                </p>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[0.6875rem] font-medium text-slate-300 mb-1">
                      Select File *
                    </label>
                    <input
                      type="file"
                      accept=".pdf,.txt,.md,.markdown,.html,.htm,.rst,.ts,.tsx,.js,.jsx,.py,.java,.json"
                      onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                      required
                      className="w-full text-[0.6875rem] text-slate-300 file:mr-2.5 file:py-1 file:px-3 file:rounded-lg file:border file:border-emerald-500/40 file:text-[0.6875rem] file:font-semibold file:bg-emerald-950/60 file:text-emerald-200 hover:file:bg-emerald-900/80 cursor-pointer"
                    />
                  </div>
                  <div>
                    <label className="block text-[0.6875rem] font-medium text-slate-300 mb-1">
                      Document Title (optional)
                    </label>
                    <input
                      type="text"
                      value={docTitle}
                      onChange={(e) => setDocTitle(e.target.value)}
                      placeholder={selectedFile?.name || "e.g. Course Specification"}
                      className="w-full rounded-lg border border-ink-line/80 bg-[#1b2233] px-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                </div>

                {docUploadError && (
                  <div className="p-2 rounded bg-rose-950/40 border border-rose-500/30 text-rose-300 text-[0.6875rem]">
                    {docUploadError}
                  </div>
                )}

                <div className="flex justify-end pt-1">
                  <button
                    type="submit"
                    disabled={!selectedFile || uploadingDoc}
                    className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white font-medium text-xs shadow-md transition disabled:opacity-50 cursor-pointer"
                  >
                    {uploadingDoc ? (
                      <>
                        <span className="inline-block w-3 h-3 rounded-full border-2 border-white border-t-transparent animate-spin" />
                        <span>Extracting &amp; Segmenting…</span>
                      </>
                    ) : (
                      <>
                        <span>Upload &amp; Attach to Deck</span>
                      </>
                    )}
                  </button>
                </div>
              </form>

              {/* List of Attached Documents */}
              <div className="space-y-2.5">
                <h4 className="text-xs font-semibold text-slate-300 flex items-center justify-between">
                  <span>Attached Documents ({deckDocs.length})</span>
                  <span className="text-[0.6875rem] text-slate-400 font-normal">
                    {deckDocs.reduce((acc, d) => acc + (d.segment_count || 0), 0)} total citable segments
                  </span>
                </h4>

                {deckDocs.length === 0 ? (
                  <div className="p-6 rounded-xl border border-dashed border-ink-line/60 bg-[#131b2c]/30 text-center text-slate-400 space-y-1">
                    <p className="font-medium text-slate-300">No documents attached yet</p>
                    <p className="text-[0.6875rem]">
                      Upload course notes, specification PDFs, or source code above. You can then highlight any code block and press Alt+Q (Ask LLM) to query these documents alongside your code.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {deckDocs.map((doc) => (
                      <div
                        key={doc.id}
                        className="p-3 rounded-xl border border-ink-line/80 bg-[#162136] flex items-start justify-between gap-3 hover:border-emerald-500/40 transition"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-slate-100 truncate text-xs">
                              {doc.title}
                            </span>
                            <span className="text-[0.625rem] text-slate-400 font-mono truncate">
                              ({doc.filename})
                            </span>
                          </div>
                          <div className="flex items-center gap-2 text-[0.625rem] text-slate-400">
                            <span className="text-emerald-300/90 font-medium">
                              {doc.segment_count} citable segment{doc.segment_count === 1 ? '' : 's'}
                            </span>
                            {doc.uploaded_at && (
                              <span>• Added {new Date(doc.uploaded_at).toLocaleDateString()}</span>
                            )}
                          </div>
                          {doc.locators && doc.locators.length > 0 && (
                            <div className="flex flex-wrap gap-1 pt-1">
                              {doc.locators.slice(0, 8).map((loc, lIdx) => (
                                <span
                                  key={lIdx}
                                  className="px-1.5 py-0.2 rounded bg-black/40 text-slate-300 font-mono text-[0.5625rem] border border-white/5"
                                >
                                  {loc}
                                </span>
                              ))}
                              {doc.locators.length > 8 && (
                                <span className="text-[0.5625rem] text-slate-500">
                                  +{doc.locators.length - 8} more
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => void handleDeleteDocument(doc.id)}
                          disabled={deletingDocId === doc.id}
                          className="px-2 py-1 rounded text-[0.6875rem] text-rose-400 hover:text-rose-200 hover:bg-rose-950/40 border border-transparent hover:border-rose-500/30 transition cursor-pointer"
                          title="Remove document from deck"
                        >
                          {deletingDocId === doc.id ? 'Removing…' : 'Remove'}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Footer */}
            <div className="flex items-center justify-between border-t border-ink-line/80 bg-[#142034] px-5 py-3 text-xs">
              <span className="text-slate-400">
                Tip: In the code editor, select any code and press <kbd className="px-1 py-0.5 rounded bg-black/50 text-sky-300 border border-sky-500/30 font-mono">Alt+Q</kbd> to ask the LLM (grounded in your deck docs and pre-training).
              </span>
              <button
                type="button"
                onClick={() => setShowDocsModal(false)}
                className="px-3.5 py-1 rounded-lg border border-ink-line bg-[#1f2a40] hover:bg-[#283652] text-slate-200 font-medium cursor-pointer transition"
              >
                Done
              </button>
            </div>
          </div>
      </NativeDialog>

      <CardAnalyticsModal
        cardId={analyticsCardId}
        isOpen={Boolean(analyticsCardId)}
        onClose={() => setAnalyticsCardId(null)}
        onCardUpdated={() => {
          if (deckId) void loadCards(deckId)
        }}
      />
    </NativeDialog>
  )
}
export default DeckCardsViewer
