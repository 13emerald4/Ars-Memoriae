"""
Create a single top-priority subdeck '0 · Top 20% · Imprescindibles ★' inside
'SPAN 321 Exam 2 Tema 3' containing the highest-ROI 17 cards (~20.7% of 82 active cards),
covering all three exam parts (50% Essay, 20% Art Comparison, 30% Short Answers).

Moves existing cards in place so there are ZERO duplicates and 100% of FSRS history,
review_logs, card_lessons, and image links remain intact.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

LIVE_DB_PATH = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
USER_ID = "3e12b0d72e0e4d878e1b091bdaa3caa2"
ROOT_DECK_ID = "fe8e15f533ce4d22b52246899ae351bf"
TOP20_DECK_NAME = "0 · Top 20% · Imprescindibles ★"

# Ordered study sequence: Essay Blueprints + Level-300 -> Art Comparison -> High-Yield Short Answers
TOP20_PREFIXES = [
    # Parte II · Ensayo (50% of grade) — 8 cards
    "3acd263e",  # 1. ENSAYO MAESTRO 1 (Modelo 2014): Hispania visigoda
    "e7a4d17f",  # 2. ENSAYO MAESTRO 3: Invasión árabe y 6 fases de Al-Ándalus
    "f1526d7e",  # 3. ENSAYO MAESTRO 4: Civilización árabe y cultura hispanoárabe
    "32682ffe",  # 4. ENSAYO MAESTRO 5: Islam y convivencia de minorías
    "5b51cd34",  # 5. ENSAYO MAESTRO 2: Unificación hispanovisigoda
    "e8f42643",  # 6. ENSAYO MAESTRO 6: Edad Media España vs. Europa + bárbaros
    "cc89f92d",  # 7. EXPRESIÓN NIVEL 300: Estructura del ensayo
    "de65a878",  # 8. EXPRESIÓN NIVEL 300: Conectores académicos
    # Parte III · Comparación arte visigodo y musulmán (20% of grade) — 5 cards
    "55e7abc6",  # 9. METODOLOGÍA PARTE III (20%): Comparación integrada + conectores
    "09db3a01",  # 10. COMPARAR (Imagen Oficial PPT Diapo 221) [IMG]
    "90db40c2",  # 11. COMPARAR (Imagen A): San Pedro de la Nave vs. Mezquita de Córdoba [IMG]
    "bf8e429c",  # 12. COMPARAR (Eje 2): Arco de herradura, arcos y bóvedas
    "8fe8cb9a",  # 13. COMPARAR (Eje 8): Glosario técnico emparejado sin diccionario
    # Parte I · Preguntas cortas (30% of grade, complementing Decks 1 & 2) — 4 cards
    "d46f365a",  # 14. Cronología Edad Media (ss. V–XV, 409, Constantinopla, 1492)
    "a6d8a9ea",  # 15. Monarquía visigoda (electiva, absoluta, Aula Regia, obispos)
    "1c7fe7e6",  # 16. Las seis fases de los árabes en la Península
    "62bc9302",  # 17. Rasgos del Islam (Diapo 223), pluralidad tributaria y excepciones
]


def make_backup(db_path: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.parent / f"dev.db.backup_pre_top20_{ts}"
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(str(backup_path))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    return backup_path


def run() -> None:
    backup = make_backup(LIVE_DB_PATH)
    print(f"[BACKUP] {backup} ({backup.stat().st_size} bytes)")

    conn = sqlite3.connect(str(LIVE_DB_PATH), timeout=30)
    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    try:
        # Get or create top-level child deck at position 0
        row = cur.execute(
            "SELECT id FROM decks WHERE user_id = ? AND parent_id = ? AND name = ?",
            (USER_ID, ROOT_DECK_ID, TOP20_DECK_NAME),
        ).fetchone()
        if row:
            top20_id = row[0]
            cur.execute("UPDATE decks SET position = 0, default_priority = 100 WHERE id = ?", (top20_id,))
        else:
            top20_id = uuid.uuid4().hex
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
            cur.execute(
                """
                INSERT INTO decks (id, user_id, parent_id, name, default_priority, created_at, source_documents, position)
                VALUES (?, ?, ?, ?, 100, ?, '[]', 0)
                """,
                (top20_id, USER_ID, ROOT_DECK_ID, TOP20_DECK_NAME, ts),
            )

        # Move all 17 cards in place (preserving FSRS, notes, review_logs, card_lessons, media)
        moved = []
        for pos, pref in enumerate(TOP20_PREFIXES, 1):
            rows = cur.execute("SELECT id, tags FROM cards WHERE id LIKE ?", (pref + "%",)).fetchall()
            if len(rows) != 1:
                raise RuntimeError(f"Expected 1 card for {pref}, found {len(rows)}")
            cid, tags_str = rows[0]
            try:
                tags = json.loads(tags_str or "[]")
            except Exception:
                tags = []
            if "top-20" not in tags:
                tags.append("top-20")
            cur.execute(
                "UPDATE cards SET deck_id = ?, priority = 100, position = ?, suspended = 0, tags = ? WHERE id = ?",
                (top20_id, pos, json.dumps(tags, ensure_ascii=False), cid),
            )
            moved.append(cid)

        # Remove any now-empty leaf subdeck (e.g. '1 · Planes maestros de ensayo' since all 6 moved to Top 20%)
        empty_leaves = cur.execute(
            """
            WITH RECURSIVE sub(id) AS (
                SELECT id FROM decks WHERE id = ?
                UNION ALL
                SELECT d.id FROM decks d JOIN sub s ON d.parent_id = s.id
            )
            SELECT d.id, d.name
            FROM decks d
            JOIN sub s ON s.id = d.id
            WHERE d.id != ?
              AND (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) = 0
              AND (SELECT COUNT(*) FROM decks ch WHERE ch.parent_id = d.id) = 0
            """,
            (ROOT_DECK_ID, ROOT_DECK_ID),
        ).fetchall()
        for did, dname in empty_leaves:
            cur.execute("DELETE FROM decks WHERE id = ?", (did,))
            print(f"[CLEANUP] Removed empty subdeck: {dname}")

        conn.commit()
        print(f"[SUCCESS] Moved {len(moved)} cards into '{TOP20_DECK_NAME}' ({top20_id})")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # Verify final tree
    conn = sqlite3.connect(f"file:{LIVE_DB_PATH}?mode=ro", uri=True)
    cur = conn.cursor()
    all_decks = cur.execute(
        "SELECT id, parent_id, name, position, default_priority FROM decks WHERE user_id = ?",
        (USER_ID,),
    ).fetchall()
    by_parent: dict[str | None, list[tuple]] = {}
    for d in all_decks:
        by_parent.setdefault(d[1], []).append(d)

    total_active = 0
    total_rev = 0

    def show(did: str, indent: int = 0):
        nonlocal total_active, total_rev
        d = [x for x in all_decks if x[0] == did][0]
        cnt = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND suspended = 0", (did,)).fetchone()[0]
        rev = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND state != 'new'", (did,)).fetchone()[0]
        total_active += cnt
        total_rev += rev
        print(f"{'  ' * indent}- {d[2]} ({cnt} active, {rev} reviewed) [pos={d[3]}, prio={d[4]}]")
        for ch in sorted(by_parent.get(did, []), key=lambda x: (x[3], x[2])):
            show(ch[0], indent + 1)

    print("\n=== VERIFIED DECK TREE ===")
    show(ROOT_DECK_ID)
    print(f"TOTAL ACTIVE: {total_active} | REVIEWED: {total_rev}")
    print("integrity_check:", cur.execute("PRAGMA integrity_check").fetchall())
    conn.close()


if __name__ == "__main__":
    run()
