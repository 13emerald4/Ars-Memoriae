"""The review cycle (§4.1, §7.1).

  POST /api/review/{card_id}/answer   typed answer -> LLM grade + reasoning
  POST /api/review/{card_id}/confirm  (possibly overridden) grade -> FSRS

The split matters: the LLM's grade is only a *suggestion*. What FSRS consumes
is whatever the user confirmed, and every override is logged (§4.1 step 6) so
the calibration loop in §4.3 has something to learn from.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
import weakref
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Deck, GradingCache, ReviewLog, User
from app.routers.deps import (
    code_execution_block_reason,
    code_runner_user,
    current_user,
    parse_uuid,
)
from app.routers.deps import (
    owned_card as _owned_card,
)
from app.schemas.review import (
    AnswerDiscussRequest,
    AnswerDiscussResponse,
    CardMemoryEditOut,
    CardMemoryRestoreRequest,
    CardMemorySnapshot,
    CodeScoreHistory,
    ConfirmReviewRequest,
    ConfirmReviewResponse,
    GenerateMnemonicResponse,
    Grade,
    LessonOut,
    MutatePromptRequest,
    MutatePromptResponse,
    PretestPredictionRequest,
    PretestPredictionResponse,
    RegenerateLessonRequest,
    RunReviewCodeRequest,
    SocraticLineHintRequest,
    SocraticLineHintResponse,
    SocraticRequest,
    SocraticResponse,
    StuckAlertOut,
    SubmitAnswerRequest,
    SubmitAnswerResponse,
    WeaknessHintResponse,
)
from app.services import (
    code_score_service,
    leech_service,
    lesson_service,
    neuro_service,
    review_service,
    stuck_service,
)
from app.services.code_runner_service import run_code
from app.services.grading_profiles import resolve_grading_rubric, rubric_fingerprint
from app.services.grading_service import (
    GradingService,
    GradingUnavailable,
    VramExhaustedError,
    apply_bias,
    disagrees_with_heuristic,
    grade_for_score,
    heuristic_overlap,
)
from app.services.question_format_service import split_solution_and_reference_tests
from app.services.rendering import render, select_grading_profile
from app.services.sync_service import sync_manager

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/review", tags=["review"])



async def _disputed_recently(db: AsyncSession, card_id: uuid.UUID) -> bool:
    """§4.2: two overrides in a row on this card escalates the next grading."""
    rows = await db.execute(
        select(ReviewLog.overridden)
        .where(ReviewLog.card_id == card_id)
        .order_by(ReviewLog.reviewed_at.desc())
        .limit(2)
    )
    flags = [r[0] for r in rows.all()]
    return len(flags) == 2 and all(flags)


def format_latency(latency_ms: int | None) -> str | None:
    """A neutral FYI about response time, shown to the user but never fed to
    the grader — how long recall took says nothing about whether it was
    correct, which is the whole reason grading no longer sees it (§4.1)."""
    if not latency_ms or latency_ms <= 0:
        return None
    seconds = latency_ms // 1000
    minutes, rem = divmod(seconds, 60)
    return f"answered in {minutes}m {rem}s"


def _manual(
    reference: str,
    reason: str,
    latency_note: str | None = None,
    automaticity_exceeded: bool = False,
    automaticity_threshold_ms: int | None = None,
    automaticity_note: str | None = None,
    vram_constrained: bool = False,
    failed_model: str | None = None,
    fallback_model: str | None = None,
    available_fallback_models: list[str] | None = None,
) -> SubmitAnswerResponse:
    """§4.3 — the fallback is a real opt-out, not a degraded error state: the
    user gets the reference answer and the four buttons, same as Phase 1."""
    return SubmitAnswerResponse(
        suggested_grade=Grade.good,
        confidence=0.0,
        reasoning="",
        degraded_to_manual=True,
        degraded_reason=reason,
        reference_answer=reference,
        needs_confirmation=True,
        latency_note=latency_note,
        automaticity_exceeded=automaticity_exceeded,
        automaticity_threshold_ms=automaticity_threshold_ms,
        automaticity_note=automaticity_note,
        vram_constrained=vram_constrained,
        failed_model=failed_model,
        fallback_model=fallback_model,
        available_fallback_models=available_fallback_models or [],
    )


_RUNNABLE_LANGUAGES = {
    "python": "python",
    "py": "python",
    "typescript": "typescript",
    "ts": "typescript",
    "javascript": "javascript",
    "js": "javascript",
}
_TS_MARKERS = (
    "```ts",
    "```typescript",
    "interface ",
    "type ",
    "function ",
    ": number",
    ": string",
    ": boolean",
    "const ",
    "let ",
    "public ",
    "private ",
)
_SANDBOX_HARNESS_IDENTIFIERS = (
    "describe",
    "test",
    "it",
    "expect",
    "assertEquals",
    "assertNotEquals",
    "assertTrue",
    "assertFalse",
    "assertNull",
    "assertNotNull",
    "assertThrows",
    "checkExpect",
    "checkExpectExact",
    "checkError",
    "checkErrorExact",
    "assertOk",
    "assertErr",
    "fail",
)


def _infer_code_language(
    field_values: dict, user_answer: str, requested_language: str | None = None
) -> str:
    for candidate in (requested_language, field_values.get("language")):
        if isinstance(candidate, str):
            mapped = _RUNNABLE_LANGUAGES.get(candidate.strip().lower())
            if mapped:
                return mapped
    sample = str(field_values.get("starter_code") or user_answer or field_values.get("Front") or "")
    if "def " in sample or "class Solution:" in sample:
        return "python"
    if any(marker in sample for marker in _TS_MARKERS):
        return "typescript"
    return "python"


# A code card with `type_check` set also has its answer checked by the
# TypeScript compiler. A run that behaves right but is typed wrong is capped
# here, inside the "hard" band.
TYPE_ERROR_SCORE_CAP = 60


def _type_check_options(field_values: dict) -> dict:
    """The type-check settings a code card's fields ask for."""
    if not field_values.get("type_check"):
        return {}
    tests = field_values.get("type_tests")
    return {"type_check": True, "type_tests": tests if isinstance(tests, str) else None}


def _is_harness_redeclaration_error(exec_res: dict, has_student_test_code: bool) -> bool:
    if has_student_test_code or exec_res.get("status") != "Compile Error":
        return False
    err = str(exec_res.get("error") or "")
    return any(f"Identifier '{ident}' has already been declared" in err for ident in _SANDBOX_HARNESS_IDENTIFIERS)


