"""Import CPSC 210 Textbook Chapter Exercises tree into Ars Memoriae.

Creates a 3-level hierarchy under the existing `CPSC 210` deck:
  CPSC 210
    └── Textbook Chapter Exercises
          ├── Part 1 — Foundations
          │     ├── Ch 01 — Learning a New Language
          │     ...
          ├── Part 2 — Abstraction
          │     ...
          └── Part 3 — Evolution
                ...

Usage:
  python backend/scripts/import_textbook_exercises.py --verify-only
  python backend/scripts/import_textbook_exercises.py --apply
  python backend/scripts/import_textbook_exercises.py --apply --replace
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.code_runner_service import run_code  # noqa: E402

USER_EMAIL = "michael.r.polley@outlook.com"
CPSC210_ROOT_NAME = "CPSC 210"
TREE_ROOT_NAME = "Textbook Chapter Exercises"
DEFAULT_DB_PATH = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
DATA_FILES = [
    BACKEND_DIR / "data" / "cpsc210_textbook_exercises_p1.json",
    BACKEND_DIR / "data" / "cpsc210_textbook_exercises_p2.json",
    BACKEND_DIR / "data" / "cpsc210_textbook_exercises_p3.json",
]


def load_exercises() -> list[dict]:
    items: list[dict] = []
    for p in DATA_FILES:
        items.extend(json.loads(p.read_text(encoding="utf-8")))
    return items


async def verify_code_cards(items: list[dict]) -> bool:
    """Verify every Math / Code card's reference solution passes its reference_tests."""
    all_ok = True
    tested = 0
    for item in items:
        if item["note_type"] != "Math / Code":
            continue
        # Ch 09 is a pure test-writing exercise where `Back` IS the test suite and
        # `starter_code` holds the complete implementation under test.
        if item["chapter_num"] == 9:
            code = item["starter_code"]
            test_code = item["Back"]
        else:
            code = item["Back"]
            test_code = item["reference_tests"]

        tested += 1
        res = await run_code(
            code=code,
            test_cases=[],
            language="typescript",
            test_code=test_code,
            timeout_sec=10.0,
        )
        status = res.get("status")
        passed = res.get("passed_count", 0)
        total = res.get("total_count", 0)
        ok = status == "Accepted" and total > 0 and passed == total
        mark = "OK" if ok else "FAIL"
        print(f"[{mark:4s}] Ch {item['chapter_num']:02d} | {item['title'][:58]:58s} | {status} ({passed}/{total})")
        if not ok:
            all_ok = False
            err = res.get("error") or ""
            print(f"       error: {err[:500]}")
            for r in res.get("results", []):
                if not r.get("passed"):
                    print(f"       failed test: {r.get('name') or r.get('input')} -> {r.get('error') or r.get('actual')}")
    print(f"\nVerified {tested} code cards — all_ok={all_ok}")
    return all_ok


def check_la_overlap(conn: sqlite3.Connection, cpsc210_id: str, items: list[dict]) -> list[str]:
    la_deck = conn.execute(
        "SELECT id FROM decks WHERE parent_id = ? AND name = 'Lecture Activities'",
        (cpsc210_id,),
    ).fetchone()
    if not la_deck:
        return []
    la_rows = conn.execute(
        """
        SELECT d.name, n.field_values
        FROM cards c
        JOIN decks d ON d.id = c.deck_id
        JOIN notes n ON n.id = c.note_id
        WHERE d.parent_id = ?
        """,
        (la_deck[0],),
    ).fetchall()
    la_titles = set()
    for dname, fv_raw in la_rows:
        fv = json.loads(fv_raw)
        t = (fv.get("title") or "").strip().lower()
        if t:
            la_titles.add((dname, t))

    overlaps = []
    for item in items:
        it_title = item["title"].strip().lower()
        for dname, lt in la_titles:
            if it_title == lt:
                overlaps.append(f"Exact title match: {item['title']!r} == [{dname}] {lt!r}")
    return overlaps


