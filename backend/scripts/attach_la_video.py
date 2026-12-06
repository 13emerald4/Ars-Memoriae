"""Attach a rendered CPSC 210 LA video (plus chapters and optional WebVTT captions) to its deck."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
DEFAULT_MEDIA_ROOT = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\media")
VALID_TIERS = ("easy", "medium", "hard")


def attach_video(
    la_code: str,
    video_path: Path,
    chapters_path: Path | None,
    vtt_path: Path | None,
    db_path: Path,
    media_root: Path,
    tier: str | None = None,
) -> dict:
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    if tier is not None and tier not in VALID_TIERS:
        raise ValueError(f"Invalid tier {tier!r}; expected one of {VALID_TIERS}")

    chapters: list[dict] = []
    if chapters_path and chapters_path.is_file():
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            chapters = raw
        elif isinstance(raw, dict) and isinstance(raw.get("chapters"), list):
            chapters = raw["chapters"]

    stem = f"{la_code}_{tier}" if tier else la_code
    dest_dir = media_root / "videos" / "cpsc210"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{stem}.mp4"
    if video_path.resolve() != dest_file.resolve():
        shutil.copy2(video_path, dest_file)
    video_url = f"/media/videos/cpsc210/{stem}.mp4"

    resolved_vtt = vtt_path if vtt_path is not None else video_path.with_suffix(".vtt")
    dest_vtt: Path | None = None
    if resolved_vtt and resolved_vtt.is_file():
        dest_vtt = dest_dir / f"{stem}.vtt"
        if resolved_vtt.resolve() != dest_vtt.resolve():
            shutil.copy2(resolved_vtt, dest_vtt)

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT d.id, d.name, d.video_url, d.video_variants
        FROM decks d
        JOIN decks p ON d.parent_id = p.id
        WHERE p.name = 'Lecture Activities' AND d.name LIKE ?
        """,
        (f"{la_code}%",),
    ).fetchall()
    if len(rows) != 1:
        conn.close()
        raise RuntimeError(f"Expected 1 deck matching {la_code!r}, found {len(rows)}: {rows}")

    deck_id, deck_name, existing_url, existing_variants_raw = rows[0]
    chapters_json = json.dumps(chapters, ensure_ascii=False)

    if tier is None:
        cur.execute(
            "UPDATE decks SET video_url = ?, video_chapters = ? WHERE id = ?",
            (video_url, chapters_json, deck_id),
        )
    else:
        variants: dict = {}
        if existing_variants_raw:
            try:
                parsed = json.loads(existing_variants_raw)
                if isinstance(parsed, dict):
                    variants = parsed
            except json.JSONDecodeError:
                variants = {}
        variants[tier] = {
            "video_url": video_url,
            "chapters": chapters,
        }
        variants_json = json.dumps(variants, ensure_ascii=False)
        if tier == "medium" or not existing_url:
            cur.execute(
                "UPDATE decks SET video_url = ?, video_chapters = ?, video_variants = ? WHERE id = ?",
                (video_url, chapters_json, variants_json, deck_id),
            )
        else:
            cur.execute(
                "UPDATE decks SET video_variants = ? WHERE id = ?",
                (variants_json, deck_id),
            )

    conn.commit()
    conn.close()

    return {
        "la_code": la_code,
        "tier": tier,
        "deck_id": deck_id,
        "deck_name": deck_name,
        "video_url": video_url,
        "dest_file": str(dest_file),
        "vtt_file": str(dest_vtt) if dest_vtt else None,
        "chapters": len(chapters),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--la", required=True, help="LA code prefix, e.g. LA01.1")
    parser.add_argument("--video", required=True, type=Path, help="Path to rendered MP4")
    parser.add_argument("--chapters", type=Path, default=None, help="Path to chapters JSON")
    parser.add_argument("--vtt", type=Path, default=None, help="Path to WebVTT captions file")
    parser.add_argument("--tier", choices=VALID_TIERS, default=None, help="Optional difficulty tier")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--media-root", type=Path, default=DEFAULT_MEDIA_ROOT)
    args = parser.parse_args()

    result = attach_video(
        args.la,
        args.video,
        args.chapters,
        args.vtt,
        args.db,
        args.media_root,
        tier=args.tier,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