def _format_execution_summary(exec_res: dict) -> str:
    status_text = str(exec_res.get("status") or "Unknown")
    passed = int(exec_res.get("passed_count", 0))
    total = int(exec_res.get("total_count", 0))
    lines = [
        f"Verified Sandbox Test Execution: {status_text} ({passed}/{total} test cases passed).",
    ]
    if exec_res.get("error"):
        lines.append(f"Sandbox error: {str(exec_res['error']).strip()[:500]}")
    results = exec_res.get("results") or []
    for tc in results[:4]:
        idx = tc.get("test_index")
        ok = "PASS" if tc.get("passed") else "FAIL"
        detail = f"Case {idx}: {ok}"
        if not tc.get("passed"):
            if tc.get("error"):
                detail += f" (error={str(tc['error'])[:180]})"
            else:
                detail += (
                    f" (expected={json.dumps(tc.get('expected'))[:120]}, "
                    f"actual={json.dumps(tc.get('actual'))[:120]})"
                )
        lines.append(f"- {detail}")
    if not results and exec_res.get("student_tests"):
        for st in (exec_res.get("student_tests") or [])[:6]:
            name = st.get("test_name") or "unnamed test"
            if st.get("passed"):
                lines.append(f"- PASS: {name}")
            else:
                err = str(st.get("error") or "failed").strip()[:180]
                lines.append(f"- FAIL: {name} ({err})")
    if status_text == "Type Error":
        lines.append(
            "The TypeScript type check FAILED (errors above), so the answer's types or syntax are wrong even where "
            "the runtime tests pass. Ground the score and weaknesses in those errors."
        )
    elif status_text == "Accepted" and total > 0 and passed == total:
        lines.append(
            "All sandbox unit tests PASSED at runtime. Do NOT claim the user's code fails these tests "
            "or returns a starter stub value such as -1; evaluate code quality, complexity, and edge cases not tested above."
        )
    else:
        lines.append(
            "Sandbox tests did NOT all pass. Ground your score and weaknesses in the failing cases or error shown above."
        )
    return "\n".join(lines)


def _unsubmitted_axis_result(what: str) -> dict:
    """The verdict for an axis the user left empty: graded, not skipped, so the
    Solution and Tests always both carry a score and a comment."""
    return {
        "score": 0,
        "grade": "again",
        "confidence": 1.0,
        "matched_points": [],
        "missed_points": [f"No {what} submitted"],
        "weaknesses": [],
        "improvements": [],
        "persistent_weaknesses": [],
        "overlooked_phrases": [],
        "reasoning": f"No {what} was submitted, so this part scores 0.",
        "model_used": None,
        "escalated": False,
    }


def _format_student_tests_execution_summary(exec_res: dict) -> str | None:
    st_total = int(exec_res.get("student_total_count") or 0)
    test_type_errors = exec_res.get("test_type_errors") or []
    status_text = str(exec_res.get("status") or "Unknown")
    err_text = str(exec_res.get("error") or "").strip()
    has_compile_or_type_issue = status_text in ("Compile Error", "Type Error", "Runtime Error") and bool(
        err_text or test_type_errors
    )
    if st_total <= 0 and not exec_res.get("student_tests") and not has_compile_or_type_issue:
        return None
    st_passed = int(exec_res.get("student_passed_count") or 0)
    lines = [
        f"Student Unit Test Suite Verification (run against Reference Solution): "
        f"{status_text}, {st_passed}/{st_total} student tests passed."
    ]
    if err_text and status_text in ("Compile Error", "Runtime Error"):
        lines.append(f"Test suite compile/runtime error: {err_text[:400]}")
    for te in test_type_errors[:6]:
        line_no = te.get("line")
        msg = str(te.get("message") or "").strip()[:220]
        snippet = str(te.get("text") or "").strip()[:120]
        loc = f"Line {line_no}: " if line_no else ""
        lines.append(f"- Type/Syntax Error ({loc}{msg})" + (f" in `{snippet}`" if snippet else ""))
    for st in (exec_res.get("student_tests") or [])[:6]:
        name = st.get("test_name") or "unnamed test"
        if st.get("passed"):
            lines.append(f"- PASS: {name}")
        else:
            err = str(st.get("error") or "failed").strip()[:180]
            lines.append(f"- FAIL: {name} ({err})")
    return "\n".join(lines)


def _merge_separate_code_and_test_results(
    sol_result: dict | None,
    tests_result: dict | None,
    tests_skipped_reason: str | None,
) -> dict:
    """Combine independent Solution and Tests grading results into one cached payload
    without blending or cross-penalizing their individual scores.

    The two parts are never averaged. The single number FSRS needs is the
    weaker part's: a card is only known once both parts are."""
    sol_score = sol_result.get("score") if sol_result else None
    tst_score = tests_result.get("score") if tests_result else None

    if sol_score is not None and tst_score is not None:
        overall_score = round(min(float(sol_score), float(tst_score)))
    elif sol_score is not None:
        overall_score = int(sol_score)
    elif tst_score is not None:
        overall_score = int(tst_score)
    else:
        overall_score = 0

    def _prefixed(items: list[str] | None, tag: str) -> list[str]:
        if not items:
            return []
        return [f"[{tag}] {x}" for x in items if str(x).strip()]

    both_ran = bool(sol_result and tests_result)
    if both_ran:
        matched_points = _prefixed(sol_result.get("matched_points"), "Solution") + _prefixed(
            tests_result.get("matched_points"), "Tests"
        )
        missed_points = _prefixed(sol_result.get("missed_points"), "Solution") + _prefixed(
            tests_result.get("missed_points"), "Tests"
        )
        weaknesses = _prefixed(sol_result.get("weaknesses"), "Solution") + _prefixed(
            tests_result.get("weaknesses"), "Tests"
        )
        improvements = _prefixed(sol_result.get("improvements"), "Solution") + _prefixed(
            tests_result.get("improvements"), "Tests"
        )
        persistent_weaknesses = _prefixed(sol_result.get("persistent_weaknesses"), "Solution") + _prefixed(
            tests_result.get("persistent_weaknesses"), "Tests"
        )
        overlooked_phrases = list(sol_result.get("overlooked_phrases") or []) + list(
            tests_result.get("overlooked_phrases") or []
        )
        reasoning_parts = []
        if sol_result.get("reasoning"):
            reasoning_parts.append(f"Solution: {sol_result['reasoning']}")
        if tests_result.get("reasoning"):
            reasoning_parts.append(f"Tests: {tests_result['reasoning']}")
        reasoning = " | ".join(reasoning_parts)
        confidence = min(float(sol_result.get("confidence", 0.5)), float(tests_result.get("confidence", 0.5)))
        model_used = sol_result.get("model_used") or tests_result.get("model_used")
        escalated = bool(sol_result.get("escalated") or tests_result.get("escalated"))
        sol_sf = sol_result.get("socratic_followup")
        tst_sf = tests_result.get("socratic_followup")
        if sol_score is not None and tst_score is not None and float(tst_score) < float(sol_score):
            socratic_followup = tst_sf or sol_sf
        else:
            socratic_followup = sol_sf or tst_sf
    else:
        primary = sol_result or tests_result or {}
        matched_points = list(primary.get("matched_points") or [])
        missed_points = list(primary.get("missed_points") or [])
        weaknesses = list(primary.get("weaknesses") or [])
        improvements = list(primary.get("improvements") or [])
        persistent_weaknesses = list(primary.get("persistent_weaknesses") or [])
        overlooked_phrases = list(primary.get("overlooked_phrases") or [])
        reasoning = str(primary.get("reasoning") or "")
        confidence = float(primary.get("confidence", 0.5))
        model_used = primary.get("model_used")
        escalated = bool(primary.get("escalated", False))
        socratic_followup = primary.get("socratic_followup")

    return {
        "score": overall_score,
        "grade": grade_for_score(overall_score),
        "confidence": confidence,
        "matched_points": matched_points[:16],
        "missed_points": missed_points[:16],
        "overlooked_phrases": overlooked_phrases[:16],
        "weaknesses": weaknesses[:16],
        "improvements": improvements[:16],
        "persistent_weaknesses": persistent_weaknesses[:16],
        "reasoning": reasoning,
        "model_used": model_used,
        "escalated": escalated,
        "socratic_followup": socratic_followup,
        "solution_score": sol_score,
        "solution_reasoning": sol_result.get("reasoning") if sol_result else None,
        "solution_matched_points": list(sol_result.get("matched_points") or []) if sol_result else [],
        "solution_missed_points": list(sol_result.get("missed_points") or []) if sol_result else [],
        "tests_score": tst_score,
        "tests_reasoning": tests_result.get("reasoning") if tests_result else None,
        "tests_matched_points": list(tests_result.get("matched_points") or []) if tests_result else [],
        "tests_missed_points": list(tests_result.get("missed_points") or []) if tests_result else [],
        "tests_skipped_reason": tests_skipped_reason,
    }


