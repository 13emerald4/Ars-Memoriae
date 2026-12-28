"""Review-cycle contract (§7.1) — the three types Review.tsx needs."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Grade(str, Enum):
    again = "again"
    hard = "hard"
    good = "good"
    easy = "easy"


class QueueItem(BaseModel):
    kind: str  # "card" | "extract"
    id: str
    deck_or_source_id: str
    front: str | None = None  # populated when kind == "card"
    # The card's reference answer, sent up front so "show answer" is a local
    # UI reveal rather than a round trip — grading (POST .../answer) is a
    # separate, LLM-backed opinion about a *typed* answer, not the only way
    # to learn what the card's back says.
    back: str | None = None
    extract_content: str | None = None  # populated when kind == "extract"
    priority: int
    # Beyond the §7.1 minimum, so the UI can label and route without a
    # second round-trip per item.
    effective_priority: float = 0
    deck_name: str | None = None
    source_title: str | None = None
    state: str | None = None
    template_kind: str | None = None
    grading_profile: str | None = None
    note_id: str | None = None
    # Populated for image-occlusion cards so the UI can draw the masks (Phase 4).
    occlusion: dict | None = None
    image: str | None = None
    back_image: str | None = None
    # Where this card's answer comes from in the uploaded document. Sent with
    # the card so the reveal can show the reading without a round trip.
    references: list[dict] = Field(default_factory=list)
    # Coding problem metadata for the LeetCode 50/50 Split IDE
    starter_code: str | None = None
    starter_tests: str | None = None
    reference_tests: str | None = None
    test_cases: list[dict] = Field(default_factory=list)
    time_complexity: str | None = None
    space_complexity: str | None = None
    edge_cases: list[str] = Field(default_factory=list)
    title: str | None = None
    difficulty: str | None = None
    category: str | None = None
    # Longitudinal Weakness Memory
    active_weaknesses: list[str] = Field(default_factory=list)
    weakness_history: list[dict] = Field(default_factory=list)
    failure_reminder: str | None = None
    # Thematic context, documentation & source documents
    deck_documentation: str | None = None
    deck_thematic_nature: str | None = None
    deck_source_documents: list[dict | str] = Field(default_factory=list)
    card_documentation: str | None = None
    card_thematic_nature: str | None = None
    card_source_documents: list[dict | str] = Field(default_factory=list)
    lexicon_glosses: list[dict] = Field(default_factory=list)
    position: int | None = None
    # Card Progression & Memory Metrics
    stability: float | None = None
    retrievability: float | None = None
    fsrs_difficulty: float | None = None
    last_grade: str | None = None
    review_count: int = 0
    lapses: int = 0
    # Neuroscience enhancements
    is_schema_checkpoint: bool = False
    spatial_x: float | None = None
    spatial_y: float | None = None
    spatial_locus: str | None = None
    mnemonic_vignette: str | None = None


class SessionSummary(BaseModel):
    """What GET /api/queue/session returns — the composed plan's shape, used to
    render the session header and the §3.1 guardrail notices."""

    counts: dict[str, int]
    caps: dict[str, int]
    budget_seconds: float
    notes: list[str] = Field(default_factory=list)
    items: list[QueueItem] = Field(default_factory=list)


class CodeScoreAxisSummary(BaseModel):
    latest: float | None = None
    previous: float | None = None
    best: float | None = None
    attempts: int = 0


class CodeScorePoint(BaseModel):
    graded_at: str
    solution_score: float | None = None
    tests_score: float | None = None


class CodeScoreHistory(BaseModel):
    """A code card's Solution and Tests percentages, tracked separately."""

    attempts: list[CodeScorePoint] = Field(default_factory=list)
    solution: CodeScoreAxisSummary = Field(default_factory=CodeScoreAxisSummary)
    tests: CodeScoreAxisSummary = Field(default_factory=CodeScoreAxisSummary)


class SubmitAnswerRequest(BaseModel):
    typed_answer: str = Field(max_length=100_000)
    test_code: str | None = Field(default=None, max_length=100_000)
    language: str | None = Field(default=None, max_length=64)
    latency_ms: int = Field(ge=0)
    model: str | None = Field(default=None, max_length=128)
    allow_smaller_model: bool = False

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)


class RunReviewCodeRequest(BaseModel):
    code: str
    test_code: str | None = None
    custom_test_cases: list[dict] = Field(default_factory=list)
    language: str = "python"


