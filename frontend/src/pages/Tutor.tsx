import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api/client'
import {
  ALL_GENERATION_MODEL_OPTIONS,
  isAllowedGradingModel,
  isAntigravityModel,
  type Deck,
  type TutorMessage,
  type TutorSessionOut,
  type TutorSessionSummary,
  type TutorSubskill,
} from '../api/types'
import { CodeEditor } from '../components/CodeEditor'
import { NativeDialog } from '../components/NativeDialog'
import { AllSidesResizeHandles } from '../components/PanelEdgeHandles'
import { ResizableSplitter } from '../components/ResizableSplitter'
import { RichText } from '../components/RichText'
import { dialogs } from '../components/dialogs'
import { Empty, ErrorNote, Spinner } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { useSplitPaneLayout } from '../hooks/useSplitPaneLayout'
import { storage } from '../utils/storage'
import { copyToClipboard } from '../utils/clipboard'

const PHASE_META: Record<string, { label: string; badge: string }> = {
  diagnostic: {
    label: 'Diagnostic Calibration',
    badge: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
  },
  teaching: {
    label: 'Maieutic Teaching',
    badge: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
  },
  final_assessment: {
    label: 'Final Mixed Assessment',
    badge: 'border-purple-500/40 bg-purple-500/15 text-purple-200',
  },
  completed: {
    label: 'Mastered',
    badge: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200',
  },
}

const MODE_LABELS: Record<string, string> = {
  devils_advocate: "Devil's Advocate",
  spaced_review: 'Spaced Review',
  narrow_contradiction: 'Narrow Probe',
  direct_explain_and_retest: 'Direct Explain + Retest',
  just_tell_me: 'Single Override',
  final_assessment: 'Final Check',
  integrative_final: 'Integrative Final',
}

function LevelBlocks({ level, target }: { level: number; target: number }) {
  return (
    <span className="inline-flex items-center gap-0.5" aria-label={`Level ${level} of 5`}>
      {[0, 1, 2, 3, 4].map((idx) => {
        const filled = idx < level
        const color = filled
          ? level >= target
            ? 'bg-emerald-400'
            : level >= 2
              ? 'bg-sky-400'
              : 'bg-amber-400'
          : 'bg-slate-700/70'
        return <span key={idx} className={`h-2.5 w-2 rounded-[2px] ${color}`} />
      })}
    </span>
  )
}

function buildDeckDepthList(decks: Deck[]): Array<{ deck: Deck; depth: number }> {
  const byParent = new Map<string | null, Deck[]>()
  for (const d of decks) {
    const key = d.parent_id || null
    const list = byParent.get(key) || []
    list.push(d)
    byParent.set(key, list)
  }
  const knownIds = new Set(decks.map((d) => d.id))
  const out: Array<{ deck: Deck; depth: number }> = []
  function visit(d: Deck, depth: number) {
    out.push({ deck: d, depth })
    for (const child of byParent.get(d.id) || []) {
      visit(child, depth + 1)
    }
  }
  for (const d of decks) {
    if (!d.parent_id || !knownIds.has(d.parent_id)) {
      visit(d, 0)
    }
  }
  return out
}

