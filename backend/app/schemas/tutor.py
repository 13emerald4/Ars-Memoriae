"""Pydantic schemas for the Jane Street Socratic Tutor API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TutorSubskillOut(BaseModel):
    id: str
    title: str
    card_id: str | None = None
    branch_index: int = 0
    level: int = 0
    level_label: str = "unaware"
    checks_passed: int = 0
    unprompted_checks: int = 0
    edge_case_passed: bool = False
    consecutive_misses: int = 0
    needs_retest: bool = False
    misconceptions: list[str] = Field(default_factory=list)
    last_tested_turn: int = 0


class TutorBranchOut(BaseModel):
    index: int
    title: str
    subskill_ids: list[str] = Field(default_factory=list)


class TutorMessageOut(BaseModel):
    role: Literal["tutor", "student", "system"]
    text: str
    phase: str
    subskill_id: str | None = None
    turn_mode: str | None = None
    verdict: str | None = None
    misconception: str | None = None
    created_at: str


class TutorTurnMeta(BaseModel):
    command: str | None = None
    verdict: str | None = None
    leveled_up: bool = False
    leveled_down: bool = False
    weakness_recorded: str | None = None
    weakness_card_id: str | None = None
    turn_mode: str | None = None


class TutorCreateIn(BaseModel):
    deck_id: str | None = None
    card_id: str | None = None
    target_level: Literal[4, 5] = 4
    branch_index: int = Field(default=0, ge=0)
    model: str | None = None
    resume_state: str | None = None
    skip_diagnostic: bool = False
    reuse_active: bool = True


class TutorTurnIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=12000)
    user_code: str | None = Field(default=None, max_length=30000)
    model: str | None = None


class TutorPatchIn(BaseModel):
    current_subskill_id: str | None = None
    active_branch_index: int | None = Field(default=None, ge=0)
    target_level: Literal[4, 5] | None = None
    difficulty_bias: int | None = Field(default=None, ge=-2, le=2)


class TutorSessionSummary(BaseModel):
    id: str
    scope: Literal["deck", "card"]
    deck_id: str | None = None
    card_id: str | None = None
    topic: str
    target_level: int
    phase: str
    active_branch_index: int
    overall_progress_pct: int
    branch_progress_pct: int
    subskill_count: int
    turn_count: int
    model_used: str | None = None
    created_at: datetime
    updated_at: datetime


class TutorSessionOut(TutorSessionSummary):
    difficulty_bias: int
    branches: list[TutorBranchOut]
    subskills: list[TutorSubskillOut]
    current_subskill_id: str | None = None
    awaiting_devils_advocate: bool = False
    messages: list[TutorMessageOut]
    skill_map_ascii: str
    last_turn_meta: TutorTurnMeta | None = None
