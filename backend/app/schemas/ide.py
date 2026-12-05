"""Schemas for the real-time Antigravity IDE bridge."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.review import Grade


class IdeContextSyncIn(BaseModel):
    """Live state snapshot pushed by the active browser Review tab."""

    kind: Literal["card", "extract", "none"] = "none"
    card_id: str | None = None
    extract_id: str | None = None
    deck_id: str | None = None
    deck_name: str | None = None
    url: str | None = None
    revealed: bool = False
    front: str | None = None
    back: str | None = None
    is_code_card: bool = False
    language: str | None = None
    starter_code: str | None = None
    starter_tests: str | None = None
    reference_tests: str | None = None
    typed_answer: str = ""
    test_code: str = ""
    active_editor_tab: str | None = None
    cursor_line: int | None = None
    highlighted_text: str | None = None
    highlight_context: str | None = None
    highlight_source: str | None = None
    code_run_result: dict[str, Any] | None = None
    grading_result: dict[str, Any] | None = None
    guide_history: list[dict[str, Any]] = Field(default_factory=list)
    discuss_history: list[dict[str, Any]] = Field(default_factory=list)
    qa_history: list[dict[str, Any]] = Field(default_factory=list)
    lesson_summary: str | None = None
    active_weaknesses: list[str] = Field(default_factory=list)
    pending_request: str | None = None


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
