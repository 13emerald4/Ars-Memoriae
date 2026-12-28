"""Build the 'SPAN 321 -> Final Exam — Tema 4: La Reconquista Cristiana (14 dic)' deck tree.

Strictly grounded verbatim in '2023. Presentation Tema 4.pdf' (zero added outside content).

Creates:
- Course root deck: 'SPAN 321' (reused if already present)
- Exam root deck: 'Final Exam — Tema 4: La Reconquista Cristiana (14 dic)'
- 5 thematic subdecks matching Slide 2 ('Objetivo') of Presentation Tema 4:
    01 La Reconquista y los Reinos Cristianos
    02 Organización Política y Social
    03 Vida Religiosa
    04 Vida Cultural: Literatura
    05 Vida Cultural: Arte
- 3 priority-tier subdecks inside each thematic subdeck, ordered highest to lowest:
    P1 — Alta prioridad   [priority=90, position=1]
    P2 — Prioridad media  [priority=70, position=2]
    P3 — Prioridad baja   [priority=40, position=3]
- 78 cards loaded from backend/data/span321_final_tema4.json (with 13 Tema 4 artwork images)

Idempotent: safe to re-run (purges and rebuilds only the Final Exam subtree).
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import delete, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Card, Deck, Note, NoteType, User  # noqa: E402

USER_EMAIL = "michael.r.polley@outlook.com"
DATA_FILE = BACKEND_DIR / "data" / "span321_final_tema4.json"

COURSE_ROOT_NAME = "SPAN 321"
EXAM_DECK_NAME = "Final Exam — Tema 4: La Reconquista Cristiana (14 dic)"
EXAM_TITLE = "SPAN 321 — Examen III (Final, Tema 4)"
EXAM_DATE = datetime(2026, 12, 14, 12, 0, 0)

SOURCE_DOCS = [
    "2023. Presentation Tema 4.pdf",
]

TIERS: dict[int, tuple[str, int, str]] = {
    1: (
        "P1 — Alta prioridad",
        90,
        "Conceptos troncales del Tema 4 (prioridad más alta).",
    ),
    2: (
        "P2 — Prioridad media",
        70,
        "Desarrollos, comparaciones y obras principales del Tema 4.",
    ),
    3: (
        "P3 — Prioridad baja",
        40,
        "Detalles, ejemplos específicos y citas adicionales del Tema 4.",
    ),
}

SUBDECKS_META: list[dict] = [
    {
        "name": "01 La Reconquista y los Reinos Cristianos",
        "short": "01 Reconquista",
        "position": 1,
        "priority": 75,
        "theme": "Reconquista y los tres núcleos cristianos (diap. 3–37).",
        "doc": "2023. Presentation Tema 4.pdf (diap. 3–37): Reconquista, núcleo cántabro-asturiano, núcleo pirenaico central y núcleo pirenaico oriental.",
    },
    {
        "name": "02 Organización Política y Social",
        "short": "02 Política y Social",
        "position": 2,
        "priority": 85,
        "theme": "La vida social y política: zona central peninsular y el levante catalán (diap. 39–51).",
        "doc": "2023. Presentation Tema 4.pdf (diap. 39–51): zona central peninsular (nobles, libres, siervos, municipios, fueros, concejos abiertos, monarquía, Consejo Real, Curia Plena) y levante catalán (Aragón y Cataluña).",
    },
    {
        "name": "03 Vida Religiosa",
        "short": "03 Vida Religiosa",
        "position": 3,
        "priority": 85,
        "theme": "Cristianismo (Cluny, Císter, órdenes), moros/mudéjares, judíos y conversos (diap. 52–78).",
        "doc": "2023. Presentation Tema 4.pdf (diap. 52–78): tolerancia relativa, Orden de Cluny, Monjes del Císter, monjes guerreros, órdenes mendicantes, mudéjares, judíos y judíos conversos.",
    },
    {
        "name": "04 Vida Cultural: Literatura",
        "short": "04 Literatura",
        "position": 4,
        "priority": 80,
        "theme": "Lenguas, complejidad cultural, Mester de Clerecía, Mester de Juglaría, s. XIII, s. XIV y literatura catalana (diap. 79–92).",
        "doc": "2023. Presentation Tema 4.pdf (diap. 79–92): latín y lenguas romances, Francia/Italia/Castilla-León, Berceo, Mío Cid, Escuela de Traductores de Toledo, Alfonso X, Don Juan Manuel, Arcipreste de Hita, Ramón Llull y Ausiàs March.",
    },
    {
        "name": "05 Vida Cultural: Arte",
        "short": "05 Arte",
        "position": 5,
        "priority": 80,
        "theme": "Arte mozárabe, románico, gótico y mudéjar con obras de las diapositivas (diap. 94–197).",
        "doc": "2023. Presentation Tema 4.pdf (diap. 94–197): Mozárabe (arquitectura y Beato de Liébana), Románico (arquitectura, escultura y pintura), Gótico (arquitectura, escultura y pintura) y Mudéjar.",
    },
]


async def _collect_subtree_ids(db, user_id, root_id) -> list:
    rows = (await db.scalars(select(Deck).where(Deck.user_id == user_id))).all()
    children: dict = {}
    for d in rows:
        children.setdefault(d.parent_id, []).append(d.id)
    out = []
    stack = [root_id]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(children.get(cur, []))
    return out


async def build_deck() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"Card data file not found: {DATA_FILE}")

    cards_data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    media_root = Path(settings.media_root)

    for item in cards_data:
        img = item.get("image")
        if img:
            rel = img.removeprefix("/media/")
            if not (media_root / rel).is_file():
                raise FileNotFoundError(f"Referenced media image missing: {media_root / rel}")

    print(f"Database URL : {settings.database_url}")
    print(f"Media root   : {media_root}")
    print(f"Loaded cards : {len(cards_data)} from {DATA_FILE.name}")

    async with SessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == USER_EMAIL))
        if user is None:
            raise RuntimeError(f"User '{USER_EMAIL}' not found in database.")

        note_type = await db.scalar(
            select(NoteType).where(NoteType.user_id == user.id, NoteType.name == "Basic")
        )
        if note_type is None:
            raise RuntimeError(f"'Basic' note type not found for user '{USER_EMAIL}'.")

        course_root = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.parent_id.is_(None),
                Deck.name == COURSE_ROOT_NAME,
            )
        )
        if course_root is None:
            course_root = Deck(
                user_id=user.id,
                parent_id=None,
                name=COURSE_ROOT_NAME,
                default_priority=75,
                position=1,
                thematic_nature="SPAN 321 (UBC).",
                documentation="Mazo raíz del curso SPAN 321.",
                source_documents=[],
            )
            db.add(course_root)
            await db.flush()

        exam_deck = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.parent_id == course_root.id,
                Deck.name == EXAM_DECK_NAME,
            )
        )
        if exam_deck is not None:
            print(f"= Purging existing '{EXAM_DECK_NAME}' (id={exam_deck.id}) for clean rebuild...")
            subtree_ids = await _collect_subtree_ids(db, user.id, exam_deck.id)
            note_ids = (
                await db.scalars(select(Card.note_id).where(Card.deck_id.in_(subtree_ids)))
            ).all()
            await db.execute(delete(Card).where(Card.deck_id.in_(subtree_ids)))
            if note_ids:
                await db.execute(delete(Note).where(Note.id.in_(note_ids)))
            child_ids = [did for did in subtree_ids if did != exam_deck.id]
            for did in reversed(child_ids):
                await db.execute(delete(Deck).where(Deck.id == did))
            await db.flush()
        else:
            exam_deck = Deck(
                user_id=user.id,
                parent_id=course_root.id,
                name=EXAM_DECK_NAME,
                source_documents=SOURCE_DOCS,
            )
            db.add(exam_deck)
            await db.flush()

        exam_deck.position = 1
        exam_deck.default_priority = 85
        exam_deck.target_event_title = EXAM_TITLE
        exam_deck.target_event_date = EXAM_DATE
        exam_deck.thematic_nature = "Tema 4 completo: La Reconquista cristiana (ss. VIII–XV) — estrictamente según 2023. Presentation Tema 4.pdf."
        exam_deck.documentation = (
            "Organizado en 5 submazos temáticos según el Objetivo de la diapositiva 2 de '2023. Presentation Tema 4.pdf', "
            "cada uno dividido en 3 niveles de prioridad de mayor a menor: P1 (90), P2 (70) y P3 (40)."
        )
        exam_deck.source_documents = SOURCE_DOCS

        tier_decks: dict[tuple[str, int], Deck] = {}
        for meta in SUBDECKS_META:
            topic_deck = Deck(
                user_id=user.id,
                parent_id=exam_deck.id,
                name=meta["name"],
                default_priority=meta["priority"],
                position=meta["position"],
                target_event_title=EXAM_TITLE,
                target_event_date=EXAM_DATE,
                thematic_nature=meta["theme"],
                documentation=meta["doc"],
                source_documents=SOURCE_DOCS,
            )
            db.add(topic_deck)
            await db.flush()
            print(f"  + Subdeck [{meta['position']}]: {meta['name']}")

            for tier_num in (1, 2, 3):
                tier_label, tier_prio, tier_doc = TIERS[tier_num]
                t_deck = Deck(
                    user_id=user.id,
                    parent_id=topic_deck.id,
                    name=f"{meta['short']} · {tier_label}",
                    default_priority=tier_prio,
                    position=tier_num,
                    target_event_title=EXAM_TITLE,
                    target_event_date=EXAM_DATE,
                    thematic_nature=meta["theme"],
                    documentation=f"{tier_doc}\n\nSección: {meta['name']}.",
                    source_documents=SOURCE_DOCS,
                )
                db.add(t_deck)
                await db.flush()
                tier_decks[(meta["name"], tier_num)] = t_deck

        per_tier_pos: dict[tuple[str, int], int] = {}
        inserted = 0
        checkpoints = 0
        with_images = 0

        for item in cards_data:
            sub_name = item["subdeck"]
            tier_num = int(item["tier"])
            tier_tag = f"P{tier_num}"
            tier_prio = TIERS[tier_num][1]
            target_deck = tier_decks[(sub_name, tier_num)]

            front_text = item["front"].strip()
            back_text = item["back"].strip()
            img_url = item.get("image")
            if img_url:
                with_images += 1
                if img_url not in front_text:
                    front_text = f"{front_text}\n\n![]({img_url})"

            note = Note(
                user_id=user.id,
                note_type_id=note_type.id,
                field_values={
                    "Front": front_text,
                    "Back": back_text,
                },
            )
            db.add(note)
            await db.flush()

            pos_key = (sub_name, tier_num)
            per_tier_pos[pos_key] = per_tier_pos.get(pos_key, 0) + 1

            tags = ["span321", "final-exam", "tema4", tier_tag]
            for t in item.get("tags", []):
                if t not in tags:
                    tags.append(t)

            is_star = bool(item.get("star"))
            if is_star:
                checkpoints += 1

            card = Card(
                note_id=note.id,
                deck_id=target_deck.id,
                template_slot="default",
                state="new",
                step=0,
                priority=tier_prio,
                origin="manual",
                lapse_count=0,
                leech_flag=False,
                suspended=False,
                tags=tags,
                active_weaknesses=[],
                weakness_history=[],
                source_documents=SOURCE_DOCS,
                lexicon_glosses=[],
                position=per_tier_pos[pos_key],
                is_schema_checkpoint=is_star,
            )
            db.add(card)
            inserted += 1

        await db.commit()

    print("\n" + "=" * 70)
    print(f"SUCCESS: Rebuilt '{COURSE_ROOT_NAME} -> {EXAM_DECK_NAME}' (strictly verbatim Tema 4)")
    print(f"  Thematic subdecks : {len(SUBDECKS_META)}")
    print(f"  Priority subdecks : {len(tier_decks)} (3 levels per subdeck: P1=90, P2=70, P3=40)")
    print(f"  Total cards       : {inserted}")
    print(f"  Checkpoints (★)   : {checkpoints}")
    print(f"  Visual art cards  : {with_images}")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(build_deck())
