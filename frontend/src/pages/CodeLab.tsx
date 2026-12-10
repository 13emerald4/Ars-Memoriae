import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api/client'
import type {
  CodeLeech,
  CodeProblemOut,
  CodeProblemSummary,
  CodeProgressionStats,
  CodeSubmissionOut,
  Deck,
  RunCodeResponse,
  SubmitCodeResponse,
} from '../api/types'
import { CodeEditor } from '../components/CodeEditor'
import { CodeSocraticTutor } from '../components/CodeSocraticTutor'
import { CodeTestConsole } from '../components/CodeTestConsole'
import { AllSidesResizeHandles } from '../components/PanelEdgeHandles'
import { ResizableSplitter } from '../components/ResizableSplitter'
import { RichText } from '../components/RichText'
import { NativeDialog } from '../components/NativeDialog'
import { Empty, ErrorNote, Section, Spinner } from '../components/ui'
import { useTheme } from '../components/ThemeContext'
import { useWorkspace } from '../components/WorkspaceContext'
import { useAuth } from '../hooks/useAuth'
import { hiddenPanels, useHiddenPanels } from '../hooks/useHiddenPanels'
import { useSplitPaneLayout } from '../hooks/useSplitPaneLayout'

const BLIND75_CATEGORIES = [
  { name: 'Arrays & Hashing', desc: 'Hash maps, frequency counters, and prefix products' },
  { name: 'Two Pointers', desc: 'Converging or sliding pointer pairs on arrays/strings' },
  { name: 'Sliding Window', desc: 'Dynamic or fixed-size sub-segment optimization' },
  { name: 'Stack', desc: 'LIFO structure, monotonic stacks, bracket matching' },
  { name: 'Binary Search', desc: 'Logarithmic search on sorted or rotated spaces' },
  { name: 'Linked List', desc: 'Pointer manipulation, cycle detection, reordering' },
  { name: 'Trees', desc: 'DFS, BFS, BST invariants, LCA, and traversals' },
  { name: 'Tries', desc: 'Prefix trees for efficient prefix search and wildcards' },
  { name: 'Heap / Priority Queue', desc: 'Dynamic order statistics and stream median' },
  { name: 'Backtracking', desc: 'Combinatorial decision trees and matrix searches' },
  { name: 'Graphs', desc: 'Connected components, topological sort, cycle detection' },
  { name: 'Advanced Graphs', desc: 'Lexicographical order & alien alphabet precedence' },
  { name: '1-D Dynamic Programming', desc: 'Subproblem memoization, state transitions' },
  { name: '2-D Dynamic Programming', desc: 'Grid paths, subsequence alignments' },
  { name: 'Greedy', desc: 'Locally optimal choices (Kadane, Jump Game)' },
  { name: 'Intervals', desc: 'Merging, non-overlapping scheduling, room allocation' },
  { name: 'Math & Geometry', desc: 'Matrix transpositions, spiral traversals, set zeroes' },
  { name: 'Bit Manipulation', desc: 'Bitwise XOR cancellations, Hamming weights, shifts' },
]