def backup_db(db_path: Path) -> Path:
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = db_path.with_name(f"{db_path.name}.backup_pre_tb_exercises_{ts}")
    # Use SQLite online backup API so WAL state is captured consistently
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(bak))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    print(f"Created consistent backup: {bak} ({bak.stat().st_size} bytes)")
    return bak


def delete_deck_subtree(conn: sqlite3.Connection, deck_id: str) -> None:
    children = [r[0] for r in conn.execute("SELECT id FROM decks WHERE parent_id = ?", (deck_id,)).fetchall()]
    for cid in children:
        delete_deck_subtree(conn, cid)
    card_ids = [r[0] for r in conn.execute("SELECT id FROM cards WHERE deck_id = ?", (deck_id,)).fetchall()]
    note_ids = []
    if card_ids:
        ph = ",".join("?" for _ in card_ids)
        note_ids = [r[0] for r in conn.execute(f"SELECT DISTINCT note_id FROM cards WHERE id IN ({ph})", card_ids).fetchall()]
        conn.execute(f"DELETE FROM card_lessons WHERE card_id IN ({ph})", card_ids)
        conn.execute(f"DELETE FROM card_references WHERE card_id IN ({ph})", card_ids)
        conn.execute(f"DELETE FROM review_logs WHERE card_id IN ({ph})", card_ids)
        conn.execute(f"DELETE FROM cards WHERE id IN ({ph})", card_ids)
    if note_ids:
        ph = ",".join("?" for _ in note_ids)
        conn.execute(f"DELETE FROM notes WHERE id IN ({ph})", note_ids)
    conn.execute("DELETE FROM decks WHERE id = ?", (deck_id,))


