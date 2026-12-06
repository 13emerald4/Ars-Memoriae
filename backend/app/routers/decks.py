"""Deck / note_type / note / card CRUD, plus PATCH /api/priority (§7)."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy import ColumnElement, and_, case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import (
    Card,
    Deck,
    Extract,
    GradingCache,
    KnowledgeNode,
    Note,
    NoteType,
    ReviewLog,
    Source,
    User,
)
from app.routers.deps import current_user, parse_uuid
from app.schemas.code_practice import (
    DeckDocumentOut,
    DeckDocumentsListResponse,
    QueryDeckDocsRequest,
    QueryDeckDocsResponse,
)
from app.schemas.core import (
    CardAnalyticsOut,
    CardLexiconGlossAdd,
    CardLexiconGlossesUpdate,
    CardMemoryNoteIn,
    CardNeuroPropsUpdate,
    CardNextIntervalsOut,
    CardOut,
    CardReorderRequest,
    CardReviewLogItemOut,
    DeckCreate,
    DeckOut,
    DeckReorderRequest,
    DeckStatsOut,
    DeckUpdate,
    NoteCreate,
    NoteOut,
    NoteTypeCreate,
    NoteTypeOut,
    NoteUpdate,
    PriorityUpdate,
)
from app.schemas.review import QueueItem
from app.services import code_score_service, document_service, ir_service, tree_service
from app.services.code_ai_service import merge_lexicon_glosses
from app.services.document_service import DocumentError
from app.services.fsrs_service import FSRSService, Rating
from app.services.note_service import default_note_type, sync_cards
from app.services.question_format_service import (
    format_question_with_code_blocks,
    split_solution_and_reference_tests,
    strip_exhaustive_assignment_comments,
)
from app.services.rendering import occlusion_payload, render
from app.services.sync_service import sync_manager


def _format_note_field_values(field_values: dict | None) -> dict:
    fv = dict(field_values or {})
    is_code = bool(
        fv.get("starter_code")
        or fv.get("starter_tests")
        or fv.get("reference_tests")
        or fv.get("ref_tests")
        or fv.get("test_cases")
    )
    if isinstance(fv.get("Front"), str):
        fv["Front"] = format_question_with_code_blocks(
            fv["Front"],
            starter_code=fv.get("starter_code") if isinstance(fv.get("starter_code"), str) else None,
            language=fv.get("language") if isinstance(fv.get("language"), str) else None,
        )
    if isinstance(fv.get("Back"), str):
        existing_ref_tests = fv.get("reference_tests") or fv.get("ref_tests")
        clean_back, clean_ref_tests = split_solution_and_reference_tests(
            fv["Back"],
            existing_ref_tests if isinstance(existing_ref_tests, str) else None,
            is_code=is_code,
        )
        fv["Back"] = clean_back
        if clean_ref_tests:
            fv["reference_tests"] = clean_ref_tests
    if isinstance(fv.get("starter_code"), str) and fv["starter_code"].strip():
        fv["starter_code"] = strip_exhaustive_assignment_comments(fv["starter_code"], strip_short_todo=False)
    if isinstance(fv.get("starter_tests"), str) and fv["starter_tests"].strip():
        fv["starter_tests"] = strip_exhaustive_assignment_comments(fv["starter_tests"], strip_short_todo=False)
    return fv

router = APIRouter(prefix="/api", tags=["decks"])


async def _owned_deck(db: AsyncSession, user: User, deck_id: uuid.UUID) -> Deck:
    deck = await db.get(Deck, deck_id)
    if deck is None or deck.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "deck not found")
    return deck


async def _owned_card(db: AsyncSession, user: User, card_id: uuid.UUID) -> Card:
    card = await db.get(Card, card_id)
    if card is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    deck = await db.get(Deck, card.deck_id)
    if deck is None or deck.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    return card


def card_out(card: Card, deck_name: str | None = None) -> CardOut:
    front, back = render(
        card.note.note_type.template_kind, card.note.field_values or {}, card.template_slot
    )
    deck = card.deck
    fv = (card.note.field_values or {}) if card.note else {}
    raw_title = fv.get("title")
    clean_title = str(raw_title).strip() if isinstance(raw_title, str) and raw_title.strip() else None
    return CardOut(
        id=str(card.id),
        note_id=str(card.note_id),
        deck_id=str(card.deck_id),
        deck_name=deck_name or (deck.name if deck else None),
        template_slot=card.template_slot,
        state=card.state,
        due=card.due,
        stability=card.stability,
        difficulty=card.difficulty,
        priority=card.effective_priority,
        lapse_count=card.lapse_count,
        leech_flag=card.leech_flag,
        suspended=card.suspended,
        tags=list(card.tags or []),
        title=clean_title,
        front=front,
        back=back,
        image=str((card.note.field_values or {}).get("Image", "") or (card.note.field_values or {}).get("image", "")).strip() or None if card.note else None,
        back_image=str((card.note.field_values or {}).get("BackImage", "") or (card.note.field_values or {}).get("back_image", "")).strip() or None if card.note else None,
        occlusion=occlusion_payload(card.note.field_values or {}, card.template_slot)
        if card.note.note_type.template_kind == "image_occlusion"
        else None,
        documentation=card.documentation or (deck.documentation if deck else None),
        thematic_nature=card.thematic_nature or (deck.thematic_nature if deck else None),
        source_documents=list(card.source_documents or (deck.source_documents if deck else [])),
        lexicon_glosses=list(card.lexicon_glosses or []),
        position=card.position,
        is_schema_checkpoint=getattr(card, "is_schema_checkpoint", False),
        spatial_x=getattr(card, "spatial_x", None),
        spatial_y=getattr(card, "spatial_y", None),
        spatial_locus=getattr(card, "spatial_locus", None),
        mnemonic_vignette=getattr(card, "mnemonic_vignette", None),
    )


# ── decks ───────────────────────────────────────────────────────────────────


class DeckStatsAccumulator:
    """Accumulates and rolls up card difficulty and recall rating statistics for a deck."""

    def __init__(self) -> None:
        self.total_cards: int = 0
        self.viewed_cards: int = 0
        self.new_cards: int = 0
        self.learning_cards: int = 0
        self.review_cards: int = 0
        self.due_cards: int = 0
        self.diff_counts: dict[str, int] = {"Easy": 0, "Medium": 0, "Hard": 0, "Unrated": 0}
        self.rating_counts: dict[str, int] = {
            "Again": 0,
            "Hard": 0,
            "Good": 0,
            "Easy": 0,
            "Unrated": 0,
        }
        self.total_reviews: int = 0

    def add(self, other: DeckStatsAccumulator) -> None:
        self.total_cards += other.total_cards
        self.viewed_cards += other.viewed_cards
        self.new_cards += other.new_cards
        self.learning_cards += other.learning_cards
        self.review_cards += other.review_cards
        self.due_cards += other.due_cards
        for k, v in other.diff_counts.items():
            self.diff_counts[k] = self.diff_counts.get(k, 0) + v
        for k, v in other.rating_counts.items():
            self.rating_counts[k] = self.rating_counts.get(k, 0) + v
        self.total_reviews += other.total_reviews

    def clone(self) -> DeckStatsAccumulator:
        c = DeckStatsAccumulator()
        c.total_cards = self.total_cards
        c.viewed_cards = self.viewed_cards
        c.new_cards = self.new_cards
        c.learning_cards = self.learning_cards
        c.review_cards = self.review_cards
        c.due_cards = self.due_cards
        c.diff_counts = dict(self.diff_counts)
        c.rating_counts = dict(self.rating_counts)
        c.total_reviews = self.total_reviews
        return c

    def to_out(self, deck_id: str, deck_name: str) -> DeckStatsOut:
        total = self.total_cards
        viewed_ratio = round(self.viewed_cards / total, 4) if total > 0 else 0.0
        cleaned_diff = {
            k: v for k, v in self.diff_counts.items() if v > 0 or k in ("Easy", "Medium", "Hard")
        }
        diff_props = {
            k: round(v / total, 4) if total > 0 else 0.0 for k, v in cleaned_diff.items()
        }
        cleaned_ratings = {
            k: v
            for k, v in self.rating_counts.items()
            if v > 0 or k in ("Again", "Hard", "Good", "Easy")
        }
        rating_props = {
            k: round(v / total, 4) if total > 0 else 0.0 for k, v in cleaned_ratings.items()
        }
        return DeckStatsOut(
            id=deck_id,
            name=deck_name,
            total_cards=total,
            viewed_cards=self.viewed_cards,
            new_cards=self.new_cards,
            learning_cards=self.learning_cards,
            review_cards=self.review_cards,
            due_cards=self.due_cards,
            viewed_ratio=viewed_ratio,
            difficulty_counts=cleaned_diff,
            difficulty_proportions=diff_props,
            rating_counts=cleaned_ratings,
            rating_proportions=rating_props,
            total_reviews=self.total_reviews,
        )


@router.get("/decks", response_model=list[DeckOut])
async def list_decks(
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> list[DeckOut]:
    now = datetime.now(UTC)
    decks = (
        await db.scalars(
            select(Deck)
            .where(Deck.user_id == user.id)
            .order_by(Deck.position.asc(), Deck.name.asc())
        )
    ).all()

    # Everything below is aggregated in the database and comes back as a few
    # rows per deck. This endpoint is called on most page loads; reading every
    # card, its note body and every review log into Python to count them does
    # not survive a real collection.
    owned = (Deck.user_id == user.id, Card.suspended.is_(False))

    def tally(condition) -> ColumnElement[int]:
        return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

    direct_stats: dict[uuid.UUID, DeckStatsAccumulator] = defaultdict(DeckStatsAccumulator)

    state_rows = await db.execute(
        select(
            Card.deck_id,
            func.count(Card.id),
            tally(Card.state == "new"),
            tally(Card.state.in_(("learning", "relearning"))),
            tally(Card.state == "review"),
            tally(and_(Card.due.is_not(None), Card.due <= now, Card.state != "new")),
        )
        .join(Deck, Card.deck_id == Deck.id)
        .where(*owned)
        .group_by(Card.deck_id)
    )
    for deck_id, total, new_n, learning_n, review_n, due_n in state_rows:
        acc = direct_stats[deck_id]
        acc.total_cards = int(total)
        acc.new_cards = int(new_n)
        acc.viewed_cards = int(total) - int(new_n)
        acc.learning_cards = int(learning_n)
        acc.review_cards = int(review_n)
        acc.due_cards = int(due_n)

    # Difficulty: an explicit label on the note wins; otherwise the card's FSRS
    # difficulty picks a bucket. Grouped per distinct (label, bucket), so the
    # label rule itself stays in Python below, unchanged.
    fsrs_bucket = case(
        (Card.difficulty.is_(None), "Unrated"),
        (Card.difficulty <= 4.0, "Easy"),
        (Card.difficulty <= 7.0, "Medium"),
        else_="Hard",
    )
    per_card = (
        select(
            Card.deck_id.label("deck_id"),
            Note.field_values["difficulty"].label("label_a"),
            Note.field_values["Difficulty"].label("label_b"),
            Note.field_values["diff"].label("label_c"),
            fsrs_bucket.label("bucket"),
        )
        .join(Note, Card.note_id == Note.id)
        .join(Deck, Card.deck_id == Deck.id)
        .where(*owned)
        .subquery()
    )
    difficulty_rows = await db.execute(
        select(
            per_card.c.deck_id,
            per_card.c.label_a,
            per_card.c.label_b,
            per_card.c.label_c,
            per_card.c.bucket,
            func.count(),
        ).group_by(
            per_card.c.deck_id,
            per_card.c.label_a,
            per_card.c.label_b,
            per_card.c.label_c,
            per_card.c.bucket,
        )
    )
    for deck_id, label_a, label_b, label_c, bucket, n in difficulty_rows:
        acc = direct_stats[deck_id]
        raw_diff = label_a or label_b or label_c
        if raw_diff and isinstance(raw_diff, str) and raw_diff.strip():
            label = raw_diff.strip().capitalize()
        else:
            label = bucket
        acc.diff_counts[label] = acc.diff_counts.get(label, 0) + int(n)

    # Each card's most recent grade, then counted per deck. Cards never
    # reviewed fall out of the outer join as NULL and count as Unrated.
    ranked = (
        select(
            ReviewLog.card_id.label("card_id"),
            ReviewLog.final_grade.label("grade"),
            func.row_number()
            .over(
                partition_by=ReviewLog.card_id,
                order_by=(ReviewLog.reviewed_at.desc(), ReviewLog.id.desc()),
            )
            .label("rn"),
        )
        .join(Card, ReviewLog.card_id == Card.id)
        .join(Deck, Card.deck_id == Deck.id)
        .where(*owned)
        .subquery()
    )
    latest = select(ranked.c.card_id, ranked.c.grade).where(ranked.c.rn == 1).subquery()
    rating_rows = await db.execute(
        select(Card.deck_id, latest.c.grade, func.count(Card.id))
        .join(Deck, Card.deck_id == Deck.id)
        .outerjoin(latest, latest.c.card_id == Card.id)
        .where(*owned)
        .group_by(Card.deck_id, latest.c.grade)
    )
    rating_labels = {"again": "Again", "hard": "Hard", "good": "Good", "easy": "Easy"}
    for deck_id, grade, n in rating_rows:
        direct_stats[deck_id].rating_counts[rating_labels.get(grade, "Unrated")] += int(n)

    review_rows = await db.execute(
        select(Card.deck_id, func.count(ReviewLog.id))
        .join(Card, ReviewLog.card_id == Card.id)
        .join(Deck, Card.deck_id == Deck.id)
        .where(*owned)
        .group_by(Card.deck_id)
    )
    for deck_id, rev_count in review_rows:
        direct_stats[deck_id].total_reviews = int(rev_count)

    children_map: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
    for d in decks:
        children_map[d.parent_id].append(d.id)

    total_counts: dict[uuid.UUID, int] = {}
    total_dues: dict[uuid.UUID, int] = {}
    total_news: dict[uuid.UUID, int] = {}
    total_stats: dict[uuid.UUID, DeckStatsAccumulator] = {}

    def rollup(
        deck_id: uuid.UUID, seen: set[uuid.UUID] | None = None
    ) -> tuple[int, int, int, DeckStatsAccumulator]:
        if deck_id in total_counts:
            return (
                total_counts[deck_id],
                total_dues[deck_id],
                total_news[deck_id],
                total_stats[deck_id],
            )
        if seen is None:
            seen = set()
        if deck_id in seen:
            return 0, 0, 0, DeckStatsAccumulator()
        seen.add(deck_id)

        st = (
            direct_stats[deck_id].clone()
            if deck_id in direct_stats
            else DeckStatsAccumulator()
        )
        c = st.total_cards
        du = st.due_cards
        nw = st.new_cards

        for child_id in children_map.get(deck_id, []):
            rc, rdu, rnw, rst = rollup(child_id, seen)
            c += rc
            du += rdu
            nw += rnw
            st.add(rst)

        total_counts[deck_id] = c
        total_dues[deck_id] = du
        total_news[deck_id] = nw
        total_stats[deck_id] = st
        return c, du, nw, st

    for d in decks:
        if d.id not in total_counts:
            rollup(d.id)

    return [
        DeckOut(
            id=str(d.id),
            name=d.name,
            parent_id=str(d.parent_id) if d.parent_id else None,
            desired_retention_override=d.desired_retention_override,
            default_priority=d.default_priority,
            position=d.position,
            card_count=direct_stats[d.id].total_cards if d.id in direct_stats else 0,
            due_count=direct_stats[d.id].due_cards if d.id in direct_stats else 0,
            new_count=direct_stats[d.id].new_cards if d.id in direct_stats else 0,
            total_card_count=total_counts.get(d.id, 0),
            total_due_count=total_dues.get(d.id, 0),
            total_new_count=total_news.get(d.id, 0),
            target_event_date=d.target_event_date,
            target_event_title=d.target_event_title,
            documentation=d.documentation,
            thematic_nature=d.thematic_nature,
            source_documents=list(d.source_documents or []),
            grading_standard_override=d.grading_standard_override,
            grading_rubric_override=d.grading_rubric_override,
            video_url=d.video_url,
            video_chapters=list(d.video_chapters or []),
            video_variants=dict(d.video_variants or {}),
            stats=total_stats[d.id].to_out(str(d.id), d.name) if d.id in total_stats else None,
        )
        for d in decks
    ]


@router.post("/decks", response_model=DeckOut, status_code=201)
async def create_deck(
    body: DeckCreate,
    background: BackgroundTasks,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DeckOut:
    parent_id = None
    if body.parent_id:
        parent = await _owned_deck(db, user, parse_uuid(body.parent_id, "parent_id"))
        parent_id = parent.id
    deck = Deck(
        user_id=user.id,
        name=body.name,
        parent_id=parent_id,
        desired_retention_override=body.desired_retention_override,
        default_priority=body.default_priority,
        position=body.position,
        target_event_date=body.target_event_date,
        target_event_title=body.target_event_title,
        documentation=body.documentation,
        thematic_nature=body.thematic_nature,
        source_documents=body.source_documents or [],
        grading_standard_override=body.grading_standard_override,
        grading_rubric_override=body.grading_rubric_override,
        video_url=body.video_url,
        video_chapters=body.video_chapters or [],
        video_variants=body.video_variants or {},
    )
    db.add(deck)
    await db.commit()
    await db.refresh(deck)
    background.add_task(
        sync_manager.broadcast_to_user,
        user.id,
        "DECK_MUTATED",
        {"action": "create", "deck_id": str(deck.id), "name": deck.name},
    )
    return DeckOut(
        id=str(deck.id),
        name=deck.name,
        parent_id=str(deck.parent_id) if deck.parent_id else None,
        desired_retention_override=deck.desired_retention_override,
        default_priority=deck.default_priority,
        position=deck.position,
        target_event_date=deck.target_event_date,
        target_event_title=deck.target_event_title,
        documentation=deck.documentation,
        thematic_nature=deck.thematic_nature,
        source_documents=list(deck.source_documents or []),
        grading_standard_override=deck.grading_standard_override,
        grading_rubric_override=deck.grading_rubric_override,
        video_url=deck.video_url,
        video_chapters=list(deck.video_chapters or []),
        video_variants=dict(deck.video_variants or {}),
    )


@router.post("/decks/reorder", response_model=list[DeckOut])
async def reorder_decks(
    body: DeckReorderRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DeckOut]:
    """Reorder and/or re-parent multiple decks in one batch transaction."""
    for item in body.items:
        deck = await _owned_deck(db, user, parse_uuid(item.id))
        target_parent_id: uuid.UUID | None = None
        if item.parent_id:
            parent = await _owned_deck(db, user, parse_uuid(item.parent_id, "parent_id"))
            if parent.id == deck.id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "a deck cannot be its own parent")
            curr = parent
            while curr.parent_id:
                if curr.parent_id == deck.id:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST, "cannot move a deck inside its own subdeck"
                    )
                curr = await db.get(Deck, curr.parent_id)
                if not curr:
                    break
            target_parent_id = parent.id

        deck.parent_id = target_parent_id
        deck.position = item.position

        # Sync KnowledgeNode if present
        kn = (
            await db.execute(
                select(KnowledgeNode).where(
                    KnowledgeNode.user_id == user.id, KnowledgeNode.deck_id == deck.id
                )
            )
        ).scalar_one_or_none()
        if kn:
            if deck.parent_id:
                p_kn = (
                    await db.execute(
                        select(KnowledgeNode).where(
                            KnowledgeNode.user_id == user.id,
                            KnowledgeNode.deck_id == deck.parent_id,
                        )
                    )
                ).scalar_one_or_none()
                kn.parent_id = p_kn.id if p_kn else None
            else:
                kn.parent_id = None
            kn.position = deck.position

    await db.commit()
    return await list_decks(user=user, db=db)


@router.patch("/decks/{deck_id}", response_model=DeckOut)
async def update_deck(
    deck_id: str,
    body: DeckUpdate,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DeckOut:
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    data = body.model_dump(exclude_unset=True)
    parent_changed = False
    if "parent_id" in data:
        raw = data.pop("parent_id")
        parent_changed = True
        if raw:
            parent = await _owned_deck(db, user, parse_uuid(raw, "parent_id"))
            if parent.id == deck.id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "a deck cannot be its own parent")
            # Walk ancestors to ensure no cycles
            curr = parent
            while curr.parent_id:
                if curr.parent_id == deck.id:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST, "cannot move a deck inside its own subdeck"
                    )
                curr = await db.get(Deck, curr.parent_id)
                if not curr:
                    break
            deck.parent_id = parent.id
        else:
            deck.parent_id = None
    if "position" in data:
        deck.position = data.pop("position")
    for key, value in data.items():
        setattr(deck, key, value)

    # Sync KnowledgeNode if present
    kn = (
        await db.execute(
            select(KnowledgeNode).where(
                KnowledgeNode.user_id == user.id, KnowledgeNode.deck_id == deck.id
            )
        )
    ).scalar_one_or_none()
    if kn:
        if parent_changed:
            if deck.parent_id:
                p_kn = (
                    await db.execute(
                        select(KnowledgeNode).where(
                            KnowledgeNode.user_id == user.id,
                            KnowledgeNode.deck_id == deck.parent_id,
                        )
                    )
                ).scalar_one_or_none()
                kn.parent_id = p_kn.id if p_kn else None
            else:
                kn.parent_id = None
        kn.position = deck.position

    await db.commit()
    await db.refresh(deck)
    return DeckOut(
        id=str(deck.id),
        name=deck.name,
        parent_id=str(deck.parent_id) if deck.parent_id else None,
        desired_retention_override=deck.desired_retention_override,
        default_priority=deck.default_priority,
        position=deck.position,
        target_event_date=deck.target_event_date,
        target_event_title=deck.target_event_title,
        documentation=deck.documentation,
        thematic_nature=deck.thematic_nature,
        source_documents=list(deck.source_documents or []),
        grading_standard_override=deck.grading_standard_override,
        grading_rubric_override=deck.grading_rubric_override,
        video_url=deck.video_url,
        video_chapters=list(deck.video_chapters or []),
        video_variants=dict(deck.video_variants or {}),
    )


@router.get("/decks/{deck_id}/stats", response_model=DeckStatsOut)
async def deck_stats(
    deck_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DeckStatsOut:
    """Return live review progress and difficulty distribution stats for a specific deck or the entire collection."""
    now = datetime.now(UTC)
    all_user_decks = (
        await db.scalars(select(Deck).where(Deck.user_id == user.id))
    ).all()

    if deck_id in ("__root__", "all", "collection"):
        target_ids = [d.id for d in all_user_decks]
        deck_name = "All Decks"
        deck_id_str = "__root__"
    else:
        deck = await _owned_deck(db, user, parse_uuid(deck_id))
        deck_name = deck.name
        deck_id_str = str(deck.id)

        # Collect all descendant deck IDs
        children_map: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
        for d in all_user_decks:
            children_map[d.parent_id].append(d.id)

        target_ids = [deck.id]
        queue = [deck.id]
        while queue:
            cur = queue.pop(0)
            for child_id in children_map.get(cur, []):
                target_ids.append(child_id)
                queue.append(child_id)

    stmt = (
        select(Card, Note)
        .join(Note, Card.note_id == Note.id)
        .where(Card.deck_id.in_(target_ids), Card.suspended.is_(False))
    )
    rows = (await db.execute(stmt)).all()

    total_cards = len(rows)
    viewed_cards = sum(1 for c, _ in rows if c.state != "new")
    new_cards = sum(1 for c, _ in rows if c.state == "new")
    learning_cards = sum(1 for c, _ in rows if c.state in ("learning", "relearning"))
    review_cards = sum(1 for c, _ in rows if c.state == "review")
    due_cards = sum(
        1
        for c, _ in rows
        if c.due
        and (c.due if c.due.tzinfo else c.due.replace(tzinfo=UTC)) <= now
        and c.state != "new"
    )

    viewed_ratio = round(viewed_cards / total_cards, 4) if total_cards > 0 else 0.0

    diff_counts: dict[str, int] = {"Easy": 0, "Medium": 0, "Hard": 0, "Unrated": 0}

    for card, note in rows:
        fv = note.field_values or {}
        raw_diff = fv.get("difficulty") or fv.get("Difficulty") or fv.get("diff")
        if raw_diff and isinstance(raw_diff, str) and raw_diff.strip():
            label = raw_diff.strip().capitalize()
            if label not in diff_counts:
                diff_counts[label] = 0
            diff_counts[label] += 1
        elif card.difficulty is not None:
            if card.difficulty <= 4.0:
                diff_counts["Easy"] += 1
            elif card.difficulty <= 7.0:
                diff_counts["Medium"] += 1
            else:
                diff_counts["Hard"] += 1
        else:
            diff_counts["Unrated"] += 1

    cleaned_counts = {
        k: v for k, v in diff_counts.items() if v > 0 or k in ("Easy", "Medium", "Hard")
    }
    diff_props = {
        k: round(v / total_cards, 4) if total_cards > 0 else 0.0 for k, v in cleaned_counts.items()
    }

    # Recall rating distribution: latest final_grade per card in this deck
    log_stmt = (
        select(ReviewLog.card_id, ReviewLog.final_grade)
        .join(Card, ReviewLog.card_id == Card.id)
        .where(Card.deck_id.in_(target_ids))
        .order_by(ReviewLog.reviewed_at.asc())
    )
    log_rows = (await db.execute(log_stmt)).all()
    total_reviews = len(log_rows)

    latest_rating_by_card: dict[uuid.UUID, str] = {}
    for c_id, f_grade in log_rows:
        latest_rating_by_card[c_id] = f_grade

    rating_counts: dict[str, int] = {"Again": 0, "Hard": 0, "Good": 0, "Easy": 0, "Unrated": 0}
    for card, _ in rows:
        grade = latest_rating_by_card.get(card.id)
        if grade == "again":
            rating_counts["Again"] += 1
        elif grade == "hard":
            rating_counts["Hard"] += 1
        elif grade == "good":
            rating_counts["Good"] += 1
        elif grade == "easy":
            rating_counts["Easy"] += 1
        else:
            rating_counts["Unrated"] += 1

    cleaned_rating_counts = {
        k: v for k, v in rating_counts.items() if v > 0 or k in ("Again", "Hard", "Good", "Easy")
    }
    rating_props = {
        k: round(v / total_cards, 4) if total_cards > 0 else 0.0
        for k, v in cleaned_rating_counts.items()
    }

    return DeckStatsOut(
        id=deck_id_str,
        name=deck_name,
        total_cards=total_cards,
        viewed_cards=viewed_cards,
        new_cards=new_cards,
        learning_cards=learning_cards,
        review_cards=review_cards,
        due_cards=due_cards,
        viewed_ratio=viewed_ratio,
        difficulty_counts=cleaned_counts,
        difficulty_proportions=diff_props,
        rating_counts=cleaned_rating_counts,
        rating_proportions=rating_props,
        total_reviews=total_reviews,
    )


@router.get("/decks/{deck_id}/persist-items", response_model=list[QueueItem])
async def deck_persist_items(
    deck_id: str,
    unseen_only: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[QueueItem]:
    """Return all active cards in a deck formatted as QueueItems for persist review mode."""
    from app.routers.queue import to_schema
    from app.services.queue_service import compose_deck_persist_queue

    if deck_id in ("__root__", "all"):
        items = await compose_deck_persist_queue(db, user, None, unseen_only=unseen_only)
        return [to_schema(i) for i in items]

    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    items = await compose_deck_persist_queue(db, user, deck.id, unseen_only=unseen_only)
    return [to_schema(i) for i in items]


@router.get("/decks/{deck_id}/all-cards-run-items", response_model=list[QueueItem])
async def deck_all_cards_run_items(
    deck_id: str,
    order: str = Query(default="curriculum", pattern="^(curriculum|difficulty)$"),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[QueueItem]:
    """Return all active cards in a deck formatted as QueueItems, ordered consecutively (by curriculum position or difficulty)."""
    from app.routers.queue import to_schema
    from app.services.queue_service import compose_deck_all_cards_run_queue

    if deck_id in ("__root__", "all"):
        items = await compose_deck_all_cards_run_queue(db, user, None, order=order)
        return [to_schema(i) for i in items]

    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    items = await compose_deck_all_cards_run_queue(db, user, deck.id, order=order)
    return [to_schema(i) for i in items]


@router.delete("/decks", status_code=204)
async def delete_all_decks(
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> None:
    """Delete all decks belonging to the current user, cascading associated notes and cards."""
    deck_ids = (await db.scalars(select(Deck.id).where(Deck.user_id == user.id))).all()
    if not deck_ids:
        return

    note_ids = (
        await db.scalars(select(Card.note_id).where(Card.deck_id.in_(deck_ids)).distinct())
    ).all()

    await tree_service.detach_entity_node(db, KnowledgeNode.deck_id.in_(deck_ids))

    if note_ids:
        notes = (await db.scalars(select(Note).where(Note.id.in_(note_ids)))).all()
        for note in notes:
            await db.delete(note)
    await db.execute(delete(Card).where(Card.deck_id.in_(deck_ids)))

    await db.execute(delete(Deck).where(Deck.id.in_(deck_ids)))

    await db.commit()


@router.delete("/decks/{deck_id}", status_code=204)
async def delete_deck(
    deck_id: str,
    cascade: bool = Query(default=True),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    deck = await _owned_deck(db, user, parse_uuid(deck_id))

    # Collect target deck and all descendant subdecks recursively
    all_deck_ids = [deck.id]
    to_visit = [deck.id]
    while to_visit:
        curr_id = to_visit.pop()
        child_ids = (
            await db.scalars(
                select(Deck.id).where(Deck.user_id == user.id, Deck.parent_id == curr_id)
            )
        ).all()
        for c_id in child_ids:
            if c_id not in all_deck_ids:
                all_deck_ids.append(c_id)
                to_visit.append(c_id)

    total_cards = (
        await db.scalar(
            select(func.count()).select_from(Card).where(Card.deck_id.in_(all_deck_ids))
        )
    ) or 0

    if total_cards and not cascade:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"deck and its subdecks hold {total_cards} cards — move or delete them first, or pass cascade=true",
        )
    if not cascade and len(all_deck_ids) > 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"deck contains {len(all_deck_ids) - 1} subdecks — delete them first, or pass cascade=true",
        )

    if cascade:
        note_ids = (
            await db.scalars(select(Card.note_id).where(Card.deck_id.in_(all_deck_ids)).distinct())
        ).all()
        if note_ids:
            notes = (await db.scalars(select(Note).where(Note.id.in_(note_ids)))).all()
            for note in notes:
                await db.delete(note)
        # Delete any remaining cards
        await db.execute(delete(Card).where(Card.deck_id.in_(all_deck_ids)))

    # Topics filed under any of these decks in the knowledge tree outlive them; lift them
    # to its parent rather than letting the node's FK cascade delete them.
    await tree_service.detach_entity_node(db, KnowledgeNode.deck_id.in_(all_deck_ids))

    # Delete all descendant decks
    await db.execute(delete(Deck).where(Deck.id.in_(all_deck_ids)))

    await db.commit()


# ── note types ──────────────────────────────────────────────────────────────


@router.get("/note-types", response_model=list[NoteTypeOut])
async def list_note_types(
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> list[NoteTypeOut]:
    rows = (await db.scalars(select(NoteType).where(NoteType.user_id == user.id))).all()
    return [
        NoteTypeOut(
            id=str(n.id),
            name=n.name,
            template_kind=n.template_kind,
            fields=n.fields or {},
            grading_profile=n.grading_profile,
        )
        for n in rows
    ]


@router.post("/note-types", response_model=NoteTypeOut, status_code=201)
async def create_note_type(
    body: NoteTypeCreate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> NoteTypeOut:
    nt = NoteType(
        user_id=user.id,
        name=body.name,
        template_kind=body.template_kind,
        fields=body.fields,
        grading_profile=body.grading_profile,
    )
    db.add(nt)
    await db.commit()
    await db.refresh(nt)
    return NoteTypeOut(
        id=str(nt.id),
        name=nt.name,
        template_kind=nt.template_kind,
        fields=nt.fields or {},
        grading_profile=nt.grading_profile,
    )


# ── notes & cards ───────────────────────────────────────────────────────────


@router.post("/notes", response_model=NoteOut, status_code=201)
async def create_note(
    body: NoteCreate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> NoteOut:
    deck = await _owned_deck(db, user, parse_uuid(body.deck_id, "deck_id"))

    if body.note_type_id:
        nt = await db.get(NoteType, parse_uuid(body.note_type_id, "note_type_id"))
        if nt is None or nt.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "note type not found")
    else:
        nt = await default_note_type(db, user, body.template_kind or "basic")

    note = Note(
        user_id=user.id,
        note_type_id=nt.id,
        field_values=_format_note_field_values(body.field_values),
    )
    db.add(note)
    await db.flush()
    await sync_cards(
        db,
        note,
        nt,
        deck.id,
        tags=body.tags,
        priority=body.priority,
        documentation=body.documentation,
        thematic_nature=body.thematic_nature,
        source_documents=body.source_documents,
    )
    await db.commit()
    return await _note_out(db, note.id)


@router.get("/notes/{note_id}", response_model=NoteOut)
async def get_note(
    note_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> NoteOut:
    note = await db.get(Note, parse_uuid(note_id))
    if note is None or note.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "note not found")
    return await _note_out(db, note.id)


@router.patch("/notes/{note_id}", response_model=NoteOut)
async def update_note(
    note_id: str,
    body: NoteUpdate,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> NoteOut:
    note = await db.get(Note, parse_uuid(note_id))
    if note is None or note.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "note not found")
    if body.field_values is not None:
        note.field_values = _format_note_field_values(body.field_values)
    nt = await db.get(NoteType, note.note_type_id)
    cards = (await db.scalars(select(Card).where(Card.note_id == note.id))).all()
    deck_id = cards[0].deck_id if cards else None
    if deck_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "note has no cards to update")
    await sync_cards(db, note, nt, deck_id, tags=body.tags)
    if body.field_values is not None:
        # Cached grades were judged against the old reference answer.
        await db.execute(
            delete(GradingCache).where(
                GradingCache.card_id.in_(select(Card.id).where(Card.note_id == note.id))
            )
        )
    await db.commit()
    return await _note_out(db, note.id)


@router.delete("/notes/{note_id}", status_code=204)
async def delete_note(
    note_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> None:
    note = await db.get(Note, parse_uuid(note_id))
    if note is None or note.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "note not found")
    await db.delete(note)
    await db.commit()


@router.get("/cards", response_model=list[CardOut])
async def list_cards(
    deck_id: str | None = None,
    direct_only: bool = False,
    tag: str | None = None,
    search: str | None = None,
    include_suspended: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CardOut]:
    """Browse — also serves §9.5's "everything else" manual-override view."""
    stmt = select(Card).join(Deck, Deck.id == Card.deck_id).where(Deck.user_id == user.id)
    if deck_id:
        parsed_id = parse_uuid(deck_id, "deck_id")
        if direct_only:
            stmt = stmt.where(Card.deck_id == parsed_id)
        else:
            from app.services.queue_service import deck_scope
            scope = await deck_scope(db, user, parsed_id)
            if scope and scope.deck_ids:
                stmt = stmt.where(Card.deck_id.in_(scope.deck_ids))
            else:
                stmt = stmt.where(Card.deck_id == parsed_id)
    if not include_suspended:
        stmt = stmt.where(Card.suspended.is_(False))
    if direct_only:
        stmt = stmt.order_by(Card.position.is_(None), Card.position, Card.id).limit(limit + offset)
    else:
        stmt = stmt.order_by(Card.due.is_(None), Card.due).limit(limit + offset)

    cards = list((await db.scalars(stmt)).all())
    # Tag filtering happens here rather than in SQL: TEXT[] degrades to JSON on
    # SQLite, so array containment is not portable (see app/models docstring).
    if tag:
        cards = [c for c in cards if tag in (c.tags or [])]
    out = [card_out(c) for c in cards]
    if search:
        needle = search.lower()
        out = [c for c in out if needle in c.front.lower() or needle in c.back.lower()]
    return out[offset : offset + limit]


