"""Attach all rendered 3-tier Socratic LA videos (LA01.1-LA20.2 x easy/medium/hard) to dev.db."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from attach_la_video import DEFAULT_DB, DEFAULT_MEDIA_ROOT, VALID_TIERS, attach_video


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chapters-dir",
        type=Path,
        default=Path(r"C:\Users\micha\study-video-pipeline\build\socratic_chapters"),
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--media-root", type=Path, default=DEFAULT_MEDIA_ROOT)
    parser.add_argument("--la", nargs="*", default=None, help="Optional LA filter (e.g. LA01.1)")
    args = parser.parse_args()

    videos_dir = args.media_root / "videos" / "cpsc210"
    chapters_files = sorted(args.chapters_dir.glob("LA*_medium.chapters.json"))
    la_codes = [p.name.split("_medium.chapters.json")[0] for p in chapters_files]
    if args.la:
        wanted = set(args.la)
        la_codes = [c for c in la_codes if c in wanted]

    attached = 0
    for la_code in la_codes:
        for tier in VALID_TIERS:
            stem = f"{la_code}_{tier}"
            mp4 = videos_dir / f"{stem}.mp4"
            vtt = videos_dir / f"{stem}.vtt"
            ch = args.chapters_dir / f"{stem}.chapters.json"
            if not mp4.is_file():
                print(f"SKIP {stem}: missing {mp4}")
                continue
            res = attach_video(
                la_code,
                mp4,
                ch if ch.is_file() else None,
                vtt if vtt.is_file() else None,
                args.db,
                args.media_root,
                tier=tier,
            )
            attached += 1
            print(f"ATTACHED {stem}: deck={res['deck_name']} chapters={res['chapters']}")

    print(json.dumps({"attached": attached}, indent=2))


if __name__ == "__main__":
    main()
