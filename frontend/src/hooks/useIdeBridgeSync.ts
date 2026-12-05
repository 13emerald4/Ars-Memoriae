import { useEffect, useRef, useState } from 'react'
import { api, createSyncSocket, token } from '../api/client'
import type {
  AnswerDiscussTurn,
  DeckDocMessage,
  Grade,
  Lesson,
  QueueItem,
  RunCodeResponse,
  SocraticTurn,
  SubmitAnswerResponse,
} from '../api/types'
import {
  clearIdeSelection,
  subscribeIdeRequest,
  subscribeIdeSelection,
  type IdeSelectionSnapshot,
} from '../utils/ideBridge'

export interface IdeCardReviewedEvent {
  card_id: string
  deck_id?: string
  final_grade: Grade
  source?: string
  advance?: boolean
  state?: string
  next_due?: string
}

interface UseIdeBridgeSyncParams {
  item: QueueItem | null
  revealed: boolean
  isCodeCard: boolean
  codeLanguage: string
  typedAnswer: string
  testCode: string
  activeEditorTab: string
  cursorLine: number
  codeRunResult: RunCodeResponse | null
  gradingResult: SubmitAnswerResponse | null
  guideHistory: SocraticTurn[]
  discussHistory: AnswerDiscussTurn[]
  qaHistory: DeckDocMessage[]
  lesson: Lesson | null
  onIdeGrade: (gradeResult: SubmitAnswerResponse, reveal: boolean) => void
  onIdeDiscuss: (question: string | null, replyMarkdown: string) => void
  onIdeSocraticHint: (replyMarkdown: string) => void
  onIdeCardReviewed: (event: IdeCardReviewedEvent) => void
}

function summarizeLesson(lesson: Lesson | null): string | null {
  if (!lesson || !lesson.available) return null
  const parts: string[] = []
  if (lesson.body) parts.push(lesson.body)
  if (lesson.key_points?.length) {
    parts.push(`Key points:\n- ${lesson.key_points.join('\n- ')}`)
  }
  if (lesson.socratic) {
    const s = lesson.socratic
    const socraticFields: Array<[string, string | null | undefined]> = [
      ['Core idea', s.core_idea],
      ['Rule', s.rule],
      ['Invariants', s.invariants],
      ['Types', s.types],
      ['Memory model', s.memory_model],
      ['Trap', s.trap],
      ['Failure mode', s.failure_mode],
      ['Think it through', s.think_it_through],
    ]
    for (const [label, value] of socraticFields) {
      if (value) parts.push(`${label}: ${value}`)
    }
  }
  const combined = parts.join('\n\n').trim()
  if (!combined) return null
  return combined.length > 12000 ? `${combined.slice(0, 12000)}\n... [truncated]` : combined
}

/** Keeps the active browser card, highlight, draft, and LLM state synced to `/api/ide/context`
 *  and listens on `/api/sync/ws` for grades or replies pushed from Antigravity IDE. */
