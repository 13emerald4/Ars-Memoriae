"""Learn & Practice — teach the idea before testing recall, across Easy / Medium / Hard tiers."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Card, CardLesson, CardReference, Extract, User
from app.services.grading_service import GradingService, GradingUnavailable
from app.services.rendering import render

log = logging.getLogger(__name__)

# Enough to teach one idea in full Socratic Parsimony depth (Core idea, 2-3
# 45+ word Answer-First subsections + commented code example, Think it through).
LESSON_MAX_WORDS = 380
VALID_DIFFICULTIES = ("easy", "medium", "hard")


def normalize_difficulty(value: str | None) -> str:
    raw = (value or "medium").strip().lower()
    if raw in VALID_DIFFICULTIES:
        return raw
    return "medium"


def normalize_lesson_variants(
    socratic_lessons: dict[str, Any] | None = None,
    socratic_lesson: str | None = None,
    key_points: list[str] | None = None,
    model_used: str | None = "preseeded",
) -> tuple[str, list[str], dict[str, dict[str, Any]]]:
    """Normalize either 3-tier ``socratic_lessons`` or legacy single ``socratic_lesson``.

    Returns ``(medium_body, medium_key_points, variants_dict)``.
    """
    variants: dict[str, dict[str, Any]] = {}
    if isinstance(socratic_lessons, dict):
        for tier in VALID_DIFFICULTIES:
            raw_tier = socratic_lessons.get(tier)
            if isinstance(raw_tier, str) and raw_tier.strip():
                variants[tier] = {
                    "body": raw_tier.strip(),
                    "key_points": [],
                    "model_used": model_used,
                }
            elif isinstance(raw_tier, dict):
                body = str(raw_tier.get("body") or raw_tier.get("lesson") or "").strip()
                raw_kps = raw_tier.get("key_points")
                kps = [str(p).strip() for p in raw_kps if str(p).strip()] if isinstance(raw_kps, list) else []
                tier_model = str(raw_tier.get("model_used") or model_used or "").strip() or model_used
                if body:
                    variants[tier] = {
                        "body": body,
                        "key_points": kps[:8],
                        "model_used": tier_model,
                    }

    legacy_body = (socratic_lesson or "").strip()
    legacy_kps = [str(p).strip() for p in (key_points or []) if str(p).strip()][:8]
    if legacy_body and "medium" not in variants:
        variants["medium"] = {
            "body": legacy_body,
            "key_points": legacy_kps,
            "model_used": model_used,
        }
    elif "medium" in variants and not variants["medium"]["key_points"] and legacy_kps:
        variants["medium"]["key_points"] = legacy_kps

    primary = variants.get("medium") or variants.get("easy") or variants.get("hard")
    if primary:
        return primary["body"], list(primary["key_points"]), variants
    return legacy_body, legacy_kps, variants


def _extract_cached_variants(cached: CardLesson | None) -> dict[str, dict[str, Any]]:
    if cached is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    raw_variants = cached.variants if isinstance(cached.variants, dict) else {}
    for tier in VALID_DIFFICULTIES:
        v = raw_variants.get(tier)
        if isinstance(v, dict):
            body = str(v.get("body") or v.get("lesson") or "").strip()
            if body:
                kps = [str(p).strip() for p in (v.get("key_points") or []) if str(p).strip()]
                out[tier] = {
                    "body": body,
                    "key_points": kps,
                    "model_used": v.get("model_used") or cached.model_used,
                }
    if "medium" not in out and cached.body and cached.body.strip():
        out["medium"] = {
            "body": cached.body.strip(),
            "key_points": [str(p).strip() for p in (cached.key_points or []) if str(p).strip()],
            "model_used": cached.model_used,
        }
    return out


async def _citations(db: AsyncSession, card: Card) -> list[dict]:
    rows = (
        await db.execute(
            select(CardReference, Extract.content)
            .outerjoin(Extract, Extract.id == CardReference.extract_id)
            .where(CardReference.card_id == card.id)
            .order_by(CardReference.position, CardReference.created_at)
        )
    ).all()
    return [
        {
            "quote": ref.quote or "",
            "quote_verified": ref.quote_verified,
            "locator": ref.locator,
            "source_title": ref.source_title,
            "extract_id": str(ref.extract_id) if ref.extract_id else None,
            "passage": passage,
        }
        for ref, passage in rows
    ]


def _teaching_text(citations: list[dict]) -> list[str]:
    """What the model is allowed to teach from."""
    out: list[str] = []
    for c in citations:
        text = (c.get("passage") or "").strip() or (c.get("quote") or "").strip()
        if text:
            out.append(text)
    return out


def _fallback_body(citations: list[dict]) -> str:
    parts = []
    for c in citations:
        text = (c.get("passage") or "").strip() or (c.get("quote") or "").strip()
        if not text:
            continue
        where = c.get("locator") or c.get("source_title")
        parts.append(f"{where}\n\n{text}" if where else text)
    return "\n\n———\n\n".join(parts)


async def get_lesson(
    db: AsyncSession,
    user: User,
    card: Card,
    *,
    difficulty: str = "medium",
    regenerate: bool = False,
    model: str | None = None,
) -> dict:
    """Return or regenerate a Socratic lesson at ``difficulty`` (easy/medium/hard)."""
    diff = normalize_difficulty(difficulty)
    cached = await db.get(CardLesson, card.id)
    citations = await _citations(db, card)

    service = GradingService.for_user(user, requested_model=model)
    effective_model = service.model
    variants = _extract_cached_variants(cached)
    cached_variant = variants.get(diff)

    if (
        not regenerate
        and cached_variant is not None
        and cached_variant["body"]
        and cached_variant.get("model_used") in (effective_model, "imported", "preseeded")
    ):
        return {
            "available": True,
            "reason": None,
            "body": cached_variant["body"],
            "key_points": list(cached_variant["key_points"]),
            "generated": True,
            "model_used": cached_variant.get("model_used"),
            "cached": True,
            "citations": citations,
            "difficulty": diff,
            "available_difficulties": [d for d in VALID_DIFFICULTIES if d in variants],
            "variants": variants,
            "is_temporary": False,
        }

    note = card.note
    field_values = note.field_values or {}
    why = (field_values.get("why") or "").strip()
    doc = (field_values.get("documentation") or "").strip()
    thematic = (field_values.get("thematic_nature") or "").strip()

    front, back = render(
        note.note_type.template_kind, field_values, card.template_slot
    )

    passages = _teaching_text(citations)
    note_excerpts = [p for p in [why, doc, thematic] if p]
    if passages:
        seen_norm = {p.strip().lower() for p in passages}
        for extra in [*note_excerpts, back.strip() if back else ""]:
            if extra and extra.strip().lower() not in seen_norm:
                passages.append(extra.strip())
                seen_norm.add(extra.strip().lower())
    else:
        if note_excerpts:
            passages = note_excerpts
        elif back and back.strip():
            passages = [back.strip()]
        elif cached_variant and cached_variant["body"]:
            passages = [cached_variant["body"]]
        elif variants:
            any_v = next(iter(variants.values()))
            if any_v.get("body"):
                passages = [any_v["body"]]

    def source_only(reason: str | None) -> dict:
        fallback_body = _fallback_body(citations) if citations else (why or doc or back)
        return {
            "available": bool(fallback_body.strip()),
            "reason": reason,
            "body": fallback_body,
            "key_points": [],
            "generated": False,
            "model_used": None,
            "cached": False,
            "citations": citations,
            "difficulty": diff,
            "available_difficulties": [d for d in VALID_DIFFICULTIES if d in variants],
            "variants": variants,
            "is_temporary": False,
        }

    if not user.llm_grading_consent:
        if regenerate:
            raise GradingUnavailable(
                "LLM consent is off — enable it in Settings to regenerate a Socratic lesson."
            )
        if citations or why or doc:
            return source_only("consent_not_given")
        return {
            "available": False,
            "reason": "no_citations",
            "body": "",
            "key_points": [],
            "generated": False,
            "model_used": None,
            "cached": False,
            "citations": [],
            "difficulty": diff,
            "available_difficulties": [d for d in VALID_DIFFICULTIES if d in variants],
            "variants": variants,
            "is_temporary": False,
        }

    if not passages:
        return {
            "available": False,
            "reason": "no_citations",
            "body": "",
            "key_points": [],
            "generated": False,
            "model_used": None,
            "cached": False,
            "citations": [],
            "difficulty": diff,
            "available_difficulties": [d for d in VALID_DIFFICULTIES if d in variants],
            "variants": variants,
            "is_temporary": False,
        }

    gen_kwargs: dict[str, Any] = {
        "front": front,
        "back": back,
        "passages": passages,
        "max_words": LESSON_MAX_WORDS,
        "model": effective_model,
    }
    if diff != "medium" or regenerate:
        gen_kwargs["difficulty"] = diff
    result = await service.generate_lesson(**gen_kwargs)

    used_model = service.last_used_model or effective_model
    updated_variants = dict(variants)
    updated_variants[diff] = {
        "body": result["lesson"],
        "key_points": list(result["key_points"]),
        "model_used": used_model,
    }

    # Never overwrite preseeded/imported default lessons when regenerating:
    # return the regenerated version ephemerally for the current session so
    # re-entering the card always restores the original default lesson.
    has_protected_default = (
        cached is not None
        and (
            cached.model_used in ("preseeded", "imported")
            or (
                cached_variant is not None
                and cached_variant.get("model_used") in ("preseeded", "imported")
            )
        )
    )
    is_temporary = bool(regenerate and has_protected_default)

    if not is_temporary:
        if cached is not None:
            cached.variants = updated_variants
            if diff == "medium" or not (cached.body or "").strip():
                cached.body = result["lesson"]
                cached.key_points = list(result["key_points"])
                cached.model_used = used_model
        else:
            db.add(
                CardLesson(
                    card_id=card.id,
                    body=result["lesson"],
                    key_points=list(result["key_points"]),
                    variants=updated_variants,
                    model_used=used_model,
                )
            )
        await db.commit()

    return {
        "available": True,
        "reason": None,
        "body": result["lesson"],
        "key_points": list(result["key_points"]),
        "generated": True,
        "model_used": used_model,
        "cached": False,
        "citations": citations,
        "difficulty": diff,
        "available_difficulties": [d for d in VALID_DIFFICULTIES if d in updated_variants],
        "variants": updated_variants,
        "is_temporary": is_temporary,
    }
