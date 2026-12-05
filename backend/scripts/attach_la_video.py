"""Attach a rendered CPSC 210 LA video (plus chapters and optional WebVTT captions) to its deck."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
DEFAULT_MEDIA_ROOT = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\media")


def attach_video(
    la_code: str,
    video_path: Path,
    chapters_path: Path | None,
    vtt_path: Path | None,
    db_path: Path,
    media_root: Path,
) -> dict:
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    chapters: list[dict] = []
    if chapters_path and chapters_path.is_file():
        raw = json.loads(chapters_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            chapters = raw
        elif isinstance(raw, dict) and isinstance(raw.get("chapters"), list):
            chapters = raw["chapters"]

    dest_dir = media_root / "videos" / "cpsc210"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{la_code}.mp4"
    shutil.copy2(video_path, dest_file)
    video_url = f"/media/videos/cpsc210/{la_code}.mp4"

    resolved_vtt = vtt_path if vtt_path is not None else video_path.with_suffix(".vtt")
    dest_vtt: Path | None = None
    if resolved_vtt and resolved_vtt.is_file():
        dest_vtt = dest_dir / f"{la_code}.vtt"
        shutil.copy2(resolved_vtt, dest_vtt)

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT d.id, d.name
        FROM decks d
        JOIN decks p ON d.parent_id = p.id
        WHERE p.name = 'Lecture Activities' AND d.name LIKE ?
        """,
        (f"{la_code}%",),
    ).fetchall()
    if len(rows) != 1:
        conn.close()
        raise RuntimeError(f"Expected 1 deck matching {la_code!r}, found {len(rows)}: {rows}")

    deck_id, deck_name = rows[0]
    cur.execute(
        "UPDATE decks SET video_url = ?, video_chapters = ? WHERE id = ?",
        (video_url, json.dumps(chapters, ensure_ascii=False), deck_id),
    )
    conn.commit()
    conn.close()

    return {
        "la_code": la_code,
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
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--media-root", type=Path, default=DEFAULT_MEDIA_ROOT)
    args = parser.parse_args()

    result = attach_video(args.la, args.video, args.chapters, args.vtt, args.db, args.media_root)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