export function useIdeBridgeSync({
  item,
  revealed,
  isCodeCard,
  codeLanguage,
  typedAnswer,
  testCode,
  activeEditorTab,
  cursorLine,
  codeRunResult,
  gradingResult,
  guideHistory,
  discussHistory,
  qaHistory,
  lesson,
  onIdeGrade,
  onIdeDiscuss,
  onIdeSocraticHint,
  onIdeCardReviewed,
}: UseIdeBridgeSyncParams): { pendingRequest: string | null } {
  const [selection, setSelection] = useState<IdeSelectionSnapshot | null>(null)
  const [pendingRequest, setPendingRequest] = useState<string | null>(null)

  const currentItemIdRef = useRef<string | null>(null)
  currentItemIdRef.current = item?.id ?? null

  const callbacksRef = useRef({
    onIdeGrade,
    onIdeDiscuss,
    onIdeSocraticHint,
    onIdeCardReviewed,
  })
  callbacksRef.current = {
    onIdeGrade,
    onIdeDiscuss,
    onIdeSocraticHint,
    onIdeCardReviewed,
  }

  // Reset per-card selection and pending prompt when switching cards.
  useEffect(() => {
    clearIdeSelection()
    setSelection(null)
    setPendingRequest(null)
  }, [item?.id])

  useEffect(() => {
    const unsubSel = subscribeIdeSelection((next) => {
      setSelection(next)
    })
    const unsubReq = subscribeIdeRequest((prompt, nextSelection) => {
      if (nextSelection) setSelection(nextSelection)
      setPendingRequest(prompt)
    })
    return () => {
      unsubSel()
      unsubReq()
    }
  }, [])

  // Listen for grades / explanations pushed back from Antigravity IDE.
  useEffect(() => {
    if (!token.get()) return
    return createSyncSocket((event) => {
      const activeId = currentItemIdRef.current
      if (!activeId) return
      if (event.type === 'IDE_FEEDBACK' && event.data?.card_id === activeId) {
        setPendingRequest(null)
        if (event.data.kind === 'grade' && event.data.result) {
          callbacksRef.current.onIdeGrade(
            event.data.result as SubmitAnswerResponse,
            event.data.reveal !== false,
          )
        } else if (event.data.kind === 'socratic_hint') {
          callbacksRef.current.onIdeSocraticHint(String(event.data.reply_markdown || ''))
        } else {
          callbacksRef.current.onIdeDiscuss(
            typeof event.data.question === 'string' ? event.data.question : null,
            String(event.data.reply_markdown || ''),
          )
        }
      } else if (
        event.type === 'CARD_REVIEWED' &&
        event.data?.source === 'ide' &&
        event.data?.card_id === activeId
      ) {
        setPendingRequest(null)
        callbacksRef.current.onIdeCardReviewed(event.data as IdeCardReviewedEvent)
      }
    })
  }, [])

  // Debounced live context sync to backend + local runtime file.
  useEffect(() => {
    if (!token.get()) return
    const timer = window.setTimeout(() => {
      const lessonSummary = summarizeLesson(lesson)
      const isCard = item?.kind === 'card'
      const isExtract = item?.kind === 'extract'
      const payload = {
        kind: item ? item.kind : ('none' as const),
        card_id: isCard ? item.id : null,
        extract_id: isExtract ? item.id : null,
        deck_id: item?.deck_or_source_id ?? null,
        deck_name: item?.deck_name || item?.source_title || null,
        url: typeof window !== 'undefined' ? window.location.href : null,
        revealed,
        front: isCard ? item.front : isExtract ? item.extract_content : null,
        back: isCard ? item.back : null,
        is_code_card: isCodeCard,
        language: isCodeCard ? codeLanguage : null,
        starter_code: item?.starter_code ?? null,
        starter_tests: item?.starter_tests ?? null,
        reference_tests: item?.reference_tests ?? null,
        typed_answer: typedAnswer,
        test_code: testCode,
        active_editor_tab: isCodeCard ? activeEditorTab : null,
        cursor_line: isCodeCard ? cursorLine : null,
        highlighted_text: selection?.text ?? null,
        highlight_context: selection?.context ?? null,
        highlight_source: selection?.source ?? null,
        code_run_result: codeRunResult
          ? {
              status: codeRunResult.status,
              passed_count: codeRunResult.passed_count,
              total_count: codeRunResult.total_count,
              runtime_ms: codeRunResult.runtime_ms,
              error: codeRunResult.error ?? null,
              results: codeRunResult.results.slice(0, 8),
              student_tests: codeRunResult.student_tests?.slice(0, 8) ?? [],
              student_passed_count: codeRunResult.student_passed_count ?? null,
              student_total_count: codeRunResult.student_total_count ?? null,
            }
          : null,
        grading_result: gradingResult
          ? {
              score: gradingResult.score,
              suggested_grade: gradingResult.suggested_grade,
              reasoning: gradingResult.reasoning,
              matched_points: gradingResult.matched_points,
              missed_points: gradingResult.missed_points,
              solution_score: gradingResult.solution_score ?? null,
              solution_reasoning: gradingResult.solution_reasoning ?? null,
              tests_score: gradingResult.tests_score ?? null,
              tests_reasoning: gradingResult.tests_reasoning ?? null,
              model_used: gradingResult.model_used,
              socratic_followup: gradingResult.socratic_followup ?? null,
            }
          : null,
        guide_history: guideHistory.slice(-16),
        discuss_history: discussHistory.slice(-16),
        qa_history: qaHistory.slice(-16),
        lesson_summary: lessonSummary,
        active_weaknesses: item?.active_weaknesses ?? [],
        pending_request: pendingRequest,
      }
      void api.syncIdeContext(payload).catch(() => {
        // Never disrupt study flow if offline or restarting server
      })
    }, 250)

    return () => window.clearTimeout(timer)
  }, [
    item,
    revealed,
    isCodeCard,
    codeLanguage,
    typedAnswer,
    testCode,
    activeEditorTab,
    cursorLine,
    selection,
    codeRunResult,
    gradingResult,
    guideHistory,
    discussHistory,
    qaHistory,
    lesson,
    pendingRequest,
  ])

  return { pendingRequest }
}