export default function Tutor() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const { deckId, cardId, sessionId } = useParams<{
    deckId?: string
    cardId?: string
    sessionId?: string
  }>()

  // Unconditional hooks above any early return
  const tutorSplitRef = useRef<HTMLDivElement>(null)
  const tutorSkillMapRef = useRef<HTMLElement>(null)
  const tutorLayout = useSplitPaneLayout('memorization.tutorLayout', {
    leftWidthPercent: 33,
    editorHeight: 640,
  })
  const [session, setSession] = useState<TutorSessionOut | null>(null)
  const [sessions, setSessions] = useState<TutorSessionSummary[]>([])
  const [decks, setDecks] = useState<Deck[]>([])
  const [selectedDeckId, setSelectedDeckId] = useState<string>(deckId || '')
  const [targetLevel, setTargetLevel] = useState<4 | 5>(4)
  const [selectedModel, setSelectedModel] = useState<string>(() => {
    const saved = storage.get('ars_tutor_model')
    if (saved && isAllowedGradingModel(saved)) return saved
    if (user?.grading_model && isAllowedGradingModel(user.grading_model)) return user.grading_model
    return 'qwen3.5:9b'
  })
  const [ollamaModels, setOllamaModels] = useState<string[]>([])
  const [input, setInput] = useState('')
  const [showCodePad, setShowCodePad] = useState(false)
  const [codeText, setCodeText] = useState('')
  const [codeLanguage, setCodeLanguage] = useState<'typescript' | 'python'>('typescript')
  const [showAscii, setShowAscii] = useState(false)
  const [copiedAscii, setCopiedAscii] = useState(false)
  const [resumeOpen, setResumeOpen] = useState(false)
  const [resumeText, setResumeText] = useState('')
  const [loading, setLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [launchAttempt, setLaunchAttempt] = useState(0)

  const transcriptEndRef = useRef<HTMLDivElement>(null)
  const autoLaunchKeyRef = useRef<string>('')

  const canUseAntigravity = Boolean(user?.can_use_antigravity)

  const modelOptions = useMemo(() => {
    const preset = ALL_GENERATION_MODEL_OPTIONS.filter(
      (m) => canUseAntigravity || m.provider !== 'antigravity',
    ).map((m) => ({
      id: m.id,
      label: m.name.toLowerCase().includes(m.badge.toLowerCase())
        ? m.name
        : `${m.name} (${m.badge})`,
    }))
    const seen = new Set(preset.map((m) => m.id))
    for (const om of ollamaModels) {
      if (isAllowedGradingModel(om) && (canUseAntigravity || !isAntigravityModel(om)) && !seen.has(om)) {
        seen.add(om)
        preset.push({ id: om, label: `${om} (Local Ollama)` })
      }
    }
    if (
      selectedModel &&
      isAllowedGradingModel(selectedModel) &&
      (canUseAntigravity || !isAntigravityModel(selectedModel)) &&
      !seen.has(selectedModel)
    ) {
      preset.unshift({ id: selectedModel, label: selectedModel })
    }
    return preset
  }, [canUseAntigravity, ollamaModels, selectedModel])

  const orderedDecks = useMemo(() => buildDeckDepthList(decks), [decks])

  const refreshSidebarLists = useCallback(async () => {
    const [decksResult, sessionsResult] = await Promise.allSettled([
      api.decks(),
      api.tutorSessions(),
    ])
    if (decksResult.status === 'fulfilled') {
      const deckList = decksResult.value
      setDecks(deckList)
      setSelectedDeckId((prev) => {
        if (prev) return prev
        const laDeck = deckList.find((d) => d.name.toLowerCase().includes('lecture activities'))
        const firstNonEmpty = deckList.find((d) => (d.total_card_count ?? d.card_count) > 0)
        return laDeck?.id || firstNonEmpty?.id || deckList[0]?.id || ''
      })
    } else {
      setError(decksResult.reason)
    }

    if (sessionsResult.status === 'fulfilled') {
      setSessions(sessionsResult.value)
    } else {
      const reason = sessionsResult.reason
      const msg = reason instanceof Error ? reason.message : String(reason ?? '')
      if (/not found|404/i.test(msg)) {
        setError(
          new Error(
            'Tutor API (/api/tutor/sessions) is not loaded on the running backend yet — restart uvicorn on port 8000.',
          ),
        )
      } else {
        setError(reason)
      }
    }
  }, [])

  useEffect(() => {
    void refreshSidebarLists()
    api
      .llmStatus()
      .then((st) => {
        const models = st.providers?.ollama?.models || []
        if (Array.isArray(models) && models.length > 0) {
          setOllamaModels(models)
        }
      })
      .catch(() => {})
  }, [refreshSidebarLists])

  // Auto-load or auto-launch when route carries :sessionId, :deckId, or :cardId
  useEffect(() => {
    const key = sessionId ? `s:${sessionId}` : deckId ? `d:${deckId}` : cardId ? `c:${cardId}` : ''
    if (!key) {
      setError(null)
      return
    }
    if (autoLaunchKeyRef.current === key) return
    autoLaunchKeyRef.current = key

    let cancelled = false
    setLoading(true)
    setError(null)

    const op = sessionId
      ? api.getTutorSession(sessionId)
      : deckId
        ? api.createTutorSession({ deck_id: deckId, target_level: targetLevel, model: selectedModel })
        : api.createTutorSession({ card_id: cardId, target_level: targetLevel, model: selectedModel })

    op.then((res) => {
      if (cancelled) return
      setSession(res)
      if (res.scope === 'card') setShowCodePad(true)
      void refreshSidebarLists()
    })
      .catch((err) => {
        if (!cancelled) setError(err)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
      if (autoLaunchKeyRef.current === key) {
        autoLaunchKeyRef.current = ''
      }
    }
  }, [sessionId, deckId, cardId, targetLevel, selectedModel, refreshSidebarLists, launchAttempt])

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [session?.messages?.length])

  const branchSubskills = useMemo(() => {
    if (!session) return []
    const items = session.subskills.filter(
      (s) => s.branch_index === session.active_branch_index,
    )
    return items.length > 0 ? items : session.subskills
  }, [session])

  const currentFocus: TutorSubskill | null = useMemo(() => {
    if (!session || !session.current_subskill_id) return null
    return session.subskills.find((s) => s.id === session.current_subskill_id) || null
  }, [session])

  async function handleStartDeck(forceNew = false) {
    if (!selectedDeckId) return
    setLoading(true)
    setError(null)
    try {
      const created = await api.createTutorSession({
        deck_id: selectedDeckId,
        target_level: targetLevel,
        model: selectedModel,
        reuse_active: !forceNew,
      })
      setSession(created)
      autoLaunchKeyRef.current = `s:${created.id}`
      navigate(`/tutor/${created.id}`, { replace: true })
      void refreshSidebarLists()
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }

  async function handleSendMessage(overrideText?: string) {
    if (!session || sending) return
    const text = (overrideText ?? input).trim()
    if (!text) return
    if (overrideText === undefined) setInput('')
    setSending(true)
    setError(null)
    try {
      const updated = await api.tutorTurn(session.id, {
        message: text,
        user_code: showCodePad && codeText.trim() ? codeText : undefined,
        model: selectedModel,
      })
      setSession(updated)
      void refreshSidebarLists()
    } catch (err) {
      setError(err)
      if (overrideText === undefined) setInput(text)
    } finally {
      setSending(false)
    }
  }

  async function handlePatch(patchBody: {
    current_subskill_id?: string | null
    active_branch_index?: number
    target_level?: 4 | 5
  }) {
    if (!session) return
    setError(null)
    try {
      const updated = await api.patchTutorSession(session.id, patchBody)
      setSession(updated)
    } catch (err) {
      setError(err)
    }
  }

  async function handleDeleteSession(id: string) {
    const ok = await dialogs.confirm({
      title: 'Delete tutor session?',
      message: 'This removes the tutor transcript and 0–5 progress map. Your deck FSRS schedule stays untouched.',
      confirmLabel: 'Delete',
      danger: true,
    })
    if (!ok) return
    try {
      await api.deleteTutorSession(id)
      if (session?.id === id) {
        setSession(null)
        autoLaunchKeyRef.current = ''
        navigate('/tutor', { replace: true })
      }
      void refreshSidebarLists()
    } catch (err) {
      setError(err)
    }
  }

  async function handleResumeSubmit() {
    const block = resumeText.trim()
    if (!block) return
    setResumeOpen(false)
    if (session) {
      await handleSendMessage(`resume from: ${block}`)
      setResumeText('')
      return
    }
    if (!selectedDeckId) return
    setLoading(true)
    setError(null)
    try {
      const created = await api.createTutorSession({
        deck_id: selectedDeckId,
        target_level: targetLevel,
        model: selectedModel,
        resume_state: block,
        reuse_active: false,
      })
      setSession(created)
      setResumeText('')
      autoLaunchKeyRef.current = `s:${created.id}`
      navigate(`/tutor/${created.id}`, { replace: true })
      void refreshSidebarLists()
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }

  const phaseMeta = PHASE_META[session?.phase || 'diagnostic'] || PHASE_META.teaching

  return (
    <div className="space-y-4">
      {/* Top header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-ink-line bg-ink-soft px-4 py-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-bold tracking-tight text-slate-100">
              Jane Street Socratic Tutor
            </h1>
            {session && (
              <span className={`rounded-full border px-2.5 py-0.5 text-[0.6875rem] font-semibold ${phaseMeta.badge}`}>
                {phaseMeta.label}
              </span>
            )}
            <span className="rounded-full border border-ink-line bg-ink px-2.5 py-0.5 text-[0.6875rem] text-slate-400">
              FSRS Independent · Weaknesses Synced
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Diagnostic calibration, 0–5 mastery map, devil&apos;s advocate challenges, interleaved review, and cumulative assessment.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Tutor model"
            className="input py-1 text-xs"
            value={selectedModel}
            onChange={(e) => {
              setSelectedModel(e.target.value)
              storage.set('ars_tutor_model', e.target.value)
            }}
          >
            {modelOptions.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>

          {session && (
            <>
              <button
                type="button"
                className="btn text-xs"
                onClick={() => {
                  setSession(null)
                  autoLaunchKeyRef.current = ''
                  navigate('/tutor')
                }}
              >
                All Sessions
              </button>
              <button
                type="button"
                className="btn btn-primary text-xs"
                disabled={loading || !session.deck_id}
                onClick={() => {
                  if (session.card_id && session.scope === 'card') {
                    setLoading(true)
                    api
                      .createTutorSession({
                        card_id: session.card_id,
                        target_level: targetLevel,
                        model: selectedModel,
                        reuse_active: false,
                      })
                      .then((res) => {
                        setSession(res)
                        autoLaunchKeyRef.current = `s:${res.id}`
                        navigate(`/tutor/${res.id}`, { replace: true })
                        void refreshSidebarLists()
                      })
                      .catch(setError)
                      .finally(() => setLoading(false))
                  } else if (session.deck_id) {
                    setSelectedDeckId(session.deck_id)
                    void handleStartDeck(true)
                  }
                }}
              >
                New Session
              </button>
            </>
          )}
        </div>
      </div>

      <ErrorNote error={error} />
      {Boolean(error) && (cardId || deckId) && !session && !loading && (
        <div className="flex items-center gap-3 rounded-xl border border-sky-500/30 bg-sky-500/10 px-4 py-2.5 text-xs text-sky-200">
          <span>Auto-launch failed. You can retry with the selected model or choose another model above.</span>
          <button
            type="button"
            className="btn btn-primary text-xs shrink-0"
            onClick={() => {
              autoLaunchKeyRef.current = ''
              setLaunchAttempt((n) => n + 1)
            }}
          >
            Retry Launch
          </button>
        </div>
      )}
      {!user?.llm_grading_consent && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          LLM access is off. Enable consent in{' '}
          <Link to="/settings" className="underline font-semibold">
            Settings
          </Link>{' '}
          to start or continue tutor turns.
        </div>
      )}

      {loading && <Spinner label="Initializing Socratic diagnostic…" />}

      {/* Launcher View when no active session */}
      {!session && !loading && (
        <div className="grid gap-4 lg:grid-cols-12">
          <section className="card space-y-4 lg:col-span-5">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Start a Socratic Deck Session</h2>
              <p className="mt-1 text-xs text-slate-400">
                Decks with &gt;10 cards are automatically grouped into focused branches of 4–9 subskills.
              </p>
            </div>

            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Deck</label>
                <select
                  aria-label="Choose deck"
                  className="input w-full text-xs"
                  value={selectedDeckId}
                  onChange={(e) => setSelectedDeckId(e.target.value)}
                >
                  {orderedDecks.map(({ deck, depth }) => (
                    <option key={deck.id} value={deck.id}>
                      {`${'  '.repeat(depth)}${depth > 0 ? '↳ ' : ''}${deck.name} (${deck.total_card_count ?? deck.card_count})`}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Target Level</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setTargetLevel(4)}
                    className={`rounded-lg border px-3 py-2 text-left text-xs transition cursor-pointer ${
                      targetLevel === 4
                        ? 'border-sky-500/60 bg-sky-500/15 text-sky-100'
                        : 'border-ink-line bg-ink text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <div className="font-semibold">4/5 · Independent</div>
                    <div className="text-[0.6875rem] text-slate-400">Solve without hints</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => setTargetLevel(5)}
                    className={`rounded-lg border px-3 py-2 text-left text-xs transition cursor-pointer ${
                      targetLevel === 5
                        ? 'border-emerald-500/60 bg-emerald-500/15 text-emerald-100'
                        : 'border-ink-line bg-ink text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <div className="font-semibold">5/5 · Can Teach It</div>
                    <div className="text-[0.6875rem] text-slate-400">Edge cases + teach-back</div>
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  disabled={!selectedDeckId || loading}
                  onClick={() => void handleStartDeck(false)}
                  className="btn btn-primary text-xs"
                >
                  Start / Continue Tutor
                </button>
                <button
                  type="button"
                  disabled={!selectedDeckId || loading}
                  onClick={() => setResumeOpen(true)}
                  className="btn text-xs"
                >
                  Resume From State…
                </button>
              </div>
            </div>
          </section>

          <section className="card space-y-3 lg:col-span-7">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-100">Saved Tutor Sessions</h2>
              <span className="text-xs text-slate-500">{sessions.length} total</span>
            </div>

            {sessions.length === 0 ? (
              <Empty title="No tutor sessions yet. Pick a deck on the left or launch Tutor from any deck or card." />
            ) : (
              <div className="space-y-2">
                {sessions.map((s) => {
                  const meta = PHASE_META[s.phase] || PHASE_META.teaching
                  return (
                    <div
                      key={s.id}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-ink-line bg-ink px-3.5 py-2.5"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-sm text-slate-100 truncate">
                            {s.topic}
                          </span>
                          <span className="chip text-[0.625rem]">
                            {s.scope === 'card' ? 'Single Card' : 'Deck Tree'}
                          </span>
                          <span className={`rounded-full border px-2 py-0.5 text-[0.625rem] font-medium ${meta.badge}`}>
                            {meta.label}
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-slate-400">
                          {s.subskill_count} subskills · {s.overall_progress_pct}% mastery · {s.turn_count} turns · Target {s.target_level}/5
                        </p>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          className="btn btn-primary text-xs px-3 py-1"
                          onClick={() => {
                            autoLaunchKeyRef.current = ''
                            navigate(`/tutor/${s.id}`)
                          }}
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger text-xs px-2.5 py-1"
                          onClick={() => void handleDeleteSession(s.id)}
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        </div>
      )}

      {/* Active Session Workspace */}
      {session && (
        <div ref={tutorSplitRef} className="flex flex-col lg:flex-row items-stretch gap-4 lg:gap-0 w-full">
          {/* Left Rail: Skill Map */}
          <aside
            ref={tutorSkillMapRef}
            style={{
              ['--tutor-left-w' as string]: `${tutorLayout.leftWidthPercent}%`,
              ...(tutorLayout.leftHeight !== null
                ? { height: `${tutorLayout.leftHeight}px` }
                : {}),
            } as React.CSSProperties}
            className={`relative space-y-3 rounded-2xl border border-ink-line bg-ink-soft p-4 w-full lg:basis-[var(--tutor-left-w)] lg:shrink-0 lg:grow-0 min-w-0 ${
              tutorLayout.leftHeight !== null ? 'overflow-y-auto scroll-stable' : ''
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-[0.6875rem] font-semibold uppercase tracking-wider text-sky-400">
                  {session.scope === 'card' ? 'Single-Card Drill' : 'Deck Curriculum'}
                </p>
                <h2 className="truncate text-base font-bold text-slate-100">{session.topic}</h2>
              </div>
              <span className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-xs text-sky-200 shrink-0">
                {session.branch_progress_pct}%
              </span>
            </div>

            {/* Branch selector when >1 branch */}
            {session.branches.length > 1 && (
              <div className="space-y-1.5">
                <span className="block text-[0.6875rem] font-medium text-slate-400">
                  Branches ({session.overall_progress_pct}% overall)
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {session.branches.map((b) => (
                    <button
                      key={b.index}
                      type="button"
                      onClick={() => void handlePatch({ active_branch_index: b.index })}
                      className={`rounded-lg border px-2 py-1 text-[0.6875rem] font-medium transition cursor-pointer ${
                        session.active_branch_index === b.index
                          ? 'border-sky-400/60 bg-sky-500/20 text-sky-100'
                          : 'border-ink-line bg-ink text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {b.title}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Target & Difficulty controls */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-ink-line bg-ink px-3 py-2 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400">Target:</span>
                {[4, 5].map((lvl) => (
                  <button
                    key={lvl}
                    type="button"
                    onClick={() => void handlePatch({ target_level: lvl as 4 | 5 })}
                    className={`rounded px-2 py-0.5 font-mono text-[0.6875rem] cursor-pointer ${
                      session.target_level === lvl
                        ? 'bg-sky-500/25 text-sky-200 border border-sky-500/40'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {lvl}/5
                  </button>
                ))}
              </div>
              <span className="font-mono text-[0.6875rem] text-slate-400">
                Diff: {session.difficulty_bias >= 0 ? `+${session.difficulty_bias}` : session.difficulty_bias}
              </span>
            </div>

            {/* Interactive Subskills */}
            <div className="space-y-1.5 max-h-[420px] overflow-y-auto pr-1">
              {branchSubskills.map((s) => {
                const isFocus = s.id === session.current_subskill_id
                return (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => void handlePatch({ current_subskill_id: s.id })}
                    className={`w-full rounded-xl border p-2.5 text-left transition cursor-pointer ${
                      isFocus
                        ? 'border-sky-400/60 bg-sky-500/10'
                        : 'border-ink-line bg-ink hover:border-slate-600'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-100 truncate">
                        {isFocus ? '→ ' : ''}
                        {s.title}
                        {s.level >= 4 ? ' ★' : ''}
                      </span>
                      <LevelBlocks level={s.level} target={session.target_level} />
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[0.6875rem] text-slate-400">
                      <span>
                        {s.level}/5 · {s.level_label}
                      </span>
                      {s.misconceptions.length > 0 && (
                        <span className="text-amber-300">
                          {s.misconceptions.length} gap{s.misconceptions.length === 1 ? '' : 's'}
                        </span>
                      )}
                    </div>
                  </button>
                )
              })}
            </div>

            {/* ASCII Toggle */}
            <div className="border-t border-ink-line pt-2">
              <div className="flex items-center justify-between">
                <button
                  type="button"
                  className="text-xs text-slate-400 underline hover:text-slate-200 cursor-pointer"
                  onClick={() => setShowAscii((v) => !v)}
                >
                  {showAscii ? 'Hide ASCII Skill Map' : 'Show ASCII Skill Map'}
                </button>
                <button
                  type="button"
                  className="text-xs text-sky-300 hover:text-sky-200 cursor-pointer"
                  onClick={() => {
                    void copyToClipboard(session.skill_map_ascii).then((ok) => {
                      if (!ok) return
                      setCopiedAscii(true)
                      setTimeout(() => setCopiedAscii(false), 1800)
                    })
                  }}
                >
                  {copiedAscii ? 'Copied ✓' : 'Copy ASCII'}
                </button>
              </div>
              {showAscii && (
                <pre className="mt-2 overflow-x-auto rounded-lg border border-ink-line bg-ink p-2.5 font-mono text-[0.6875rem] leading-relaxed text-slate-300">
                  {session.skill_map_ascii}
                </pre>
              )}
            </div>
            <AllSidesResizeHandles
              label="skill map"
              sideClassName="hidden lg:flex"
              cornerClassName="hidden lg:flex"
              widthReadout={`${Math.round(tutorLayout.leftWidthPercent)}%`}
              heightReadout={tutorLayout.leftHeight !== null ? `${tutorLayout.leftHeight}px` : 'Auto'}
              onResizeWidth={(deltaW) => {
                const width = tutorSplitRef.current?.getBoundingClientRect().width || 1100
                tutorLayout.handleHorizontalResize(deltaW, width)
              }}
              onResizeHeight={(deltaH) => {
                const curH = tutorSkillMapRef.current?.getBoundingClientRect().height || 520
                tutorLayout.handleLeftHeightResize(deltaH, curH)
              }}
              onResetWidth={tutorLayout.resetHorizontal}
              onResetHeight={tutorLayout.resetLeftHeight}
            />
          </aside>

          <div className="hidden lg:flex items-stretch mx-1">
            <ResizableSplitter
              direction="horizontal"
              ariaLabel="Resize skill map and tutor dialogue"
              valueNow={Math.round(tutorLayout.leftWidthPercent)}
              valueMin={8}
              valueMax={92}
              liveReadout={`${Math.round(tutorLayout.leftWidthPercent)}%`}
              onResize={(delta) => {
                const width = tutorSplitRef.current?.getBoundingClientRect().width || 1100
                tutorLayout.handleHorizontalResize(delta, width)
              }}
              onDoubleClick={tutorLayout.resetHorizontal}
              collapseTooltip="Drag to resize panels (Double-click to reset)"
            />
          </div>

          {/* Main Dialogue & Code Scratchpad */}
          <section
            style={{
              ['--tutor-dialogue-h' as string]: `${tutorLayout.editorHeight}px`,
            } as React.CSSProperties}
            className="relative flex flex-col flex-1 min-w-0 rounded-2xl border border-ink-line bg-ink-soft min-h-[640px] lg:min-h-0 lg:h-[var(--tutor-dialogue-h)]"
          >
            {/* Current focus bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-ink-line px-4 py-2.5">
              <div className="text-xs">
                <span className="text-slate-400">Current Focus: </span>
                <span className="font-semibold text-slate-100">
                  {currentFocus ? currentFocus.title : session.topic}
                </span>
                {session.awaiting_devils_advocate && (
                  <span className="ml-2 rounded bg-purple-500/20 border border-purple-500/40 px-1.5 py-0.5 text-[0.625rem] text-purple-200">
                    Devil&apos;s Advocate Challenge
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className="btn text-xs px-2.5 py-1"
                  onClick={() => setShowCodePad((v) => !v)}
                >
                  {showCodePad ? 'Hide Code Pad' : 'Code Scratchpad'}
                </button>
              </div>
            </div>

            {/* Transcript */}
            <div className="flex-1 space-y-3 overflow-y-auto p-4 max-h-[520px]">
              {session.messages.map((m: TutorMessage, idx: number) => {
                const isTutor = m.role === 'tutor'
                const modeLabel = m.turn_mode ? MODE_LABELS[m.turn_mode] : null
                return (
                  <div
                    key={idx}
                    className={`rounded-xl border px-3.5 py-2.5 text-sm ${
                      isTutor
                        ? 'border-sky-500/25 bg-ink text-slate-100'
                        : 'ml-6 border-ink-line bg-slate-900/60 text-slate-200'
                    }`}
                  >
                    <div className="mb-1 flex flex-wrap items-center gap-2 text-[0.6875rem]">
                      <span className={`font-semibold ${isTutor ? 'text-sky-300' : 'text-emerald-300'}`}>
                        {isTutor ? 'Socratic Tutor' : 'You'}
                      </span>
                      {modeLabel && (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                          {modeLabel}
                        </span>
                      )}
                      {m.verdict && m.verdict !== 'none' && (
                        <span
                          className={`rounded px-1.5 py-0.5 font-mono ${
                            m.verdict === 'correct'
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : m.verdict === 'partial'
                                ? 'bg-amber-500/15 text-amber-300'
                                : 'bg-rose-500/15 text-rose-300'
                          }`}
                        >
                          {m.verdict}
                        </span>
                      )}
                    </div>
                    <div className="prose prose-invert prose-sm max-w-none leading-relaxed">
                      <RichText text={m.text} plainCodeBlocks />
                    </div>
                  </div>
                )
              })}
              {session.last_turn_meta?.weakness_recorded && (
                <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-200">
                  Recorded gap onto card weakness memory: {session.last_turn_meta.weakness_recorded}
                </div>
              )}
              {sending && <Spinner label="Evaluating reasoning & preparing next question…" />}
              <div ref={transcriptEndRef} />
            </div>

            {/* Optional Code Scratchpad */}
            {showCodePad && (
              <div className="border-t border-ink-line bg-ink px-4 py-3 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-300">
                    Code Scratchpad (attached to your next reply)
                  </span>
                  <select
                    aria-label="Scratchpad language"
                    className="input py-0.5 text-xs"
                    value={codeLanguage}
                    onChange={(e) => setCodeLanguage(e.target.value as 'typescript' | 'python')}
                  >
                    <option value="typescript">TypeScript</option>
                    <option value="python">Python</option>
                  </select>
                </div>
                <CodeEditor
                  code={codeText}
                  onChange={setCodeText}
                  language={codeLanguage}
                  hideRunButtons={true}
                  hideFooter={true}
                  height="170px"
                  placeholder="// Write code or a counterexample to test with the tutor..."
                />
              </div>
            )}

            {/* Quick Jane Street Command Chips & Composer */}
            <div className="border-t border-ink-line p-3 space-y-2.5 bg-ink/70">
              <div className="flex flex-wrap items-center gap-1.5">
                {[
                  { label: 'Show Progress', cmd: 'show progress' },
                  { label: 'Harder', cmd: 'harder' },
                  { label: 'Easier', cmd: 'easier' },
                  { label: 'Just Tell Me', cmd: 'just tell me' },
                  { label: 'Save State', cmd: 'save state' },
                ].map((c) => (
                  <button
                    key={c.cmd}
                    type="button"
                    disabled={sending}
                    onClick={() => void handleSendMessage(c.cmd)}
                    className="rounded-lg border border-ink-line bg-ink-soft px-2.5 py-1 text-[0.6875rem] font-medium text-slate-300 hover:border-sky-500/50 hover:text-sky-200 disabled:opacity-40 cursor-pointer"
                  >
                    {c.label}
                  </button>
                ))}
                <button
                  type="button"
                  disabled={sending}
                  onClick={() => setResumeOpen(true)}
                  className="rounded-lg border border-ink-line bg-ink-soft px-2.5 py-1 text-[0.6875rem] font-medium text-slate-300 hover:border-sky-500/50 hover:text-sky-200 disabled:opacity-40 cursor-pointer"
                >
                  Resume From…
                </button>
              </div>

              <div className="flex gap-2">
                <textarea
                  rows={2}
                  className="input flex-1 resize-y text-sm"
                  placeholder="Answer the tutor's question concisely (Cmd/Ctrl + Enter to send)…"
                  value={input}
                  disabled={sending}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.code === 'Enter' && input.trim()) {
                      e.preventDefault()
                      void handleSendMessage()
                    }
                  }}
                />
                <button
                  type="button"
                  disabled={sending || !input.trim()}
                  onClick={() => void handleSendMessage()}
                  className="btn btn-primary self-end px-4 py-2 text-xs font-semibold"
                >
                  Send
                </button>
              </div>
            </div>
            <AllSidesResizeHandles
              label="tutor dialogue"
              sideClassName="hidden lg:flex"
              cornerClassName="hidden lg:flex"
              widthReadout={`${Math.round(100 - tutorLayout.leftWidthPercent)}%`}
              heightReadout={`${tutorLayout.editorHeight}px`}
              onResizeWidth={(deltaW) => {
                const width = tutorSplitRef.current?.getBoundingClientRect().width || 1100
                tutorLayout.handleHorizontalResize(-deltaW, width)
              }}
              onResizeHeight={(deltaH) => tutorLayout.handleEditorHeightResize(deltaH)}
              onResetWidth={tutorLayout.resetHorizontal}
              onResetHeight={tutorLayout.resetEditorHeight}
            />
          </section>
        </div>
      )}

      {/* Resume Saved State Dialog */}
      <NativeDialog
        open={resumeOpen}
        onClose={() => setResumeOpen(false)}
        ariaLabel="Resume saved Socratic tutor state"
        className="w-full max-w-lg rounded-2xl border border-ink-line bg-ink-soft p-5 text-slate-100 shadow-2xl"
      >
        <div className="space-y-3">
          <h3 className="text-sm font-bold">Resume From Saved Tutor State</h3>
          <p className="text-xs text-slate-400">
            Paste a block generated by &ldquo;Save State&rdquo; to restore subskill levels, target, and focus.
          </p>
          <textarea
            data-autofocus
            rows={7}
            className="input w-full font-mono text-xs"
            placeholder="Paste saved tutor state block here..."
            value={resumeText}
            onChange={(e) => setResumeText(e.target.value)}
          />
          <div className="flex justify-end gap-2">
            <button type="button" className="btn text-xs" onClick={() => setResumeOpen(false)}>
              Cancel
            </button>
            <button
              type="button"
              disabled={!resumeText.trim()}
              className="btn btn-primary text-xs"
              onClick={() => void handleResumeSubmit()}
            >
              Restore &amp; Continue
            </button>
          </div>
        </div>
      </NativeDialog>
    </div>
  )
}
