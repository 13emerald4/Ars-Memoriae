"""Real-time Antigravity IDE bridge router.

Syncs the active browser review card, highlight, typed answer/code, and LLM
histories so Antigravity IDE can answer questions in real time and push grades
or explanations back to the open browser tab.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.netutil import is_local_request
from app.core.security import SCOPE_FULL, decode_token
from app.db import get_db
from app.models import Deck, Extract, User
from app.routers.deps import (
    bearer,
    current_user,
    parse_uuid,
    token_scope,
    user_for_claims,
)
from app.routers.deps import (
    owned_card as _owned_card,
)
from app.routers.deps import (
    owned_extract as _owned_extract_pair,
)
from app.schemas.ide import IdeConfirmIn, IdeContextSyncIn, IdeFeedbackIn, NeovimOpenIn
from app.services.neovim_service import neovim_service
from app.schemas.review import ConfirmReviewResponse, Grade, StuckAlertOut
from app.services import leech_service, review_service, stuck_service
from app.services.grading_service import grade_for_score
from app.services.ide_bridge_service import ide_bridge_service
from app.services.question_format_service import split_solution_and_reference_tests
from app.services.rendering import render, select_grading_profile
from app.services.sync_service import sync_manager

router = APIRouter(prefix="/api/ide", tags=["ide-bridge"])


async def _ide_caller(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    bridge_token: str | None = Header(default=None, alias="X-IDE-Bridge-Token"),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Allows either a signed-in user JWT or a local-only IDE bridge token."""
    if creds is not None:
        claims = decode_token(creds.credentials)
        user = await user_for_claims(db, claims)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
        if claims is not None:
            request.state.token_scope = claims.scope
        return user

    if bridge_token and is_local_request(request) and settings.ide_bridge_enabled:
        if not ide_bridge_service.verify_bridge_token(bridge_token):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid IDE bridge token")
        uid = await ide_bridge_service.get_local_user_id()
        if uid is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "no active local review session has synced yet",
            )
        user = await db.get(User, uid)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "active local user not found")
        request.state.token_scope = SCOPE_FULL
        return user

    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing credentials")


async def _owned_extract(db: AsyncSession, user: User, extract_id: uuid.UUID) -> Extract:
    extract, _source = await _owned_extract_pair(db, user, extract_id)
    return extract


def _is_local_full_session(request: Request) -> bool:
    return is_local_request(request) and token_scope(request) == SCOPE_FULL


