"""Auth, settings, deck/note/card CRUD, IR, import and stats schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.review import CodeScoreHistory

# ── auth & settings ─────────────────────────────────────────────────────────


# scrypt's cost grows with input length; an unbounded password is a cheap way
# to make the server burn CPU.
MAX_PASSWORD_LENGTH = 1024



class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=MAX_PASSWORD_LENGTH)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(min_length=8, max_length=MAX_PASSWORD_LENGTH)


class RegistrationStatus(BaseModel):
    open: bool


class PairingTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    scope: str
    expires_in: int


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: str
    email: str
    desired_retention: float
    grading_model: str
    queue_time_budget_minutes: int
    leech_remediation_opt_in: bool
    daily_new_limit: int
    daily_review_limit: int
    backlog_spread_days: int
    leech_threshold: int
    llm_grading_consent: bool
    fsrs_optimized_at: datetime | None = None
    grading_bias: float = 0.0
    automaticity_threshold_ms: int | None = 3000
    target_event_date: datetime | None = None
    target_event_title: str | None = None
    peak_retention_target: float | None = 0.95
    show_pre_leetcode: bool = False
    show_code_lab: bool = False
    show_thematic_context: bool = True
    tutorial_completed: bool = False
    timezone: str | None = None
    # Neuroscience enhancements
    enable_schema_checkpoints: bool = True
    enable_prompt_mutation: bool = False
    enable_prediction_mode: bool = False
    grading_standard: str = "standard"
    grading_rubric: str | None = None
    can_use_antigravity: bool = False


class GradingStandardPresetOut(BaseModel):
    id: str
    name: str
    summary: str
    rubric_text: str


class UserUpdate(BaseModel):
    desired_retention: float | None = Field(default=None, ge=0.7, le=0.99)
    grading_model: str | None = None
    grading_standard: Literal["standard", "jane_street_socratic", "custom"] | None = None
    grading_rubric: str | None = Field(default=None, max_length=4000)
    queue_time_budget_minutes: int | None = Field(default=None, ge=1, le=600)

    @field_validator("grading_model")
    @classmethod
    def validate_grading_model(cls, v: str | None) -> str | None:
        from app.services.grading_service import validate_grading_model_name

        return validate_grading_model_name(v)

    leech_remediation_opt_in: bool | None = None
    daily_new_limit: int | None = Field(default=None, ge=0, le=9999)
    daily_review_limit: int | None = Field(default=None, ge=0, le=99999)
    backlog_spread_days: int | None = Field(default=None, ge=1, le=60)
    leech_threshold: int | None = Field(default=None, ge=2, le=100)
    llm_grading_consent: bool | None = None
    automaticity_threshold_ms: int | None = Field(default=None, ge=500, le=30000)
    target_event_date: datetime | None = None
    target_event_title: str | None = None
    peak_retention_target: float | None = Field(default=None, ge=0.7, le=0.99)
    show_pre_leetcode: bool | None = None
    show_code_lab: bool | None = None
    show_thematic_context: bool | None = None
    tutorial_completed: bool | None = None
    enable_schema_checkpoints: bool | None = None
    enable_prompt_mutation: bool | None = None
    enable_prediction_mode: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str | None) -> str | None:
        if v is not None:
            from app.core.timeutil import is_valid_timezone

            if not is_valid_timezone(v):
                raise ValueError(f"unknown timezone '{v}'; use an IANA name like America/Vancouver")
        return v


class QueueConfigOut(BaseModel):
    review_weight: float
    new_weight: float
    ir_weight: float
    seconds_per_review: float
    seconds_per_ir_extract: float


class QueueConfigUpdate(BaseModel):
    review_weight: float | None = Field(default=None, ge=0, le=1)
    new_weight: float | None = Field(default=None, ge=0, le=1)
    ir_weight: float | None = Field(default=None, ge=0, le=1)
    seconds_per_review: float | None = Field(default=None, gt=0, le=600)
    seconds_per_ir_extract: float | None = Field(default=None, gt=0, le=3600)


# ── decks / notes / cards ───────────────────────────────────────────────────


class DeckCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    parent_id: str | None = None
    desired_retention_override: float | None = Field(default=None, ge=0.7, le=0.99)
    default_priority: int = Field(default=50, ge=0, le=100)
    position: int = 0
    target_event_date: datetime | None = None
    target_event_title: str | None = Field(default=None, max_length=300)
    documentation: str | None = Field(default=None, max_length=100_000)
    thematic_nature: str | None = Field(default=None, max_length=2000)
    source_documents: list[dict | str] = Field(default_factory=list, max_length=100)
    grading_standard_override: Literal["standard", "jane_street_socratic", "custom"] | None = None
    grading_rubric_override: str | None = Field(default=None, max_length=4000)
    video_url: str | None = Field(default=None, max_length=2048)
    video_chapters: list[dict] = Field(default_factory=list, max_length=200)
    video_variants: dict[str, dict] = Field(default_factory=dict)


class DeckUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    parent_id: str | None = None
    desired_retention_override: float | None = Field(default=None, ge=0.7, le=0.99)
    default_priority: int | None = Field(default=None, ge=0, le=100)
    position: int | None = None
    target_event_date: datetime | None = None
    target_event_title: str | None = Field(default=None, max_length=300)
    documentation: str | None = Field(default=None, max_length=100_000)
    thematic_nature: str | None = Field(default=None, max_length=2000)
    source_documents: list[dict | str] | None = Field(default=None, max_length=100)
    grading_standard_override: Literal["standard", "jane_street_socratic", "custom"] | None = None
    grading_rubric_override: str | None = Field(default=None, max_length=4000)
    video_url: str | None = Field(default=None, max_length=2048)
    video_chapters: list[dict] | None = Field(default=None, max_length=200)
    video_variants: dict[str, dict] | None = None


class DeckReorderItem(BaseModel):
    id: str
    parent_id: str | None = None
    position: int = 0


class DeckReorderRequest(BaseModel):
    items: list[DeckReorderItem]


class CardReorderItem(BaseModel):
    id: str
    position: int
    deck_id: str | None = None


class CardReorderRequest(BaseModel):
    items: list[CardReorderItem]


class DeckStatsOut(BaseModel):
    id: str
    name: str
    total_cards: int
    viewed_cards: int
    new_cards: int
    learning_cards: int
    review_cards: int
    due_cards: int
    viewed_ratio: float
    difficulty_counts: dict[str, int]
    difficulty_proportions: dict[str, float]
    rating_counts: dict[str, int] = Field(default_factory=dict)
    rating_proportions: dict[str, float] = Field(default_factory=dict)
    total_reviews: int = 0


class DeckOut(BaseModel):
    id: str
    name: str
    parent_id: str | None
    desired_retention_override: float | None
    default_priority: int
    position: int = 0
    card_count: int = 0
    due_count: int = 0
    new_count: int = 0
    total_card_count: int = 0
    total_due_count: int = 0
    total_new_count: int = 0
    target_event_date: datetime | None = None
    target_event_title: str | None = None
    documentation: str | None = None
    thematic_nature: str | None = None
    source_documents: list[dict | str] = Field(default_factory=list)
    grading_standard_override: str | None = None
    grading_rubric_override: str | None = None
    video_url: str | None = None
    video_chapters: list[dict] = Field(default_factory=list)
    video_variants: dict[str, dict] = Field(default_factory=dict)
    stats: DeckStatsOut | None = None



class NoteTypeCreate(BaseModel):
    name: str
    template_kind: str = "basic"
    fields: dict = Field(default_factory=dict)
    grading_profile: str = "short_answer"


class NoteTypeOut(BaseModel):
    id: str
    name: str
    template_kind: str
    fields: dict
    grading_profile: str


class NoteCreate(BaseModel):
    deck_id: str
    note_type_id: str | None = None
    template_kind: str | None = None  # convenience: pick/create a default note type
    field_values: dict
    tags: list[str] = Field(default_factory=list)
    priority: int | None = Field(default=None, ge=0, le=100)
    documentation: str | None = None
    thematic_nature: str | None = None
    source_documents: list[dict | str] = Field(default_factory=list)


class NoteUpdate(BaseModel):
    field_values: dict | None = None
    tags: list[str] | None = None


class CardOut(BaseModel):
    id: str
    note_id: str
    deck_id: str
    deck_name: str | None = None
    template_slot: str
    state: str
    due: datetime | None
    stability: float | None
    difficulty: float | None
    priority: int
    lapse_count: int
    leech_flag: bool
    suspended: bool
    tags: list[str]
    title: str | None = None
    front: str
    back: str
    image: str | None = None
    back_image: str | None = None
    occlusion: dict | None = None
    documentation: str | None = None
    thematic_nature: str | None = None
    source_documents: list[dict | str] = Field(default_factory=list)
    lexicon_glosses: list[dict] = Field(default_factory=list)
    position: int | None = None
    # Neuroscience enhancements
    is_schema_checkpoint: bool = False
    spatial_x: float | None = None
    spatial_y: float | None = None
    spatial_locus: str | None = None
    mnemonic_vignette: str | None = None


class CardNeuroPropsUpdate(BaseModel):
    is_schema_checkpoint: bool | None = None
    spatial_x: float | None = None
    spatial_y: float | None = None
    spatial_locus: str | None = None
    mnemonic_vignette: str | None = None


class CardLexiconGlossesUpdate(BaseModel):
    glosses: list[dict]


class CardLexiconGlossAdd(BaseModel):
    gloss: dict


class CardReviewLogItemOut(BaseModel):
    id: int
    reviewed_at: datetime
    final_grade: str
    typed_answer: str | None = None
    latency_ms: int | None = None
    llm_grade: str | None = None
    llm_reasoning: str | None = None
    llm_confidence: float | None = None
    overridden: bool = False
    user_confidence: int | None = None
    is_blitz: bool = False
    weaknesses: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    is_pretest_prediction: bool = False
    prediction_error_detected: bool = False
    mutation_type: str | None = None
    # Code cards: Solution and Tests graded separately.
    solution_score: float | None = None
    solution_grade: str | None = None
    solution_reasoning: str | None = None
    tests_score: float | None = None
    tests_grade: str | None = None
    tests_reasoning: str | None = None


class CardNextIntervalsOut(BaseModel):
    again: str
    hard: str
    good: str
    easy: str


class CardAnalyticsOut(BaseModel):
    card: CardOut
    retrievability: float | None = None
    next_intervals: CardNextIntervalsOut | None = None
    total_reviews: int = 0
    recall_rate: float = 0.0
    rating_counts: dict[str, int] = Field(default_factory=dict)
    rating_percentages: dict[str, float] = Field(default_factory=dict)
    avg_latency_ms: int | None = None
    fastest_latency_ms: int | None = None
    slowest_latency_ms: int | None = None
    automaticity_achieved: bool | None = None
    total_overridden: int = 0
    active_weaknesses: list[str] = Field(default_factory=list)
    weakness_history: list[dict] = Field(default_factory=list)
    review_logs: list[CardReviewLogItemOut] = Field(default_factory=list)
    # Code cards: Solution and Tests percentages tracked separately.
    code_score_history: CodeScoreHistory | None = None


class CardMemoryNoteIn(BaseModel):
    memory_note: str


class NoteOut(BaseModel):
    id: str
    note_type_id: str
    template_kind: str
    field_values: dict
    created_at: datetime
    cards: list[CardOut] = Field(default_factory=list)


class SisterPairOut(BaseModel):
    """A pair of notes detected as confusable (§2, §14 Phase 4)."""

    id: str
    kind: str  # interference | duplicate | convergent
    status: str
    front_similarity: float
    back_similarity: float
    note_a_id: str
    note_b_id: str
    front_a: str = ""
    back_a: str = ""
    front_b: str = ""
    back_b: str = ""


class PriorityUpdate(BaseModel):
    """PATCH /api/priority — one endpoint for deck | card | source (§7)."""

    target: str  # "deck" | "card" | "source" | "extract"
    id: str
    priority: int = Field(ge=0, le=100)


# ── incremental reading (§8) ────────────────────────────────────────────────


class SourceCreate(BaseModel):
    title: str | None = None
    raw_text: str | None = None
    url: str | None = None
    priority: int = Field(default=50, ge=0, le=100)
    # File the new source under a knowledge-tree branch instead of the root.
    parent_node_id: str | None = None


class SourceOut(BaseModel):
    id: str
    title: str
    url: str | None
    priority: int
    status: str
    created_at: datetime
    extract_count: int = 0
    active_extract_count: int = 0
    # False for a document uploaded to generate cards from — it never appears
    # in the composed Review queue as something to read (§9).
    for_reading: bool = True


class ExtractOut(BaseModel):
    id: str
    source_id: str
    source_title: str | None = None
    content: str
    priority: int
    position: int
    # "p. 42" / "§ 3.1" for uploaded documents; None for pasted text and URLs.
    locator: str | None = None
    next_shown_at: datetime | None
    status: str


class ExtractSplitRequest(BaseModel):
    """Carve a child extract out of a parent (§7). Either supply the exact
    text, or a character span within the parent's content."""

    text: str | None = None
    start: int | None = None
    end: int | None = None
    priority: int | None = Field(default=None, ge=0, le=100)
    remove_from_parent: bool = True


