"""Fix existing code decks so:
1. Reference solutions (`Back`) contain ONLY clean code required to solve the task
   (no exhaustive assignment instruction walls, no markdown essays, no unit tests).
2. `starter_code` holds the matching clean starter stub(s) so emerald green target
   highlighting highlights ONLY the code lines the student is required to write.
3. `starter_tests` holds the matching clean starter test stub(s) (Unit Tests tab).
4. `reference_tests` holds the complete reference test suite (Ref Tests tab).

Idempotent: safe to re-run without duplicating or losing data.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

REPO_BACKEND = Path(__file__).resolve().parents[1]
if str(REPO_BACKEND) not in sys.path:
    sys.path.insert(0, str(REPO_BACKEND))

from app.services.question_format_service import (  # noqa: E402
    _TEST_CODE_RE,
    _TEST_HEADING_RE,
    _join_named_code_blocks,
    _parse_fenced_code_blocks_with_headings,
    split_solution_and_reference_tests,
    strip_exhaustive_assignment_comments,
)

FILE_PATH_RE = re.compile(r"((?:src|test|tests)/[A-Za-z0-9_.-]+\.(?:ts|tsx|js|jsx|py))", re.IGNORECASE)


def norm_path(heading: str) -> str:
    m = FILE_PATH_RE.search(heading or "")
    return m.group(1).lower() if m else (heading or "").strip().lower()


def extract_starter_files_from_front(
    front: str,
    target_sol_paths: list[str],
    target_test_paths: list[str],
) -> tuple[str | None, str | None]:
    front_blocks = _parse_fenced_code_blocks_with_headings(front)
    by_path: dict[str, tuple[str, str]] = {}
    for h, _lang, code in front_blocks:
        p = norm_path(h)
        if p.startswith(("src/", "test/", "tests/")) and p not in by_path:
            # Preserve exact canonical path label from heading
            m = FILE_PATH_RE.search(h)
            label = m.group(1) if m else h
            by_path[p] = (label, strip_exhaustive_assignment_comments(code))

    # Match starter source files corresponding to solution files (or all src/ if Back empty)
    if target_sol_paths:
        sol_pairs = [by_path[p] for p in target_sol_paths if p in by_path]
    else:
        sol_pairs = [
            by_path[p]
            for p in by_path
            if p.startswith("src/") and not p.endswith(".types.ts")
        ]

    if target_test_paths:
        test_pairs = [by_path[p] for p in target_test_paths if p in by_path]
    else:
        test_pairs = [by_path[p] for p in by_path if p.startswith(("test/", "tests/"))]

    starter_code = _join_named_code_blocks(sol_pairs) if sol_pairs else None
    starter_tests = _join_named_code_blocks(test_pairs) if test_pairs else None
    return starter_code, starter_tests


def migrate_db(db_path: Path, backup_path: Path | None, apply: bool) -> None:
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute(
        """
        SELECT c.id, c.position, d.name, n.id, n.field_values
        FROM cards c
        JOIN notes n ON c.note_id = n.id
        JOIN decks d ON c.deck_id = d.id
        ORDER BY d.name, c.position, c.id
        """
    ).fetchall()

    backup_records = []
    updated = 0

    for cid, pos, deck_name, nid, fv_raw in rows:
        fv = json.loads(fv_raw) if fv_raw else {}
        front = fv.get("Front") or ""
        back = fv.get("Back") or ""
        existing_ref_tests = fv.get("reference_tests") or fv.get("ref_tests")

        back_blocks = _parse_fenced_code_blocks_with_headings(back)
        sol_paths: list[str] = []
        test_paths: list[str] = []
        for h, _lang, code in back_blocks:
            p = norm_path(h)
            is_test = bool((h and _TEST_HEADING_RE.search(h)) or _TEST_CODE_RE.search(code))
            if is_test:
                test_paths.append(p)
            else:
                sol_paths.append(p)

        is_code = bool(
            fv.get("starter_code")
            or fv.get("starter_tests")
            or existing_ref_tests
            or fv.get("test_cases")
            or back_blocks
            or "src/" in front
        )
        if not is_code:
            continue

        backup_records.append({"card_id": cid, "note_id": nid, "field_values": fv})

        clean_back, clean_ref_tests = split_solution_and_reference_tests(
            back,
            existing_ref_tests,
            is_code=True,
        )

        # Extract starter files from Front (for LA09.1 where sol_paths=[], keep starter_code empty)
        is_pure_test_task = bool(test_paths and not sol_paths)
        extracted_starter, extracted_starter_tests = extract_starter_files_from_front(
            front,
            sol_paths if not is_pure_test_task else ["__none__"],
            test_paths,
        )

        new_fv = dict(fv)
        new_fv["Back"] = clean_back

        if clean_ref_tests:
            new_fv["reference_tests"] = clean_ref_tests
        if extracted_starter and not new_fv.get("starter_code"):
            new_fv["starter_code"] = extracted_starter
        elif isinstance(new_fv.get("starter_code"), str) and new_fv["starter_code"].strip():
            new_fv["starter_code"] = strip_exhaustive_assignment_comments(new_fv["starter_code"])

        if extracted_starter_tests and not new_fv.get("starter_tests"):
            new_fv["starter_tests"] = extracted_starter_tests
        elif isinstance(new_fv.get("starter_tests"), str) and new_fv["starter_tests"].strip():
            new_fv["starter_tests"] = strip_exhaustive_assignment_comments(new_fv["starter_tests"])

        if not new_fv.get("language"):
            sample = f"{clean_back}\n{clean_ref_tests or ''}\n{new_fv.get('starter_code') or ''}"
            if any(tok in sample for tok in ("export ", ": number", ": string", "vitest", "@ubccpsc")):
                new_fv["language"] = "typescript"

        has_test_leak = bool(_TEST_CODE_RE.search(new_fv["Back"]))
        print(
            f"[{deck_name}] pos={pos or 0:02d} {cid[:8]} | "
            f"starter={len((new_fv.get('starter_code') or '').splitlines()):3d}L | "
            f"back={len(new_fv['Back'].splitlines()):3d}L | "
            f"starter_tests={len((new_fv.get('starter_tests') or '').splitlines()):3d}L | "
            f"ref_tests={len((new_fv.get('reference_tests') or '').splitlines()):3d}L | "
            f"test_leak={has_test_leak}"
        )

        if apply:
            conn.execute(
                "UPDATE notes SET field_values = ? WHERE id = ?",
                (json.dumps(new_fv, ensure_ascii=False), nid),
            )
            updated += 1

    if apply:
        if backup_path is not None:
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            backup_path.write_text(json.dumps(backup_records, indent=2, ensure_ascii=False), encoding="utf-8")
        conn.commit()
        print(f"\nApplied updates to {updated} notes in {db_path}")
    else:
        print(f"\nDry run complete ({len(backup_records)} code notes checked). Pass --apply to write.")
    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, help="Path to SQLite dev.db")
    parser.add_argument("--backup", default=None, help="Optional backup JSON path")
    parser.add_argument("--apply", action="store_true", help="Write changes to DB")
    args = parser.parse_args()
    migrate_db(Path(args.db), Path(args.backup) if args.backup else None, args.apply)