class SubmitAnswerResponse(BaseModel):
    suggested_grade: Grade
    # 0-100 correctness score — the primary grading feedback (§4.1). None in
    # manual/degraded mode, where there is no automated assessment to show.
    score: float | None = None
    confidence: float
    matched_points: list[str] = Field(default_factory=list)
    missed_points: list[str] = Field(default_factory=list)
    overlooked_phrases: list[str] = Field(default_factory=list)
    # Longitudinal Weakness Tracking
    weaknesses: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    persistent_weaknesses: list[str] = Field(default_factory=list)
    reasoning: str
    degraded_to_manual: bool = False  # true when §4.3 fallback triggered
    # §4.3 extras
    reference_answer: str = ""
    needs_confirmation: bool = False
    heuristic_overlap: float | None = None
    model_used: str | None = None
    cached: bool = False
    degraded_reason: str | None = None
    # Informational only — response time never factors into the grade (§4.1).
    latency_note: str | None = None
    # Memory Athlete / Automaticity Latency Thresholding (§Feature 4)
    automaticity_exceeded: bool = False
    automaticity_threshold_ms: int | None = None
    automaticity_note: str | None = None
    # VRAM / Memory Constraint Interactivity
    vram_constrained: bool = False
    failed_model: str | None = None
    fallback_model: str | None = None
    available_fallback_models: list[str] = Field(default_factory=list)
    # Independent grading axes for coding cards (Solution vs Unit Tests)
    solution_score: float | None = None
    solution_grade: Grade | None = None
    solution_reasoning: str | None = None
    solution_matched_points: list[str] = Field(default_factory=list)
    solution_missed_points: list[str] = Field(default_factory=list)
    tests_score: float | None = None
    tests_grade: Grade | None = None
    tests_reasoning: str | None = None
    tests_matched_points: list[str] = Field(default_factory=list)
    tests_missed_points: list[str] = Field(default_factory=list)
    tests_skipped_reason: str | None = None
    # Code cards: each part's own record across attempts (no blended number).
    code_score_history: CodeScoreHistory | None = None
    # Active grading standard + optional Socratic devil's-advocate challenge.
    grading_standard: str | None = None
    socratic_followup: str | None = None


class WeaknessHintResponse(BaseModel):
    hint: str
    active_weaknesses: list[str] = Field(default_factory=list)
    has_past_weaknesses: bool = False


class LessonOut(BaseModel):
    """Learn & Practice: what to teach before this card's question."""

    # False only when the card has no citations to teach from — the mode is
    # built on the document-import path's references.
    available: bool
    # Why the lesson is absent, or why it fell back to the raw source.
    reason: str | None = None
    body: str = ""
    key_points: list[str] = Field(default_factory=list)
    # False when the body is the cited passage verbatim rather than a written
    # lesson, so the UI can label it honestly.
    generated: bool = False
    model_used: str | None = None
    cached: bool = False
    citations: list[dict] = Field(default_factory=list)
    difficulty: str = "medium"
    available_difficulties: list[str] = Field(default_factory=list)
    variants: dict[str, dict] = Field(default_factory=dict)
    is_temporary: bool = False


class RegenerateLessonRequest(BaseModel):
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    model: str | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)


class SocraticTurn(BaseModel):
    role: str  # "guide" | "student"
    text: str = Field(max_length=1000)


class SocraticRequest(BaseModel):
    """The conversation so far, plus whatever the student just typed. Empty
    `message` on an empty `history` means "just started — ask an opener"."""

    history: list[SocraticTurn] = Field(default_factory=list, max_length=20)
    message: str = Field(default="", max_length=1000)
    model: str | None = None
    allow_smaller_model: bool = False
    user_code: str | None = None
    test_code: str | None = None
    execution_summary: str | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)


class SocraticResponse(BaseModel):
    message: str
    on_track: bool = False
    degraded: bool = False
    degraded_reason: str | None = None
    model_used: str | None = None
    vram_constrained: bool = False
    failed_model: str | None = None
    fallback_model: str | None = None
    available_fallback_models: list[str] = Field(default_factory=list)
    # Independent grading axes for coding cards (Solution vs Unit Tests)
    solution_score: float | None = None
    solution_grade: Grade | None = None
    solution_reasoning: str | None = None
    solution_matched_points: list[str] = Field(default_factory=list)
    solution_missed_points: list[str] = Field(default_factory=list)
    tests_score: float | None = None
    tests_grade: Grade | None = None
    tests_reasoning: str | None = None
    tests_matched_points: list[str] = Field(default_factory=list)
    tests_missed_points: list[str] = Field(default_factory=list)
    tests_skipped_reason: str | None = None


class SocraticLineHintRequest(BaseModel):
    code: str
    line_number: int
    language: str = "typescript"
    test_code: str | None = None
    execution_summary: str | None = None
    model: str | None = None
    allow_smaller_model: bool = False

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)