@router.put("/context")
async def sync_live_context(
    body: IdeContextSyncIn,
    request: Request,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Called by the browser Review view to publish current card, highlight, and draft state."""
    payload = body.model_dump()

    if body.card_id:
        card = await _owned_card(db, user, parse_uuid(body.card_id, "card_id"))
        note = card.note
        fv = note.field_values or {}
        front, back = render(note.note_type.template_kind, fv, card.template_slot)
        if not payload.get("front"):
            payload["front"] = front
        if not payload.get("back"):
            payload["back"] = back
        if not payload.get("deck_id"):
            payload["deck_id"] = str(card.deck_id)
        if not payload.get("active_weaknesses"):
            payload["active_weaknesses"] = list(card.active_weaknesses or [])
        if not payload.get("starter_code") and fv.get("starter_code"):
            payload["starter_code"] = str(fv.get("starter_code"))
        if not payload.get("starter_tests") and fv.get("starter_tests"):
            payload["starter_tests"] = str(fv.get("starter_tests"))
        if not payload.get("reference_tests") and fv.get("reference_tests"):
            payload["reference_tests"] = str(fv.get("reference_tests"))
    elif body.extract_id:
        await _owned_extract(db, user, parse_uuid(body.extract_id, "extract_id"))

    snapshot = await ide_bridge_service.update_context(
        user.id,
        user.email,
        payload,
        persist_local_file=_is_local_full_session(request),
    )
    return {"status": "ok", "updated_at": snapshot["updated_at"]}


@router.get("/context")
async def get_live_context(user: User = Depends(_ide_caller)) -> dict[str, Any]:
    """Returns the latest live card, highlight, draft, and LLM state for the active user."""
    snapshot = await ide_bridge_service.get_context(user.id)
    if snapshot is None:
        return {"kind": "none", "user_id": str(user.id), "user_email": user.email}
    return snapshot


@router.post("/feedback")
async def push_ide_feedback(
    body: IdeFeedbackIn,
    request: Request,
    user: User = Depends(_ide_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Pushes an Antigravity IDE grade, explanation, or Socratic hint back to the browser."""
    cid = parse_uuid(body.card_id, "card_id")
    card = await _owned_card(db, user, cid)
    note = card.note
    fv = note.field_values or {}
    _, back = render(note.note_type.template_kind, fv, card.template_slot)
    profile = select_grading_profile(note.note_type.grading_profile, note.note_type.template_kind)
    is_code_card = bool(
        profile == "math_code"
        or fv.get("starter_code")
        or fv.get("starter_tests")
        or fv.get("reference_tests")
        or (isinstance(fv.get("test_cases"), list) and len(fv.get("test_cases")) > 0)
    )
    if is_code_card:
        sol_back, _ = split_solution_and_reference_tests(
            back, str(fv.get("reference_tests") or "").strip() or None, is_code=True
        )
        reference_answer = sol_back.strip() or back
    else:
        reference_answer = back

    now_iso = datetime.now(UTC).isoformat()
    payload: dict[str, Any] = {
        "card_id": str(card.id),
        "kind": body.kind,
        "model_used": body.model_used,
        "timestamp": now_iso,
        "reveal": body.reveal,
    }

    if body.kind == "grade":
        score = body.score
        if score is None and body.solution_score is not None and body.tests_score is not None:
            score = min(body.solution_score, body.tests_score)
        elif score is None and body.solution_score is not None:
            score = body.solution_score
        elif score is None and body.tests_score is not None:
            score = body.tests_score

        suggested = body.suggested_grade or (
            Grade(grade_for_score(score)) if score is not None else Grade.good
        )
        sol_grade = (
            Grade(grade_for_score(body.solution_score)) if body.solution_score is not None else None
        )
        tst_grade = Grade(grade_for_score(body.tests_score)) if body.tests_score is not None else None

        grade_result = {
            "suggested_grade": suggested.value,
            "score": score,
            "confidence": 1.0,
            "matched_points": body.matched_points,
            "missed_points": body.missed_points,
            "weaknesses": body.weaknesses,
            "improvements": body.improvements,
            "reasoning": body.reasoning or body.reply_markdown or "",
            "degraded_to_manual": False,
            "reference_answer": reference_answer,
            "needs_confirmation": False,
            "heuristic_overlap": None,
            "model_used": body.model_used,
            "cached": False,
            "degraded_reason": None,
            "latency_note": None,
            "solution_score": body.solution_score,
            "solution_grade": sol_grade.value if sol_grade else None,
            "solution_reasoning": body.solution_reasoning,
            "solution_matched_points": body.solution_matched_points,
            "solution_missed_points": body.solution_missed_points,
            "tests_score": body.tests_score,
            "tests_grade": tst_grade.value if tst_grade else None,
            "tests_reasoning": body.tests_reasoning,
            "tests_matched_points": body.tests_matched_points,
            "tests_missed_points": body.tests_missed_points,
            "grading_standard": "antigravity-ide",
            "socratic_followup": body.socratic_followup,
        }
        payload["result"] = grade_result
        await ide_bridge_service.patch_context(
            user.id,
            {"grading_result": grade_result, "pending_request": None},
            persist_local_file=_is_local_full_session(request),
        )
    else:
        payload["question"] = body.question
        payload["reply_markdown"] = body.reply_markdown or body.reasoning or ""
        await ide_bridge_service.patch_context(
            user.id,
            {"pending_request": None},
            persist_local_file=_is_local_full_session(request),
        )

    delivered = await sync_manager.broadcast_to_user(user.id, "IDE_FEEDBACK", payload)
    return {"status": "ok", "delivered_sockets": delivered, "payload": payload}


@router.post("/confirm", response_model=ConfirmReviewResponse)
async def confirm_from_ide(
    body: IdeConfirmIn,
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(_ide_caller),
    db: AsyncSession = Depends(get_db),
) -> ConfirmReviewResponse:
    """Records a review grade from Antigravity IDE through `review_service.record_review`."""
    cid = parse_uuid(body.card_id, "card_id")
    card = await _owned_card(db, user, cid)
    deck = await db.get(Deck, card.deck_id)
    now = datetime.now(UTC)

    snapshot = await ide_bridge_service.get_context(user.id)
    typed_answer = body.typed_answer
    test_code = body.test_code
    if snapshot and snapshot.get("card_id") == str(card.id):
        if typed_answer is None:
            typed_answer = snapshot.get("typed_answer") or None
        if test_code is None:
            test_code = snapshot.get("test_code") or None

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
        typed_answer=typed_answer,
        latency_ms=body.latency_ms,
        overridden=body.overridden,
        confidence=body.confidence,
        is_blitz=False,
        test_code=test_code,
        code_card=review_service.is_code_card(card, test_code),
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
            "source": "ide",
            "advance": body.advance,
        },
    )
    await ide_bridge_service.patch_context(
        user.id,
        {"pending_request": None},
        persist_local_file=_is_local_full_session(request),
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


def _require_local_neovim_access(request: Request) -> None:
    if not _is_local_full_session(request):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Launching local Neovim is only available from localhost with a full session.",
        )


@router.get("/neovim/status")
async def neovim_status(
    request: Request,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Reports whether local nvim.exe is available on this host."""
    if not _is_local_full_session(request):
        return {"available": False, "executable": None, "version": None, "active_sessions": 0}
    return neovim_service.status(user.id)


@router.post("/neovim/open")
async def open_in_neovim(
    body: NeovimOpenIn,
    request: Request,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Opens the current code buffer in a local Neovim terminal window."""
    _require_local_neovim_access(request)
    try:
        session = neovim_service.open_buffer(
            user_id=user.id,
            code=body.code,
            language=body.language,
            title=body.title,
        )
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {
        "session_id": session.session_id,
        "file_path": str(session.file_path),
        "opened_with": session.opened_with,
        "language": session.language,
    }


@router.get("/neovim/sessions/{session_id}")
async def sync_from_neovim(
    session_id: str,
    request: Request,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Reads the latest saved buffer content from an active local Neovim session."""
    _require_local_neovim_access(request)
    data = neovim_service.read_session(user.id, session_id)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Neovim session not found")
    return data


@router.delete("/neovim/sessions/{session_id}")
async def close_neovim_session(
    session_id: str,
    request: Request,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Closes tracking for a local Neovim session and cleans up its temp file."""
    _require_local_neovim_access(request)
    removed = neovim_service.close_session(user.id, session_id)
    if not removed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Neovim session not found")
    return {"closed": True}
