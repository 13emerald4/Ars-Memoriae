"""Sister-card interference detection (§14 Phase 4).

Two cards interfere when they *look* alike but must be answered differently —
"hablar / to speak" against "hablarse / to talk to each other". That, not raw
similarity, is what makes a pair hard: identical-on-both-sides pairs are merely
duplicates, and are worth surfacing for a different reason.

So each candidate pair is scored on both halves independently and classified:

    front similar + back different  -> interference  (the confusable case)
    front similar + back similar    -> duplicate
    front different + back similar  -> convergent    (two prompts, one answer)

Similarity is computed locally — token Jaccard blended with character-trigram
cosine, which catches morphological variants that token overlap alone misses.
Nothing is sent anywhere: the spec's "no GPU/inference infra needed" applies
here too, and an embedding call per note-pair would be a real cost for a
feature that runs over the whole collection.

Comparing every pair is O(n²), so candidates are blocked through an inverted
index: only notes sharing a reasonably distinctive token are ever scored.
"""

from __future__ import annotations

import asyncio
import math
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Note, NoteType, SisterPair, User
from app.services.rendering import render

# A token indexing more than this share of the collection carries no signal and
# would blow up the candidate set ("the", "what", a deck-wide prefix).
MAX_BLOCK_SHARE = 0.10
MAX_BLOCK_ABSOLUTE = 400

# Calibrated against known-confusable pairs (Australia/Austria, hablar/hablarse,
# Krebs first/final step) versus unrelated ones. With the adaptive weighting
# below, real confusables bottom out around 0.53 and unrelated pairs top out
# around 0.30, so 0.52 sits in a wide gap rather than on a cliff edge.
FRONT_SIMILAR = 0.52
BACK_SIMILAR = 0.52
MIN_TEXT_CHARS = 3

_WORD_RE = re.compile(r"[\w']+", re.UNICODE)
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "do", "does", "for", "from",
    "how", "in", "is", "it", "of", "on", "or", "that", "the", "to", "was", "were", "what",
    "when", "where", "which", "who", "why", "with",
}


@dataclass(slots=True)
class Candidate:
    note_a: uuid.UUID
    note_b: uuid.UUID
    front_similarity: float
    back_similarity: float
    kind: str
    front_a: str
    front_b: str


@dataclass(slots=True)
class _NoteSig:
    front_ok: bool
    front_tokens: frozenset[str]
    front_trigrams: frozenset[str]
    back_ok: bool
    back_tokens: frozenset[str]
    back_trigrams: frozenset[str]


# ── similarity primitives ───────────────────────────────────────────────────


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(normalize(text)) if w not in _STOPWORDS}


def trigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[^\w ]+", "", normalize(text)).replace("_", "")
    t = f"  {cleaned} "
    return {t[i : i + 3] for i in range(len(t) - 2)} if len(t) >= 3 else set()


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def cosine(a: set[str], b: set[str]) -> float:
    """Cosine over binary set membership — a plain overlap ratio normalized by
    the geometric mean of the two sizes, so a short string matching inside a
    long one doesn't score as high as two genuinely similar strings."""
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


MAX_TOKEN_WEIGHT = 0.65
TOKEN_WEIGHT_SATURATES_AT = 3


def _similarity_from_parts(
    ok_a: bool,
    tok_a: frozenset[str] | set[str],
    tri_a: frozenset[str] | set[str],
    ok_b: bool,
    tok_b: frozenset[str] | set[str],
    tri_b: frozenset[str] | set[str],
) -> float:
    if not ok_a or not ok_b or not tok_a or not tok_b:
        return 0.0
    n = min(len(tok_a), len(tok_b))
    w_token = MAX_TOKEN_WEIGHT * min(1.0, n / TOKEN_WEIGHT_SATURATES_AT)
    return w_token * jaccard(tok_a, tok_b) + (1 - w_token) * cosine(tri_a, tri_b)