class ExtractScheduleRequest(BaseModel):
    days: int | None = Field(default=None, ge=0, le=3650)
    status: str | None = None  # "active" | "done"
    priority: int | None = Field(default=None, ge=0, le=100)


class GenerateCardsRequest(BaseModel):
    text: str | None = None  # highlighted span; defaults to the whole extract
    max_cards: int = Field(default=5, ge=1, le=10)
    model: str | None = None
    thinking_budget: int | None = Field(default=None)


class SuggestedCard(BaseModel):
    kind: str
    title: str | None = None
    front: str
    back: str
    cloze_text: str | None = None
    image: str | None = None
    starter_code: str | None = Field(default=None, max_length=15_000)
    starter_tests: str | None = Field(default=None, max_length=20_000)
    reference_tests: str | None = Field(default=None, max_length=30_000)
    test_cases: list[dict] = Field(default_factory=list)
    language: str | None = Field(default=None, max_length=30)
    socratic_lesson: str | None = Field(default=None, max_length=10_000)
    key_points: list[str] = Field(default_factory=list)
    socratic_lessons: dict[str, dict] | None = None


class GenerateCardsResponse(BaseModel):
    suggestions: list[SuggestedCard] = Field(default_factory=list)
    degraded: bool = False
    reason: str | None = None


