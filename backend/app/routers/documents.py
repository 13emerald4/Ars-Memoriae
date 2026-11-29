"""Upload a document, generate a deck from it, keep the citations.

The chain is: upload -> the document becomes an IR source whose extracts each
remember their page/heading -> the model proposes cards, each quoting the span
it used -> the user approves -> cards are created with those citations
attached, so review can show the reading behind the answer.

Generation is deliberately a *proposal*: nothing is written until
``/accept-deck``, matching how grading and IR card generation already work.
Approving LLM output before it becomes durable is the pattern this app is
built around, and bulk-generating a hundred cards is the last place to break
it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import CardLesson, CardReference, Deck, Extract, KnowledgeNode, Note, Source, User
from app.routers.deps import current_user, parse_uuid
from app.schemas.documents import (
    AcceptDeckRequest,
    AcceptDeckResponse,
    CitedCard,
    DocumentOut,
    GenerateDeckRequest,
    GenerateDeckResponse,
)
from app.services import document_service, ir_service, tree_service
from app.services.document_service import DocumentError
from app.services.grading_service import GradingService, GradingUnavailable
from app.services.note_service import default_note_type, sync_cards
from app.services.question_format_service import (
    format_question_with_code_blocks,
    split_solution_and_reference_tests,
    strip_exhaustive_assignment_comments,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["documents"])

# Sections are generated concurrently, but capped to 2 so a local model isn't
# swamped by large document chunks.
GENERATION_CONCURRENCY = 2


async def _owned_source(db: AsyncSession, user: User, source_id: uuid.UUID) -> Source:
    source = await db.get(Source, source_id)
    if source is None or source.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return source


@router.post("", response_model=DocumentOut, status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    parent_node_id: str | None = Form(default=None),
    priority: int = Form(default=50),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentOut:
    """Ingest a document as reading material with citable segments."""
    if not document_service.supported(file.filename or ""):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"unsupported file type; upload one of: "
            f"{', '.join(document_service.SUPPORTED_SUFFIXES)}",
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
        # Parsing a large PDF is CPU-bound; keep it off the event loop.
        parsed_title, segments = await asyncio.to_thread(
            document_service.extract_document, file.filename or "document", data
        )
    except DocumentError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    node_id = None
    if parent_node_id:
        node = await db.get(KnowledgeNode, parse_uuid(parent_node_id, "parent_node_id"))
        if node is None or node.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "parent node not found")
        node_id = node.id

    target_title = (title or "").strip() or parsed_title
    raw_text = "\n\n".join(s.text for s in segments)

    # Check for exact identical source for this user to prevent duplicate tree nodes
    existing_source = await db.scalar(
        select(Source).where(
            Source.user_id == user.id,
            Source.title == target_title,
            Source.raw_text == raw_text,
        )
    )
    if existing_source is not None:
        source_node = await db.scalar(
            select(KnowledgeNode).where(KnowledgeNode.source_id == existing_source.id)
        )
        return DocumentOut(
            source_id=str(existing_source.id),
            title=existing_source.title,
            segment_count=len(segments),
            locators=_distinct_locators([s.locator for s in segments]),
            node_id=str(source_node.id) if source_node else None,
        )

    # Clean up any un-cited draft source with the same title from previous upload attempts
    existing_draft = await db.scalar(
        select(Source).where(
            Source.user_id == user.id,
            Source.title == target_title,
            Source.for_reading.is_(False),
        )
    )
    if existing_draft is not None:
        has_citations = await db.scalar(
            select(func.count(CardReference.id))
            .join(Extract, Extract.id == CardReference.extract_id)
            .where(Extract.source_id == existing_draft.id)
        )
        if not has_citations:
            await tree_service.detach_entity_node(db, KnowledgeNode.source_id == existing_draft.id)
            await db.delete(existing_draft)
            await db.flush()

    source = await ir_service.create_source(
        db,
        user.id,
        title=target_title,
        raw_text=raw_text,
        priority=max(0, min(100, priority)),
        parent_node_id=node_id,
        segments=[(s.locator, s.text) for s in segments],
        # This document exists to generate and cite cards from — it must never
        # be auto-surfaced in Review as something to read (see Source.for_reading).
        for_reading=False,
    )
    await db.commit()

    source_node = await db.scalar(
        select(KnowledgeNode).where(KnowledgeNode.source_id == source.id)
    )
    return DocumentOut(
        source_id=str(source.id),
        title=source.title,
        segment_count=len(segments),
        locators=_distinct_locators([s.locator for s in segments]),
        node_id=str(source_node.id) if source_node else None,
    )


def _distinct_locators(locators: list[str], limit: int = 12) -> list[str]:
    seen: list[str] = []
    for loc in locators:
        if loc and loc not in seen:
            seen.append(loc)
        if len(seen) >= limit:
            break
    return seen


@router.post("/{source_id}/generate-deck", response_model=GenerateDeckResponse)
async def generate_deck(
    source_id: str,
    body: GenerateDeckRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> GenerateDeckResponse:
    """Propose cards for a slice of the document, each citing its passage.

    Returns ``degraded`` rather than an error when the key or consent is
    missing, so the caller gets the same "this is off, here's why" shape the
    grading path uses instead of a 4xx it has to special-case.
    """
    source = await _owned_source(db, user, parse_uuid(source_id))

    extracts = list(
        (
            await db.scalars(
                select(Extract)
                .where(Extract.source_id == source.id)
                .order_by(Extract.position)
            )
        ).all()
    )
    total = len(extracts)
    window = extracts[body.start_section : body.start_section + body.max_sections]

    if not user.llm_grading_consent:
        return GenerateDeckResponse(
            source_id=str(source.id), title=source.title, sections_total=total,
            degraded=True, reason="consent_not_given",
        )
    if not window:
        return GenerateDeckResponse(
            source_id=str(source.id), title=source.title, sections_total=total,
            degraded=True, reason="no_sections_in_range",
        )

    service = GradingService.for_user(user, body.model)
    semaphore = asyncio.Semaphore(GENERATION_CONCURRENCY)

    async def one(extract: Extract, idx: int) -> tuple[Extract, list[dict] | str]:
        async with semaphore:
            if idx > 0:
                await asyncio.sleep(0.4 * idx)
            try:
                return extract, await service.generate_cards_with_citations(
                    extract.content,
                    extract.locator or "",
                    body.max_cards_per_section,
                    model=service.model,
                    thinking_budget=body.thinking_budget,
                )
            except GradingUnavailable as exc:
                return extract, str(exc)

    results = await asyncio.gather(*(one(e, i) for i, e in enumerate(window)))

    cards: list[CitedCard] = []
    warnings: list[str] = []
    failures = 0
    for extract, outcome in results:
        where = extract.locator or f"section {extract.position + 1}"
        if isinstance(outcome, str):
            failures += 1
            warnings.append(f"{where}: {outcome}")
            continue
        for c in outcome:
            if not c["quote_verified"] and c["quote"]:
                warnings.append(
                    f"{where}: a quote could not be found in the source text and was "
                    "dropped — the full passage is cited instead"
                )
            cards.append(
                CitedCard(
                    kind=c["kind"],
                    front=c["front"],
                    back=c["back"],
                    cloze_text=c["cloze_text"],
                    quote=c["quote"] if c["quote_verified"] else "",
                    quote_verified=c["quote_verified"],
                    locator=extract.locator,
                    extract_id=str(extract.id),
                    socratic_lesson=c.get("socratic_lesson"),
                    key_points=c.get("key_points") or [],
                    socratic_lessons=c.get("socratic_lessons"),
                )
            )

    next_section = body.start_section + len(window)
    if failures > 0:
        detail = "; ".join(sorted(set(warnings))[:5]) or "Deck generation failed on the selected model."
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)

    return GenerateDeckResponse(
        source_id=str(source.id),
        title=source.title,
        cards=cards,
        sections_used=len(window),
        sections_total=total,
        next_section=next_section if next_section < total else None,
        degraded=False,
        reason=None,
        warnings=sorted(set(warnings))[:20],
    )


@router.post("/{source_id}/accept-deck", response_model=AcceptDeckResponse, status_code=201)
async def accept_deck(
    source_id: str,
    body: AcceptDeckRequest,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> AcceptDeckResponse:
    """Create the approved cards, each keeping its citation into the document."""
    source = await _owned_source(db, user, parse_uuid(source_id))

    existing = await db.scalar(select(Deck).where(Deck.user_id == user.id, Deck.name == body.deck))
    deck_created = existing is None
    thematic_nature = body.thematic_nature or f"Document Study: {source.title}"
    documentation = (
        body.documentation
        or f"Deck generated from document '{source.title}'. Includes {len(body.cards)} citable cards."
    )
    doc_meta = {"title": source.title, "source_id": str(source.id)}
    if source.url:
        doc_meta["url"] = source.url
    source_docs = list(body.source_documents) if body.source_documents else [doc_meta]

    deck = existing or Deck(
        user_id=user.id,
        name=body.deck,
        default_priority=body.priority if body.priority is not None else 50,
        thematic_nature=thematic_nature,
        documentation=documentation,
        source_documents=source_docs,
    )
    if deck_created:
        db.add(deck)
        await db.flush()
    else:
        existing_docs = list(deck.source_documents or [])
        if not any(isinstance(d, dict) and d.get("source_id") == str(source.id) for d in existing_docs):
            existing_docs.append(doc_meta)
            deck.source_documents = existing_docs
        if not deck.thematic_nature:
            deck.thematic_nature = thematic_nature
        if not deck.documentation:
            deck.documentation = documentation

    # Only extracts belonging to *this* document are citable, so a crafted
    # extract_id can't attach another user's reading to a card.
    owned_extracts = {
        e_id
        for (e_id,) in (
            await db.execute(select(Extract.id).where(Extract.source_id == source.id))
        ).all()
    }

    warnings: list[str] = []
    notes_created = 0
    cards_created = 0
    references_created = 0

    for i, item in enumerate(body.cards):
        is_cloze = item.kind == "cloze"
        is_code = (
            item.kind == "code"
            or bool(item.starter_code)
            or bool(item.starter_tests)
            or bool(item.reference_tests)
            or bool(item.test_cases)
        )
        if is_cloze:
            if not (item.cloze_text or "").strip():
                warnings.append(f"card {i}: cloze with no cloze_text — skipped")
                continue
            fields = {"Text": item.cloze_text, "Extra": item.back or ""}
        else:
            if not item.front.strip() or not item.back.strip():
                warnings.append(f"card {i}: front and back are both required — skipped")
                continue
            clean_back, clean_ref_tests = split_solution_and_reference_tests(
                item.back,
                item.reference_tests,
                is_code=is_code,
            )
            fields = {
                "Front": format_question_with_code_blocks(
                    item.front,
                    starter_code=item.starter_code,
                    language=item.language,
                ),
                "Back": clean_back,
            }
            if clean_ref_tests:
                fields["reference_tests"] = clean_ref_tests
            if is_code or clean_ref_tests:
                if item.title:
                    fields["title"] = item.title
                if item.starter_code:
                    fields["starter_code"] = strip_exhaustive_assignment_comments(
                        item.starter_code, strip_short_todo=False
                    )
                if item.starter_tests:
                    fields["starter_tests"] = strip_exhaustive_assignment_comments(
                        item.starter_tests, strip_short_todo=False
                    )
                if item.test_cases:
                    fields["test_cases"] = item.test_cases
                if item.language:
                    fields["language"] = item.language

        extract_id = None
        if item.extract_id:
            candidate = parse_uuid(item.extract_id, "extract_id")
            if candidate in owned_extracts:
                extract_id = candidate
            else:
                warnings.append(f"card {i}: citation did not belong to this document — dropped")

        nt = await default_note_type(
            db,
            user,
            "cloze" if is_cloze else "basic",
            grading_profile="math_code" if (is_code and not is_cloze) else "short_answer",
        )
        note = Note(user_id=user.id, note_type_id=nt.id, field_values=fields)
        db.add(note)
        await db.flush()
        card_doc = (
            item.quote
            if item.quote_verified
            else f"Cites '{source.title}' ({item.locator or 'Section'})"
        )
        new_cards = await sync_cards(
            db,
            note,
            nt,
            deck.id,
            tags=["document", source.title[:40]],
            origin="extract" if extract_id else "manual",
            origin_extract_id=extract_id,
            documentation=card_doc,
            thematic_nature=thematic_nature,
            source_documents=[doc_meta],
        )
        notes_created += 1
        cards_created += len(new_cards)

        from app.services.lesson_service import normalize_lesson_variants

        lesson_text, clean_kps, lesson_variants = normalize_lesson_variants(
            socratic_lessons=item.socratic_lessons,
            socratic_lesson=item.socratic_lesson,
            key_points=item.key_points,
            model_used="preseeded",
        )
        for card in new_cards:
            db.add(
                CardReference(
                    card_id=card.id,
                    source_id=source.id,
                    extract_id=extract_id,
                    quote=item.quote if item.quote_verified else "",
                    quote_verified=item.quote_verified,
                    locator=item.locator,
                    source_title=source.title,
                )
            )
            references_created += 1
            if lesson_text:
                db.add(
                    CardLesson(
                        card_id=card.id,
                        body=lesson_text,
                        key_points=clean_kps,
                        variants=lesson_variants,
                        model_used="preseeded",
                    )
                )

    await db.commit()
    return AcceptDeckResponse(
        deck_id=str(deck.id),
        deck_created=deck_created,
        notes_created=notes_created,
        cards_created=cards_created,
        references_created=references_created,
        warnings=warnings,
    )