def _build_sig(front: str, back: str) -> _NoteSig:
    norm_f = normalize(front)
    front_ok = len(norm_f) >= MIN_TEXT_CHARS
    front_tokens = frozenset(tokens(front)) if front_ok else frozenset()
    front_trigrams = frozenset(trigrams(front)) if (front_ok and front_tokens) else frozenset()

    norm_b = normalize(back)
    back_ok = len(norm_b) >= MIN_TEXT_CHARS
    back_tokens = frozenset(tokens(back)) if back_ok else frozenset()
    back_trigrams = frozenset(trigrams(back)) if (back_ok and back_tokens) else frozenset()

    return _NoteSig(
        front_ok=front_ok,
        front_tokens=front_tokens,
        front_trigrams=front_trigrams,
        back_ok=back_ok,
        back_tokens=back_tokens,
        back_trigrams=back_trigrams,
    )


def similarity(a: str, b: str) -> float:
    """Blend token overlap with character-trigram overlap.

    Tokens carry meaning; trigrams catch inflection and typos ("hablar" vs
    "hablarse"). The blend is *adaptive*, because a fixed weighting fails at
    both ends: on a one-word card Jaccard is brutally binary (0 or 1) and
    swamps the trigram signal that is the only thing distinguishing "hablar"
    from "hablarse", while on a long card trigrams rate any two sentences in
    the same language as vaguely alike. So token weight scales with how many
    tokens there actually are to compare, saturating at three.
    """
    if len(normalize(a)) < MIN_TEXT_CHARS or len(normalize(b)) < MIN_TEXT_CHARS:
        return 0.0
    tokens_a, tokens_b = tokens(a), tokens(b)
    if not tokens_a or not tokens_b:
        # Nothing but stopwords on one side. Trigrams would happily rate
        # "what is the of a" against "when is the of an" as near-identical,
        # but there is no content to base a confusability claim on.
        return 0.0
    return _similarity_from_parts(True, tokens_a, trigrams(a), True, tokens_b, trigrams(b))


def classify(front_sim: float, back_sim: float) -> str | None:
    front_close = front_sim >= FRONT_SIMILAR
    back_close = back_sim >= BACK_SIMILAR
    if front_close and back_close:
        return "duplicate"
    if front_close:
        return "interference"
    if back_close:
        return "convergent"
    return None


# ── detection ───────────────────────────────────────────────────────────────


def find_candidates(items: list[tuple[uuid.UUID, str, str]]) -> list[Candidate]:
    """``items`` is [(note_id, front, back)]. Returns classified pairs.

    Blocking keeps this near-linear on real collections: a pair is only scored
    if it shares a token that isn't collection-wide boilerplate.
    """
    total = len(items)
    if total < 2:
        return []

    by_id: dict[uuid.UUID, tuple[str, str]] = {}
    sigs: dict[uuid.UUID, _NoteSig] = {}
    index: dict[str, list[uuid.UUID]] = defaultdict(list)
    for note_id, front, back in items:
        by_id[note_id] = (front, back)
        sig = _build_sig(front, back)
        sigs[note_id] = sig
        for token in sig.front_tokens | sig.back_tokens:
            index[token].append(note_id)

    cap = max(2, min(MAX_BLOCK_ABSOLUTE, int(total * MAX_BLOCK_SHARE)))
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for note_ids in index.values():
        if len(note_ids) < 2 or len(note_ids) > cap:
            continue
        for i, a in enumerate(note_ids):
            for b in note_ids[i + 1 :]:
                pairs.add((a, b) if a < b else (b, a))

    out: list[Candidate] = []
    for a, b in pairs:
        sig_a = sigs[a]
        sig_b = sigs[b]
        front_sim = _similarity_from_parts(
            sig_a.front_ok,
            sig_a.front_tokens,
            sig_a.front_trigrams,
            sig_b.front_ok,
            sig_b.front_tokens,
            sig_b.front_trigrams,
        )
        back_sim = _similarity_from_parts(
            sig_a.back_ok,
            sig_a.back_tokens,
            sig_a.back_trigrams,
            sig_b.back_ok,
            sig_b.back_tokens,
            sig_b.back_trigrams,
        )
        kind = classify(front_sim, back_sim)
        if kind is None:
            continue
        front_a = by_id[a][0]
        front_b = by_id[b][0]
        out.append(
            Candidate(
                note_a=a,
                note_b=b,
                front_similarity=round(front_sim, 4),
                back_similarity=round(back_sim, 4),
                kind=kind,
                front_a=front_a,
                front_b=front_b,
            )
        )

    # Most-confusable first: interference before duplicates, then by how alike.
    order = {"interference": 0, "convergent": 1, "duplicate": 2}
    out.sort(key=lambda c: (order[c.kind], -max(c.front_similarity, c.back_similarity)))
    return out