@router.post("/cards/reorder", response_model=list[CardOut])
async def reorder_cards(
    body: CardReorderRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CardOut]:
    """Reorder and/or move cards across decks in one batch transaction."""
    cards_out = []
    for item in body.items:
        card = await _owned_card(db, user, parse_uuid(item.id))
        if item.deck_id:
            deck = await _owned_deck(db, user, parse_uuid(item.deck_id))
            card.deck_id = deck.id
        card.position = item.position
        cards_out.append(card)
    await db.commit()
    for c in cards_out:
        await db.refresh(c)
    return [card_out(c) for c in cards_out]


@router.post("/cards/{card_id}/suspend", response_model=CardOut)
async def toggle_suspend(
    card_id: str,
    suspended: bool = True,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardOut:
    card = await _owned_card(db, user, parse_uuid(card_id))
    card.suspended = suspended
    await db.commit()
    await db.refresh(card)
    return card_out(card)


@router.post("/cards/{card_id}/postpone")
async def postpone_card(
    card_id: str,
    hours: int = Query(default=4, ge=1, le=168),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Postpone a card's due timestamp so it does not reappear immediately in the session queue."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    now = datetime.now(UTC)
    card.due = now + timedelta(hours=hours)
    await db.commit()
    return {"card_id": str(card.id), "due": card.due.isoformat(), "postponed_hours": hours}


def format_interval_delta(delta: timedelta) -> str:
    secs = max(0, delta.total_seconds())
    if secs < 60:
        return f"{int(secs)}s"
    if secs < 3600:
        mins = secs / 60
        return f"{int(mins)}m" if mins.is_integer() else f"{mins:.1f}m"
    if secs < 86400:
        hours = secs / 3600
        return f"{int(hours)}h" if hours.is_integer() else f"{hours:.1f}h"
    days = secs / 86400
    if days >= 365:
        return f"{days / 365:.1f}y"
    if days >= 30:
        return f"{days / 30:.1f}mo"
    return f"{int(days)}d" if days.is_integer() else f"{days:.1f}d"


@router.get("/cards/{card_id}/analytics", response_model=CardAnalyticsOut)
async def get_card_analytics(
    card_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardAnalyticsOut:
    """Retrieve detailed learning analytics, memory stats, weak points, and history for a single card."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    now = datetime.now(UTC)

    # 1. Fetch review logs
    stmt = (
        select(ReviewLog)
        .where(ReviewLog.card_id == card.id)
        .order_by(ReviewLog.reviewed_at.desc())
    )
    logs = list((await db.scalars(stmt)).all())

    total_reviews = len(logs)
    total_overridden = sum(1 for log_item in logs if log_item.overridden)

    # 2. Performance metrics
    recall_count = sum(1 for log_item in logs if log_item.final_grade in ("hard", "good", "easy"))
    recall_rate = round((recall_count / total_reviews) * 100, 1) if total_reviews > 0 else 0.0

    rating_counts = {"again": 0, "hard": 0, "good": 0, "easy": 0}
    for log_item in logs:
        rating_counts[log_item.final_grade] = rating_counts.get(log_item.final_grade, 0) + 1

    rating_percentages = {
        k: round((v / total_reviews) * 100, 1) if total_reviews > 0 else 0.0
        for k, v in rating_counts.items()
    }

    latencies = [log_item.latency_ms for log_item in logs if log_item.latency_ms is not None and log_item.latency_ms > 0]
    if latencies:
        avg_latency = int(sum(latencies) / len(latencies))
        fastest_latency = min(latencies)
        slowest_latency = max(latencies)
        automaticity_achieved = avg_latency <= 3000 and recall_rate >= 80.0
    else:
        avg_latency = None
        fastest_latency = None
        slowest_latency = None
        automaticity_achieved = None

    # 3. Retrievability and next intervals via FSRS
    retrievability = None
    next_intervals = None
    try:
        fsrs = FSRSService(fuzz=False)
        fsrs_card = FSRSService.to_fsrs_card(
            state=card.state,
            stability=card.stability,
            difficulty=card.difficulty,
            step=card.step,
            due=card.due,
            last_review=card.last_review,
        )
        if card.stability is not None and card.last_review is not None:
            retrievability = round(float(fsrs.retrievability(fsrs_card, now)), 4)

        intervals = {}
        for rating_key, rating_val in [
            ("again", Rating.Again),
            ("hard", Rating.Hard),
            ("good", Rating.Good),
            ("easy", Rating.Easy),
        ]:
            simulated, _ = fsrs.schedule(fsrs_card, rating_val, now)
            delta = simulated.due - now
            intervals[rating_key] = format_interval_delta(delta)
        next_intervals = CardNextIntervalsOut(**intervals)
    except Exception:
        pass

    log_items = [
        CardReviewLogItemOut(
            id=entry.id,
            reviewed_at=entry.reviewed_at,
            final_grade=entry.final_grade,
            typed_answer=entry.typed_answer,
            latency_ms=entry.latency_ms,
            llm_grade=entry.llm_grade,
            llm_reasoning=entry.llm_reasoning,
            llm_confidence=entry.llm_confidence,
            overridden=entry.overridden,
            user_confidence=entry.user_confidence,
            is_blitz=entry.is_blitz,
            weaknesses=entry.weaknesses or [],
            improvements=entry.improvements or [],
            solution_score=entry.solution_score,
            solution_grade=entry.solution_grade,
            solution_reasoning=entry.solution_reasoning,
            tests_score=entry.tests_score,
            tests_grade=entry.tests_grade,
            tests_reasoning=entry.tests_reasoning,
        )
        for entry in logs
    ]

    code_history = await code_score_service.score_history(db, card.id)
    return CardAnalyticsOut(
        card=card_out(card),
        retrievability=retrievability,
        next_intervals=next_intervals,
        total_reviews=total_reviews,
        recall_rate=recall_rate,
        rating_counts=rating_counts,
        rating_percentages=rating_percentages,
        avg_latency_ms=avg_latency,
        fastest_latency_ms=fastest_latency,
        slowest_latency_ms=slowest_latency,
        automaticity_achieved=automaticity_achieved,
        total_overridden=total_overridden,
        active_weaknesses=list(card.active_weaknesses or []),
        weakness_history=list(card.weakness_history or []),
        review_logs=log_items,
        code_score_history=code_history if code_history["attempts"] else None,
    )


@router.patch("/cards/{card_id}/memory-note", response_model=CardOut)
async def update_card_memory_note(
    card_id: str,
    body: CardMemoryNoteIn,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardOut:
    """Update or clear personal memory anchor / documentation note on a card."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    note_text = body.memory_note.strip()
    card.documentation = note_text if note_text else None
    await db.commit()
    await db.refresh(card)
    return card_out(card)


@router.patch("/cards/{card_id}/lexicon-glosses", response_model=CardOut)
async def update_card_lexicon_glosses(
    card_id: str,
    body: CardLexiconGlossesUpdate,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardOut:
    """Update saved lexicon/concordance glosses on a card."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    card.lexicon_glosses = body.glosses
    await db.commit()
    await db.refresh(card)
    return card_out(card)


@router.post("/cards/{card_id}/lexicon-glosses", response_model=CardOut)
async def add_card_lexicon_gloss(
    card_id: str,
    body: CardLexiconGlossAdd,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardOut:
    """Merge/append a single lexicon gloss onto a card without overwriting existing definitions."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    gloss = dict(body.gloss or {})
    term = str(gloss.get("term", "")).strip()
    if not term:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "gloss term cannot be empty")
    gloss["term"] = term
    if not gloss.get("pinned_at"):
        gloss["pinned_at"] = datetime.now(UTC).isoformat()
    merged = merge_lexicon_glosses(card.lexicon_glosses, [gloss])
    card.lexicon_glosses = list(merged)
    await db.commit()
    await db.refresh(card)
    return card_out(card)


@router.patch("/priority")
async def set_priority(
    body: PriorityUpdate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    """One endpoint for deck | card | source | extract priority (§7)."""
    target_id = parse_uuid(body.id)
    if body.target == "deck":
        obj = await _owned_deck(db, user, target_id)
        obj.default_priority = body.priority
    elif body.target == "card":
        obj = await _owned_card(db, user, target_id)
        obj.priority = body.priority
    elif body.target == "source":
        obj = await db.get(Source, target_id)
        if obj is None or obj.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "source not found")
        obj.priority = body.priority
    elif body.target == "extract":
        obj = await db.get(Extract, target_id)
        source = await db.get(Source, obj.source_id) if obj else None
        if obj is None or source is None or source.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "extract not found")
        obj.priority = body.priority
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown target {body.target!r}")
    await db.commit()
    return {"target": body.target, "id": body.id, "priority": body.priority}


async def _note_out(db: AsyncSession, note_id: uuid.UUID) -> NoteOut:
    note = await db.get(Note, note_id)
    nt = await db.get(NoteType, note.note_type_id)
    cards = (await db.scalars(select(Card).where(Card.note_id == note.id))).all()
    return NoteOut(
        id=str(note.id),
        note_type_id=str(note.note_type_id),
        template_kind=nt.template_kind,
        field_values=note.field_values or {},
        created_at=note.created_at,
        cards=[card_out(c) for c in cards],
    )


def _distinct_locators(locators: list[str], limit: int = 20) -> list[str]:
    seen: list[str] = []
    for loc in locators:
        if loc and loc not in seen:
            seen.append(loc)
        if len(seen) >= limit:
            break
    return seen


@router.post("/decks/{deck_id}/documents", response_model=DeckDocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_deck_document(
    deck_id: str,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DeckDocumentOut:
    """Uploads a document (.pdf, .md, .txt, code file) attached to a specific deck for grounding."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    if not document_service.supported(file.filename or ""):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"unsupported file type; upload one of: {', '.join(document_service.SUPPORTED_SUFFIXES)}",
        )

    data = b""
    while chunk := await file.read(1 << 20):
        data += chunk
        if len(data) > document_service.MAX_DOCUMENT_BYTES:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"file exceeds {document_service.MAX_DOCUMENT_BYTES // (1024 * 1024)} MB",
            )

    try:
        parsed_title, segments = await asyncio.to_thread(
            document_service.extract_document, file.filename or "document", data
        )
    except DocumentError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    target_title = (title or "").strip() or parsed_title
    raw_text = "\n\n".join(s.text for s in segments)

    source = await ir_service.create_source(
        db,
        user.id,
        title=target_title,
        raw_text=raw_text,
        priority=deck.default_priority,
        segments=[(s.locator, s.text) for s in segments],
        for_reading=False,
    )

    doc_id = str(uuid.uuid4())
    locators = _distinct_locators([s.locator for s in segments], limit=20)
    now_iso = datetime.now(UTC).isoformat()
    doc_entry = {
        "id": doc_id,
        "source_id": str(source.id),
        "filename": file.filename or "document",
        "title": target_title,
        "segment_count": len(segments),
        "locators": locators,
        "uploaded_at": now_iso,
    }

    current_docs = list(deck.source_documents or [])
    current_docs.append(doc_entry)
    deck.source_documents = current_docs
    await db.commit()
    await db.refresh(deck)

    return DeckDocumentOut(
        id=doc_id,
        source_id=str(source.id),
        filename=file.filename or "document",
        title=target_title,
        segment_count=len(segments),
        locators=locators,
        uploaded_at=now_iso,
    )


@router.get("/decks/{deck_id}/documents", response_model=DeckDocumentsListResponse)
async def list_deck_documents(
    deck_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DeckDocumentsListResponse:
    """Lists all documents attached to a deck."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    docs_out: list[DeckDocumentOut] = []
    for d in (deck.source_documents or []):
        if isinstance(d, dict):
            doc_id = str(d.get("id") or d.get("source_id") or uuid.uuid4())
            source_id = str(d.get("source_id") or "")
            filename = str(d.get("filename") or d.get("title") or "document")
            title = str(d.get("title") or d.get("filename") or "Untitled Document")
            segment_count = int(d.get("segment_count") or 0)
            locators = list(d.get("locators") or [])
            uploaded_at = d.get("uploaded_at")
            docs_out.append(
                DeckDocumentOut(
                    id=doc_id,
                    source_id=source_id,
                    filename=filename,
                    title=title,
                    segment_count=segment_count,
                    locators=locators,
                    uploaded_at=uploaded_at,
                )
            )
        elif isinstance(d, str):
            docs_out.append(
                DeckDocumentOut(
                    id=str(uuid.uuid4()),
                    source_id="",
                    filename=d,
                    title=d,
                    segment_count=0,
                    locators=[],
                    uploaded_at=None,
                )
            )
    return DeckDocumentsListResponse(deck_id=str(deck.id), documents=docs_out)


@router.delete("/decks/{deck_id}/documents/{doc_id}")
async def delete_deck_document(
    deck_id: str,
    doc_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Removes a document from the deck."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    current_docs = list(deck.source_documents or [])
    new_docs = []
    removed_source_id = None
    for d in current_docs:
        if isinstance(d, dict):
            if str(d.get("id")) == doc_id or str(d.get("source_id")) == doc_id:
                removed_source_id = d.get("source_id")
                continue
        elif isinstance(d, str) and d == doc_id:
            continue
        new_docs.append(d)

    deck.source_documents = new_docs
    await db.commit()
    return {"status": "deleted", "doc_id": doc_id, "source_id": removed_source_id}


@router.post("/decks/{deck_id}/query-docs", response_model=QueryDeckDocsResponse)
async def query_deck_documents(
    deck_id: str,
    body: QueryDeckDocsRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> QueryDeckDocsResponse:
    """Finds information within attached deck docs for a query / highlighted code block."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    from app.services.code_ai_service import CodeAiService, rank_extracts_for_query

    ai_svc = CodeAiService.for_user(user, body.model)
    source_ids = []
    curr_deck: Deck | None = deck
    visited_deck_ids = set()
    while curr_deck and curr_deck.user_id == user.id and curr_deck.id not in visited_deck_ids:
        visited_deck_ids.add(curr_deck.id)
        for d in (curr_deck.source_documents or []):
            if isinstance(d, dict) and d.get("source_id"):
                try:
                    sid = parse_uuid(d["source_id"])
                    wanted = not body.doc_id or body.doc_id in (str(sid), str(d.get("id")))
                    if wanted and sid not in source_ids:
                        source_ids.append(sid)
                except Exception:
                    pass
        if curr_deck.parent_id:
            curr_deck = await db.get(Deck, curr_deck.parent_id)
        else:
            break

    if not source_ids:
        return QueryDeckDocsResponse(
            found_info="No documentation attached to this deck. Upload documentation using the 'Deck Docs' button.",
            doc_citation=None,
            explanation=None,
            key_takeaway=None,
            citations=[],
            model_used=ai_svc.grading_service.model,
            available_models=[],
        )

    rows = (
        await db.execute(
            select(Extract, Source)
            .join(Source, Extract.source_id == Source.id)
            .where(Extract.source_id.in_(source_ids))
        )
    ).all()

    if not rows:
        return QueryDeckDocsResponse(
            found_info="Attached documents contain no readable extracts.",
            doc_citation=None,
            explanation=None,
            key_takeaway=None,
            citations=[],
            model_used=ai_svc.grading_service.model,
            available_models=[],
        )

    top_excerpts = rank_extracts_for_query(
        query=body.query,
        extracts_with_sources=rows,
        top_k=5,
    )

    from app.services.grading_service import GradingUnavailable, VramExhaustedError

    try:
        res = await ai_svc.query_deck_docs(
            query=body.query,
            doc_excerpts=top_excerpts,
            full_code=body.full_code,
            language=body.language,
            model=ai_svc.grading_service.model,
        )
    except (GradingUnavailable, VramExhaustedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return QueryDeckDocsResponse(**res)


# ── Neuroscience Enhancements ────────────────────────────────────────────────


@router.patch("/cards/{card_id}/neuro-props", response_model=CardOut)
@router.patch("/decks/cards/{card_id}/neuro-props", response_model=CardOut)
async def update_card_neuro_props(
    card_id: str,
    body: CardNeuroPropsUpdate,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> CardOut:
    """Updates neuroscience-specific attributes (schema checkpoint, locus, coordinates, mnemonic)."""
    card = await _owned_card(db, user, parse_uuid(card_id))
    for key, val in body.model_dump(exclude_unset=True).items():
        setattr(card, key, val)
    await db.commit()
    await db.refresh(card)
    return card_out(card)


@router.post("/decks/{deck_id}/auto-palace", response_model=list[CardOut])
@router.post("/{deck_id}/auto-palace", response_model=list[CardOut])
async def auto_generate_memory_palace(
    deck_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CardOut]:
    """Arranges cards in this deck into a virtual memory palace layout (rooms + loci + coordinates)."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    cards = list(
        (
            await db.scalars(
                select(Card)
                .where(Card.deck_id == deck.id, Card.suspended.is_(False))
                .order_by(Card.position, Card.id)
            )
        ).all()
    )
    if not cards:
        return []

    rooms = [
        "Grand Vestibule",
        "Library of Epistemology",
        "Observatory Gallery",
        "Atrium of First Principles",
        "Vault of Axioms",
        "Sanctum of Dialectics",
        "Laboratory Alcove",
        "Rotunda of Socratic Inquiry",
    ]
    loci_names = [
        "North Pedestal",
        "East Bookshelf",
        "South Alcove",
        "West Hearth",
        "Center Fountain",
        "Marble Table",
        "Gilded Cornice",
        "Bronze Sundial",
    ]

    import math

    for idx, card in enumerate(cards):
        room_idx = idx // len(loci_names)
        room_name = rooms[room_idx % len(rooms)]
        locus_name = loci_names[idx % len(loci_names)]
        card.spatial_locus = f"{room_name} · {locus_name}"

        room_col = room_idx % 3
        room_row = room_idx // 3
        pos_in_room = idx % len(loci_names)
        angle = (2 * math.pi / len(loci_names)) * pos_in_room
        radius = 120.0

        card.spatial_x = round(room_col * 400.0 + 200.0 + radius * math.cos(angle), 1)
        card.spatial_y = round(room_row * 400.0 + 200.0 + radius * math.sin(angle), 1)

    await db.commit()
    for c in cards:
        await db.refresh(c)
    return [card_out(c) for c in cards]


@router.post("/decks/{deck_id}/clear-palace", response_model=list[CardOut])
@router.post("/{deck_id}/clear-palace", response_model=list[CardOut])
@router.delete("/decks/{deck_id}/auto-palace", response_model=list[CardOut])
@router.delete("/{deck_id}/auto-palace", response_model=list[CardOut])
async def clear_memory_palace(
    deck_id: str,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CardOut]:
    """Clears memory palace loci and coordinates for all cards in this deck, restoring clean sequential order."""
    deck = await _owned_deck(db, user, parse_uuid(deck_id))
    cards = list(
        (
            await db.scalars(
                select(Card)
                .where(Card.deck_id == deck.id)
                .order_by(Card.position, Card.id)
            )
        ).all()
    )
    if not cards:
        return []

    for idx, card in enumerate(cards):
        card.spatial_locus = None
        card.spatial_x = None
        card.spatial_y = None
        if card.position is None:
            card.position = idx

    await db.commit()
    for c in cards:
        await db.refresh(c)
    return [card_out(c) for c in cards]



