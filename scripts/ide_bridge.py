"""Local CLI helper for Antigravity IDE <-> Ars Memoriae live browser bridge."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTEXT_FILE = REPO_ROOT / "backend" / ".ide_live_context.json"
TOKEN_FILE = REPO_ROOT / "backend" / ".ide_bridge_token"
DEFAULT_URL = os.environ.get("ARS_MEMORIAE_URL", "http://127.0.0.1:8000").rstrip("/")


def _read_context() -> dict[str, Any]:
    if not CONTEXT_FILE.is_file():
        raise SystemExit(
            f"No live context found at {CONTEXT_FILE}. Open a card in the browser Review page first."
        )
    return json.loads(CONTEXT_FILE.read_text(encoding="utf-8"))


def _read_token() -> str:
    if not TOKEN_FILE.is_file():
        raise SystemExit(
            f"No IDE bridge token found at {TOKEN_FILE}. Sync a card from localhost in the browser first."
        )
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token:
        raise SystemExit(f"IDE bridge token file {TOKEN_FILE} is empty.")
    return token


def _post(path: str, payload: dict[str, Any], base_url: str = DEFAULT_URL) -> dict[str, Any]:
    token = _read_token()
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-IDE-Bridge-Token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"HTTP {exc.code} from {path}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"Could not reach Ars Memoriae at {base_url}: {exc}") from exc


def _resolve_card_id(explicit: str | None) -> str:
    if explicit:
        return explicit
    ctx = _read_context()
    cid = ctx.get("card_id")
    if not cid:
        raise SystemExit("Live context does not have an active card_id.")
    return str(cid)


def cmd_status(args: argparse.Namespace) -> None:
    ctx = _read_context()
    if not args.show_back and not ctx.get("revealed"):
        ctx = {**ctx, "back": "[HIDDEN — card not revealed yet; pass --show-back if grading/explicitly asked]"}
    print(json.dumps(ctx, indent=2, ensure_ascii=False))


def cmd_grade(args: argparse.Namespace) -> None:
    card_id = _resolve_card_id(args.card_id)
    payload: dict[str, Any] = {
        "card_id": card_id,
        "kind": "grade",
        "score": args.score,
        "suggested_grade": args.grade,
        "reasoning": args.reasoning,
        "matched_points": args.matched or [],
        "missed_points": args.missed or [],
        "weaknesses": args.weaknesses or [],
        "improvements": args.improvements or [],
        "solution_score": args.solution_score,
        "solution_reasoning": args.solution_reasoning,
        "tests_score": args.tests_score,
        "tests_reasoning": args.tests_reasoning,
        "socratic_followup": args.followup,
        "reveal": not args.no_reveal,
        "model_used": args.model_used,
    }
    res = _post("/api/ide/feedback", payload, base_url=args.url)
    print(json.dumps(res, indent=2, ensure_ascii=False))


def cmd_reply(args: argparse.Namespace) -> None:
    card_id = _resolve_card_id(args.card_id)
    payload: dict[str, Any] = {
        "card_id": card_id,
        "kind": args.kind,
        "question": args.question,
        "reply_markdown": args.reply,
        "model_used": args.model_used,
    }
    res = _post("/api/ide/feedback", payload, base_url=args.url)
    print(json.dumps(res, indent=2, ensure_ascii=False))


def cmd_confirm(args: argparse.Namespace) -> None:
    card_id = _resolve_card_id(args.card_id)
    payload: dict[str, Any] = {
        "card_id": card_id,
        "final_grade": args.grade,
        "overridden": args.overridden,
        "advance": not args.no_advance,
    }
    res = _post("/api/ide/confirm", payload, base_url=args.url)
    print(json.dumps(res, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ars Memoriae <-> Antigravity IDE bridge CLI")
    parser.add_argument("--url", default=DEFAULT_URL, help="Backend base URL (default: http://127.0.0.1:8000)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Print the live browser review snapshot")
    p_status.add_argument("--show-back", action="store_true", help="Include reference answer even if unrevealed")
    p_status.set_defaults(func=cmd_status)

    p_grade = sub.add_parser("grade", help="Push an IDE grade back to the active browser card")
    p_grade.add_argument("--card-id", help="Target card UUID (defaults to active card)")
    p_grade.add_argument("--score", type=int, help="Overall 0-100 score")
    p_grade.add_argument("--grade", choices=["again", "hard", "good", "easy"], help="Suggested FSRS grade")
    p_grade.add_argument("--reasoning", default="", help="Grading reasoning")
    p_grade.add_argument("--matched", action="append", help="Matched point (repeatable)")
    p_grade.add_argument("--missed", action="append", help="Missed point (repeatable)")
    p_grade.add_argument("--weaknesses", action="append", help="Weakness note (repeatable)")
    p_grade.add_argument("--improvements", action="append", help="Improvement suggestion (repeatable)")
    p_grade.add_argument("--solution-score", type=int, help="Solution 0-100 score")
    p_grade.add_argument("--solution-reasoning", help="Solution-specific reasoning")
    p_grade.add_argument("--tests-score", type=int, help="Tests 0-100 score")
    p_grade.add_argument("--tests-reasoning", help="Tests-specific reasoning")
    p_grade.add_argument("--followup", help="Optional Socratic follow-up challenge")
    p_grade.add_argument("--no-reveal", action="store_true", help="Do not auto-reveal card answer")
    p_grade.add_argument("--model-used", default="antigravity-ide")
    p_grade.set_defaults(func=cmd_grade)

    p_reply = sub.add_parser("reply", help="Push an explanation or Socratic hint back to the browser")
    p_reply.add_argument("--card-id", help="Target card UUID (defaults to active card)")
    p_reply.add_argument("--kind", choices=["discuss", "explanation", "socratic_hint"], default="discuss")
    p_reply.add_argument("--question", help="Optional student question/highlight label")
    p_reply.add_argument("--reply", required=True, help="Markdown reply text")
    p_reply.add_argument("--model-used", default="antigravity-ide")
    p_reply.set_defaults(func=cmd_reply)

    p_confirm = sub.add_parser("confirm", help="Record an FSRS review grade for the active card")
    p_confirm.add_argument("--card-id", help="Target card UUID (defaults to active card)")
    p_confirm.add_argument("--grade", required=True, choices=["again", "hard", "good", "easy"])
    p_confirm.add_argument("--overridden", action="store_true")
    p_confirm.add_argument("--no-advance", action="store_true", help="Keep current card open after recording")
    p_confirm.set_defaults(func=cmd_confirm)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
