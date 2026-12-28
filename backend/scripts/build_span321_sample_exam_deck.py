"""Build the standalone practice exam deck for 'Exam 3 Sample. 2013-2014.docx' under 'SPAN 321'.

Creates:
- Deck under 'SPAN 321': 'Practice Final Exam — Sample 2013–2014 (Temas 4 y 5)' (position=2)
- 6 cards in exact exam order (Pregunta 1 Essay 50% + Preguntas 2.1–2.5 50%), including
  all 3 original embedded images from the .docx on Questions 2.4 and 2.5.

Idempotent: safe to re-run; only touches this practice exam deck.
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
DATA_FILE = BACKEND_DIR / "data" / "span321_sample_exam_2014.json"

COURSE_ROOT_NAME = "SPAN 321"
PRACTICE_DECK_NAME = "Practice Final Exam — Sample 2013–2014 (Tema 4)"
LEGACY_DECK_NAME = "Practice Final Exam — Sample 2013–2014 (Temas 4 y 5)"
EXAM_TITLE = "SPAN 321 — Examen III (Final, Tema 4)"
EXAM_DATE = datetime(2026, 12, 14, 12, 0, 0)

SOURCE_DOCS = [
    "Exam 3 Sample. 2013-2014.docx",
    "2023. Presentation Tema 4.pdf",
]


async def build_sample_deck() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"Data file not found: {DATA_FILE}")

    cards_data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    media_root = Path(settings.media_root)

    for item in cards_data:
        for img in item.get("images", []):
            rel = img.removeprefix("/media/")
            if not (media_root / rel).is_file():
                raise FileNotFoundError(f"Missing media image: {media_root / rel}")

    async with SessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == USER_EMAIL))
        if user is None:
            raise RuntimeError(f"User '{USER_EMAIL}' not found.")

        note_type = await db.scalar(
            select(NoteType).where(NoteType.user_id == user.id, NoteType.name == "Basic")
        )
        if note_type is None:
            raise RuntimeError("'Basic' note type not found.")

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
                thematic_nature="Historia, Cultura y Civilización de España (UBC SPAN 321 — Prof. Marisol).",
                documentation="Mazo raíz del curso SPAN 321 (UBC).",
                source_documents=[],
            )
            db.add(course_root)
            await db.flush()

        deck = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.parent_id == course_root.id,
                Deck.name.in_([PRACTICE_DECK_NAME, LEGACY_DECK_NAME]),
            )
        )
        if deck is not None:
            print(f"= Rebuilding existing deck '{deck.name}' -> '{PRACTICE_DECK_NAME}' (id={deck.id})...")
            deck.name = PRACTICE_DECK_NAME
            note_ids = (
                await db.scalars(select(Card.note_id).where(Card.deck_id == deck.id))
            ).all()
            await db.execute(delete(Card).where(Card.deck_id == deck.id))
            if note_ids:
                await db.execute(delete(Note).where(Note.id.in_(note_ids)))
            await db.flush()
        else:
            deck = Deck(
                user_id=user.id,
                parent_id=course_root.id,
                name=PRACTICE_DECK_NAME,
                source_documents=SOURCE_DOCS,
            )
            db.add(deck)
            await db.flush()
            print(f"+ Created deck '{PRACTICE_DECK_NAME}' (id={deck.id})")

        deck.position = 2
        deck.default_priority = 90
        deck.target_event_title = EXAM_TITLE
        deck.target_event_date = EXAM_DATE
        deck.thematic_nature = (
            "Preguntas de Tema 4 del Examen Muestra 2013–2014 (Prof. Marisol): "
            "Pregunta 1 (Ensayo, 50%) y Pregunta 2.1 (Cultura catalana medieval)."
        )
        deck.documentation = (
            "Contiene exclusivamente las preguntas de Tema 4 de 'Exam 3 Sample. 2013-2014.docx' "
            "(se omitieron las preguntas 2.2–2.5 correspondientes al Tema 5)."
        )
        deck.source_documents = SOURCE_DOCS

        img_total = 0
        for item in cards_data:
            front = item["front"].strip()
            back = item["back"].strip()
            imgs = item.get("images", [])
            if imgs:
                img_md = "\n\n".join(f"![]({u})" for u in imgs)
                front = f"{front}\n\n{img_md}"
                img_total += len(imgs)

            note = Note(
                user_id=user.id,
                note_type_id=note_type.id,
                field_values={"Front": front, "Back": back},
            )
            db.add(note)
            await db.flush()

            card = Card(
                note_id=note.id,
                deck_id=deck.id,
                template_slot="default",
                state="new",
                step=0,
                priority=int(item["priority"]),
                origin="manual",
                lapse_count=0,
                leech_flag=False,
                suspended=False,
                tags=item["tags"],
                active_weaknesses=[],
                weakness_history=[],
                source_documents=SOURCE_DOCS,
                lexicon_glosses=[],
                position=int(item["num"]),
                is_schema_checkpoint=bool(item.get("star")),
            )
            db.add(card)

        await db.commit()

    print(f"SUCCESS: Built '{COURSE_ROOT_NAME} -> {PRACTICE_DECK_NAME}' with {len(cards_data)} cards ({img_total} original exam images).")


if __name__ == "__main__":
    asyncio.run(build_sample_deck())