def import_tree(db_path: Path, items: list[dict], replace: bool) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")

    user_row = conn.execute("SELECT id FROM users WHERE email = ?", (USER_EMAIL,)).fetchone()
    if not user_row:
        raise RuntimeError(f"User {USER_EMAIL} not found in {db_path}")
    user_id = user_row[0]

    root_row = conn.execute(
        "SELECT id FROM decks WHERE user_id = ? AND parent_id IS NULL AND name = ?",
        (user_id, CPSC210_ROOT_NAME),
    ).fetchone()
    if not root_row:
        raise RuntimeError(f"Root deck {CPSC210_ROOT_NAME!r} not found")
    cpsc210_id = root_row[0]

    overlaps = check_la_overlap(conn, cpsc210_id, items)
    if overlaps:
        raise RuntimeError("Overlap detected with Lecture Activities:\n" + "\n".join(overlaps))

    note_types = {
        name: nt_id
        for nt_id, name in conn.execute(
            "SELECT id, name FROM note_types WHERE user_id = ?", (user_id,)
        ).fetchall()
    }
    for req_nt in ("Math / Code", "Conceptual"):
        if req_nt not in note_types:
            raise RuntimeError(f"Required note type {req_nt!r} not found for user {USER_EMAIL}")

    existing = conn.execute(
        "SELECT id FROM decks WHERE user_id = ? AND parent_id = ? AND name = ?",
        (user_id, cpsc210_id, TREE_ROOT_NAME),
    ).fetchone()
    if existing:
        if not replace:
            raise RuntimeError(
                f"Deck {TREE_ROOT_NAME!r} already exists (id={existing[0]}). Pass --replace to rebuild it."
            )
        delete_deck_subtree(conn, existing[0])
        print(f"Removed existing {TREE_ROOT_NAME!r} subtree (id={existing[0]})")

    max_pos_row = conn.execute(
        "SELECT COALESCE(MAX(position), -1) FROM decks WHERE parent_id = ?",
        (cpsc210_id,),
    ).fetchone()
    tree_pos = (max_pos_row[0] if max_pos_row else -1) + 1
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(sep=" ")

    tree_id = uuid.uuid4().hex
    conn.execute(
        """
        INSERT INTO decks (id, user_id, parent_id, name, default_priority, created_at, thematic_nature, source_documents, position)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tree_id,
            user_id,
            cpsc210_id,
            TREE_ROOT_NAME,
            50,
            now_iso,
            "All end-of-chapter and in-chapter exercises from the UBC CPSC 210 Software Construction Textbook (Ch. 01–22), organized by Part and Chapter. Zero overlap with Lecture Activities (LA01.1–LA20.2).",
            json.dumps(["Software Construction Textbook.pdf"]),
            tree_pos,
        ),
    )

    part_ids: dict[int, str] = {}
    ch_ids: dict[int, str] = {}
    created_cards = 0

    for item in items:
        pnum = item["part_num"]
        if pnum not in part_ids:
            pid = uuid.uuid4().hex
            part_ids[pnum] = pid
            conn.execute(
                """
                INSERT INTO decks (id, user_id, parent_id, name, default_priority, created_at, source_documents, position)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    tree_id,
                    item["part_name"],
                    50,
                    now_iso,
                    json.dumps(["Software Construction Textbook.pdf"]),
                    pnum,
                ),
            )

        cnum = item["chapter_num"]
        if cnum not in ch_ids:
            cid_deck = uuid.uuid4().hex
            ch_ids[cnum] = cid_deck
            conn.execute(
                """
                INSERT INTO decks (id, user_id, parent_id, name, default_priority, created_at, source_documents, position)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid_deck,
                    user_id,
                    part_ids[pnum],
                    item["chapter_name"],
                    50,
                    now_iso,
                    json.dumps(["Software Construction Textbook.pdf"]),
                    cnum,
                ),
            )

        nt_id = note_types[item["note_type"]]
        if item["note_type"] == "Math / Code":
            field_values = {
                "Front": item["Front"],
                "Back": item["Back"],
                "title": item["title"],
                "starter_code": item["starter_code"],
                "starter_tests": item["starter_tests"],
                "reference_tests": item["reference_tests"],
                "language": "typescript",
                "difficulty": item["difficulty"],
                "category": item["category"],
                "edge_cases": item.get("edge_cases", []),
            }
        else:
            field_values = {
                "Front": item["Front"],
                "Back": item["Back"],
                "title": item["title"],
                "difficulty": item["difficulty"],
                "category": item["category"],
            }

        note_id = uuid.uuid4().hex
        card_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO notes (id, user_id, note_type_id, field_values, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (note_id, user_id, nt_id, json.dumps(field_values, ensure_ascii=False), now_iso),
        )
        conn.execute(
            """
            INSERT INTO cards (
                id, note_id, deck_id, template_slot, state, origin, lapse_count,
                leech_flag, suspended, tags, active_weaknesses, weakness_history,
                source_documents, lexicon_glosses, position, is_schema_checkpoint
            )
            VALUES (?, ?, ?, 0, 'new', 'manual', 0, 0, 0, ?, '[]', '[]', ?, '{}', ?, 0)
            """,
            (
                card_id,
                note_id,
                ch_ids[cnum],
                json.dumps(item.get("tags", []), ensure_ascii=False),
                json.dumps([f"Software Construction Textbook.pdf ({item['page_ref']})"]),
                item["card_order"],
            ),
        )
        created_cards += 1

    conn.commit()
    conn.close()
    print(
        f"\nImported '{TREE_ROOT_NAME}': {len(part_ids)} parts, {len(ch_ids)} chapter subdecks, {created_cards} cards into {db_path}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--skip-verify", action="store_true")
    args = parser.parse_args()

    items = load_exercises()
    print(f"Loaded {len(items)} textbook exercise cards from {len(DATA_FILES)} data files.")

    if not args.skip_verify:
        ok = asyncio.run(verify_code_cards(items))
        if not ok:
            print("ABORT: One or more code cards failed verification.")
            sys.exit(1)

    if args.verify_only or not args.apply:
        return

    backup_db(args.db)
    import_tree(args.db, items, replace=args.replace)


if __name__ == "__main__":
    main()