class AcceptCardsRequest(BaseModel):
    deck_id: str
    cards: list[SuggestedCard]
    priority: int | None = Field(default=None, ge=0, le=100)


# ── import (§11) ────────────────────────────────────────────────────────────


class JsonImportNote(BaseModel):
    kind: str = "basic"  # "basic" | "cloze" | "code"
    card_type: str | None = None
    deck: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=300)
    category: str | None = Field(default=None, max_length=100)
    difficulty: str | None = Field(default=None, max_length=50)
    front: str | None = Field(default=None, max_length=20_000)
    back: str | None = Field(default=None, max_length=20_000)
    cloze_text: str | None = Field(default=None, max_length=20_000)
    image: str | None = Field(default=None, max_length=20_000)
    back_image: str | None = Field(default=None, max_length=20_000)
    starter_code: str | None = Field(default=None, max_length=15_000)
    starter_tests: str | None = Field(default=None, max_length=20_000)
    reference_tests: str | None = Field(default=None, max_length=30_000)
    test_cases: list[dict] = Field(default_factory=list)
    # Code cards: the runner language, and an optional TypeScript type check
    # of the answer (strict) together with `type_tests`, lines that only
    # compile when the answer's types are right (see ts_sandbox_worker.mjs).
    language: str | None = Field(default=None, max_length=30)
    type_check: bool = False
    type_tests: str | None = Field(default=None, max_length=10_000)
    time_complexity: str | None = Field(default=None, max_length=100)
    space_complexity: str | None = Field(default=None, max_length=100)
    edge_cases: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list, max_length=50)
    priority: int | None = Field(default=None, ge=0, le=100)
    # Optional Learn & Practice citation (§ Learn & Practice). There is no
    # uploaded document behind a JSON import, so unlike the document-generated
    # path there is nothing to verify `quote` against — it is taken as given,
    # the same way a hand-typed citation would be.
    quote: str | None = Field(default=None, max_length=4000)
    locator: str | None = Field(default=None, max_length=200)
    source_title: str | None = Field(default=None, max_length=300)
    # Learn & Practice: Socratic lesson and key takeaways
    socratic_lesson: str | None = Field(default=None, max_length=10_000)
    lesson: str | None = Field(default=None, max_length=10_000)
    key_points: list[str] = Field(default_factory=list)
    socratic_lessons: dict[str, dict] | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_common_flashcard_shapes(cls, data):
        """LLM flashcard generators overwhelmingly export ``card_type`` /
        ``question`` / ``answer`` rather than our ``kind`` / ``front`` /
        ``back`` — translate instead of forcing every upload through one exact
        vocabulary. Only fills in fields the caller didn't already set, so an
        upload already using our names is untouched."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        card_type = str(data.get("card_type") or "").strip().lower()
        if (
            card_type == "code"
            or data.get("starter_code")
            or data.get("test_cases")
            or data.get("starter_tests")
            or data.get("reference_tests")
            or data.get("ref_tests")
        ):
            data.setdefault("kind", "code")
        elif "kind" not in data and card_type:
            data["kind"] = "cloze" if card_type == "cloze" else "basic"
        is_cloze = data.get("kind", "basic") == "cloze"

        question = data.get("question") or data.get("prompt")
        if question is not None:
            data.setdefault("cloze_text" if is_cloze else "front", question)
        answer = data.get("answer") or data.get("solution")
        if answer is not None:
            data.setdefault("back", answer)
        ref_tests = data.get("reference_tests") or data.get("ref_tests") or data.get("test_solution")
        if ref_tests is not None:
            data.setdefault("reference_tests", ref_tests)

        img = (
            data.get("image")
            or data.get("image_url")
            or data.get("picture")
            or data.get("img")
            or data.get("photo")
        )
        if img is not None and "image" not in data:
            data["image"] = str(img).strip()

        b_img = (
            data.get("back_image")
            or data.get("back_image_url")
            or data.get("back_picture")
            or data.get("back_img")
        )
        if b_img is not None and "back_image" not in data:
            data["back_image"] = str(b_img).strip()

        return data


class JsonImportRequest(BaseModel):
    deck: str = Field(min_length=1, max_length=200)
    # Only applied if `deck` doesn't already exist — an upload into an
    # existing deck should never silently change its priority.
    priority: int | None = Field(default=None, ge=0, le=100)
    notes: list[JsonImportNote] = Field(min_length=1, max_length=5000)


class JsonImportResult(BaseModel):
    deck_id: str
    deck_created: bool
    notes_created: int
    cards_created: int
    citations_created: int = 0
    warnings: list[str] = Field(default_factory=list)


# ── stats (§7) ──────────────────────────────────────────────────────────────


class LeechOut(BaseModel):
    card_id: str
    front: str
    back: str
    lapse_count: int
    deck_name: str | None
    suggestion_id: str | None = None
    suggestion_kind: str | None = None
    suggestion_rationale: str | None = None
    suggested_cards: list[dict] = Field(default_factory=list)


class StatsOut(BaseModel):
    heatmap: dict[str, int]
    forecast: dict[str, int]
    retention: dict[str, float]
    totals: dict[str, float]
    grading: dict[str, float]
    ir_throughput: dict[str, int]
    velocity: dict[str, float]
    leeches: list[LeechOut] = Field(default_factory=list)


# ── memory champion / athlete schemas ──────────────────────────────────────


class AtomicityIssueOut(BaseModel):
    severity: str  # "info" | "warning" | "danger"
    code: str
    message: str
    suggestion: str


class AtomicityLintRequest(BaseModel):
    front: str
    back: str
    template_kind: str = "basic"


class AtomicityLintResponse(BaseModel):
    score: int
    is_atomic: bool
    word_count_front: int
    word_count_back: int
    word_count_total: int
    issues: list[AtomicityIssueOut] = Field(default_factory=list)


class SequentialClozeRequest(BaseModel):
    title: str
    steps: list[str] = Field(min_length=2)
    window_size: int = 1
    deck_id: str | None = None


class SequentialClozeItem(BaseModel):
    step_index: int
    total_steps: int
    front: str
    back: str
    target_step: str
    context_before: list[str] = Field(default_factory=list)
    context_after: list[str] = Field(default_factory=list)


class SequentialClozeResponse(BaseModel):
    cards: list[SequentialClozeItem] = Field(default_factory=list)
    notes_created: int = 0
    cards_created: int = 0


class DecomposeCardRequest(BaseModel):
    front: str
    back: str


class DecomposedCardItem(BaseModel):
    front: str
    back: str


class DecomposeCardResponse(BaseModel):
    cards: list[DecomposedCardItem] = Field(default_factory=list)


class EventReadinessResponse(BaseModel):
    target_event_date: datetime | None = None
    target_event_title: str | None = None
    days_remaining: float | None = None
    is_active: bool = False
    projected_retention: float = 0.0
    total_cards_count: int = 0
    due_cards_count: int = 0
    unstable_cards_count: int = 0
    estimated_daily_reviews_needed: int = 0
    status_label: str = "No event set"