async def scan_user(db: AsyncSession, user: User, limit: int = 200) -> dict:
    """Recompute sister pairs for one user, preserving dismissals."""
    rows = (
        await db.execute(
            select(Note, NoteType)
            .join(NoteType, NoteType.id == Note.note_type_id)
            .where(Note.user_id == user.id)
        )
    ).all()

    items: list[tuple[uuid.UUID, str, str]] = []
    for note, note_type in rows:
        # A note's first card is representative enough for interference; scoring
        # every cloze deletion separately mostly finds a note against itself.
        front, back = render(note_type.template_kind, note.field_values or {}, "default")
        if note_type.template_kind == "cloze":
            front, back = render(note_type.template_kind, note.field_values or {}, "c1")
        if not front.strip() and not back.strip():
            continue
        items.append((note.id, front, back))

    candidates = (await asyncio.to_thread(find_candidates, items))[:limit]

    existing = {
        (p.note_a_id, p.note_b_id): p
        for p in (await db.scalars(select(SisterPair).where(SisterPair.user_id == user.id))).all()
    }
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    created = 0

    for cand in candidates:
        key = (cand.note_a, cand.note_b)
        seen.add(key)
        pair = existing.get(key)
        if pair is None:
            db.add(
                SisterPair(
                    user_id=user.id,
                    note_a_id=cand.note_a,
                    note_b_id=cand.note_b,
                    front_similarity=cand.front_similarity,
                    back_similarity=cand.back_similarity,
                    kind=cand.kind,
                )
            )
            created += 1
        elif pair.status != "dismissed":
            # Refresh scores on edited notes, but never resurrect a dismissal:
            # the user has already said these two don't confuse them.
            pair.front_similarity = cand.front_similarity
            pair.back_similarity = cand.back_similarity
            pair.kind = cand.kind

    for key, pair in existing.items():
        if key not in seen and pair.status == "open":
            await db.delete(pair)

    await db.commit()
    counts: dict[str, int] = defaultdict(int)
    for c in candidates:
        counts[c.kind] += 1
    return {
        "notes_scanned": len(items),
        "pairs_found": len(candidates),
        "pairs_created": created,
        "by_kind": dict(counts),
    }


async def spacing_conflicts(db: AsyncSession, user: User) -> dict[uuid.UUID, set[uuid.UUID]]:
    """note_id -> notes it should be kept away from in a session.

    "Keep related/confusable cards apart" (§2), applied to the
    composed queue rather than to scheduling: showing two confusable cards
    back to back is exactly how the interference gets reinforced.
    """
    pairs = (
        await db.scalars(
            select(SisterPair).where(
                SisterPair.user_id == user.id,
                SisterPair.status == "open",
                SisterPair.kind.in_(("interference", "duplicate")),
            )
        )
    ).all()
    graph: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for p in pairs:
        graph[p.note_a_id].add(p.note_b_id)
        graph[p.note_b_id].add(p.note_a_id)
    return graph