def _is_worker_spawn_error(exec_res: dict | None) -> bool:
    """True when the host failed to spawn the execution worker (infrastructure fault).

    Never treat a worker spawn failure as a student Runtime Error or penalize grades.
    """
    if not isinstance(exec_res, dict):
        return False
    return str(exec_res.get("error") or "").startswith("Failed to spawn ")


def _apply_execution_guardrails(result: dict, exec_res: dict) -> None:
    if "score" not in result or _is_worker_spawn_error(exec_res):
        return
    exec_status = exec_res.get("status")
    total = int(exec_res.get("total_count", 0))
    score = int(result["score"])
    if exec_status == "Compile Error":
        score = min(score, 39)
        result["score"] = score
        result["grade"] = grade_for_score(score)
        return
    if total <= 0:
        if exec_status == "Type Error":
            score = min(score, TYPE_ERROR_SCORE_CAP)
            result["score"] = score
            result["grade"] = grade_for_score(score)
        return
    passed = int(exec_res.get("passed_count", 0))
    if exec_status == "Accepted" and passed == total:
        score = max(score, 70)
    elif passed == 0:
        score = min(score, 39)
    elif passed < total:
        cap = round(35 + 50 * (passed / total))
        score = min(score, cap)
    if exec_status == "Type Error":
        # Right behaviour, wrong types: at best "hard", never "good".
        score = min(score, TYPE_ERROR_SCORE_CAP)
    result["score"] = score
    result["grade"] = grade_for_score(score)


