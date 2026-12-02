"""Validate and apply updated Socratic Parsimony 3-tier lessons for CPSC 210 :: Lecture Activities.

Usage:
    python scripts/update_cpsc210_la_socratic_lessons.py --dry-run
    python scripts/update_cpsc210_la_socratic_lessons.py --apply
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
DEFAULT_SCRATCH = Path(
    r"C:\Users\micha\.gemini\antigravity\brain\40b6f4ab-8adb-45e2-9ab3-b16492e78475\scratch"
)
LA_PARENT_DECK_ID = "45c3bf3c50bd4ca7a217c09df41a30c7"
TIERS = ("easy", "medium", "hard")

FORBIDDEN_PATTERNS = [
    r"\\term\b",
    r"\\ix\b",
    r"\\code\b",
    r"\\chap\b",
    r"\\subsection\b",
    r"\\begin\{",
    r"\\footnote\b",
    r"(?m)^\|.+\|\s*$",
]

WARMUP_OPENERS = (
    "in this task",
    "think of ",
    "let's ",
    "consider ",
    "imagine ",
    "when implementing ",
    "this question ",
)


def validate_lesson_tier(
    card_id: str, tier: str, entry: dict, *, require_code_block: bool = True
) -> list[str]:
    """Return a list of Socratic Parsimony validation errors for one tier entry."""
    errs: list[str] = []
    if not isinstance(entry, dict):
        return [f"{card_id}[{tier}]: entry is not an object"]

    body = str(entry.get("body") or "").strip()
    kps = entry.get("key_points")
    if not body:
        errs.append(f"{card_id}[{tier}]: empty body")
        return errs

    if not body.startswith("> **Core idea.**"):
        errs.append(f"{card_id}[{tier}]: must start with '> **Core idea.**'")

    if not re.search(r"> \*\*Think it through:\*\*[^\n]*\?", body):
        errs.append(f"{card_id}[{tier}]: missing closing '> **Think it through:** ...?' question")
    elif "> **Think it through:**" not in body.splitlines()[-1]:
        last_think_idx = body.rfind("> **Think it through:**")
        after_think = body[last_think_idx:]
        if "\n### " in after_think or "\n```" in after_think:
            errs.append(f"{card_id}[{tier}]: '> **Think it through:**' must be the closing block")

    headings = list(re.finditer(r"(?m)^###\s+(.+)$", body))
    if not (2 <= len(headings) <= 3):
        errs.append(f"{card_id}[{tier}]: expected 2-3 '### ...?' headings, got {len(headings)}")

    for idx, m in enumerate(headings):
        heading_text = m.group(1).strip()
        if not heading_text.endswith("?"):
            errs.append(f"{card_id}[{tier}]: heading does not end in '?': {heading_text!r}")

        sec_end = headings[idx + 1].start() if idx + 1 < len(headings) else body.rfind("> **Think it through:**")
        if sec_end < m.end():
            sec_end = len(body)
        sec_text = body[m.end() : sec_end].strip()

        first_line = sec_text.splitlines()[0].strip() if sec_text else ""
        if not first_line or first_line.startswith("###") or first_line.startswith("```") or first_line.startswith(">"):
            errs.append(f"{card_id}[{tier}]: missing direct answer line immediately after heading {heading_text!r}")
        else:
            lowered = first_line.lower()
            for prefix in WARMUP_OPENERS:
                if lowered.startswith(prefix):
                    errs.append(f"{card_id}[{tier}]: warm-up opener {first_line[:40]!r} under heading {heading_text!r}")
                    break

        sec_prose = re.sub(r"```[\s\S]*?```", "", sec_text).strip()
        sec_prose_words = len(sec_prose.split())
        if sec_prose_words < 45:
            errs.append(
                f"{card_id}[{tier}]: subsection {heading_text!r} has only {sec_prose_words} prose words (min 45)"
            )

    code_blocks = re.findall(r"```([a-zA-Z0-9_-]*)\n([\s\S]*?)```", body)
    if require_code_block:
        if len(code_blocks) != 1:
            errs.append(f"{card_id}[{tier}]: expected 1 fenced code block, got {len(code_blocks)}")
        else:
            _lang, code_inner = code_blocks[0]
            code_lines = [ln for ln in code_inner.splitlines() if ln.strip()]
            if not (3 <= len(code_lines) <= 14):
                errs.append(f"{card_id}[{tier}]: code block must be 3-14 non-empty lines, got {len(code_lines)}")
            if "//" not in code_inner:
                errs.append(f"{card_id}[{tier}]: code block must include inline '//' explanation comments")

    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, body):
            errs.append(f"{card_id}[{tier}]: forbidden pattern {pat!r}")

    words = len(body.split())
    if words < 215 or words > 420:
        errs.append(f"{card_id}[{tier}]: word count {words} outside [215, 420]")

    if not isinstance(kps, list) or not (3 <= len(kps) <= 6):
        errs.append(f"{card_id}[{tier}]: key_points must have 3-6 items, got {0 if not isinstance(kps, list) else len(kps)}")
    else:
        for i, kp in enumerate(kps):
            if not isinstance(kp, str) or len(kp.strip()) < 8:
                errs.append(f"{card_id}[{tier}]: key_points[{i}] is empty/too short")

    return errs


def load_batches(batches_dir: Path) -> dict[str, dict]:
    merged: dict[str, dict] = {}
    for idx in range(1, 7):
        path = batches_dir / f"la_lessons_batch_{idx}.json"
        if not path.exists():
            raise FileNotFoundError(f"Missing batch file: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path} must be a JSON object mapping card_id -> variants")
        for cid, entry in data.items():
            if cid in merged:
                raise ValueError(f"Duplicate card_id across batches: {cid}")
            merged[cid] = entry
    return merged


def run(db_path: Path, batches_dir: Path, backup_dir: Path, apply: bool) -> int:
    merged = load_batches(batches_dir)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        db_card_rows = conn.execute(
            """
            SELECT c.id, d.name
            FROM cards c
            JOIN decks d ON d.id = c.deck_id
            WHERE d.parent_id = ?
            ORDER BY d.position, d.name, c.position, c.id
            """,
            (LA_PARENT_DECK_ID,),
        ).fetchall()
        expected_ids = {row[0] for row in db_card_rows}
        actual_ids = set(merged.keys())

        missing = sorted(expected_ids - actual_ids)
        extra = sorted(actual_ids - expected_ids)
        if missing or extra:
            print(f"CARD ID MISMATCH: missing={missing[:10]} ({len(missing)}), extra={extra[:10]} ({len(extra)})")
            return 1

        errors: list[str] = []
        word_counts: dict[str, list[int]] = {t: [] for t in TIERS}
        for cid in sorted(expected_ids):
            card_obj = merged[cid]
            tier_bodies: list[str] = []
            for tier in TIERS:
                entry = card_obj.get(tier)
                errors.extend(validate_lesson_tier(cid, tier, entry))
                if isinstance(entry, dict) and entry.get("body"):
                    b = str(entry["body"]).strip()
                    tier_bodies.append(b)
                    word_counts[tier].append(len(b.split()))
            if len(tier_bodies) == 3 and len(set(tier_bodies)) < 3:
                errors.append(f"{cid}: easy/medium/hard bodies must all be distinct")

        print(f"Checked {len(expected_ids)} cards ({len(expected_ids) * 3} lessons).")
        for t in TIERS:
            wc = word_counts[t]
            if wc:
                print(f"  {t:6s}: n={len(wc)}, min={min(wc)}, avg={sum(wc)/len(wc):.1f}, max={max(wc)} words")

        if errors:
            print(f"\nVALIDATION FAILED ({len(errors)} errors):")
            for err in errors[:50]:
                print(" -", err)
            if len(errors) > 50:
                print(f" ... and {len(errors) - 50} more.")
            return 1

        print("VALIDATION PASSED: 201/201 lessons conform to Socratic Parsimony rules.")
        if not apply:
            print("Dry run complete; no DB rows modified.")
            return 0

        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / "dev.db.backup_before_la_socratic_v2.db"
        bconn = sqlite3.connect(str(backup_path))
        try:
            conn.backup(bconn)
        finally:
            bconn.close()
        print(f"Backup written to: {backup_path}")

        updated = 0
        inserted = 0
        with conn:
            for cid in expected_ids:
                card_obj = merged[cid]
                variants = {}
                for tier in TIERS:
                    variants[tier] = {
                        "body": str(card_obj[tier]["body"]).strip(),
                        "key_points": [str(p).strip() for p in card_obj[tier]["key_points"] if str(p).strip()],
                        "model_used": "preseeded",
                    }
                med = variants["medium"]
                variants_json = json.dumps(variants, ensure_ascii=False)
                kps_json = json.dumps(med["key_points"], ensure_ascii=False)
                cur = conn.execute(
                    """
                    UPDATE card_lessons
                    SET body = ?, key_points = ?, variants = ?, model_used = 'preseeded'
                    WHERE card_id = ?
                    """,
                    (med["body"], kps_json, variants_json, cid),
                )
                if cur.rowcount == 0:
                    conn.execute(
                        """
                        INSERT INTO card_lessons (card_id, body, key_points, variants, model_used, generated_at)
                        VALUES (?, ?, ?, ?, 'preseeded', CURRENT_TIMESTAMP)
                        """,
                        (cid, med["body"], kps_json, variants_json),
                    )
                    inserted += 1
                else:
                    updated += 1

        print(f"APPLIED: updated={updated}, inserted={inserted} card_lessons rows.")
        return 0
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate & apply Socratic Parsimony lessons for CPSC 210 LA deck.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--batches-dir", type=Path, default=DEFAULT_SCRATCH)
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_SCRATCH)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    sys.exit(run(args.db, args.batches_dir, args.backup_dir, apply=args.apply))


if __name__ == "__main__":
    main()
