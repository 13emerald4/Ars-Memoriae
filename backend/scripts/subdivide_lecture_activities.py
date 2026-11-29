"""Subdivide Lecture Activities into per-LA subdecks and per-task cards atomically.

Usage:
  python subdivide_lecture_activities.py --db <path> --batches-dir <dir> [--apply] [--replace-subdecks]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

PARENT_DECK_ID = "45c3bf3c50bd4ca7a217c09df41a30c7"
USER_ID = "3e12b0d72e0e4d878e1b091bdaa3caa2"
MATH_CODE_NOTE_TYPE_ID = "9a04dea851c94a50be0b39310f7ecce1"

# Partial LA cards (kept intact in their own subdecks)
PARTIAL_LAS = [
    {
        "la_code": "LA18.2",
        "la_order": 18,
        "subdeck_name": "LA18.2 — Partial Transcription",
        "card_id": "a8e7bccd10a24b4b9c1a6462d4785161",  # resolved dynamically by prefix if needed
        "id_prefix": "a8e7bccd",
    },
    {
        "la_code": "LA19.2",
        "la_order": 19,
        "subdeck_name": "LA19.2 — An API Is a Promise (Partial)",
        "card_id": None,
        "id_prefix": "d2bf8bfd",
    },
]


def load_batches(batches_dir: Path) -> list[dict]:
    las: list[dict] = []
    for n in range(1, 7):
        p = batches_dir / f"la_tasks_batch_{n}.json"
        if not p.exists():
            raise FileNotFoundError(f"Missing batch file: {p}")
        las.extend(json.loads(p.read_text(encoding="utf-8")))
    seen_orders = set()
    for la in las:
        order = la["la_order"]
        if order in seen_orders:
            raise ValueError(f"Duplicate la_order: {order}")
        seen_orders.add(order)
    expected = set(range(1, 18)) | {20}
    if seen_orders != expected:
        raise ValueError(f"Expected la_orders {sorted(expected)}, got {sorted(seen_orders)}")
    return sorted(las, key=lambda x: x["la_order"])


def build_lesson_variants(socratic_lessons: dict) -> tuple[str, list[str], dict]:
    variants: dict[str, dict] = {}
    for tier in ("easy", "medium", "hard"):
        t = socratic_lessons[tier]
        body = (t.get("lesson") or t.get("body") or "").strip()
        kps = [str(k).strip() for k in (t.get("key_points") or []) if str(k).strip()]
        variants[tier] = {
            "body": body,
            "key_points": kps,
            "model_used": "preseeded",
        }
    med = variants["medium"]
    return med["body"], med["key_points"], variants


def run_migration(db_path: Path, batches_dir: Path, backup_dir: Path, apply: bool, replace_subdecks: bool) -> None:
    las = load_batches(batches_dir)
    conn = sqlite3.connect(str(db_path))

    existing_subdecks = conn.execute(
        "SELECT id, name FROM decks WHERE parent_id = ?", (PARENT_DECK_ID,)
    ).fetchall()
    if existing_subdecks and not replace_subdecks:
        print(f"ABORT: {len(existing_subdecks)} child subdecks already exist under {PARENT_DECK_ID}. Pass --replace-subdecks to re-run.")
        conn.close()
        sys.exit(1)

    orig_cards = conn.execute(
        """
        SELECT c.id, c.note_id, c.position, c.tags, n.field_values
        FROM cards c JOIN notes n ON c.note_id = n.id
        WHERE c.deck_id = ?
        ORDER BY c.position, c.id
        """,
        (PARENT_DECK_ID,),
    ).fetchall()

    orig_cids = [r[0] for r in orig_cards]
    rev_count = 0
    if orig_cids:
        ph = ",".join("?" for _ in orig_cids)
        rev_count = conn.execute(f"SELECT COUNT(*) FROM review_logs WHERE card_id IN ({ph})", orig_cids).fetchone()[0]
    if rev_count > 0:
        print(f"ABORT: Found {rev_count} review_logs on original monolithic cards! Preserving history requires manual review.")
        conn.close()
        sys.exit(1)

    # Identify partial cards to preserve vs monolithic cards to replace
    partial_cards: dict[str, tuple[str, str]] = {}
    monolithic_to_delete: list[tuple[str, str]] = []
    for cid, nid, pos, _tags, fv_raw in orig_cards:
        matched_partial = None
        for p in PARTIAL_LAS:
            if cid.startswith(p["id_prefix"]):
                matched_partial = p["la_code"]
                partial_cards[matched_partial] = (cid, nid)
                break
        if not matched_partial:
            monolithic_to_delete.append((cid, nid))

    total_new_cards = sum(len(la["cards"]) for la in las)
    print(f"Plan Summary ({'APPLY' if apply else 'DRY RUN'}):")
    print(f"  Batch LAs loaded: {len(las)} | Total new task cards: {total_new_cards}")
    print(f"  Partial cards to move into subdecks: {list(partial_cards.keys())}")
    print(f"  Monolithic cards/notes to replace: {len(monolithic_to_delete)}")

    if not apply:
        for la in las:
            print(f"  [{la['la_order']:02d}] {la['subdeck_name']} -> {len(la['cards'])} cards")
        for p in PARTIAL_LAS:
            print(f"  [{p['la_order']:02d}] {p['subdeck_name']} -> 1 partial card")
        conn.close()
        return

    # Save backup first
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_path, backup_dir / "dev.db.pre_subdivide.bak")

    backup_rows = []
    for cid, nid, pos, tags_raw, fv_raw in orig_cards:
        lesson = conn.execute("SELECT body, key_points, model_used, variants FROM card_lessons WHERE card_id=?", (cid,)).fetchone()
        backup_rows.append({
            "card_id": cid,
            "note_id": nid,
            "position": pos,
            "tags": json.loads(tags_raw) if tags_raw else [],
            "field_values": json.loads(fv_raw) if fv_raw else {},
            "lesson": {
                "body": lesson[0],
                "key_points": json.loads(lesson[1]) if lesson[1] else [],
                "model_used": lesson[2],
                "variants": json.loads(lesson[3]) if lesson[3] else {},
            } if lesson else None,
        })
    (backup_dir / "lecture_activities_pre_subdivide_backup.json").write_text(
        json.dumps(backup_rows, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    try:
        conn.execute("BEGIN IMMEDIATE")

        if existing_subdecks and replace_subdecks:
            sub_ids = [r[0] for r in existing_subdecks]
            ph = ",".join("?" for _ in sub_ids)
            sub_cards = conn.execute(f"SELECT id, note_id FROM cards WHERE deck_id IN ({ph})", sub_ids).fetchall()
            sub_cids = [r[0] for r in sub_cards]
            sub_nids = [r[1] for r in sub_cards]
            if sub_cids:
                cph = ",".join("?" for _ in sub_cids)
                conn.execute(f"DELETE FROM card_lessons WHERE card_id IN ({cph})", sub_cids)
                conn.execute(f"DELETE FROM card_references WHERE card_id IN ({cph})", sub_cids)
                conn.execute(f"UPDATE tutor_sessions SET card_id = NULL WHERE card_id IN ({cph})", sub_cids)
                conn.execute(f"DELETE FROM cards WHERE id IN ({cph})", sub_cids)
            if sub_nids:
                nph = ",".join("?" for _ in sub_nids)
                conn.execute(f"DELETE FROM notes WHERE id IN ({nph})", sub_nids)
            conn.execute(f"DELETE FROM decks WHERE id IN ({ph})", sub_ids)

        # Create 20 subdecks + insert task cards / move partial cards
        la_by_order = {la["la_order"]: la for la in las}
        partial_by_order = {p["la_order"]: p for p in PARTIAL_LAS}

        for pos in range(1, 21):
            if pos in la_by_order:
                la = la_by_order[pos]
                subdeck_id = uuid.uuid4().hex
                conn.execute(
                    """
                    INSERT INTO decks (id, user_id, parent_id, name, desired_retention_override, default_priority, source_documents, position)
                    VALUES (?, ?, ?, ?, NULL, 50, '[]', ?)
                    """,
                    (subdeck_id, USER_ID, PARENT_DECK_ID, la["subdeck_name"], pos),
                )
                for c in la["cards"]:
                    note_id = uuid.uuid4().hex
                    card_id = uuid.uuid4().hex
                    fv = {
                        "Front": c["front"],
                        "Back": c["back"],
                        "title": c["title"],
                        "starter_code": c.get("starter_code") or "",
                        "starter_tests": c.get("starter_tests") or "",
                        "reference_tests": c.get("reference_tests") or "",
                        "language": "typescript",
                        "difficulty": c["difficulty"],
                        "category": c["category"],
                        "edge_cases": c.get("edge_cases") or [],
                    }
                    conn.execute(
                        "INSERT INTO notes (id, user_id, note_type_id, field_values) VALUES (?, ?, ?, ?)",
                        (note_id, USER_ID, MATH_CODE_NOTE_TYPE_ID, json.dumps(fv, ensure_ascii=False)),
                    )
                    tags = list(c.get("tags") or [])
                    if "code" not in tags:
                        tags.append("code")
                    conn.execute(
                        """
                        INSERT INTO cards (
                            id, note_id, deck_id, template_slot, state, stability, difficulty, step,
                            due, last_review, priority, origin, origin_extract_id, lapse_count,
                            leech_flag, suspended, tags, active_weaknesses, weakness_history,
                            documentation, thematic_nature, source_documents, lexicon_glosses,
                            position, is_schema_checkpoint, spatial_x, spatial_y, spatial_locus, mnemonic_vignette
                        ) VALUES (
                            ?, ?, ?, 'default', 'new', NULL, NULL, NULL,
                            NULL, NULL, NULL, 'manual', NULL, 0,
                            0, 0, ?, '[]', '[]',
                            NULL, NULL, '[]', '[]',
                            ?, 0, NULL, NULL, NULL, NULL
                        )
                        """,
                        (card_id, note_id, subdeck_id, json.dumps(tags, ensure_ascii=False), int(c["task_order"])),
                    )
                    med_body, med_kps, variants = build_lesson_variants(c["socratic_lessons"])
                    conn.execute(
                        """
                        INSERT INTO card_lessons (card_id, body, key_points, model_used, variants)
                        VALUES (?, ?, ?, 'preseeded', ?)
                        """,
                        (
                            card_id,
                            med_body,
                            json.dumps(med_kps, ensure_ascii=False),
                            json.dumps(variants, ensure_ascii=False),
                        ),
                    )
            elif pos in partial_by_order:
                p = partial_by_order[pos]
                subdeck_id = uuid.uuid4().hex
                conn.execute(
                    """
                    INSERT INTO decks (id, user_id, parent_id, name, desired_retention_override, default_priority, source_documents, position)
                    VALUES (?, ?, ?, ?, NULL, 50, '[]', ?)
                    """,
                    (subdeck_id, USER_ID, PARENT_DECK_ID, p["subdeck_name"], pos),
                )
                if p["la_code"] in partial_cards:
                    pcid, _pnid = partial_cards[p["la_code"]]
                    conn.execute(
                        "UPDATE cards SET deck_id = ?, position = 1 WHERE id = ?",
                        (subdeck_id, pcid),
                    )

        # Cleanly delete the 18 replaced monolithic cards & notes
        del_cids = [cid for cid, _ in monolithic_to_delete]
        del_nids = [nid for _, nid in monolithic_to_delete]
        if del_cids:
            cph = ",".join("?" for _ in del_cids)
            conn.execute(f"DELETE FROM card_lessons WHERE card_id IN ({cph})", del_cids)
            conn.execute(f"DELETE FROM card_references WHERE card_id IN ({cph})", del_cids)
            conn.execute(f"UPDATE tutor_sessions SET card_id = NULL WHERE card_id IN ({cph})", del_cids)
            conn.execute(f"DELETE FROM cards WHERE id IN ({cph})", del_cids)
        if del_nids:
            nph = ",".join("?" for _ in del_nids)
            conn.execute(f"DELETE FROM notes WHERE id IN ({nph})", del_nids)

        conn.commit()
        print(f"\nMIGRATION COMPLETE: Created 20 subdecks, inserted {total_new_cards} task cards + {len(partial_cards)} partial cards, removed {len(del_cids)} monolithic cards.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--batches-dir", required=True)
    ap.add_argument("--backup-dir", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--replace-subdecks", action="store_true")
    args = ap.parse_args()
    run_migration(Path(args.db), Path(args.batches_dir), Path(args.backup_dir), args.apply, args.replace_subdecks)