class SocraticLineHintResponse(BaseModel):
    hint: str
    target_concept: str | None = None
    line_number: int
    current_line_text: str
    degraded: bool = False
    degraded_reason: str | None = None


class AnswerDiscussTurn(BaseModel):
    role: Literal["student", "assistant"]
    text: str = Field(max_length=4000)


class CardMemorySnapshot(BaseModel):
    """Editable long-term memory/hint fields stored on a Card."""

    active_weaknesses: list[str] = Field(default_factory=list)
    mnemonic_vignette: str | None = None
    documentation: str | None = None


class CardMemoryEditOut(BaseModel):
    field: Literal["active_weaknesses", "mnemonic_vignette", "documentation"]
    action: str
    summary: str


class CardMemoryRestoreRequest(BaseModel):
    """Restores a card's memory fields to a previous snapshot (Undo)."""

    active_weaknesses: list[str] = Field(default_factory=list, max_length=50)
    mnemonic_vignette: str | None = Field(default=None, max_length=2000)
    documentation: str | None = Field(default=None, max_length=20_000)


class AnswerDiscussRequest(BaseModel):
    """Post-grading interactive Q&A about a submitted answer, tests, and score."""

    question: str = Field(min_length=1, max_length=2000)
    history: list[AnswerDiscussTurn] = Field(default_factory=list, max_length=24)
    user_answer: str = Field(default="", max_length=12000)
    test_code: str | None = Field(default=None, max_length=12000)
    execution_summary: str | None = Field(default=None, max_length=4000)
    grade_summary: dict | None = None
    model: str | None = None
    allow_smaller_model: bool = False
    allow_memory_edit: bool = False

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)


class AnswerDiscussResponse(BaseModel):
    reply: str
    model_used: str | None = None
    degraded: bool = False
    degraded_reason: str | None = None
    memory_edit_allowed: bool = False
    memory_updates: list[CardMemoryEditOut] = Field(default_factory=list)
    memory_previous: CardMemorySnapshot | None = None
    memory_current: CardMemorySnapshot | None = None


class ConfirmReviewRequest(BaseModel):
    final_grade: Grade
    overridden: bool = False
    typed_answer: str | None = None
    latency_ms: int | None = None
    confidence: int | None = Field(default=None, ge=1, le=4)
    is_blitz: bool = False
    # A code card's Tests buffer, as graded. Locates the grading result (keyed
    # on answer + tests) so the review log keeps both axes' verdicts.
    test_code: str | None = None
    # One id per attempt at a card, chosen by the client. A confirm resent
    # with the same id (double click, retry after a dropped reply) gets the
    # first outcome back instead of recording a second review.
    client_review_id: str | None = Field(default=None, min_length=8, max_length=64)


class StuckAlertOut(BaseModel):
    """A real-time nudge that this stretch is going badly (§ Stuck-state
    detector) — accuracy or per-answer time crossing a line, not a per-card
    verdict like leech flagging."""

    reason: str  # "accuracy" | "latency"
    message: str
    suggested_break_minutes: int


class ConfirmReviewResponse(BaseModel):
    next_due: datetime
    new_stability: float
    new_difficulty: float
    state: str
    interval_days: float
    lapse_count: int
    leech_flagged: bool = False
    stuck_alert: StuckAlertOut | None = None
    automaticity_exceeded: bool = False


# ── Neuroscience Enhancement Schemas ───────────────────────────────────────────


class MutatePromptRequest(BaseModel):
    mutation_type: str = "counterfactual"  # "counterfactual", "scenario", "adversarial", "perspective"


class MutatePromptResponse(BaseModel):
    card_id: str
    original_front: str
    mutated_prompt: str
    mutation_type: str
    model_used: str | None = None


class GenerateMnemonicResponse(BaseModel):
    card_id: str
    mnemonic_vignette: str
    model_used: str | None = None


class PretestPredictionRequest(BaseModel):
    prediction: str
    confidence: int = Field(ge=1, le=4)  # 1: Wild guess to 4: Solid certainty


class PretestPredictionResponse(BaseModel):
    card_id: str
    prediction: str
    reference_answer: str
    confidence: int
    is_accurate: bool
    feedback: str
    high_confidence_error: bool


class ContrastDrillResponse(BaseModel):
    pair_id: str
    concept_a_title: str
    concept_b_title: str
    front_a: str
    back_a: str
    front_b: str
    back_b: str
    discriminative_challenge: str
    key_distinction: str
    divergent_conditions: list[dict] = Field(default_factory=list)

