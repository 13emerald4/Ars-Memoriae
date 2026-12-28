"""Schemas for the real-time Antigravity IDE bridge."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.review import Grade


class IdeContextSyncIn(BaseModel):
    """Live state snapshot pushed by the active browser Review tab."""

    kind: Literal["card", "extract", "none"] = "none"
    card_id: str | None = Field(default=None, max_length=64)
    extract_id: str | None = Field(default=None, max_length=64)
    deck_id: str | None = Field(default=None, max_length=64)
    deck_name: str | None = Field(default=None, max_length=512)
    url: str | None = Field(default=None, max_length=2048)
    revealed: bool = False
    front: str | None = Field(default=None, max_length=100_000)
    back: str | None = Field(default=None, max_length=100_000)
    is_code_card: bool = False
    language: str | None = Field(default=None, max_length=64)
    starter_code: str | None = Field(default=None, max_length=100_000)
    starter_tests: str | None = Field(default=None, max_length=100_000)
    reference_tests: str | None = Field(default=None, max_length=100_000)
    typed_answer: str = Field(default="", max_length=100_000)
    test_code: str = Field(default="", max_length=100_000)
    active_editor_tab: str | None = Field(default=None, max_length=64)
    cursor_line: int | None = Field(default=None, ge=0)
    highlighted_text: str | None = Field(default=None, max_length=32_000)
    highlight_context: str | None = Field(default=None, max_length=32_000)
    highlight_source: str | None = Field(default=None, max_length=256)
    code_run_result: dict[str, Any] | None = None
    grading_result: dict[str, Any] | None = None
    guide_history: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    discuss_history: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    qa_history: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    lesson_summary: str | None = Field(default=None, max_length=50_000)
    active_weaknesses: list[str] = Field(default_factory=list, max_length=50)
    pending_request: str | None = Field(default=None, max_length=16_000)


class IdeFeedbackIn(BaseModel):
    """Grading, explanation, or Socratic reply pushed from Antigravity IDE to the browser."""

    card_id: str
    kind: Literal["grade", "discuss", "socratic_hint", "explanation"] = "grade"
    score: int | None = Field(default=None, ge=0, le=100)
    suggested_grade: Grade | None = None
    reasoning: str | None = None
    matched_points: list[str] = Field(default_factory=list)
    missed_points: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    solution_score: int | None = Field(default=None, ge=0, le=100)
    solution_reasoning: str | None = None
    solution_matched_points: list[str] = Field(default_factory=list)
    solution_missed_points: list[str] = Field(default_factory=list)
    tests_score: int | None = Field(default=None, ge=0, le=100)
    tests_reasoning: str | None = None
    tests_matched_points: list[str] = Field(default_factory=list)
    tests_missed_points: list[str] = Field(default_factory=list)
    socratic_followup: str | None = None
    question: str | None = None
    reply_markdown: str | None = None
    reveal: bool = True
    model_used: str = "antigravity-ide"


class IdeConfirmIn(BaseModel):
    """Records an FSRS review grade directly from Antigravity IDE."""

    card_id: str
    final_grade: Grade
    overridden: bool = False
    typed_answer: str | None = None
    test_code: str | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    confidence: int | None = Field(default=None, ge=1, le=4)
    advance: bool = True


class NeovimOpenIn(BaseModel):
    """Request to open the current IDE buffer in a local Neovim terminal."""

    code: str = Field(default="", max_length=200_000)
    language: str = Field(default="python", max_length=32)
    title: str | None = Field(default=None, max_length=120)

