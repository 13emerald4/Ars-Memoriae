"""Separate Solution and Tests score tracking for code cards.

A code card is graded on two independent parts. Their percentages are kept
apart here, attempt by attempt, so each part has its own record (latest,
previous, best, history) rather than one blended number.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeGradeAttempt

# How many recent attempts a tracker shows; the query never reads more.
HISTORY_LIMIT = 30


def record_attempt(
    db: AsyncSession,
    card_id: uuid.UUID,
    *,
    solution_score: float | None,
    tests_score: float | None,
    model_used: str | None,
) -> None:
    """Adds one attempt to the session; the caller commits."""
    if solution_score is None and tests_score is None:
        return
    db.add(
        CodeGradeAttempt(
            card_id=card_id,
            solution_score=solution_score,
            tests_score=tests_score,
            model_used=model_used,
        )
    )


def _axis_summary(points: list[dict], key: str) -> dict:
    values = [p[key] for p in points if p[key] is not None]
    return {
        "latest": values[-1] if values else None,
        "previous": values[-2] if len(values) > 1 else None,
        "best": max(values) if values else None,
        "attempts": len(values),
    }


async def score_history(db: AsyncSession, card_id: uuid.UUID) -> dict:
    """The card's recent attempts, oldest first, plus a summary per part."""
    rows = (
        await db.scalars(
            select(CodeGradeAttempt)
            .where(CodeGradeAttempt.card_id == card_id)
            .order_by(CodeGradeAttempt.graded_at.desc(), CodeGradeAttempt.id.desc())
            .limit(HISTORY_LIMIT)
        )
    ).all()
    points = [
        {
            "graded_at": row.graded_at.isoformat(),
            "solution_score": row.solution_score,
            "tests_score": row.tests_score,
        }
        for row in reversed(rows)
    ]
    return {
        "attempts": points,
        "solution": _axis_summary(points, "solution_score"),
        "tests": _axis_summary(points, "tests_score"),
    }