export default function CodeLab() {
  const { user, refresh } = useAuth()
  const [viewMode, setViewMode] = useState<'workbench' | 'tree' | 'roadmap' | 'stats'>('workbench')
  const [layoutMode, setLayoutMode] = useState<'split' | 'code' | 'problem'>('split')
  const [problems, setProblems] = useState<CodeProblemSummary[]>([])
  const [codeStats, setCodeStats] = useState<CodeProgressionStats | null>(null)
  const [selectedSlug, setSelectedSlug] = useState<string | null>(null)
  const [problemDetail, setProblemDetail] = useState<CodeProblemOut | null>(null)
  const [activeTab, setActiveTab] = useState<
    'description' | 'editorial' | 'solutions' | 'submissions' | 'tutor'
  >('description')

  const [language, setLanguage] = useState<string>('python')
  const [code, setCode] = useState<string>('')
  const [submissions, setSubmissions] = useState<CodeSubmissionOut[]>([])
  const [decks, setDecks] = useState<Deck[]>([])

  const [loading, setLoading] = useState(true)
  const [running, setRunning] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [runResult, setRunResult] = useState<RunCodeResponse | SubmitCodeResponse | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [exportMsg, setExportMsg] = useState<string | null>(null)

  const { setCognitiveContext } = useTheme()
  const { config: wsConfig, toggleCodeLabModule } = useWorkspace()
  const { hidden: removedPanels } = useHiddenPanels()
  const splitLayout = useSplitPaneLayout('memorization.codeLabLayout', {
    leftWidthPercent: 48,
    editorHeight: 440,
    consoleHeight: 230,
  })
  const splitContainerRef = useRef<HTMLDivElement>(null)
  const leftPaneRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (
      runResult &&
      (runResult.passed_count < runResult.total_count ||
        runResult.status === 'Runtime Error' ||
        runResult.status === 'Test Failure')
    ) {
      setCognitiveContext('diagnostic')
    } else {
      setCognitiveContext('flow')
    }
    return () => setCognitiveContext(null)
  }, [runResult, setCognitiveContext])

  // Filters & Search
  const [categoryFilter, setCategoryFilter] = useState<string>('All')
  const [difficultyFilter, setDifficultyFilter] = useState<string>('All')
  const [statusFilter, setStatusFilter] = useState<'All' | 'Solved' | 'Todo'>('All')
  const [searchQuery, setSearchQuery] = useState<string>('')

  // Popover toggles in Left Pane
  const [showTopics, setShowTopics] = useState(false)
  const [showHints, setShowHints] = useState(false)

  // Tree View Expand / Collapse State
  const [expandedBranches, setExpandedBranches] = useState<Set<string>>(
    new Set(BLIND75_CATEGORIES.map((c) => c.name)),
  )

  // Speed-run Timer
  const [timerSec, setTimerSec] = useState(0)
  const [timerActive, setTimerActive] = useState(false)

  // AI Forge Modal State
  const [forgeOpen, setForgeOpen] = useState(false)
  const [forgeTopic, setForgeTopic] = useState('')
  const [forgeDifficulty, setForgeDifficulty] = useState('Medium')
  const [forging, setForging] = useState(false)

  const loadData = useCallback(async () => {
    try {
      setLoading(true)
      const [list, statsData, dList] = await Promise.all([
        api.listCodeProblems({ kind: 'problem' }),
        api.getCodeStats().catch(() => null),
        api.decks().catch(() => []),
      ])
      setProblems(list)
      setCodeStats(statsData)
      setDecks(dList)
      if (list.length > 0 && !selectedSlug) {
        setSelectedSlug(list[0].slug)
      }
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [selectedSlug])

  useEffect(() => {
    void loadData()
  }, [loadData])

  // Load problem details
  useEffect(() => {
    if (!selectedSlug) return
    let active = true
    api
      .getCodeProblem(selectedSlug)
      .then((detail) => {
        if (!active) return
        setProblemDetail(detail)
        const starter =
          detail.starter_codes?.[language] ||
          detail.starter_codes?.python ||
          detail.starter_codes?.typescript ||
          ''
        setCode(starter)
        setRunResult(null)
        setTimerSec(0)
        setTimerActive(true)
        setShowTopics(false)
        setShowHints(false)
      })
      .catch((err) => {
        if (active) setError(err)
      })

    api
      .listCodeSubmissions(undefined, 15)
      .then((subs) => {
        if (active) setSubmissions(subs)
      })
      .catch(() => {})

    return () => {
      active = false
    }
  }, [selectedSlug, language])

  // Timer tick
  useEffect(() => {
    let interval: any
    if (timerActive) {
      interval = setInterval(() => setTimerSec((s) => s + 1), 1000)
    }
    return () => clearInterval(interval)
  }, [timerActive])

  const formatTimer = (totalSec: number) => {
    const mins = Math.floor(totalSec / 60)
    const secs = totalSec % 60
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`
  }

  // Filtered problems list
  const filteredProblems = useMemo(() => {
    return problems.filter((p) => {
      if (categoryFilter !== 'All' && p.category !== categoryFilter) return false
      if (difficultyFilter !== 'All' && p.difficulty !== difficultyFilter) return false
      if (statusFilter === 'Solved' && p.last_status !== 'Accepted') return false
      if (statusFilter === 'Todo' && p.last_status === 'Accepted') return false
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase()
        if (!p.title.toLowerCase().includes(q) && !p.slug.toLowerCase().includes(q)) return false
      }
      return true
    })
  }, [problems, categoryFilter, difficultyFilter, statusFilter, searchQuery])

  // Grouped problems by category for Tree structure & sorted optgroup dropdown
  const groupedCategories = useMemo(() => {
    const map = new Map<string, CodeProblemSummary[]>()
    for (const cat of BLIND75_CATEGORIES) {
      map.set(cat.name, [])
    }
    for (const p of problems) {
      const list = map.get(p.category)
      if (list) {
        list.push(p)
      } else {
        map.set(p.category, [p])
      }
    }
    return BLIND75_CATEGORIES.map((cat) => {
      const catProbs = map.get(cat.name) || []
      const solved = catProbs.filter((p) => p.last_status === 'Accepted').length
      return {
        category: cat.name,
        desc: cat.desc,
        problems: catProbs,
        total: catProbs.length,
        solved,
        pct: catProbs.length > 0 ? Math.round((solved / catProbs.length) * 100) : 0,
      }
    }).filter((group) => group.total > 0)
  }, [problems])

  // Sequential Next / Prev navigation
  const currentIndex = problems.findIndex((p) => p.slug === selectedSlug)
  const prevProblem = currentIndex > 0 ? problems[currentIndex - 1] : null
  const nextProblem =
    currentIndex >= 0 && currentIndex < problems.length - 1 ? problems[currentIndex + 1] : null

  const handleShuffle = () => {
    if (problems.length === 0) return
    const randIdx = Math.floor(Math.random() * problems.length)
    setSelectedSlug(problems[randIdx].slug)
  }

  const toggleBranch = (categoryName: string) => {
    setExpandedBranches((prev) => {
      const next = new Set(prev)
      if (next.has(categoryName)) {
        next.delete(categoryName)
      } else {
        next.add(categoryName)
      }
      return next
    })
  }

  const expandAllBranches = () => {
    setExpandedBranches(new Set(BLIND75_CATEGORIES.map((c) => c.name)))
  }

  const collapseAllBranches = () => {
    setExpandedBranches(new Set())
  }

  const handleRun = async () => {
    if (!problemDetail) return
    setRunning(true)
    setError(null)
    try {
      const res = await api.runCode(problemDetail.slug, {
        code,
        language,
      })
      setRunResult(res)
    } catch (err) {
      setError(err)
    } finally {
      setRunning(false)
    }
  }

  const handleSubmit = async () => {
    if (!problemDetail) return
    setSubmitting(true)
    setError(null)
    try {
      const res = await api.submitCode(problemDetail.slug, {
        code,
        language,
      })
      setRunResult(res)
      const [subs, refreshedStats, refreshedList] = await Promise.all([
        api.listCodeSubmissions(undefined, 15),
        api.getCodeStats().catch(() => null),
        api.listCodeProblems({ kind: 'problem' }),
      ])
      setSubmissions(subs)
      setCodeStats(refreshedStats)
      setProblems(refreshedList)
    } catch (err) {
      setError(err)
    } finally {
      setSubmitting(false)
    }
  }

  const handleForge = async () => {
    if (!forgeTopic.trim()) return
    setForging(true)
    setError(null)
    try {
      const newProb = await api.forgeProblem({
        topic: forgeTopic.trim(),
        difficulty: forgeDifficulty,
        target_language: language,
      })
      setForgeOpen(false)
      setForgeTopic('')
      await loadData()
      setSelectedSlug(newProb.slug)
      setViewMode('workbench')
    } catch (err) {
      setError(err)
    } finally {
      setForging(false)
    }
  }

  const handleExportCard = async (deckId: string) => {
    if (!problemDetail) return
    try {
      const resp = await api.exportProblemToCard(problemDetail.slug, deckId)
      setExportMsg(resp.message)
      setTimeout(() => setExportMsg(null), 4000)
    } catch (err) {
      setError(err)
    }
  }

  if (loading && problems.length === 0) return <Spinner />

  const totalProblemsCount = codeStats?.totals.cards ?? problems.length
  const solvedCount =
    codeStats?.totals.solved ?? problems.filter((p) => p.last_status === 'Accepted').length
  const solvedPct =
    totalProblemsCount > 0 ? Math.round((solvedCount / totalProblemsCount) * 100) : 0

  const isCurrentSolved =
    problemDetail &&
    (submissions.some((s) => s.problem_id === problemDetail.id && s.status === 'Accepted') ||
      problems.find((p) => p.slug === problemDetail.slug)?.last_status === 'Accepted')

  return (
    <div className="flex flex-col space-y-3">
      <ErrorNote error={error} />

      {/* ── 1. LEETCODE GLOBAL TOP NAVIGATION BAR ── */}
      <header className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#282828] bg-[#1a1a1a] px-3.5 py-2 shadow-md">
        {/* Left: Problem Navigator (Blind 75 selector + < > arrows + Shuffle) */}
        <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
          <button
            onClick={() => setViewMode('workbench')}
            className="flex items-center gap-1.5 text-xs font-bold text-[#eff1f6] hover:text-[#2cbb5d] transition pr-1"
            title="LeetCode Problem Studio"
          >
            <span className="text-[#ffa116] text-xs font-bold uppercase tracking-wider">Studio</span>
          </button>

          {/* Categorized Dropdown Selector */}
          <div className="relative">
            <select aria-label="Problem"
              value={selectedSlug || ''}
              onChange={(e) => {
                setSelectedSlug(e.target.value)
                setViewMode('workbench')
              }}
              className="rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1.5 text-xs font-bold text-[#eff1f6] focus:border-[#2cbb5d] focus:outline-none max-w-[min(210px,62vw)] lg:max-w-[230px] xl:max-w-[260px] cursor-pointer truncate"
            >
              {groupedCategories.map((group) => (
                <optgroup
                  key={group.category}
                  label={`${group.category} (${group.solved}/${group.total})`}
                  className="bg-[#1e1e1e] text-[#569cd6] font-bold"
                >
                  {group.problems.map((p) => (
                    <option
                      key={p.slug}
                      value={p.slug}
                      className="bg-[#1a1a1a] text-[#eff1f6] font-normal"
                    >
                      [{p.difficulty}] {p.title}{p.last_status === 'Accepted' ? ' (Solved)' : ''}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </div>

          {/* Prev / Next navigation */}
          <button
            disabled={!prevProblem}
            onClick={() => prevProblem && setSelectedSlug(prevProblem.slug)}
            className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#333333] bg-[#262626] text-xs font-bold text-[#eff1f6] hover:bg-[#333333] disabled:opacity-30 transition"
            title={prevProblem ? `Previous: ${prevProblem.title}` : 'No previous problem'}
          >
            &lt;
          </button>
          <button
            disabled={!nextProblem}
            onClick={() => nextProblem && setSelectedSlug(nextProblem.slug)}
            className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#333333] bg-[#262626] text-xs font-bold text-[#eff1f6] hover:bg-[#333333] disabled:opacity-30 transition"
            title={nextProblem ? `Next: ${nextProblem.title}` : 'No next problem'}
          >
            &gt;
          </button>

          {/* Shuffle button */}
          <button
            onClick={handleShuffle}
            className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#333333] bg-[#262626] text-xs text-[#a3a3a3] hover:text-[#eff1f6] hover:bg-[#333333] transition"
            title="Random problem"
          >
            <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="16 3 21 3 21 8" />
              <line x1="4" y1="20" x2="21" y2="3" />
              <polyline points="21 16 21 21 16 21" />
              <line x1="15" y1="15" x2="21" y2="21" />
              <line x1="4" y1="4" x2="9" y2="9" />
            </svg>
          </button>
        </div>

        {/* Center: Run & Submit Buttons (LeetCode style) */}
        <div className="flex items-center gap-2">
          <button
            onClick={handleRun}
            disabled={running || submitting}
            className="flex items-center gap-1.5 rounded-lg border border-[#3a3a3a] bg-[#262626] hover:bg-[#333333] px-3.5 py-1 text-xs font-semibold text-[#eff1f6] transition disabled:opacity-40"
            title="Run (Ctrl+Enter)"
          >
            <span className="text-xs text-[#a3a3a3]">▶</span>
            <span>{running ? 'Running…' : 'Run'}</span>
          </button>

          <button
            onClick={handleSubmit}
            disabled={running || submitting}
            className="flex items-center gap-1.5 rounded-lg bg-[#2cbb5d] hover:bg-[#2cbb5d]/90 px-4 py-1 text-xs font-bold text-[#06210f] shadow transition disabled:opacity-40"
            title="Submit (Ctrl+Shift+Enter)"
          >
            <span>{submitting ? 'Submitting…' : 'Submit'}</span>
          </button>

          {/* Reflex Timer (modular) */}
          {wsConfig.codeLabModules.studioTimer && (
            <div className="hidden md:flex items-center gap-1.5 rounded-lg border border-[#2d2d2d] bg-[#1e1e1e] px-2.5 py-1 text-xs font-mono text-[#a3a3a3]">
              <svg className="w-3 h-3 text-[#a3a3a3]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <circle cx="12" cy="12" r="10" />
                <polyline points="12 6 12 12 16 14" />
              </svg>
              <span className="font-bold text-[#eff1f6] tabular-nums">{formatTimer(timerSec)}</span>
              <button
                type="button"
                onClick={() => setTimerActive((a) => !a)}
                className="text-[0.625rem] font-bold text-[#a3a3a3] hover:text-[#eff1f6] ml-0.5 cursor-pointer"
              >
                {timerActive ? 'Pause' : 'Start'}
              </button>
            </div>
          )}
        </div>

        {/* Right: View switcher & AI Tools */}
        <div className="flex items-center gap-1.5 text-xs">
          <div className="flex items-center rounded-lg border border-[#2d2d2d] bg-[#1e1e1e] p-0.5">
            <button
              onClick={() => {
                setViewMode('workbench')
                setLayoutMode('split')
              }}
              title="Split view"
              className={`rounded px-2.5 py-1 text-xs font-semibold transition flex items-center gap-1 ${
                viewMode === 'workbench' && layoutMode === 'split'
                  ? 'bg-[#2cbb5d] text-[#06210f] shadow'
                  : 'text-[#a3a3a3] hover:text-[#eff1f6]'
              }`}
            >
              <span>◫</span>
              <span>Split</span>
            </button>
            <button
              onClick={() => {
                setViewMode('workbench')
                setLayoutMode('code')
              }}
              title="Full editor"
              className={`rounded px-2 py-1 text-xs font-semibold transition hidden sm:inline ${
                viewMode === 'workbench' && layoutMode === 'code'
                  ? 'bg-[#2cbb5d] text-[#06210f] shadow'
                  : 'text-[#a3a3a3] hover:text-[#eff1f6]'
              }`}
            >
              Code Only
            </button>
            <button
              onClick={() => setViewMode('tree')}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                viewMode === 'tree'
                  ? 'bg-[#2cbb5d] text-[#06210f] shadow'
                  : 'text-[#a3a3a3] hover:text-[#eff1f6]'
              }`}
            >
              Tree
            </button>
            <button
              onClick={() => setViewMode('roadmap')}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                viewMode === 'roadmap'
                  ? 'bg-[#2cbb5d] text-[#06210f] shadow'
                  : 'text-[#a3a3a3] hover:text-[#eff1f6]'
              }`}
            >
              Roadmap
            </button>
            <button
              onClick={() => setViewMode('stats')}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                viewMode === 'stats'
                  ? 'bg-[#2cbb5d] text-[#06210f] shadow'
                  : 'text-[#a3a3a3] hover:text-[#eff1f6]'
              }`}
            >
              Metrics
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              if (removedPanels.console) {
                hiddenPanels.show('console')
                if (!wsConfig.codeLabModules.testConsole) {
                  toggleCodeLabModule('testConsole')
                }
              } else {
                toggleCodeLabModule('testConsole')
              }
            }}
            aria-pressed={wsConfig.codeLabModules.testConsole && !removedPanels.console}
            className={`hidden md:flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium whitespace-nowrap transition cursor-pointer ${
              wsConfig.codeLabModules.testConsole && !removedPanels.console
                ? 'border-[#3a3a3a] bg-[#262626] text-[#eff1f6]'
                : 'border-[#2d2d2d] bg-[#1e1e1e] text-[#a3a3a3] hover:text-[#eff1f6]'
            }`}
            title="Show or hide testcase console"
          >
            Console
          </button>

          <button
            onClick={() => setForgeOpen(true)}
            className="hidden sm:flex items-center gap-1 rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1 text-xs font-semibold text-[#ffa116] hover:bg-[#333333] whitespace-nowrap transition cursor-pointer"
            title="Forge custom challenge with AI"
          >
            Forge
          </button>
        </div>
      </header>

      {exportMsg && (
        <div className="rounded-lg bg-[#2cbb5d]/10 border border-[#2cbb5d]/30 px-3 py-1.5 text-xs font-semibold text-[#2cbb5d]">
          {exportMsg}
        </div>
      )}

      {/* ── 2. VIEW: LEETCODE SPLIT-PANE WORKBENCH (DEFAULT) ── */}
      {viewMode === 'workbench' && problemDetail && (
        <div
          ref={splitContainerRef}
          className={
            layoutMode === 'split'
              ? 'flex flex-col md:flex-row items-stretch gap-3 md:gap-0 min-h-[540px]'
              : 'flex flex-col min-h-[540px]'
          }
        >
          {/* ── LEFT PANE: DESCRIPTION, EDITORIAL, SOLUTIONS, SUBMISSIONS, SOCRATIC ── */}
          {(layoutMode === 'split' || layoutMode === 'problem') && (
            <div
              ref={leftPaneRef}
              style={
                layoutMode === 'split'
                  ? ({
                      ['--left-basis' as string]: `${splitLayout.leftWidthPercent}%`,
                      ...(splitLayout.leftHeight !== null
                        ? { height: `${splitLayout.leftHeight}px` }
                        : {}),
                    } as React.CSSProperties)
                  : splitLayout.leftHeight !== null
                    ? { height: `${splitLayout.leftHeight}px` }
                    : undefined
              }
              className={`relative min-w-0 ${
                layoutMode === 'split'
                  ? 'w-full md:basis-[var(--left-basis)] md:shrink-0 md:grow-0 md:min-w-[140px] self-start'
                  : 'w-full'
              }`}
            >
            <div
              className={`flex flex-col rounded-xl border border-[#282828] bg-[#1a1a1a] overflow-hidden shadow-2xl ${
                splitLayout.leftHeight !== null ? 'h-full' : ''
              }`}
            >
            {/* LeetCode Tab Bar */}
            <div className="flex items-center gap-1 overflow-x-auto no-scrollbar whitespace-nowrap border-b border-[#282828] bg-[#262626] px-3 py-1.5 text-xs shrink-0">
              {(
                [
                  ['description', 'Description'],
                  ['editorial', 'Editorial'],
                  ['solutions', 'Solutions'],
                  ['submissions', 'Submissions'],
                  ['tutor', 'Socratic AI'],
                ] as const
              ).map(([tabId, label]) => (
                <button
                  key={tabId}
                  onClick={() => setActiveTab(tabId)}
                  className={`rounded-lg px-2.5 py-1 font-medium transition ${
                    activeTab === tabId
                      ? 'bg-[#1a1a1a] text-[#eff1f6] font-semibold shadow'
                      : 'text-[#a3a3a3] hover:text-[#eff1f6]'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {/* Left Pane Scrollable Body */}
            <div
              className={`flex-1 min-h-0 p-5 overflow-y-auto text-xs text-[#d4d4d4] leading-relaxed space-y-4 ${
                splitLayout.leftHeight !== null ? '' : 'max-h-[720px]'
              }`}
            >
              {/* TAB 1: DESCRIPTION */}
              {activeTab === 'description' && (
                <div className="space-y-4">
                  {/* Problem Title & Solved Checkmark */}
                  <div className="flex items-baseline justify-between gap-2 border-b border-[#282828] pb-3">
                    <h1 className="text-lg font-bold text-[#eff1f6] tracking-tight">
                      {problemDetail.title}
                    </h1>

                    {isCurrentSolved && (
                      <span className="flex items-center gap-1 text-xs font-semibold text-[#2cbb5d]">
                        <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                        <span>Solved</span>
                      </span>
                    )}
                  </div>

                  {/* Metadata & Disclosures: Difficulty, Topics, Hints */}
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span
                      className={`text-xs font-semibold ${
                        problemDetail.difficulty === 'Easy'
                          ? 'text-[#00b8a3]'
                          : problemDetail.difficulty === 'Medium'
                          ? 'text-[#ffc01e]'
                          : 'text-[#ff375f]'
                      }`}
                    >
                      {problemDetail.difficulty}
                    </span>

                    <span aria-hidden="true" className="text-[#4a4a4a]">·</span>

                    <button
                      onClick={() => setShowTopics((s) => !s)}
                      className="rounded-md bg-[#262626] hover:bg-[#333333] border border-[#3a3a3a] px-2.5 py-0.5 text-xs text-[#a3a3a3] hover:text-[#eff1f6] transition flex items-center gap-1 cursor-pointer"
                    >
                      <span>Topics</span>
                      <span className="text-[0.5625rem]">{showTopics ? '▲' : '▼'}</span>
                    </button>

                    {problemDetail.hints.length > 0 && (
                      <button
                        onClick={() => setShowHints((h) => !h)}
                        className="rounded-md bg-[#262626] hover:bg-[#333333] border border-[#3a3a3a] px-2.5 py-0.5 text-xs text-[#a3a3a3] hover:text-[#eff1f6] transition flex items-center gap-1 cursor-pointer"
                      >
                        <span>Hint</span>
                        <span className="text-[0.5625rem]">{showHints ? '▲' : '▼'}</span>
                      </button>
                    )}

                    {decks.length > 0 && (
                      <select aria-label="Add this problem to a deck"
                        onChange={(e) => {
                          if (e.target.value) handleExportCard(e.target.value)
                        }}
                        defaultValue=""
                        className="rounded-md bg-[#262626] border border-[#3a3a3a] px-2.5 py-0.5 text-xs text-[#a3a3a3] focus:outline-none cursor-pointer"
                      >
                        <option value="" disabled>
                          + Add to Deck…
                        </option>
                        {decks.map((d) => (
                          <option key={d.id} value={d.id} className="bg-[#1a1a1a] text-[#eff1f6]">
                            {d.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>

                  {/* Topics Popover Drawer */}
                  {showTopics && (
                    <div className="flex flex-wrap items-center gap-1.5 p-2.5 rounded-lg bg-[#222222] border border-[#333333]">
                      <span className="rounded bg-[#2cbb5d]/15 text-[#2cbb5d] font-semibold px-2 py-0.5 text-[0.6875rem]">
                        {problemDetail.category}
                      </span>
                      {problemDetail.tags.map((t) => (
                        <span
                          key={t}
                          className="rounded bg-[#282828] text-[#eff1f6] px-2 py-0.5 text-[0.6875rem]"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Hints Popover Drawer */}
                  {showHints && problemDetail.hints.length > 0 && (
                    <div className="space-y-2 p-3 rounded-lg bg-[#222222] border border-[#333333]">
                      {problemDetail.hints.map((hint, idx) => (
                        <div key={idx} className="text-xs text-[#d4d4d4]">
                          <strong className="text-[#ffa116]">Hint {idx + 1}:</strong> {hint}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Problem Description Content */}
                  {/* Problem text is markdown (`code`, **bold**, fenced blocks).
                      As plain text it showed the backticks and asterisks. */}
                  <RichText
                    text={problemDetail.description}
                    className="text-xs leading-relaxed text-[#eff1f6]"
                    codeLanguage={language}
                    compactCode
                  />

                  {/* Examples (Formatted in LeetCode Box) */}
                  <div className="space-y-3 pt-2">
                    {problemDetail.examples.map((ex, idx) => (
                      <div key={idx} className="space-y-1">
                        <p className="font-bold text-[#eff1f6] text-xs">Example {idx + 1}:</p>
                        <div className="space-y-1.5 rounded-lg border border-[#333333] bg-[#222222]/70 p-3 font-mono text-xs">
                          <div>
                            <span className="font-bold text-[#a3a3a3]">Input: </span>
                            <span className="text-[#eff1f6]">{ex.input}</span>
                          </div>
                          <div>
                            <span className="font-bold text-[#a3a3a3]">Output: </span>
                            <span className="text-[#eff1f6]">{ex.output}</span>
                          </div>
                          {ex.explanation && (
                            <div className="pt-1 text-[#a3a3a3] text-[0.6875rem] font-sans">
                              <span className="font-bold text-[#a3a3a3]">Explanation: </span>
                              {ex.explanation}
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Constraints */}
                  {problemDetail.constraints.length > 0 && (
                    <div className="space-y-2 pt-2">
                      <p className="font-bold text-[#eff1f6] text-xs">Constraints:</p>
                      <ul className="list-disc list-inside space-y-1 font-mono text-[0.6875rem] text-[#eff1f6] bg-[#222222]/40 rounded-lg p-3 border border-[#333333]/60">
                        {problemDetail.constraints.map((c, i) => (
                          <li key={i}>{c}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {/* TAB 2: EDITORIAL */}
              {activeTab === 'editorial' && (
                <div className="space-y-3">
                  <h3 className="text-sm font-bold text-[#00b8a3]">
                    Algorithmic Intuition &amp; Complexity Proof
                  </h3>
                  {problemDetail.editorial ? (
                    <RichText
                      text={problemDetail.editorial}
                      className="text-xs leading-relaxed text-[#eff1f6]"
                      codeLanguage={language}
                      compactCode
                    />
                  ) : (
                    <p className="text-[#a3a3a3] italic">No editorial written yet.</p>
                  )}
                </div>
              )}

              {/* TAB 3: SOLUTIONS */}
              {activeTab === 'solutions' && (
                <div className="space-y-4">
                  <h3 className="text-sm font-bold text-[#2cbb5d]">
                    Canonical Solutions
                  </h3>
                  {Object.entries(problemDetail.solutions).map(([lang, solCode]) => (
                    <div key={lang} className="space-y-1">
                      <p className="font-bold text-xs uppercase text-[#a3a3a3]">{lang}</p>
                      <pre className="rounded-lg border border-[#333333] bg-[#222222] p-3 text-xs text-[#eff1f6] font-mono overflow-x-auto whitespace-pre">
                        {solCode}
                      </pre>
                    </div>
                  ))}
                </div>
              )}

              {/* TAB 4: SUBMISSIONS */}
              {activeTab === 'submissions' && (
                <div className="space-y-3">
                  <h3 className="text-sm font-bold text-[#eff1f6]">Submissions History</h3>
                  {submissions.length === 0 ? (
                    <p className="text-[#a3a3a3] italic">No submissions recorded yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {submissions.map((sub) => (
                        <div
                          key={sub.id}
                          className="flex items-center justify-between rounded-lg border border-[#333333] bg-[#222222] p-2.5 text-xs font-mono"
                        >
                          <div className="flex items-center gap-2">
                            <span
                              className={`font-bold ${
                                sub.status === 'Accepted' ? 'text-[#2cbb5d]' : 'text-[#ff375f]'
                              }`}
                            >
                              {sub.status}
                            </span>
                            <span className="text-[#a3a3a3]">
                              ({sub.passed_tests}/{sub.total_tests})
                            </span>
                          </div>
                          <div className="text-[#a3a3a3] text-[0.6875rem]">
                            {sub.runtime_ms ? `${sub.runtime_ms} ms` : ''} •{' '}
                            {new Date(sub.created_at).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* TAB 5: SOCRATIC AI */}
              {activeTab === 'tutor' && (
                <CodeSocraticTutor
                  problemTitle={problemDetail.title}
                  problemSlug={problemDetail.slug}
                  code={code}
                  language={language}
                  activeModel={user?.grading_model}
                />
              )}
            </div>
            </div>
            <AllSidesResizeHandles
              label="problem description"
              sideClassName="hidden md:flex"
              cornerClassName="hidden md:flex"
              disabledEdges={
                layoutMode !== 'split'
                  ? ['left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']
                  : []
              }
              widthReadout={`${Math.round(splitLayout.leftWidthPercent)}%`}
              heightReadout={splitLayout.leftHeight !== null ? `${splitLayout.leftHeight}px` : 'Auto'}
              onResizeWidth={
                layoutMode === 'split'
                  ? (deltaW) => {
                      const width = splitContainerRef.current?.getBoundingClientRect().width || 1100
                      splitLayout.handleHorizontalResize(deltaW, width)
                    }
                  : undefined
              }
              onResizeHeight={(deltaH) => {
                const curH = leftPaneRef.current?.getBoundingClientRect().height || 560
                splitLayout.handleLeftHeightResize(deltaH, curH)
              }}
              onResetWidth={splitLayout.resetHorizontal}
              onResetHeight={splitLayout.resetLeftHeight}
            />
          </div>
          )}

          {layoutMode === 'split' && (
            <div className="hidden md:flex items-stretch mx-1">
              <ResizableSplitter
                direction="horizontal"
                ariaLabel="Resize problem and editor panels"
                valueNow={Math.round(splitLayout.leftWidthPercent)}
                valueMin={8}
                valueMax={92}
                liveReadout={`${Math.round(splitLayout.leftWidthPercent)}%`}
                onResize={(delta) => {
                  const width = splitContainerRef.current?.getBoundingClientRect().width || 1100
                  splitLayout.handleHorizontalResize(delta, width)
                }}
                onDoubleClick={splitLayout.resetHorizontal}
                collapseTooltip="Drag to resize panels (Double-click to reset)"
              />
            </div>
          )}

          {/* ── RIGHT PANE: CODE EDITOR & TEST CONSOLE (LEETCODE STACK) ── */}
          {(layoutMode === 'split' || layoutMode === 'code') && (
            <div className="flex flex-col min-w-0 md:min-w-[140px] flex-1">
              {/* Editor Container */}
              <div className="relative w-full">
                <CodeEditor
                  code={code}
                  onChange={(val) => setCode(val)}
                  language={language}
                  onLanguageChange={(lang) => setLanguage(lang)}
                  onRun={handleRun}
                  onSubmit={handleSubmit}
                  hideRunButtons
                  hideFooter={!wsConfig.codeLabModules.editorFooterHints}
                  running={running}
                  submitting={submitting}
                  height={`${splitLayout.editorHeight}px`}
                  activeModel={user?.grading_model}
                  onActiveModelChange={(m) => {
                    void api.updateMe({ grading_model: m }).then(() => refresh())
                  }}
                />
                <AllSidesResizeHandles
                  label="code editor"
                  sideClassName="hidden md:flex"
                  cornerClassName="hidden md:flex"
                  disabledEdges={
                    layoutMode !== 'split'
                      ? ['left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']
                      : []
                  }
                  widthReadout={`${Math.round(100 - splitLayout.leftWidthPercent)}%`}
                  heightReadout={`${splitLayout.editorHeight}px`}
                  onResizeWidth={
                    layoutMode === 'split'
                      ? (deltaW) => {
                          const width = splitContainerRef.current?.getBoundingClientRect().width || 1100
                          splitLayout.handleHorizontalResize(-deltaW, width)
                        }
                      : undefined
                  }
                  onResizeHeight={(deltaH) => splitLayout.handleEditorHeightResize(deltaH)}
                  onResetWidth={splitLayout.resetHorizontal}
                  onResetHeight={splitLayout.resetEditorHeight}
                />
              </div>

              {/* Test Console Container (modular) */}
              {wsConfig.codeLabModules.testConsole && !removedPanels.console && (
                <>
                  <div className="my-1">
                    <ResizableSplitter
                      direction="vertical"
                      ariaLabel="Resize editor and test console height"
                      valueNow={splitLayout.editorHeight}
                      valueMin={140}
                      valueMax={1600}
                      liveReadout={`Editor ${splitLayout.editorHeight}px`}
                      onResize={splitLayout.handleEditorHeightResize}
                      onDoubleClick={splitLayout.resetEditorHeight}
                      collapseTooltip="Drag to resize editor height (Double-click to reset)"
                    />
                  </div>
                  <div className="relative w-full">
                    <CodeTestConsole
                      testCases={problemDetail.test_cases || []}
                      runResult={runResult}
                      running={running}
                      onRun={handleRun}
                      onSubmit={handleSubmit}
                      submitting={submitting}
                      hideActions
                      heightPx={splitLayout.consoleHeight}
                      onToggleCollapse={() => toggleCodeLabModule('testConsole')}
                      onRemove={() => hiddenPanels.hide('console')}
                    />
                    <AllSidesResizeHandles
                      label="test console"
                      sideClassName="hidden md:flex"
                      cornerClassName="hidden md:flex"
                      disabledEdges={
                        layoutMode !== 'split'
                          ? ['left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']
                          : []
                      }
                      widthReadout={`${Math.round(100 - splitLayout.leftWidthPercent)}%`}
                      heightReadout={`Console ${splitLayout.consoleHeight}px`}
                      onResizeWidth={
                        layoutMode === 'split'
                          ? (deltaW) => {
                              const width = splitContainerRef.current?.getBoundingClientRect().width || 1100
                              splitLayout.handleHorizontalResize(-deltaW, width)
                            }
                          : undefined
                      }
                      onResizeHeight={(deltaH) => splitLayout.handleConsoleBottomResize(deltaH)}
                      onResetWidth={splitLayout.resetHorizontal}
                      onResetHeight={splitLayout.resetConsoleHeight}
                    />
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      )}

      {/* ── 3. VIEW: TREE DIAGRAM HIERARCHY ── */}
      {viewMode === 'tree' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#282828] bg-[#1a1a1a] p-3">
            <div className="flex items-center gap-2">
              <button
                onClick={expandAllBranches}
                className="btn btn-secondary px-3 py-1 text-xs font-semibold text-[#eff1f6]"
              >
                Expand All Trees
              </button>
              <button
                onClick={collapseAllBranches}
                className="btn btn-secondary px-3 py-1 text-xs font-semibold text-[#eff1f6]"
              >
                Collapse All
              </button>
            </div>

            <div className="flex items-center gap-2">
              <select aria-label="Filter by difficulty"
                value={difficultyFilter}
                onChange={(e) => setDifficultyFilter(e.target.value)}
                className="rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1 text-xs text-[#eff1f6] focus:outline-none"
              >
                <option value="All">All Difficulties</option>
                <option value="Easy">Easy</option>
                <option value="Medium">Medium</option>
                <option value="Hard">Hard</option>
              </select>

              <select aria-label="Filter by status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as any)}
                className="rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1 text-xs text-[#eff1f6] focus:outline-none"
              >
                <option value="All">All Statuses</option>
                <option value="Solved">Solved Only</option>
                <option value="Todo">Todo Only</option>
              </select>
            </div>
          </div>

          <div className="rounded-2xl border border-[#282828] bg-[#1a1a1a] p-6 shadow-2xl space-y-4">
            <div className="flex items-center justify-between border-b border-[#282828] pb-3">
              <div>
                <h2 className="text-base font-bold text-[#eff1f6]">
                  Blind 75 Curriculum Tree Hierarchy
                </h2>
                <p className="text-xs text-[#a3a3a3]">
                  18 canonical category branches sorting {problems.length} problem subtrees by conceptual prerequisites.
                </p>
              </div>
              <span className="text-xs font-mono font-bold text-[#2cbb5d]">
                {solvedCount} / {totalProblemsCount} Solved ({solvedPct}%)
              </span>
            </div>

            <div className="space-y-3 font-mono">
              {groupedCategories.map((branch, branchIdx) => {
                const isLastBranch = branchIdx === groupedCategories.length - 1
                const isExpanded = expandedBranches.has(branch.category)
                const branchProblems = branch.problems.filter((p) => {
                  if (difficultyFilter !== 'All' && p.difficulty !== difficultyFilter) return false
                  if (statusFilter === 'Solved' && p.last_status !== 'Accepted') return false
                  if (statusFilter === 'Todo' && p.last_status === 'Accepted') return false
                  return true
                })

                return (
                  <div key={branch.category} className="text-xs">
                    {/* Category Branch Node */}
                    <button
                      type="button"
                      aria-expanded={isExpanded}
                      onClick={() => toggleBranch(branch.category)}
                      className="flex w-full text-left cursor-pointer items-center justify-between rounded-xl border border-[#282828] bg-[#262626]/70 px-4 py-2 hover:border-[#3a3a3a] hover:bg-[#262626] transition select-none"
                    >
                      <div className="flex items-center gap-2.5 font-sans">
                        <span className="text-[#a3a3a3] font-mono text-sm">
                          {isLastBranch ? '└──' : '├──'}
                        </span>
                        <span className="font-bold text-[#eff1f6] text-sm">{branch.category}</span>
                        <span className="text-xs text-[#a3a3a3]">
                          ({branch.solved}/{branch.total} solved)
                        </span>
                      </div>

                      <div className="flex items-center gap-3 font-sans">
                        <div className="hidden sm:flex h-2 w-24 overflow-hidden rounded-full bg-[#1e1e1e]">
                          <div
                            className="h-full rounded-full bg-[#2cbb5d] transition-all duration-300"
                            style={{ width: `${branch.pct}%` }}
                          />
                        </div>
                        <span className="text-xs font-semibold text-[#569cd6]">
                          {isExpanded ? '▼ collapse' : '▶ expand'}
                        </span>
                      </div>
                    </button>

                    {/* Problem Subtree Nodes */}
                    {isExpanded && (
                      <div className="ml-5 border-l-2 border-[#333333] pl-4 pt-2 space-y-1 font-sans">
                        {branchProblems.length === 0 ? (
                          <div className="text-[0.6875rem] text-[#a3a3a3] italic py-1 pl-4">
                            No problems match the current filter in this branch.
                          </div>
                        ) : (
                          branchProblems.map((p, pIdx) => {
                            const isLastProblem = pIdx === branchProblems.length - 1
                            const isSelected = selectedSlug === p.slug
                            const isSolved = p.last_status === 'Accepted'

                            return (
                              <button
                                key={p.slug}
                                type="button"
                                onClick={() => {
                                  setSelectedSlug(p.slug)
                                  setViewMode('workbench')
                                }}
                                className={`flex w-full text-left cursor-pointer items-center justify-between rounded-lg px-3 py-1.5 text-xs transition select-none ${
                                  isSelected
                                    ? 'border border-[#2cbb5d]/60 bg-[#2cbb5d]/10 text-[#eff1f6]'
                                    : 'border border-[#282828] bg-[#1e1e1e]/60 text-[#d4d4d4] hover:bg-[#262626]'
                                }`}
                              >
                                <div className="flex items-center gap-2.5 truncate pr-2">
                                  <span className="font-mono text-[#a3a3a3] text-xs">
                                    {isLastProblem ? '└──' : '├──'}
                                  </span>
                                  <span className="text-[0.625rem] font-mono">
                                    {isSolved ? (
                                      <span className="text-[#2cbb5d] font-bold">[Solved]</span>
                                    ) : p.has_submission ? (
                                      <span className="text-[#ffc01e] font-bold">[Tried]</span>
                                    ) : (
                                      <span className="text-[#a3a3a3]">[Todo]</span>
                                    )}
                                  </span>
                                  <span className="truncate font-semibold">{p.title}</span>
                                </div>

                                <div className="flex items-center gap-2 shrink-0">
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[0.625rem] font-bold ${
                                      p.difficulty === 'Easy'
                                        ? 'text-[#00b8a3] bg-[#00b8a3]/10'
                                        : p.difficulty === 'Medium'
                                        ? 'text-[#ffc01e] bg-[#ffc01e]/10'
                                        : 'text-[#ff375f] bg-[#ff375f]/10'
                                    }`}
                                  >
                                    {p.difficulty}
                                  </span>
                                  <span className="btn btn-primary px-2 py-0.5 text-[0.6875rem] bg-[#2cbb5d] hover:bg-[#2cbb5d]/90 text-[#06210f] font-medium">
                                    Solve &rarr;
                                  </span>
                                </div>
                              </button>
                            )
                          })
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </div>
        </div>
      )}

      {/* ── 4. VIEW: ROADMAP EXPLORER ── */}
      {viewMode === 'roadmap' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#282828] bg-[#1a1a1a] p-3">
            <div className="flex flex-1 items-center gap-2 min-w-[240px]">
              <svg className="w-3.5 h-3.5 text-[#a3a3a3]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <input
                type="text"
                placeholder="Search Blind 75 problems..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full bg-transparent text-xs text-[#eff1f6] placeholder-[#8a8a8a] focus:outline-none"
              />
            </div>

            <div className="flex items-center gap-2">
              <select aria-label="Filter by category"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className="rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1 text-xs text-[#eff1f6] focus:outline-none"
              >
                <option value="All">All Categories ({BLIND75_CATEGORIES.length})</option>
                {BLIND75_CATEGORIES.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name}
                  </option>
                ))}
              </select>

              <select aria-label="Filter by difficulty"
                value={difficultyFilter}
                onChange={(e) => setDifficultyFilter(e.target.value)}
                className="rounded-lg border border-[#333333] bg-[#262626] px-2.5 py-1 text-xs text-[#eff1f6] focus:outline-none"
              >
                <option value="All">All Difficulties</option>
                <option value="Easy">Easy</option>
                <option value="Medium">Medium</option>
                <option value="Hard">Hard</option>
              </select>
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {BLIND75_CATEGORIES.filter(
              (cat) => categoryFilter === 'All' || cat.name === categoryFilter,
            ).map((cat) => {
              const catProbs = filteredProblems.filter((p) => p.category === cat.name)
              const totalCat = problems.filter((p) => p.category === cat.name).length
              const solvedCat = problems.filter(
                (p) => p.category === cat.name && p.last_status === 'Accepted',
              ).length
              const catPct = totalCat > 0 ? Math.round((solvedCat / totalCat) * 100) : 0

              return (
                <div
                  key={cat.name}
                  className="flex flex-col rounded-xl border border-[#282828] bg-[#1a1a1a] p-4 shadow hover:border-[#3a3a3a] transition"
                >
                  <div className="flex items-start justify-between gap-2 border-b border-[#282828] pb-2.5">
                    <div>
                      <h3 className="text-sm font-bold text-[#eff1f6]">{cat.name}</h3>
                      <p className="mt-0.5 text-[0.6875rem] text-[#a3a3a3]">{cat.desc}</p>
                    </div>
                    <span className="chip text-[0.6875rem] font-bold border-[#00b8a3]/30 bg-[#00b8a3]/10 text-[#00b8a3]">
                      {solvedCat}/{totalCat}
                    </span>
                  </div>

                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[#262626]">
                    <div
                      className="h-full rounded-full bg-[#2cbb5d] transition-all duration-300"
                      style={{ width: `${catPct}%` }}
                    />
                  </div>

                  <div className="mt-2.5 flex-1 space-y-1 overflow-y-auto max-h-[220px] pr-1">
                    {catProbs.map((p) => (
                      <button
                        key={p.slug}
                        type="button"
                        onClick={() => {
                          setSelectedSlug(p.slug)
                          setViewMode('workbench')
                        }}
                        className="flex w-full text-left cursor-pointer items-center justify-between rounded-lg p-1.5 text-xs border border-[#282828] bg-[#222222]/50 hover:bg-[#262626] transition"
                      >
                        <div className="flex items-center gap-1.5 truncate pr-2">
                          <span className="text-[0.625rem] font-mono">
                            {p.last_status === 'Accepted' ? (
                              <span className="text-[#2cbb5d] font-bold">[Solved]</span>
                            ) : (
                              <span className="text-[#a3a3a3]">[Todo]</span>
                            )}
                          </span>
                          <span className="truncate font-medium text-[#eff1f6]">{p.title}</span>
                        </div>
                        <span
                          className={`shrink-0 rounded px-1.5 py-0.5 text-[0.625rem] font-semibold ${
                            p.difficulty === 'Easy'
                              ? 'text-[#00b8a3] bg-[#00b8a3]/10'
                              : p.difficulty === 'Medium'
                              ? 'text-[#ffc01e] bg-[#ffc01e]/10'
                              : 'text-[#ff375f] bg-[#ff375f]/10'
                          }`}
                        >
                          {p.difficulty}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* ── 5. VIEW: LEARNING METRICS ── */}
      {viewMode === 'stats' && codeStats && (
        <div className="space-y-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <StatCard label="Total Problems" value={codeStats.totals.cards} />
            <StatCard label="In Active Review" value={codeStats.totals.in_review} />
            <StatCard label="Submissions Logged" value={codeStats.totals.reviews_logged} />
            <StatCard
              label="Avg Stability"
              value={codeStats.totals.avg_stability_days}
              suffix="d"
              hint="Days until memory retention falls to 90%"
            />
            <StatCard
              label="Avg Difficulty"
              value={Math.round(codeStats.totals.avg_difficulty * 100)}
              suffix="%"
              hint="Overall difficulty weight across practice problems"
            />
          </div>

          <VelocityCard velocity={codeStats.velocity} />

          <Section
            title="Coding Activity Heatmap"
            description="Submissions logged per day across all Blind 75 algorithmic challenges."
          >
            <HeatmapGrid data={codeStats.heatmap} />
          </Section>

          <div className="grid gap-6 lg:grid-cols-2">
            <Section
              title="Retention Curve"
              description="Repeat solve accuracy bucketed by time elapsed between attempts."
            >
              {Object.keys(codeStats.retention).length === 0 ? (
                <Empty title="Not enough repeat submission history yet." />
              ) : (
                <div className="space-y-2.5">
                  {Object.entries(codeStats.retention).map(([bucket, rate]) => (
                    <div key={bucket} className="flex items-center gap-3">
                      <span className="w-16 text-xs text-[#a3a3a3] font-mono">{bucket}</span>
                      <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-[#262626]">
                        <div
                          className="h-full rounded-full bg-[#2cbb5d] transition-all duration-300"
                          style={{ width: `${rate * 100}%` }}
                        />
                      </div>
                      <span className="w-12 text-right text-xs tabular-nums text-[#eff1f6] font-bold">
                        {Math.round(rate * 100)}%
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </Section>

            <Section
              title="30-Day Spaced Review Forecast"
              description="Coding cards coming due for retention review over the next month."
            >
              <ForecastBars data={codeStats.forecast} color="bg-[#00b8a3]/70" />
            </Section>
          </div>

          <CodingLeeches
            leeches={codeStats.leeches}
            onSelect={(slug) => {
              setSelectedSlug(slug)
              setViewMode('workbench')
            }}
          />
        </div>
      )}

      {/* AI Problem Forge Modal */}
      {forgeOpen && (
        <NativeDialog
          open={forgeOpen}
          onClose={() => {
            if (!forging) setForgeOpen(false)
          }}
          closeOnEscape={!forging}
          closeOnBackdrop={!forging}
          ariaLabel="Forge Custom Problem with AI"
          className="w-full max-w-md"
        >
          <div className="w-full rounded-2xl border border-[#333333] bg-[#1a1a1a] p-6 shadow-2xl space-y-4">
            <h3 className="text-base font-bold text-[#eff1f6]">Forge Custom Problem with AI</h3>
            <p className="text-xs text-[#a3a3a3]">
              Generate a brand new challenge or targeted drill using Qwen 2.5 Coder.
            </p>

            <div className="space-y-3 text-xs">
              <div>
                <label className="font-semibold text-[#eff1f6] block mb-1">Topic or Concept:</label>
                <input
                  type="text"
                  placeholder="e.g. Invert a 3D matrix, Trie with wildcard, Monotonic queue"
                  value={forgeTopic}
                  onChange={(e) => setForgeTopic(e.target.value)}
                  className="w-full rounded-xl border border-[#333333] bg-[#262626] px-3 py-2 text-[#eff1f6] focus:outline-none focus:border-[#2cbb5d]"
                />
              </div>

              <div>
                <label className="font-semibold text-[#eff1f6] block mb-1">Target Difficulty:</label>
                <select aria-label="Difficulty of the generated problem"
                  value={forgeDifficulty}
                  onChange={(e) => setForgeDifficulty(e.target.value)}
                  className="w-full rounded-xl border border-[#333333] bg-[#262626] px-3 py-2 text-[#eff1f6] focus:outline-none"
                >
                  <option value="Easy">Easy</option>
                  <option value="Medium">Medium</option>
                  <option value="Hard">Hard</option>
                </select>
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setForgeOpen(false)}
                disabled={forging}
                className="btn btn-secondary px-3 py-1.5 text-xs text-[#eff1f6]"
              >
                Cancel
              </button>
              <button
                onClick={handleForge}
                disabled={forging || !forgeTopic.trim()}
                className="btn btn-primary px-3.5 py-1.5 text-xs bg-[#2cbb5d] hover:bg-[#2cbb5d]/90 text-[#06210f] font-bold"
              >
                {forging ? 'Forging Problem…' : 'Generate Challenge'}
              </button>
            </div>
          </div>
        </NativeDialog>
      )}
    </div>
  )
}

/* ────────────────────────────────────────────────────────────────────────────
 * Helper Components Matching LeetCode Dark Theme
 * ──────────────────────────────────────────────────────────────────────────── */

function StatCard({
  label,
  value,
  suffix,
  hint,
}: {
  label: string
  value: number
  suffix?: string
  hint?: string
}) {
  return (
    <div className="card bg-[#1a1a1a] border border-[#282828]" title={hint}>
      <p className="text-xs uppercase tracking-wide text-[#a3a3a3]">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-[#eff1f6]">
        {Math.round(value).toLocaleString()}
        {suffix && <span className="ml-0.5 text-base text-[#a3a3a3]">{suffix}</span>}
      </p>
    </div>
  )
}

function VelocityCard({ velocity }: { velocity: Record<string, number> }) {
  const rate = velocity.rate ?? 0
  const total = velocity.mastered_total ?? 0
  const hours = velocity.active_hours ?? 0

  return (
    <Section
      title="Mastery Velocity"
      description="Problems solved and consolidated per active practice hour (§ Velocity dashboard)."
    >
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-[#282828] bg-[#1e1e1e] p-3">
          <p className="text-xs text-[#a3a3a3]">Velocity Rate</p>
          <p className="text-xl font-bold text-[#2cbb5d] tabular-nums">{rate} / hr</p>
        </div>
        <div className="rounded-xl border border-[#282828] bg-[#1e1e1e] p-3">
          <p className="text-xs text-[#a3a3a3]">Mastered Total</p>
          <p className="text-xl font-bold text-[#eff1f6] tabular-nums">{total} problems</p>
        </div>
        <div className="rounded-xl border border-[#282828] bg-[#1e1e1e] p-3">
          <p className="text-xs text-[#a3a3a3]">Active Practice Time</p>
          <p className="text-xl font-bold text-[#569cd6] tabular-nums">{hours} hours</p>
        </div>
      </div>
    </Section>
  )
}

function HeatmapGrid({ data }: { data: Record<string, number> }) {
  const today = new Date()
  const days: { date: string; count: number }[] = []
  for (let i = 363; i >= 0; i--) {
    const d = new Date(today)
    d.setDate(d.getDate() - i)
    const key = d.toISOString().slice(0, 10)
    days.push({ date: key, count: data[key] ?? 0 })
  }
  const max = Math.max(1, ...days.map((d) => d.count))
  const level = (n: number) => {
    if (n === 0) return 'bg-[#282828]'
    const r = n / max
    if (r > 0.66) return 'bg-[#2cbb5d]'
    if (r > 0.33) return 'bg-[#2cbb5d]/70'
    return 'bg-[#2cbb5d]/40'
  }

  const weeks: { date: string; count: number }[][] = []
  for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7))

  return (
    <div className="overflow-x-auto pb-2">
      <div className="flex gap-[3px]">
        {weeks.map((week, i) => (
          <div key={i} className="flex flex-col gap-[3px]">
            {week.map((d) => (
              <span
                key={d.date}
                title={`${d.date}: ${d.count} submission${d.count === 1 ? '' : 's'}`}
                className={`h-2.5 w-2.5 rounded-[2px] ${level(d.count)}`}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}

function ForecastBars({ data, color }: { data: Record<string, number>; color: string }) {
  const entries = Object.entries(data).sort(([a], [b]) => a.localeCompare(b)).slice(0, 30)
  if (entries.length === 0) {
    return <Empty title="No upcoming reviews scheduled in the next 30 days." />
  }
  const max = Math.max(...entries.map(([, v]) => v))
  return (
    <div className="flex h-32 items-end gap-1">
      {entries.map(([date, count]) => (
        <div key={date} className="group relative flex-1" title={`${date}: ${count} due`}>
          <div
            className={`w-full rounded-t ${color}`}
            style={{ height: `${Math.max(3, (count / max) * 100)}%` }}
          />
        </div>
      ))}
    </div>
  )
}

function CodingLeeches({
  leeches,
  onSelect,
}: {
  leeches: CodeLeech[]
  onSelect: (slug: string) => void
}) {
  return (
    <Section
      title={`Coding Leeches (${leeches.length})`}
      description="Problems where test runs have failed repeatedly (§3.2). Targeted Socratic remediation prevents cognitive frustration."
    >
      {leeches.length === 0 ? (
        <Empty title="No coding leeches — zero stuck challenges detected." />
      ) : (
        <div className="space-y-3">
          {leeches.map((l) => (
            <div key={l.problem_id} className="rounded-xl border border-[#282828] p-4 bg-[#1e1e1e]">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className="chip text-[#ff375f] border-[#ff375f]/30 bg-[#ff375f]/10 font-bold">
                    {l.lapse_count} failed attempts
                  </span>
                  <span className="chip text-[#eff1f6] font-semibold">{l.category}</span>
                  <span
                    className={`chip font-semibold ${
                      l.difficulty === 'Easy'
                        ? 'text-[#00b8a3] bg-[#00b8a3]/10 border-[#00b8a3]/40'
                        : l.difficulty === 'Medium'
                        ? 'text-[#ffc01e] bg-[#ffc01e]/10 border-[#ffc01e]/40'
                        : 'text-[#ff375f] bg-[#ff375f]/10 border-[#ff375f]/40'
                    }`}
                  >
                    {l.difficulty}
                  </span>
                </div>
                <button
                  onClick={() => onSelect(l.slug)}
                  className="btn btn-primary px-3 py-1 text-xs bg-[#2cbb5d] hover:bg-[#2cbb5d]/90 text-[#06210f] font-bold"
                >
                  Practice with Socratic AI
                </button>
              </div>

              <h4 className="mt-2 text-sm font-bold text-[#eff1f6]">{l.title}</h4>

              {l.last_error && (
                <p className="mt-1 text-xs font-mono text-[#ff375f]">
                  Last Failure Status: <strong>{l.last_error}</strong>
                </p>
              )}

              <div className="mt-2.5 rounded-lg border border-[#333333] bg-[#222222] p-3">
                <p className="text-xs text-[#a3a3a3]">{l.suggestion_rationale}</p>
              </div>
            </div>
          ))}
        </div>
      )}
    </Section>
  )
}