@router.post("/{card_id}/answer", response_model=SubmitAnswerResponse)
async def submit_answer(
    card_id: str,
    body: SubmitAnswerRequest,
    request: Request,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> SubmitAnswerResponse:
    card = await _owned_card(db, user, parse_uuid(card_id))
    note = card.note
    fv = note.field_values or {}
    front, back = render(
        note.note_type.template_kind, fv, card.template_slot
    )
    # Computed once and attached to every response shape below — including the
    # manual fallback — since it's informational only and has no bearing on
    # whether grading is available.
    latency_note = format_latency(body.latency_ms)

    auto_exceeded = bool(
        user.automaticity_threshold_ms
        and body.latency_ms
        and body.latency_ms > user.automaticity_threshold_ms
    )
    def _fmt_min_sec(ms: int) -> str:
        s = ms // 1000
        m, rem = divmod(s, 60)
        return f"{m}m {rem}s"

    auto_note = (
        f"Latency ({_fmt_min_sec(body.latency_ms)}) exceeded automaticity threshold ({_fmt_min_sec(user.automaticity_threshold_ms)})."
        if auto_exceeded and user.automaticity_threshold_ms
        else None
    )

    if not user.llm_grading_consent:
        return _manual(
            back,
            "consent_not_given",
            latency_note,
            auto_exceeded,
            user.automaticity_threshold_ms,
            auto_note,
        )

    service = GradingService.for_user(user, body.model)
    target_model = service.model
    is_code_card = review_service.is_code_card(card, body.test_code)
    deck = await db.get(Deck, card.deck_id)
    effective_standard, effective_rubric = resolve_grading_rubric(user, deck)
    rubric_sig = rubric_fingerprint(effective_standard, effective_rubric)

    # §4.3 cache: identical resubmits on the *same* model and rubric reuse the cache;
    # switching models or grading standards/rubrics always re-grades.
    answer_hash = review_service.grading_cache_key(
        body.typed_answer,
        body.test_code,
        code_card=is_code_card,
        rubric_signature=rubric_sig,
    )
    cached = await db.get(GradingCache, (card.id, answer_hash))
    overlap = heuristic_overlap(back, body.typed_answer)

    cached_model = (
        (cached.response.get("_cached_for_model") or cached.response.get("model_used"))
        if cached is not None and isinstance(cached.response, dict)
        else None
    )
    model_override = cached is not None and cached_model != target_model
    if cached is not None and not model_override:
        result = dict(cached.response)
        result.pop("_cached_for_model", None)
        result.setdefault("grading_standard", effective_standard)
        cached_response = _build_response(
            result,
            back,
            overlap,
            user,
            cached=True,
            latency_note=latency_note,
            latency_ms=body.latency_ms,
        )
        # A resubmit of the same answer is not a new attempt: show the record,
        # don't add to it.
        if is_code_card:
            cached_response.code_score_history = CodeScoreHistory(
                **await code_score_service.score_history(db, card.id)
            )
        return cached_response

    test_cases = fv.get("test_cases") or []
    profile = select_grading_profile(note.note_type.grading_profile, note.note_type.template_kind)
    raw_answer = body.typed_answer.strip()
    raw_tests = (body.test_code or "").strip()
    starter_tests_clean = str(fv.get("starter_tests") or "").strip()
    is_tests_unchanged_starter = bool(raw_tests and starter_tests_clean and raw_tests == starter_tests_clean)

    # A code card is always graded on both axes, each with its own score and
    # comment. An axis exists unless the card has no part of that kind: a pure
    # test-authoring card ships its implementation (no Solution to write), and
    # a card without a test suite has no Tests to write. An empty axis that
    # does exist is graded 0, not skipped.
    has_test_suite = bool(fv.get("starter_tests") or fv.get("reference_tests"))
    is_pure_test_task = (
        "See the Tests Solution tab" in back
        or "See the Ref Tests tab" in back
        # Import strips a comment-only Back to nothing, so a code card whose
        # only reference is its test suite is a test-authoring task.
        or (is_code_card and has_test_suite and not str(fv.get("Back") or "").strip())
    )
    solution_applies = not is_code_card or not is_pure_test_task
    tests_apply = is_code_card and bool(raw_tests or is_pure_test_task or has_test_suite)
    tests_skipped_reason: str | None = "not_applicable" if is_code_card and not tests_apply else None

    raw_ref_tests_field = str(fv.get("reference_tests") or "").strip() or None
    if is_code_card:
        sol_back, ref_tests_str = split_solution_and_reference_tests(
            back, raw_ref_tests_field, is_code=True
        )
        if not sol_back.strip():
            sol_back = back
    else:
        sol_back, ref_tests_str = back, raw_ref_tests_field

    exec_res: dict | None = None
    execution_summary: str | None = None
    student_tests_summary: str | None = None
    # Grading a code card normally runs the solution and student tests separately in
    # the sandbox. A caller who may not execute code on the host still gets graded on text.
    may_execute = code_execution_block_reason(request) is None
    code_lang = _infer_code_language(fv, body.typed_answer or raw_tests or sol_back, body.language)

    if may_execute and is_code_card and solution_applies and raw_answer:
        if isinstance(test_cases, list) and len(test_cases) > 0:
            candidate_exec = await run_code(
                code=body.typed_answer,
                test_cases=test_cases,
                language=code_lang,
                test_code=None,
                timeout_sec=4.0,
                **_type_check_options(fv),
            )
            if not _is_harness_redeclaration_error(candidate_exec, False) and not _is_worker_spawn_error(candidate_exec):
                exec_res = candidate_exec
                execution_summary = _format_execution_summary(candidate_exec)
        elif ref_tests_str and code_lang in ("typescript", "javascript", "python"):
            tc_opts = _type_check_options(fv)
            run_type_check = bool(tc_opts.get("type_check"))
            candidate_exec = await run_code(
                code=body.typed_answer,
                test_cases=[],
                language=code_lang,
                test_code=ref_tests_str,
                timeout_sec=4.0,
                type_check=run_type_check,
                type_tests=tc_opts.get("type_tests"),
            )
            if candidate_exec.get("status") == "Accepted":
                exec_res = candidate_exec
                execution_summary = _format_execution_summary(candidate_exec)
            else:
                ref_baseline = await run_code(
                    code=sol_back,
                    test_cases=[],
                    language=code_lang,
                    test_code=ref_tests_str,
                    timeout_sec=4.0,
                    type_check=False,
                )
                if ref_baseline.get("status") == "Accepted":
                    exec_res = candidate_exec
                    execution_summary = _format_execution_summary(candidate_exec)
                elif code_lang == "typescript":
                    syntax_check = await run_code(
                        code=body.typed_answer,
                        test_cases=[],
                        language="typescript",
                        test_code=None,
                        timeout_sec=4.0,
                        type_check=run_type_check,
                        type_tests=tc_opts.get("type_tests"),
                    )
                    err_str = str(syntax_check.get("error") or "")
                    if (
                        syntax_check.get("status") in ("Compile Error", "Type Error", "Runtime Error")
                        and not _is_worker_spawn_error(syntax_check)
                        and "Cannot find module" not in err_str
                        and "Cannot find name" not in err_str
                        and "is not defined" not in err_str
                    ):
                        exec_res = syntax_check
                        execution_summary = _format_execution_summary(syntax_check)
        elif code_lang == "typescript":
            tc_opts = _type_check_options(fv)
            run_type_check = bool(tc_opts.get("type_check"))
            syntax_check = await run_code(
                code=body.typed_answer,
                test_cases=[],
                language="typescript",
                test_code=None,
                timeout_sec=4.0,
                type_check=run_type_check,
                type_tests=tc_opts.get("type_tests"),
            )
            err_str = str(syntax_check.get("error") or "")
            if (
                syntax_check.get("status") in ("Compile Error", "Type Error", "Runtime Error")
                and not _is_worker_spawn_error(syntax_check)
                and "Cannot find module" not in err_str
                and "Cannot find name" not in err_str
                and "is not defined" not in err_str
            ):
                exec_res = syntax_check
                execution_summary = _format_execution_summary(syntax_check)

    if may_execute and is_code_card and tests_apply and raw_tests:
        has_runnable_sol = (
            bool(sol_back.strip())
            and "Implementation is provided unmodified" not in sol_back
            and code_lang in ("typescript", "javascript", "python")
        )
        if has_runnable_sol:
            student_tests_exec = await run_code(
                code=sol_back,
                test_cases=[],
                language=code_lang,
                test_code=raw_tests,
                timeout_sec=4.0,
                type_check=(code_lang == "typescript"),
                type_check_tests=(code_lang == "typescript"),
            )
            err_str = str(student_tests_exec.get("error") or "")
            sol_type_errs = student_tests_exec.get("type_errors") or []
            skip_student_exec = (
                bool(sol_type_errs)
                or ("Cannot find module" in err_str)
                or _is_worker_spawn_error(student_tests_exec)
            )
            if not skip_student_exec and student_tests_exec.get("status") == "Compile Error":
                sol_only = await run_code(
                    code=sol_back,
                    test_cases=[],
                    language=code_lang,
                    test_code=None,
                    timeout_sec=4.0,
                    type_check=False,
                )
                if sol_only.get("status") != "Accepted":
                    skip_student_exec = True
            if not skip_student_exec:
                student_tests_summary = _format_student_tests_execution_summary(student_tests_exec)

    force_escalate = await _disputed_recently(db, card.id)
    try:
        sol_result: dict | None = None
        tests_result: dict | None = None

        need_sol_llm = solution_applies and (not is_code_card or bool(raw_answer))
        need_tests_llm = tests_apply and bool(raw_tests)

        tests_notes: list[str] = []
        if is_tests_unchanged_starter:
            tests_notes.append(
                "The submitted tests are the card's unchanged starter stub; "
                "the student did not extend them."
            )
        if student_tests_summary:
            tests_notes.append(student_tests_summary)
        tests_execution_summary = "\n\n".join(tests_notes) if tests_notes else None

        if solution_applies and is_code_card and not raw_answer:
            sol_result = _unsubmitted_axis_result("solution code")
        if tests_apply and not raw_tests:
            tests_result = _unsubmitted_axis_result("unit tests")

        if is_code_card and need_sol_llm and need_tests_llm:
            # Single LLM call grades both axes independently with separate XML sections
            # and a dual JSON schema (`{"solution": ..., "tests": ...}`).
            dual_kwargs: dict = {
                "front": front,
                "back": sol_back,
                "user_answer": body.typed_answer,
                "profile": profile,
                "card_type": note.note_type.template_kind,
                "test_code": raw_tests,
                "previous_weaknesses": card.active_weaknesses or [],
                "model": target_model,
                "allow_smaller_model": False,
                "force_escalate": force_escalate,
                "grade_scope": "solution_and_tests",
                "reference_tests": ref_tests_str,
            }
            if execution_summary is not None:
                dual_kwargs["execution_summary"] = execution_summary
            if tests_execution_summary is not None:
                dual_kwargs["tests_execution_summary"] = tests_execution_summary
            if effective_rubric:
                dual_kwargs["custom_rubric"] = effective_rubric
            dual_result = await service.grade_with_escalation(**dual_kwargs)
            sol_result = dict(dual_result["solution"])
            tests_result = dict(dual_result["tests"])
            if exec_res is not None:
                _apply_execution_guardrails(sol_result, exec_res)
        else:
            if need_sol_llm:
                grade_kwargs: dict = {
                    "front": front,
                    "back": sol_back,
                    "user_answer": body.typed_answer,
                    "profile": profile,
                    "card_type": note.note_type.template_kind,
                    "test_code": body.test_code,
                    "previous_weaknesses": card.active_weaknesses or [],
                    "model": target_model,
                    "allow_smaller_model": False,
                    "force_escalate": force_escalate,
                }
                if is_code_card:
                    grade_kwargs["grade_scope"] = "solution"
                if execution_summary is not None:
                    grade_kwargs["execution_summary"] = execution_summary
                if effective_rubric:
                    grade_kwargs["custom_rubric"] = effective_rubric
                sol_result = await service.grade_with_escalation(**grade_kwargs)
                if exec_res is not None:
                    _apply_execution_guardrails(sol_result, exec_res)

            if need_tests_llm:
                test_kwargs: dict = {
                    "front": front,
                    "back": ref_tests_str or "",
                    "user_answer": raw_tests,
                    "profile": profile,
                    "card_type": note.note_type.template_kind,
                    "test_code": raw_tests,
                    "previous_weaknesses": card.active_weaknesses or [],
                    "model": target_model,
                    "allow_smaller_model": False,
                    "force_escalate": force_escalate,
                    "grade_scope": "tests",
                    "reference_tests": ref_tests_str,
                }
                if tests_execution_summary is not None:
                    test_kwargs["execution_summary"] = tests_execution_summary
                if effective_rubric:
                    test_kwargs["custom_rubric"] = effective_rubric
                tests_result = await service.grade_with_escalation(**test_kwargs)

        if is_code_card:
            # Each axis keeps its own score and comment; FSRS uses the weaker part.
            result = _merge_separate_code_and_test_results(sol_result, tests_result, tests_skipped_reason)
        else:
            result = sol_result or {}
        result["grading_standard"] = effective_standard
    except VramExhaustedError as exc:
        return _manual(
            back,
            reason=f"vram_exhausted: {exc}",
            latency_note=latency_note,
            automaticity_exceeded=auto_exceeded,
            automaticity_threshold_ms=user.automaticity_threshold_ms,
            automaticity_note=auto_note,
            vram_constrained=True,
            failed_model=exc.failed_model,
            fallback_model=exc.fallback_model,
            available_fallback_models=exc.available_models,
        )
    except GradingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc

    # Built before the commit: a rollback below would expire `user`.
    response = _build_response(
        result,
        back,
        overlap,
        user,
        latency_note=latency_note,
        latency_ms=body.latency_ms,
    )
    if is_code_card:
        # Each part's own record: this attempt's two percentages, as shown.
        code_score_service.record_attempt(
            db,
            card.id,
            solution_score=response.solution_score,
            tests_score=response.tests_score,
            model_used=response.model_used,
        )
        response.code_score_history = CodeScoreHistory(
            **await code_score_service.score_history(db, card.id)
        )
    cache_payload = {**result, "_cached_for_model": target_model}
    if cached is not None:
        cached.response = cache_payload
        cached.created_at = datetime.now(UTC)
    else:
        db.add(GradingCache(card_id=card.id, answer_hash=answer_hash, response=cache_payload))
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent submit of the same answer cached it first; its grade
        # is as good as this one.
        await db.rollback()
    return response


def _build_response(
    result: dict,
    reference: str,
    overlap: float,
    user: User,
    cached: bool = False,
    latency_note: str | None = None,
    latency_ms: int | None = None,
) -> SubmitAnswerResponse:
    # Calibration is applied to each score independently, and the suggested
    # grade is derived from that same calibrated number — so the % the user
    # reads and the grade badge always agree.
    raw_sol = result.get("solution_score")
    raw_tst = result.get("tests_score")
    sol_score: int | None = apply_bias(int(raw_sol), user.grading_bias) if raw_sol is not None else None
    sol_grade: Grade | None = Grade(grade_for_score(sol_score)) if sol_score is not None else None
    tst_score: int | None = apply_bias(int(raw_tst), user.grading_bias) if raw_tst is not None else None
    tst_grade: Grade | None = Grade(grade_for_score(tst_score)) if tst_score is not None else None

    if sol_score is not None and tst_score is not None:
        # Not an average: FSRS schedules on the weaker part.
        score: int | None = min(sol_score, tst_score)
        grade = grade_for_score(score)
    elif sol_score is not None:
        score = sol_score
        grade = sol_grade.value if sol_grade else result["grade"]
    elif tst_score is not None:
        score = tst_score
        grade = tst_grade.value if tst_grade else result["grade"]
    else:
        raw_score = result.get("score")
        if raw_score is None:
            # A cache entry written before scoring existed: no score to show, but
            # its stored grade is still perfectly usable.
            score = None
            grade = result["grade"]
        else:
            score = apply_bias(int(raw_score), user.grading_bias)
            grade = grade_for_score(score)

    automaticity_exceeded = False
    automaticity_note = None
    if user.automaticity_threshold_ms and latency_ms and latency_ms > user.automaticity_threshold_ms:
        automaticity_exceeded = True
        automaticity_note = (
            f"Latency ({round(latency_ms / 1000.0, 1)}s) exceeded target automaticity threshold "
            f"({round(user.automaticity_threshold_ms / 1000.0, 1)}s). Graded purely on correctness."
        )

    # §4.3 sanity check: the model and the cheap heuristic disagreeing, or the
    # model being unsure, means asking the user instead of auto-accepting.
    needs_confirmation = (
        disagrees_with_heuristic(grade, overlap)
        or result["confidence"] < 0.5
    )
    return SubmitAnswerResponse(
        suggested_grade=Grade(grade),
        score=score,
        confidence=result["confidence"],
        matched_points=result.get("matched_points", []),
        missed_points=result.get("missed_points", []),
        overlooked_phrases=result.get("overlooked_phrases", []),
        weaknesses=result.get("weaknesses", []),
        improvements=result.get("improvements", []),
        persistent_weaknesses=result.get("persistent_weaknesses", []),
        reasoning=result.get("reasoning", ""),
        reference_answer=reference,
        needs_confirmation=needs_confirmation,
        heuristic_overlap=round(overlap, 3),
        model_used=result.get("model_used"),
        cached=cached,
        latency_note=latency_note,
        automaticity_exceeded=automaticity_exceeded,
        automaticity_threshold_ms=user.automaticity_threshold_ms,
        automaticity_note=automaticity_note,
        solution_score=sol_score,
        solution_grade=sol_grade,
        solution_reasoning=result.get("solution_reasoning"),
        solution_matched_points=result.get("solution_matched_points", []),
        solution_missed_points=result.get("solution_missed_points", []),
        tests_score=tst_score,
        tests_grade=tst_grade,
        tests_reasoning=result.get("tests_reasoning"),
        tests_matched_points=result.get("tests_matched_points", []),
        tests_missed_points=result.get("tests_missed_points", []),
        tests_skipped_reason=result.get("tests_skipped_reason"),
        grading_standard=result.get("grading_standard"),
        socratic_followup=result.get("socratic_followup"),
    )


@router.get("/{card_id}/lesson", response_model=LessonOut)
async def card_lesson(
    card_id: str,
    difficulty: Literal["easy", "medium", "hard"] = Query(default="medium"),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> LessonOut:
    """Learn & Practice: the lesson to read before answering this card.

    Fetched on demand rather than bundled into the queue item — the mode is
    opt-in and each lesson may cost a generation, so composing a session
    shouldn't pay for lessons nobody asked to see.
    """
    card = await _owned_card(db, user, parse_uuid(card_id))
    try:
        return LessonOut(**await lesson_service.get_lesson(db, user, card, difficulty=difficulty))
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc


@router.post("/{card_id}/lesson/regenerate", response_model=LessonOut)
async def regenerate_card_lesson(
    card_id: str,
    body: RegenerateLessonRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> LessonOut:
    """Regenerate a card's Socratic lesson at easy, medium, or hard difficulty."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    try:
        return LessonOut(
            **await lesson_service.get_lesson(
                db,
                user,
                card,
                difficulty=body.difficulty,
                regenerate=True,
                model=body.model,
            )
        )
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc


@router.post("/{card_id}/guide", response_model=SocraticResponse)
async def socratic_guide(
    card_id: str,
    body: SocraticRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> SocraticResponse:
    """The Socratic AI Guide: one diagnostic question at a time, never the
    answer. Stateless — the client resends the conversation each turn, same
    as the lesson gate needs no citation to exist here (this works off any
    card's front/back, not just ones carved from a document)."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    note = card.note
    front, back = render(
        note.note_type.template_kind, note.field_values or {}, card.template_slot
    )

    if not user.llm_grading_consent:
        return SocraticResponse(message="", degraded=True, degraded_reason="consent_not_given")
    service = GradingService.for_user(user, body.model)
    target_model = service.model
    try:
        result = await service.ask_socratic_question(
            front=front,
            back=back,
            history=[(t.role, t.text) for t in body.history],
            latest=body.message,
            active_weaknesses=card.active_weaknesses or [],
            model=target_model,
            allow_smaller_model=False,
            user_code=body.user_code,
            test_code=body.test_code,
            execution_summary=body.execution_summary,
        )
    except VramExhaustedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message or str(exc),
        ) from exc
    except GradingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return SocraticResponse(
        message=result["message"],
        on_track=result["on_track"],
        model_used=service.last_used_model or target_model,
    )


def _snapshot_card_memory(card: Card) -> CardMemorySnapshot:
    return CardMemorySnapshot(
        active_weaknesses=list(card.active_weaknesses or []),
        mnemonic_vignette=card.mnemonic_vignette,
        documentation=card.documentation,
    )


def _apply_card_memory_updates(
    card: Card, updates: dict | None
) -> tuple[list[CardMemoryEditOut], CardMemorySnapshot | None, CardMemorySnapshot | None]:
    """Applies validated LLM-proposed memory edits to `card` (called only when user opted in)."""
    if not updates or not isinstance(updates, dict):
        return [], None, None

    previous = _snapshot_card_memory(card)
    applied: list[CardMemoryEditOut] = []

    # 1. Active weaknesses (hints/mistakes shown on future reviews)
    replace_aw = updates.get("replace_active_weaknesses")
    add_aw = updates.get("add_active_weaknesses")
    remove_aw = updates.get("remove_active_weaknesses")

    if isinstance(replace_aw, list):
        cleaned = []
        seen: set[str] = set()
        for item in replace_aw:
            s = str(item).strip()[:300]
            if s and s.lower() not in seen:
                seen.add(s.lower())
                cleaned.append(s)
        cleaned = cleaned[:20]
        if cleaned != previous.active_weaknesses:
            card.active_weaknesses = cleaned
            applied.append(
                CardMemoryEditOut(
                    field="active_weaknesses",
                    action="replaced",
                    summary=f"Replaced review hints ({len(cleaned)} items)",
                )
            )
    else:
        current_aw = list(card.active_weaknesses or [])
        changed_aw = False
        removed_count = 0
        added_count = 0
        if isinstance(remove_aw, list) and remove_aw:
            drop_set = {str(x).strip().lower() for x in remove_aw if str(x).strip()}
            filtered = [w for w in current_aw if str(w).strip().lower() not in drop_set]
            removed_count = len(current_aw) - len(filtered)
            if removed_count > 0:
                current_aw = filtered
                changed_aw = True
        if isinstance(add_aw, list) and add_aw:
            seen_aw = {str(w).strip().lower() for w in current_aw}
            for item in add_aw:
                s = str(item).strip()[:300]
                if s and s.lower() not in seen_aw and len(current_aw) < 20:
                    seen_aw.add(s.lower())
                    current_aw.append(s)
                    added_count += 1
                    changed_aw = True
        if changed_aw:
            card.active_weaknesses = current_aw
            parts = []
            if added_count:
                parts.append(f"+{added_count} hint{'s' if added_count != 1 else ''}")
            if removed_count:
                parts.append(f"-{removed_count} removed")
            applied.append(
                CardMemoryEditOut(
                    field="active_weaknesses",
                    action="updated",
                    summary=", ".join(parts),
                )
            )

    # 2. One-line mnemonic recall cue
    set_mnem = updates.get("set_mnemonic_vignette")
    if isinstance(set_mnem, str):
        cleaned_mnem = set_mnem.strip()[:600] or None
        if cleaned_mnem != previous.mnemonic_vignette:
            card.mnemonic_vignette = cleaned_mnem
            applied.append(
                CardMemoryEditOut(
                    field="mnemonic_vignette",
                    action="cleared" if cleaned_mnem is None else "updated",
                    summary="Cleared recall cue" if cleaned_mnem is None else "Updated recall cue",
                )
            )

    # 3. Richer documentation / review notes
    replace_doc = updates.get("replace_documentation")
    append_doc = updates.get("append_documentation")
    if isinstance(replace_doc, str):
        cleaned_doc = replace_doc.strip()[:12_000] or None
        if cleaned_doc != previous.documentation:
            card.documentation = cleaned_doc
            applied.append(
                CardMemoryEditOut(
                    field="documentation",
                    action="cleared" if cleaned_doc is None else "replaced",
                    summary="Cleared card notes" if cleaned_doc is None else "Updated card notes",
                )
            )
    elif isinstance(append_doc, str) and append_doc.strip():
        addition = append_doc.strip()[:4000]
        base_doc = (card.documentation or "").strip()
        if addition not in base_doc:
            card.documentation = f"{base_doc}\n\n{addition}".strip()[:12_000] if base_doc else addition
            applied.append(
                CardMemoryEditOut(
                    field="documentation",
                    action="appended",
                    summary="Appended review hints to card notes",
                )
            )

    if not applied:
        return [], None, None
    return applied, previous, _snapshot_card_memory(card)


@router.post("/{card_id}/discuss", response_model=AnswerDiscussResponse)
async def discuss_answer(
    card_id: str,
    body: AnswerDiscussRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> AnswerDiscussResponse:
    """Post-grading interactive Q&A about a student's submitted answer, unit tests, and score."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    note = card.note
    fv = note.field_values or {}
    front, back = render(
        note.note_type.template_kind, fv, card.template_slot
    )

    if not user.llm_grading_consent:
        return AnswerDiscussResponse(reply="", degraded=True, degraded_reason="consent_not_given")

    profile = select_grading_profile(note.note_type.grading_profile, note.note_type.template_kind)
    test_cases = fv.get("test_cases") or []
    is_code_card = bool(
        profile == "math_code"
        or fv.get("starter_code")
        or fv.get("starter_tests")
        or fv.get("reference_tests")
        or (isinstance(test_cases, list) and len(test_cases) > 0)
        or (body.test_code or "").strip()
    )
    raw_ref_tests = str(fv.get("reference_tests") or "").strip() or None
    if is_code_card:
        sol_back, ref_tests_str = split_solution_and_reference_tests(
            back, raw_ref_tests, is_code=True
        )
        if not sol_back.strip():
            sol_back = back
    else:
        sol_back, ref_tests_str = back, raw_ref_tests

    deck = await db.get(Deck, card.deck_id)
    _, effective_rubric = resolve_grading_rubric(user, deck)

    service = GradingService.for_user(user, body.model)
    target_model = service.model
    try:
        discuss_kwargs: dict = {
            "front": front,
            "back": sol_back,
            "user_answer": body.user_answer,
            "question": body.question,
            "history": [(t.role, t.text) for t in body.history],
            "reference_tests": ref_tests_str,
            "test_code": body.test_code,
            "execution_summary": body.execution_summary,
            "grade_summary": body.grade_summary,
            "allow_memory_edit": body.allow_memory_edit,
            "model": target_model,
            "allow_smaller_model": body.allow_smaller_model,
        }
        if body.allow_memory_edit:
            discuss_kwargs["card_memory"] = {
                "active_weaknesses": list(card.active_weaknesses or []),
                "mnemonic_vignette": card.mnemonic_vignette,
                "documentation": card.documentation,
            }
        if effective_rubric:
            discuss_kwargs["custom_rubric"] = effective_rubric
        res = await service.discuss_graded_answer(**discuss_kwargs)
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc

    applied: list[CardMemoryEditOut] = []
    previous_snap: CardMemorySnapshot | None = None
    current_snap: CardMemorySnapshot | None = None
    if body.allow_memory_edit and res.get("memory_updates"):
        applied, previous_snap, current_snap = _apply_card_memory_updates(
            card, res.get("memory_updates")
        )
        if applied:
            await db.commit()
            await db.refresh(card)
            current_snap = _snapshot_card_memory(card)

    return AnswerDiscussResponse(
        reply=res["reply"],
        model_used=res["model_used"],
        memory_edit_allowed=body.allow_memory_edit,
        memory_updates=applied,
        memory_previous=previous_snap,
        memory_current=current_snap,
    )


@router.post("/{card_id}/memory-restore", response_model=CardMemorySnapshot)
async def restore_card_memory(
    card_id: str,
    body: CardMemoryRestoreRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardMemorySnapshot:
    """Restores a card's memory fields to a prior snapshot (used by Undo in Answer Discussion)."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    card.active_weaknesses = [str(w).strip()[:300] for w in body.active_weaknesses if str(w).strip()][:20]
    card.mnemonic_vignette = body.mnemonic_vignette.strip()[:600] if body.mnemonic_vignette and body.mnemonic_vignette.strip() else None
    card.documentation = body.documentation.strip()[:12_000] if body.documentation and body.documentation.strip() else None
    await db.commit()
    await db.refresh(card)
    return _snapshot_card_memory(card)


@router.post("/{card_id}/weakness-hint", response_model=WeaknessHintResponse)
async def card_weakness_hint(
    card_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> WeaknessHintResponse:
    """Targeted hint addressing previous weaknesses on this card without spoiling the solution."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    note = card.note
    front, back = render(
        note.note_type.template_kind, note.field_values or {}, card.template_slot
    )

    if not card.active_weaknesses:
        return WeaknessHintResponse(
            hint="No prior weaknesses recorded for this card. Focus on recalling the core definitions and logic.",
            active_weaknesses=[],
            has_past_weaknesses=False,
        )

    if not user.llm_grading_consent:
        return WeaknessHintResponse(
            hint=f"Focus on your previous stumbling block: {card.active_weaknesses[0]}.",
            active_weaknesses=card.active_weaknesses,
            has_past_weaknesses=True,
        )

    service = GradingService.for_user(user)
    try:
        result = await service.generate_weakness_hint(
            front=front,
            back=back,
            active_weaknesses=card.active_weaknesses,
            model=service.model,
            allow_smaller_model=False,
        )
        return WeaknessHintResponse(
            hint=result["hint"],
            active_weaknesses=card.active_weaknesses,
            has_past_weaknesses=result.get("has_past_weaknesses", True),
        )
    except VramExhaustedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message or str(exc),
        ) from exc
    except GradingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


@router.post("/{card_id}/line-hint", response_model=SocraticLineHintResponse)
async def socratic_line_hint(
    card_id: str,
    body: SocraticLineHintRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> SocraticLineHintResponse:
    """Generate a targeted Socratic hint for the line of code currently active in the IDE.

    Grounded in the reference solution for that line and the student's previous code,
    without spoiling the solution or echoing code verbatim.
    """
    card = await _owned_card(db, user, parse_uuid(card_id))
    note = card.note
    front, back = render(
        note.note_type.template_kind, note.field_values or {}, card.template_slot
    )

    lines = body.code.split("\n")
    clamped_line = max(1, min(body.line_number, max(1, len(lines))))
    current_line_text = lines[clamped_line - 1] if clamped_line <= len(lines) else ""

    if not user.llm_grading_consent:
        return SocraticLineHintResponse(
            hint="Please enable LLM grading in Settings to receive Socratic line hints.",
            line_number=clamped_line,
            current_line_text=current_line_text,
            degraded=True,
            degraded_reason="consent_not_given",
        )

    service = GradingService.for_user(user, body.model)
    target_model = service.model
    try:
        result = await service.ask_socratic_line_hint(
            front=front,
            back=back,
            code=body.code,
            line_number=clamped_line,
            language=body.language,
            model=target_model,
            allow_smaller_model=False,
            test_code=body.test_code,
            execution_summary=body.execution_summary,
        )
        return SocraticLineHintResponse(
            hint=result["hint"],
            target_concept=result.get("target_concept"),
            line_number=result["line_number"],
            current_line_text=result["current_line_text"],
        )
    except VramExhaustedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message or str(exc),
        ) from exc
    except GradingUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        log.exception("socratic line hint failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="hint_generation_failed",
        ) from exc


# One confirm per card at a time. Two requests for the same card (a double
# click, a key repeat, two tabs) would otherwise both read the card before
# either wrote it, and schedule it twice from the same starting state.
_confirm_locks: weakref.WeakValueDictionary[uuid.UUID, asyncio.Lock] = weakref.WeakValueDictionary()

# Replies to confirms that carried a client_review_id, so a resend of the same
# attempt returns the first outcome instead of logging a second review.
_RECENT_CONFIRMS_MAX = 512
_recent_confirms: OrderedDict[tuple[uuid.UUID, str], ConfirmReviewResponse] = OrderedDict()


def _confirm_lock(card_id: uuid.UUID) -> asyncio.Lock:
    lock = _confirm_locks.get(card_id)
    if lock is None:
        lock = _confirm_locks[card_id] = asyncio.Lock()
    return lock


@router.post("/{card_id}/confirm", response_model=ConfirmReviewResponse)
async def confirm_review(
    card_id: str,
    body: ConfirmReviewRequest,
    background: BackgroundTasks,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmReviewResponse:
    cid = parse_uuid(card_id)
    replay_key = (user.id, body.client_review_id) if body.client_review_id else None
    async with _confirm_lock(cid):
        if replay_key and replay_key in _recent_confirms:
            return _recent_confirms[replay_key]
        response = await _confirm_review(cid, body, background, user, db)
        if replay_key:
            _recent_confirms[replay_key] = response
            while len(_recent_confirms) > _RECENT_CONFIRMS_MAX:
                _recent_confirms.popitem(last=False)
        return response


async def _confirm_review(
    cid: uuid.UUID,
    body: ConfirmReviewRequest,
    background: BackgroundTasks,
    user: User,
    db: AsyncSession,
) -> ConfirmReviewResponse:
    card = await _owned_card(db, user, cid)
    deck = await db.get(Deck, card.deck_id)
    now = datetime.now(UTC)

    # Computed against history only — called before this review's own row
    # exists, so the query never has to exclude its own result.
    stuck_alert = await stuck_service.check_stuck(
        db, user, final_grade=body.final_grade.value, latency_ms=body.latency_ms
    )

    outcome = await review_service.record_review(
        db,
        user,
        card,
        deck,
        grade=body.final_grade.value,
        reviewed_at=now,
        typed_answer=body.typed_answer,
        latency_ms=body.latency_ms,
        overridden=body.overridden,
        confidence=body.confidence,
        is_blitz=body.is_blitz,
        test_code=body.test_code,
        code_card=review_service.is_code_card(card, body.test_code),
    )
    leech_flagged = outcome.leech_flagged
    if leech_flagged and user.leech_remediation_opt_in and user.llm_grading_consent:
        background.add_task(leech_service.generate_remediation, card.id)

    await db.commit()
    await db.refresh(card)

    due = card.due if card.due.tzinfo else card.due.replace(tzinfo=UTC)
    background.add_task(
        sync_manager.broadcast_to_user,
        user.id,
        "CARD_REVIEWED",
        {
            "card_id": str(card.id),
            "deck_id": str(card.deck_id),
            "final_grade": body.final_grade.value,
            "state": card.state,
            "next_due": due.isoformat(),
            "new_stability": card.stability or 0.0,
            "new_difficulty": card.difficulty or 0.0,
            "lapse_count": card.lapse_count,
            "timestamp": now.isoformat(),
        },
    )

    auto_exceeded = bool(
        user.automaticity_threshold_ms
        and body.latency_ms
        and body.latency_ms > user.automaticity_threshold_ms
    )
    return ConfirmReviewResponse(
        next_due=due,
        new_stability=card.stability or 0.0,
        new_difficulty=card.difficulty or 0.0,
        state=card.state,
        interval_days=round((due - now).total_seconds() / 86400.0, 4),
        lapse_count=card.lapse_count,
        leech_flagged=leech_flagged,
        stuck_alert=(
            StuckAlertOut(
                reason=stuck_alert.reason,
                message=stuck_alert.message,
                suggested_break_minutes=stuck_alert.suggested_break_minutes,
            )
            if stuck_alert
            else None
        ),
        automaticity_exceeded=auto_exceeded,
    )


@router.post("/{card_id}/run-code")
async def run_card_code(
    card_id: str,
    body: RunReviewCodeRequest,
    user: User = Depends(code_runner_user),
    db: AsyncSession = Depends(get_db),
):
    """Runs the answer against sample or custom testcases in a child process (not a sandbox)."""
    cid = parse_uuid(card_id, "card_id")
    card = await _owned_card(db, user, cid)

    # Use custom test cases if provided, or pull test cases from note field_values
    fv = (card.note.field_values if card.note else None) or {}
    test_cases = body.custom_test_cases
    if not test_cases:
        test_cases = fv.get("test_cases") or []

    res = await run_code(
        code=body.code,
        test_cases=test_cases,
        language=body.language,
        test_code=body.test_code,
        timeout_sec=4.0,
        **_type_check_options(fv),
    )
    return res


# ── Neuroscience Review Operations ──────────────────────────────────────────


@router.post("/{card_id}/mutate-prompt", response_model=MutatePromptResponse)
async def mutate_card_prompt(
    card_id: str,
    body: MutatePromptRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> MutatePromptResponse:
    """Generates an orthogonal prompt variant for reconsolidation invariant generalization."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    try:
        orig_front, mutated, model = await neuro_service.mutate_prompt(
            db, user, card, mutation_type=body.mutation_type
        )
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc
    return MutatePromptResponse(
        card_id=str(card.id),
        original_front=orig_front,
        mutated_prompt=mutated,
        mutation_type=body.mutation_type,
        model_used=model,
    )


@router.post("/{card_id}/generate-mnemonic", response_model=GenerateMnemonicResponse)
async def generate_card_mnemonic(
    card_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> GenerateMnemonicResponse:
    """Synthesizes a bizarre, sensory-rich 2-sentence visual mnemonic vignette for this card."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    try:
        vignette, model = await neuro_service.generate_mnemonic_vignette(db, user, card)
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc
    return GenerateMnemonicResponse(
        card_id=str(card.id),
        mnemonic_vignette=vignette,
        model_used=model,
    )


@router.post("/{card_id}/predict", response_model=PretestPredictionResponse)
async def submit_pretest_prediction(
    card_id: str,
    body: PretestPredictionRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> PretestPredictionResponse:
    """Evaluates a learner's pre-test hypothesis and logs prediction error (RPE)."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    try:
        result = await neuro_service.evaluate_pretest_prediction(
            db, user, card, prediction=body.prediction, confidence=body.confidence
        )
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=getattr(exc, "message", str(exc)),
        ) from exc
    db.add(
        ReviewLog(
            card_id=card.id,
            final_grade="good" if result["is_accurate"] else "again",
            typed_answer=body.prediction,
            user_confidence=body.confidence,
            is_pretest_prediction=True,
            prediction_error_detected=result["high_confidence_error"],
        )
    )
    await db.commit()
    return PretestPredictionResponse(**result)

