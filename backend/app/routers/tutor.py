"""Jane Street Socratic Tutor API routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import TutorSession, User
from app.routers.deps import current_user, parse_uuid
from app.schemas.tutor import (
    TutorCreateIn,
    TutorPatchIn,
    TutorSessionOut,
    TutorSessionSummary,
    TutorTurnIn,
)
from app.services import tutor_service
from app.services.grading_service import GradingUnavailable

router = APIRouter(prefix="/api/tutor", tags=["tutor"])


async def _load_user_session(
    db: AsyncSession, user: User, session_id: uuid.UUID
) -> TutorSession:
    row = await db.execute(
        select(TutorSession).where(
            TutorSession.id == session_id,
            TutorSession.user_id == user.id,
        )
    )
    session = row.scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tutor session not found")
    return session


@router.post("/sessions", response_model=TutorSessionOut, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: TutorCreateIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        session = await tutor_service.create_or_resume_session(
            db,
            user,
            deck_id=body.deck_id,
            card_id=body.card_id,
            target_level=body.target_level,
            branch_index=body.branch_index,
            model=body.model,
            resume_state=body.resume_state,
            skip_diagnostic=body.skip_diagnostic,
            reuse_active=body.reuse_active,
        )
    except GradingUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    await db.commit()
    return tutor_service.serialize_session_out(session)


@router.get("/sessions", response_model=list[TutorSessionSummary])
async def list_sessions(
    deck_id: str | None = Query(default=None),
    card_id: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(TutorSession).where(TutorSession.user_id == user.id)
    if deck_id:
        stmt = stmt.where(TutorSession.deck_id == parse_uuid(deck_id, "deck_id"))
    if card_id:
        stmt = stmt.where(TutorSession.card_id == parse_uuid(card_id, "card_id"))
    if scope in {"deck", "card"}:
        stmt = stmt.where(TutorSession.scope == scope)
    stmt = stmt.order_by(TutorSession.updated_at.desc()).limit(50)
    rows = (await db.execute(stmt)).scalars().all()
    return [tutor_service.serialize_session_summary(s) for s in rows]


@router.get("/sessions/{session_id}", response_model=TutorSessionOut)
async def get_session(
    session_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await _load_user_session(db, user, parse_uuid(session_id, "session_id"))
    return tutor_service.serialize_session_out(session)


@router.post("/sessions/{session_id}/turn", response_model=TutorSessionOut)
async def post_turn(
    session_id: str,
    body: TutorTurnIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await _load_user_session(db, user, parse_uuid(session_id, "session_id"))
    try:
        updated, meta = await tutor_service.process_tutor_turn(
            db,
            user,
            session,
            message=body.message,
            user_code=body.user_code,
            model=body.model,
        )
    except GradingUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    await db.commit()
    return tutor_service.serialize_session_out(updated, last_turn_meta=meta)


@router.patch("/sessions/{session_id}", response_model=TutorSessionOut)
async def patch_session(
    session_id: str,
    body: TutorPatchIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await _load_user_session(db, user, parse_uuid(session_id, "session_id"))
    updated = await tutor_service.patch_session(
        db,
        session,
        current_subskill_id=body.current_subskill_id,
        active_branch_index=body.active_branch_index,
        target_level=body.target_level,
        difficulty_bias=body.difficulty_bias,
    )
    await db.commit()
    return tutor_service.serialize_session_out(updated)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await _load_user_session(db, user, parse_uuid(session_id, "session_id"))
    await db.delete(session)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
