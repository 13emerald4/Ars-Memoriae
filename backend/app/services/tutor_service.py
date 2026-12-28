"""Jane Street Socratic Tutor: state machine, 0-5 skill map, and DB/LLM orchestration."""

from __future__ import annotations

import copy
import math
import re
import uuid
from collections import deque
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Card, CardLesson, Deck, Note, TutorSession, User, utcnow
from app.services.grading_profiles import (
    TUTOR_DIAGNOSTIC_EVAL_PROMPT,
    TUTOR_DIAGNOSTIC_QUESTION_PROMPT,
    TUTOR_TEACHING_TURN_PROMPT,
)
from app.services.grading_service import (
    GradingService,
    GradingUnavailable,
    leaks_reference_answer,
    parse_json,
)

LEVEL_LABELS: dict[int, str] = {
    0: "unaware",
    1: "heard of it",
    2: "can follow along",
    3: "can do with help",
    4: "can do independently",
    5: "can teach it",
}

_BAR_FILLED = "\u2588"
_BAR_EMPTY = "\u2591"


def _now_iso() -> str:
    return utcnow().isoformat()


def _extract_card_title(front: str, fallback_idx: int) -> str:
    """Pull a concise readable title from a card's Front markdown."""
    for raw_line in (front or "").splitlines():
        line = re.sub(r"^[#>*`\s]+", "", raw_line).strip()
        line = re.sub(r"\*+", "", line).strip()
        if not line or line.lower().startswith("## section"):
            continue
        if len(line) > 72:
            line = line[:69].rstrip() + "..."
        return line
    return f"Item {fallback_idx}"


def _extract_short_code(title: str) -> str:
    m = re.match(r"^(LA\d+(?:\.\d+)?)\b", title.strip(), re.I)
    if m:
        return m.group(1).upper()
    words = [w for w in re.split(r"\s+", title.strip()) if w]
    return " ".join(words[:2])[:18] if words else title[:18]


def _make_subskill(
    sid: str,
    title: str,
    card_id: str | None,
    branch_index: int,
) -> dict[str, Any]:
    return {
        "id": sid,
        "title": title,
        "card_id": card_id,
        "branch_index": branch_index,
        "level": 0,
        "checks_passed": 0,
        "unprompted_checks": 0,
        "edge_case_passed": False,
        "consecutive_misses": 0,
        "needs_retest": False,
        "misconceptions": [],
        "last_tested_turn": 0,
    }


def build_deck_curriculum(
    deck_name: str,
    cards_with_lessons: list[dict[str, Any]],
    subdeck_names_by_id: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Break a deck into 4-10 subskills, or a 2-level branch tree if >10 cards.

    Uncaptured placeholder cards (empty Back + '[NOT CAPTURED]' marker) are
    skipped automatically whenever at least 4 valid cards exist.
    """
    if not cards_with_lessons:
        return [], []

    non_blank = [c for c in cards_with_lessons if (c.get("back") or "").strip()]
    usable = non_blank if len(non_blank) >= 4 else cards_with_lessons
    subdeck_names = subdeck_names_by_id or {}

    # Very small decks (1-3 cards) expand from CardLesson.key_points into 4-8 subskills.
    if len(usable) <= 3:
        expanded: list[dict[str, Any]] = []
        idx = 1
        for i, c in enumerate(usable, 1):
            card_title = _extract_card_title(c.get("front") or "", i)
            short = _extract_short_code(card_title)
            kps = [str(k).strip() for k in (c.get("key_points") or []) if str(k).strip()]
            if len(kps) >= 2:
                for kp in kps[:6]:
                    label = f"{short}: {kp}" if len(usable) > 1 else kp
                    if len(label) > 84:
                        label = label[:81].rstrip() + "..."
                    expanded.append(_make_subskill(f"s{idx}", label, c.get("card_id"), 0))
                    idx += 1
            else:
                expanded.append(_make_subskill(f"s{idx}", card_title, c.get("card_id"), 0))
                idx += 1
        if 3 <= len(expanded) <= 10:
            return [{"index": 0, "title": deck_name, "subskill_ids": [s["id"] for s in expanded]}], expanded

    if len(usable) <= 10:
        subs = [
            _make_subskill(
                f"s{i}",
                _extract_card_title(c.get("front") or "", i),
                c.get("card_id"),
                0,
            )
            for i, c in enumerate(usable, 1)
        ]
        branches = [{"index": 0, "title": deck_name, "subskill_ids": [s["id"] for s in subs]}]
        return branches, subs

    # >10 cards: build a 2-level branch tree (grouped by subdeck when multi-deck, else balanced parts).
    distinct_decks: list[str] = []
    for c in usable:
        did = str(c.get("deck_id") or "")
        if did and did not in distinct_decks:
            distinct_decks.append(did)

    groups: list[tuple[str, list[dict[str, Any]]]] = []
    if len(distinct_decks) > 1:
        for did in distinct_decks:
            chunk = [c for c in usable if str(c.get("deck_id") or "") == did]
            base_title = subdeck_names.get(did) or deck_name
            if len(chunk) <= 9:
                groups.append((base_title, chunk))
            else:
                n_parts = math.ceil(len(chunk) / 6)
                size = math.ceil(len(chunk) / n_parts)
                for p in range(n_parts):
                    part = chunk[p * size : (p + 1) * size]
                    if part:
                        groups.append((f"{base_title} (Part {p + 1})", part))
    else:
        n_parts = math.ceil(len(usable) / 6)
        size = math.ceil(len(usable) / n_parts)
        for p in range(n_parts):
            part = usable[p * size : (p + 1) * size]
            if not part:
                continue
            first_code = _extract_short_code(_extract_card_title(part[0].get("front") or "", p * size + 1))
            last_code = _extract_short_code(_extract_card_title(part[-1].get("front") or "", p * size + len(part)))
            label = (
                f"Part {p + 1} ({first_code} - {last_code})"
                if first_code != last_code
                else f"Part {p + 1} ({first_code})"
            )
            groups.append((label, part))

    branches: list[dict[str, Any]] = []
    subs: list[dict[str, Any]] = []
    global_idx = 1
    for b_idx, (b_title, items) in enumerate(groups):
        b_ids: list[str] = []
        for c in items:
            sid = f"s{global_idx}"
            subs.append(
                _make_subskill(
                    sid,
                    _extract_card_title(c.get("front") or "", global_idx),
                    c.get("card_id"),
                    b_idx,
                )
            )
            b_ids.append(sid)
            global_idx += 1
        branches.append({"index": b_idx, "title": b_title, "subskill_ids": b_ids})

    return branches, subs


def build_card_curriculum(
    card_id: str,
    front: str,
    back: str,
    lesson_body: str | None = None,
    key_points: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Break a single card into 3-6 focused subskills."""
    topic = _extract_card_title(front, 1)
    cleaned_kps = [str(k).strip() for k in (key_points or []) if str(k).strip()]
    titles: list[str] = []

    if len(cleaned_kps) >= 3:
        titles = [kp[:96] for kp in cleaned_kps[:6]]
    else:
        for line in (front or "").splitlines() + (back or "").splitlines():
            m = re.match(r"^(?:##+\s+|Task\s+\d+[:.\s-]+)(.+)$", line.strip(), re.I)
            if m:
                cand = re.sub(r"[`*]+", "", m.group(1)).strip()
                if cand and cand.lower() not in {"starter code", "tests", "section"} and cand not in titles:
                    titles.append(cand[:80])
                if len(titles) >= 6:
                    break

    if len(titles) < 3:
        titles = [
            "Problem Specification & Invariants",
            "Core Implementation Logic",
            "Edge Cases & Failure Modes",
            "Verification & Tradeoffs",
        ]

    subs = [_make_subskill(f"s{i}", t, card_id, 0) for i, t in enumerate(titles, 1)]
    branches = [{"index": 0, "title": topic, "subskill_ids": [s["id"] for s in subs]}]
    return branches, subs, topic


def build_diagnostic_queue(
    subskills: list[dict[str, Any]],
    active_branch_index: int,
) -> list[dict[str, str]]:
    """Select 3-5 evenly distributed subskills in the active branch ordered easy -> hard."""
    branch_subs = [s for s in subskills if int(s.get("branch_index", 0)) == active_branch_index]
    if not branch_subs:
        branch_subs = subskills
    m = len(branch_subs)
    if m == 0:
        return []
    count = min(m, 3 if m <= 4 else (4 if m <= 6 else 5))
    if count == 1:
        indices = [0]
    else:
        indices = []
        for i in range(count):
            idx = round(i * (m - 1) / (count - 1))
            if idx not in indices:
                indices.append(idx)
    difficulties = ["easy", "medium", "medium", "hard", "hard"]
    return [
        {
            "subskill_id": branch_subs[idx]["id"],
            "difficulty": difficulties[min(pos, len(difficulties) - 1)],
        }
        for pos, idx in enumerate(indices)
    ]


def compute_progress_pct(subskills: list[dict[str, Any]], branch_index: int | None = None) -> int:
    items = (
        subskills
        if branch_index is None
        else [s for s in subskills if int(s.get("branch_index", 0)) == branch_index]
    )
    if not items:
        return 0
    total = sum(max(0, min(5, int(s.get("level", 0)))) for s in items)
    return round(total / (5 * len(items)) * 100)


def render_skill_map(
    topic: str,
    branches: list[dict[str, Any]],
    active_branch_index: int,
    subskills: list[dict[str, Any]],
    current_subskill_id: str | None,
    target_level: int = 4,
) -> str:
    """Render the Jane Street ASCII skill map with ███░░ bars and current focus marker."""
    branch_subs = [s for s in subskills if int(s.get("branch_index", 0)) == active_branch_index]
    if not branch_subs:
        branch_subs = subskills
    overall_pct = compute_progress_pct(subskills)
    branch_pct = compute_progress_pct(branch_subs)
    active_branch_title = next(
        (b["title"] for b in branches if int(b["index"]) == active_branch_index),
        topic,
    )

    lines: list[str] = []
    if len(branches) > 1:
        lines.append(
            f"{topic}  [{active_branch_title}: {branch_pct}% | Overall: {overall_pct}% | Target: {target_level}/5]"
        )
    else:
        lines.append(f"{topic}  [Overall: {overall_pct}% | Target: {target_level}/5]")

    for s in branch_subs:
        lvl = max(0, min(5, int(s.get("level", 0))))
        bar = _BAR_FILLED * lvl + _BAR_EMPTY * (5 - lvl)
        lbl = LEVEL_LABELS.get(lvl, "unaware")
        star = " *" if lvl >= 4 else "  "
        focus = "  <- current focus" if s["id"] == current_subskill_id else ""
        lines.append(f"  {s['title']:<44} [{bar}] {lvl}/5 {lbl}{star}{focus}")

    lines.append("  * = independent level (4+)")
    return "\n".join(lines)


def serialize_save_state(
    *,
    topic: str,
    scope: str,
    target_level: int,
    difficulty_bias: int,
    branches: list[dict[str, Any]],
    active_branch_index: int,
    subskills: list[dict[str, Any]],
    current_subskill_id: str | None,
) -> str:
    """Serialize session progress into a portable Jane Street resume-state block."""
    skill_map = render_skill_map(
        topic, branches, active_branch_index, subskills, current_subskill_id, target_level
    )
    compact = ", ".join(f"{s['id']}={int(s.get('level', 0))}" for s in subskills)
    misconceptions = [
        f"{s['id']}: {'; '.join(s.get('misconceptions') or [])}"
        for s in subskills
        if s.get("misconceptions")
    ]
    lines = [
        "--- SAVED SOCRATIC TUTOR STATE ---",
        f"Topic: {topic} ({scope})",
        f"Target: {target_level}/5",
        f"Branch: {active_branch_index}",
        f"Difficulty: {difficulty_bias:+d}",
        f"Focus: {current_subskill_id or ''}",
        f"Levels: {compact}",
        "",
        skill_map,
    ]
    if misconceptions:
        lines.append("")
        lines.append("Misconceptions:")
        lines.extend(f"  - {m}" for m in misconceptions)
    lines.append("--- PASTE WITH: resume from: <state> ---")
    return "\n".join(lines)


def parse_resume_state(text: str, subskills: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse a saved state block and update copied subskills + metadata."""
    updated = copy.deepcopy(subskills)
    by_id = {s["id"]: s for s in updated}
    by_title = {s["title"].strip().lower(): s for s in updated}
    meta: dict[str, Any] = {}

    m_target = re.search(r"Target:\s*([45])\s*/\s*5", text, re.I)
    if m_target:
        meta["target_level"] = int(m_target.group(1))

    m_branch = re.search(r"Branch:\s*(\d+)", text, re.I)
    if m_branch:
        meta["active_branch_index"] = int(m_branch.group(1))

    m_diff = re.search(r"Difficulty:\s*([+-]?\d+)", text, re.I)
    if m_diff:
        meta["difficulty_bias"] = max(-2, min(2, int(m_diff.group(1))))

    m_focus = re.search(r"Focus:\s*([^\r\n]+)", text, re.I)
    if m_focus:
        raw_focus = m_focus.group(1).strip()
        if raw_focus in by_id:
            meta["current_subskill_id"] = raw_focus
        elif raw_focus.lower() in by_title:
            meta["current_subskill_id"] = by_title[raw_focus.lower()]["id"]

    # Match "Levels: s1=3, s2=4, ..."
    for sid, lvl_str in re.findall(r"\b(s\d+)\s*=\s*([0-5])\b", text):
        if sid in by_id:
            by_id[sid]["level"] = int(lvl_str)

    # Match ASCII skill map lines: "Title ... [███░░] 3/5 ..."
    for line in text.splitlines():
        m_bar = re.match(r"^\s*(.+?)\s+\[[\u2588\u2591]{5}\]\s+([0-5])/5\b", line)
        if not m_bar:
            continue
        title_part = m_bar.group(1).strip().lower()
        lvl = int(m_bar.group(2))
        if title_part in by_title:
            by_title[title_part]["level"] = lvl
        else:
            for s in updated:
                if title_part in s["title"].lower() or s["title"].lower() in title_part:
                    s["level"] = lvl
                    break

    return updated, meta


def detect_command(message: str) -> tuple[str | None, str]:
    """Detect built-in Jane Street tutor commands from user input."""
    stripped = (message or "").strip()
    if not stripped:
        return None, ""
    lowered = stripped.lstrip("/").strip().lower()
    if lowered in {"show progress", "progress", "skill map"}:
        return "show_progress", ""
    if lowered == "harder":
        return "harder", ""
    if lowered == "easier":
        return "easier", ""
    if lowered in {"just tell me", "tell me"}:
        return "just_tell_me", ""
    if lowered == "save state":
        return "save_state", ""
    m_resume = re.match(r"^/?resume(?:\s+from)?\s*:\s*(.+)$", stripped, re.I | re.S)
    if m_resume:
        return "resume_from", m_resume.group(1).strip()
    return None, stripped


def _next_focus_subskill_id(
    subskills: list[dict[str, Any]],
    active_branch_index: int,
    target_level: int,
    prefer_lowest: bool = True,
) -> str | None:
    branch_subs = [s for s in subskills if int(s.get("branch_index", 0)) == active_branch_index]
    pool = [s for s in branch_subs if int(s.get("level", 0)) < target_level]
    if not pool:
        pool = [s for s in subskills if int(s.get("level", 0)) < target_level]
    if not pool:
        return None
    if prefer_lowest:
        pool = sorted(pool, key=lambda s: int(s.get("level", 0)))
    return pool[0]["id"]


def apply_diagnostic_eval(
    subskills: list[dict[str, Any]],
    diagnostic_queue: list[dict[str, Any]],
    active_branch_index: int,
    target_level: int,
    evaluated_subskill_id: str,
    verdict: str,
    estimated_level: int,
    misconception: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str | None, list[dict[str, Any]]]:
    """Place subskill level conservatively from diagnostic evidence and advance queue."""
    updated = copy.deepcopy(subskills)
    queue = copy.deepcopy(diagnostic_queue)
    target = next((s for s in updated if s["id"] == evaluated_subskill_id), None)

    capped = max(0, min(4, int(estimated_level)))
    if verdict == "wrong":
        capped = min(1, capped)
    elif verdict == "partial":
        capped = min(2, capped)

    if target is not None:
        target["level"] = capped
        if misconception and str(misconception).strip():
            clean_m = str(misconception).strip()[:160]
            if clean_m not in target["misconceptions"]:
                target["misconceptions"] = [*target["misconceptions"], clean_m][-6:]

    if queue and queue[0].get("subskill_id") == evaluated_subskill_id:
        queue.pop(0)
    elif queue:
        queue = [q for q in queue if q.get("subskill_id") != evaluated_subskill_id]

    if queue:
        return updated, queue, "diagnostic", queue[0]["subskill_id"], []

    next_focus = _next_focus_subskill_id(updated, active_branch_index, target_level, prefer_lowest=True)
    if next_focus is not None:
        return updated, [], "teaching", next_focus, []

    branch_subs = [s for s in updated if int(s.get("branch_index", 0)) == active_branch_index] or updated
    final_q = [{"subskill_id": s["id"], "integrative": False} for s in branch_subs]
    final_q.append({"subskill_id": None, "integrative": True})
    return updated, [], "final_assessment", branch_subs[0]["id"] if branch_subs else None, final_q


def apply_teaching_eval(
    subskills: list[dict[str, Any]],
    current_subskill_id: str | None,
    active_branch_index: int,
    target_level: int,
    turn_count: int,
    turns_since_review: int,
    awaiting_devils_advocate: bool,
    turn_mode: str,
    evaluated_subskill_id: str,
    verdict: str,
    misconception: str | None = None,
    edge_case_demonstrated: bool = False,
    teaching_clarity: bool = False,
    is_just_tell_me: bool = False,
) -> dict[str, Any]:
    """Apply Jane Street pedagogical leveling, misconception & review rules."""
    updated = copy.deepcopy(subskills)
    new_turn = turn_count + 1
    new_since_review = turns_since_review + 1
    new_awaiting_da = awaiting_devils_advocate
    leveled_up = False
    leveled_down = False
    recorded_weakness: str | None = None

    sub = next((s for s in updated if s["id"] == evaluated_subskill_id), None)
    if sub is None and updated:
        sub = updated[0]
        evaluated_subskill_id = sub["id"]

    next_mode = "normal"
    next_focus = current_subskill_id or evaluated_subskill_id
    next_phase = "teaching"
    final_queue: list[dict[str, Any]] = []

    if sub is None:
        return {
            "subskills": updated,
            "turn_count": new_turn,
            "turns_since_review": new_since_review,
            "awaiting_devils_advocate": False,
            "phase": "completed",
            "next_mode": "normal",
            "next_focus_id": None,
            "final_queue": [],
            "leveled_up": False,
            "leveled_down": False,
            "recorded_weakness": None,
        }

    sub["last_tested_turn"] = new_turn

    if is_just_tell_me:
        sub["needs_retest"] = True
        new_awaiting_da = False
        next_mode = "just_tell_me"
        next_focus = sub["id"]
    elif verdict == "wrong":
        new_awaiting_da = False
        sub["consecutive_misses"] = int(sub.get("consecutive_misses", 0)) + 1
        if misconception and str(misconception).strip():
            clean_m = str(misconception).strip()[:160]
            if clean_m not in sub["misconceptions"]:
                sub["misconceptions"] = [*sub["misconceptions"], clean_m][-6:]
            recorded_weakness = clean_m

        if turn_mode == "spaced_review" and int(sub.get("level", 0)) > 0:
            sub["level"] = max(0, int(sub["level"]) - 1)
            sub["checks_passed"] = 0
            sub["unprompted_checks"] = 0
            leveled_down = True
            next_focus = sub["id"]
            next_mode = "narrow_contradiction"
        elif int(sub["consecutive_misses"]) >= 3:
            sub["consecutive_misses"] = 0
            sub["needs_retest"] = True
            next_mode = "direct_explain_and_retest"
            next_focus = sub["id"]
        else:
            next_mode = "narrow_contradiction"
            next_focus = sub["id"]
    elif verdict == "partial":
        # Vague/partial answers never count toward mastery progression.
        if misconception and str(misconception).strip():
            clean_m = str(misconception).strip()[:160]
            if clean_m not in sub["misconceptions"]:
                sub["misconceptions"] = [*sub["misconceptions"], clean_m][-6:]
            if int(sub.get("consecutive_misses", 0)) >= 1:
                recorded_weakness = clean_m
        next_mode = "narrow_contradiction"
        next_focus = sub["id"]
    elif verdict == "correct":
        sub["consecutive_misses"] = 0
        if awaiting_devils_advocate:
            sub["edge_case_passed"] = True
            new_awaiting_da = False
        if edge_case_demonstrated:
            sub["edge_case_passed"] = True

        if sub.get("needs_retest"):
            # First correct check after an explanation or "just tell me" clears
            # retest debt only — must still demonstrate unprompted recall next.
            sub["needs_retest"] = False
            sub["checks_passed"] = int(sub.get("checks_passed", 0)) + 1
        else:
            sub["checks_passed"] = int(sub.get("checks_passed", 0)) + 1
            sub["unprompted_checks"] = int(sub.get("unprompted_checks", 0)) + 1

        lvl = int(sub.get("level", 0))
        if (
            lvl < 4
            and int(sub["checks_passed"]) >= 2
            and int(sub["unprompted_checks"]) >= 1
            and not sub.get("needs_retest")
        ):
            sub["level"] = lvl + 1
            sub["checks_passed"] = 0
            sub["unprompted_checks"] = 0
            leveled_up = True
        elif (
            lvl == 4
            and target_level >= 5
            and int(sub["checks_passed"]) >= 2
            and int(sub["unprompted_checks"]) >= 1
            and bool(sub.get("edge_case_passed"))
            and teaching_clarity
            and not sub.get("needs_retest")
        ):
            sub["level"] = 5
            sub["checks_passed"] = 0
            sub["unprompted_checks"] = 0
            leveled_up = True

        # Devil's advocate check before promoting to 5 or periodically on solid turns.
        if (
            not leveled_up
            and not new_awaiting_da
            and int(sub["level"]) >= 2
            and (
                (int(sub["level"]) == 4 and target_level >= 5 and not sub.get("edge_case_passed"))
                or (new_turn % 3 == 0)
            )
        ):
            new_awaiting_da = True
            next_mode = "devils_advocate"
            next_focus = sub["id"]

        # Check completion of active branch toward final assessment.
        branch_subs = [s for s in updated if int(s.get("branch_index", 0)) == active_branch_index] or updated
        if all(int(s.get("level", 0)) >= target_level for s in branch_subs):
            next_phase = "final_assessment"
            next_mode = "final_assessment"
            final_queue = [{"subskill_id": s["id"], "integrative": False} for s in branch_subs]
            final_queue.append({"subskill_id": None, "integrative": True})
            next_focus = branch_subs[0]["id"] if branch_subs else sub["id"]
        else:
            if int(sub.get("level", 0)) >= target_level and next_mode != "devils_advocate":
                candidate = _next_focus_subskill_id(
                    updated, active_branch_index, target_level, prefer_lowest=True
                )
                if candidate:
                    next_focus = candidate

            # Interleaved spaced review every 4 turns if another mastered subskill is stale.
            if next_mode == "normal" and new_since_review >= 4:
                stale = [
                    s
                    for s in branch_subs
                    if s["id"] != next_focus
                    and int(s.get("level", 0)) >= 2
                    and (new_turn - int(s.get("last_tested_turn", 0))) >= 3
                ]
                if stale:
                    stale.sort(key=lambda s: int(s.get("last_tested_turn", 0)))
                    new_since_review = 0
                    next_mode = "spaced_review"
                    next_focus = stale[0]["id"]

    return {
        "subskills": updated,
        "turn_count": new_turn,
        "turns_since_review": new_since_review,
        "awaiting_devils_advocate": new_awaiting_da,
        "phase": next_phase,
        "next_mode": next_mode,
        "next_focus_id": next_focus,
        "final_queue": final_queue,
        "leveled_up": leveled_up,
        "leveled_down": leveled_down,
        "recorded_weakness": recorded_weakness,
    }


def apply_final_eval(
    subskills: list[dict[str, Any]],
    final_queue: list[dict[str, Any]],
    target_level: int,
    evaluated_subskill_id: str | None,
    verdict: str,
    misconception: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str | None, str | None]:
    """Verify final cumulative assessment items; drop failed subskills back to teaching."""
    updated = copy.deepcopy(subskills)
    queue = copy.deepcopy(final_queue)
    recorded_weakness: str | None = None

    if verdict == "correct":
        if queue:
            queue.pop(0)
        if not queue:
            return updated, [], "completed", None, None
        nxt = queue[0].get("subskill_id")
        return updated, queue, "final_assessment", nxt, None

    target = next((s for s in updated if s["id"] == evaluated_subskill_id), None)
    if target is None and updated:
        target = updated[0]
    if target is not None:
        target["level"] = max(0, target_level - 1)
        target["checks_passed"] = 0
        target["unprompted_checks"] = 0
        target["consecutive_misses"] = 1
        if misconception and str(misconception).strip():
            clean_m = str(misconception).strip()[:160]
            if clean_m not in target["misconceptions"]:
                target["misconceptions"] = [*target["misconceptions"], clean_m][-6:]
            recorded_weakness = clean_m

    return updated, [], "teaching", target["id"] if target else None, recorded_weakness


async def sync_tutor_weakness_to_card(
    db: AsyncSession,
    user_id: uuid.UUID,
    card_id: str | None,
    misconception: str | None,
) -> str | None:
    """Append a confirmed tutor misconception into card.active_weaknesses without touching FSRS."""
    if not card_id or not misconception or not str(misconception).strip():
        return None
    try:
        card_uuid = uuid.UUID(str(card_id))
    except ValueError:
        return None

    row = await db.execute(
        select(Card)
        .join(Deck, Card.deck_id == Deck.id)
        .where(Card.id == card_uuid, Deck.user_id == user_id)
    )
    card = row.scalar_one_or_none()
    if card is None:
        return None

    clean = str(misconception).strip()[:160]
    existing = [str(w).strip() for w in (card.active_weaknesses or []) if str(w).strip()]
    if any(w.lower() == clean.lower() for w in existing):
        return None

    card.active_weaknesses = [*existing, clean][-8:]
    history = list(card.weakness_history or [])
    history.append(
        {
            "reviewed_at": _now_iso(),
            "source": "socratic_tutor",
            "weaknesses_identified": [clean],
            "text": clean,
            "recorded_at": _now_iso(),
        }
    )
    card.weakness_history = history[-50:]
    return clean


async def _collect_deck_subtree_cards(
    db: AsyncSession,
    user_id: uuid.UUID,
    root_deck_id: uuid.UUID,
) -> tuple[Deck, list[dict[str, Any]], dict[str, str]]:
    """Verify root_deck_id ownership and gather all cards + lessons across its subtree."""
    deck_rows = await db.execute(select(Deck).where(Deck.user_id == user_id))
    all_decks = deck_rows.scalars().all()
    by_id = {d.id: d for d in all_decks}
    root = by_id.get(root_deck_id)
    if root is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deck not found")

    children_map: dict[uuid.UUID | None, list[Deck]] = {}
    for d in all_decks:
        children_map.setdefault(d.parent_id, []).append(d)

    ordered_deck_ids: list[uuid.UUID] = []
    visited: set[uuid.UUID] = set()
    q: deque[uuid.UUID] = deque([root.id])
    while q:
        curr = q.popleft()
        if curr in visited:
            continue
        visited.add(curr)
        ordered_deck_ids.append(curr)
        kids = sorted(children_map.get(curr, []), key=lambda x: (x.position, x.name.lower()))
        for kid in kids:
            if kid.id not in visited:
                q.append(kid.id)

    card_rows = await db.execute(
        select(Card, Note, CardLesson)
        .join(Note, Card.note_id == Note.id)
        .outerjoin(CardLesson, CardLesson.card_id == Card.id)
        .where(Card.deck_id.in_(ordered_deck_ids))
    )
    deck_rank = {did: i for i, did in enumerate(ordered_deck_ids)}
    raw_items: list[tuple[tuple, dict[str, Any]]] = []
    for card, note, lesson in card_rows.all():
        fields = note.field_values or {}
        front = str(fields.get("Front") or fields.get("Text") or "")
        back = str(fields.get("Back") or "")
        title = _extract_card_title(front, 0)
        sort_key = (
            deck_rank.get(card.deck_id, 9999),
            card.position is None,
            card.position or 0,
            title.lower(),
            str(card.id),
        )
        raw_items.append(
            (
                sort_key,
                {
                    "card_id": str(card.id),
                    "deck_id": str(card.deck_id),
                    "front": front,
                    "back": back,
                    "lesson_body": lesson.body if lesson else None,
                    "key_points": list(lesson.key_points or []) if lesson else [],
                    "active_weaknesses": list(card.active_weaknesses or []),
                },
            )
        )
    raw_items.sort(key=lambda pair: pair[0])
    items = [pair[1] for pair in raw_items]
    subdeck_names = {str(d.id): d.name for d in all_decks if d.id in deck_rank}
    return root, items, subdeck_names


async def _load_card_context(
    db: AsyncSession,
    user_id: uuid.UUID,
    card_id: str | None,
) -> dict[str, Any]:
    """Fetch a single card's Front, Back, CardLesson, and active_weaknesses with ownership check."""
    if not card_id:
        return {}
    try:
        cuuid = uuid.UUID(str(card_id))
    except ValueError:
        return {}
    row = await db.execute(
        select(Card, Note, CardLesson)
        .join(Deck, Card.deck_id == Deck.id)
        .join(Note, Card.note_id == Note.id)
        .outerjoin(CardLesson, CardLesson.card_id == Card.id)
        .where(Card.id == cuuid, Deck.user_id == user_id)
    )
    found = row.first()
    if not found:
        return {}
    card, note, lesson = found
    fields = note.field_values or {}
    return {
        "card_id": str(card.id),
        "deck_id": str(card.deck_id),
        "front": str(fields.get("Front") or fields.get("Text") or ""),
        "back": str(fields.get("Back") or ""),
        "lesson_body": lesson.body if lesson else None,
        "key_points": list(lesson.key_points or []) if lesson else [],
        "active_weaknesses": list(card.active_weaknesses or []),
    }


def _format_reference_material(ctx: dict[str, Any], subskill_title: str) -> str:
    if not ctx:
        return f"Subskill focus: {subskill_title}"
    parts: list[str] = []
    if ctx.get("lesson_body"):
        parts.append(f"Pre-generated Lesson:\n{ctx['lesson_body'][:1100]}")
    if ctx.get("key_points"):
        kps = "\n".join(f"- {k}" for k in ctx["key_points"][:8])
        parts.append(f"Key Points:\n{kps}")
    if ctx.get("front"):
        parts.append(f"Problem / Prompt:\n{ctx['front'][:1500]}")
    if ctx.get("back"):
        parts.append(f"Reference Solution / Answer (DO NOT REVEAL):\n{ctx['back'][:1500]}")
    if ctx.get("active_weaknesses"):
        parts.append(f"Card Weaknesses: {'; '.join(ctx['active_weaknesses'][:6])}")
    return "\n\n".join(parts)


def _format_history(messages: list[dict[str, Any]], limit: int = 10) -> str:
    recent = messages[-limit:]
    if not recent:
        return "(none yet)"
    return "\n".join(
        f"{'Tutor' if m['role'] == 'tutor' else ('System' if m['role'] == 'system' else 'Student')}: {m['text']}"
        for m in recent
    )


def _enforce_leak_guard(back: str | None, reply: str, turn_mode: str) -> str:
    if turn_mode in {"direct_explain_and_retest", "just_tell_me"} or not back:
        return reply
    ref = back.strip()
    # Only enforce tight overlap checks on concise answers; for huge code blocks check non-trivial short phrases.
    if len(ref) <= 300 and leaks_reference_answer(ref, reply):
        return (
            "Hold on — let's isolate the reasoning first instead of jumping ahead. "
            "What specific condition or invariant must hold for your answer to work?"
        )
    return reply


def serialize_session_out(
    session: TutorSession,
    last_turn_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    subskills = [
        {
            **s,
            "level_label": LEVEL_LABELS.get(max(0, min(5, int(s.get("level", 0)))), "unaware"),
        }
        for s in (session.subskills or [])
    ]
    return {
        "id": str(session.id),
        "scope": session.scope,
        "deck_id": str(session.deck_id) if session.deck_id else None,
        "card_id": str(session.card_id) if session.card_id else None,
        "topic": session.topic,
        "target_level": session.target_level,
        "phase": session.phase,
        "difficulty_bias": session.difficulty_bias,
        "branches": list(session.branches or []),
        "active_branch_index": session.active_branch_index,
        "subskills": subskills,
        "current_subskill_id": session.current_subskill_id,
        "awaiting_devils_advocate": bool(session.awaiting_devils_advocate),
        "messages": list(session.messages or []),
        "skill_map_ascii": render_skill_map(
            session.topic,
            list(session.branches or []),
            session.active_branch_index,
            subskills,
            session.current_subskill_id,
            session.target_level,
        ),
        "overall_progress_pct": compute_progress_pct(subskills),
        "branch_progress_pct": compute_progress_pct(subskills, session.active_branch_index),
        "subskill_count": len(subskills),
        "turn_count": session.turn_count,
        "model_used": session.model_used,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "last_turn_meta": last_turn_meta,
    }


def serialize_session_summary(session: TutorSession) -> dict[str, Any]:
    subskills = list(session.subskills or [])
    return {
        "id": str(session.id),
        "scope": session.scope,
        "deck_id": str(session.deck_id) if session.deck_id else None,
        "card_id": str(session.card_id) if session.card_id else None,
        "topic": session.topic,
        "target_level": session.target_level,
        "phase": session.phase,
        "active_branch_index": session.active_branch_index,
        "overall_progress_pct": compute_progress_pct(subskills),
        "branch_progress_pct": compute_progress_pct(subskills, session.active_branch_index),
        "subskill_count": len(subskills),
        "turn_count": session.turn_count,
        "model_used": session.model_used,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def _require_llm_consent(user: User) -> None:
    if not user.llm_grading_consent:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="LLM consent required — enable it in Settings to run the Socratic Tutor.",
        )


async def _generate_diagnostic_question(
    svc: GradingService,
    model: str | None,
    topic: str,
    subskill_title: str,
    difficulty: str,
    ref_material: str,
    back: str | None,
) -> str:
    prompt = TUTOR_DIAGNOSTIC_QUESTION_PROMPT.format(
        topic=topic,
        subskill_title=subskill_title,
        difficulty=difficulty,
        reference_material=ref_material,
    )
    raw = await svc._generate(prompt, model=model, allow_smaller_model=False, num_predict=450)
    data = parse_json(raw)
    question = str(data.get("question") or "").strip()
    if not question:
        raise GradingUnavailable("tutor returned empty diagnostic question")
    return _enforce_leak_guard(back, question, "diagnostic")


async def _generate_teaching_turn(
    svc: GradingService,
    model: str | None,
    *,
    topic: str,
    subskill: dict[str, Any],
    target_level: int,
    difficulty_bias: int,
    turn_mode: str,
    ref_material: str,
    history: str,
    student_message: str,
    user_code: str | None,
    back: str | None,
) -> dict[str, Any]:
    code_section = f"\nStudent's code:\n```\n{user_code.strip()[:4000]}\n```" if user_code and user_code.strip() else ""
    misconceptions = "; ".join(subskill.get("misconceptions") or []) or "(none recorded)"
    prompt = TUTOR_TEACHING_TURN_PROMPT.format(
        topic=topic,
        subskill_title=subskill["title"],
        subskill_level=int(subskill.get("level", 0)),
        target_level=target_level,
        turn_mode=turn_mode,
        difficulty_bias=difficulty_bias,
        misconceptions=misconceptions,
        reference_material=ref_material,
        history=history,
        student_message=student_message or "(opening turn — pose the first question)",
        code_section=code_section,
    )
    raw = await svc._generate(prompt, model=model, allow_smaller_model=False, num_predict=450)
    data = parse_json(raw)
    reply = str(data.get("reply") or "").strip()
    if not reply:
        raise GradingUnavailable("tutor returned empty reply")
    verdict = str(data.get("verdict") or "none").lower().strip()
    if verdict not in {"correct", "partial", "wrong", "none"}:
        verdict = "partial"
    reply = _enforce_leak_guard(back, reply, turn_mode)
    return {
        "verdict": verdict,
        "misconception": (str(data.get("misconception")).strip()[:160] if data.get("misconception") else None),
        "edge_case_demonstrated": bool(data.get("edge_case_demonstrated")),
        "teaching_clarity": bool(data.get("teaching_clarity")),
        "question_style": str(data.get("question_style") or "explain_why"),
        "reply": reply,
    }


async def create_or_resume_session(
    db: AsyncSession,
    user: User,
    *,
    deck_id: str | None = None,
    card_id: str | None = None,
    target_level: int = 4,
    branch_index: int = 0,
    model: str | None = None,
    resume_state: str | None = None,
    skip_diagnostic: bool = False,
    reuse_active: bool = True,
) -> TutorSession:
    if not deck_id and not card_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide deck_id or card_id")
    if deck_id and card_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide either deck_id or card_id, not both")

    _require_llm_consent(user)
    effective_model = model or user.grading_model

    scope: str
    resolved_deck_id: uuid.UUID | None = None
    resolved_card_id: uuid.UUID | None = None
    topic: str
    branches: list[dict[str, Any]]
    subskills: list[dict[str, Any]]

    if reuse_active and not resume_state:
        existing_stmt = select(TutorSession).where(
            TutorSession.user_id == user.id,
            TutorSession.scope == ("card" if card_id else "deck"),
            TutorSession.phase != "completed",
        )
        if card_id:
            try:
                existing_cuuid = uuid.UUID(card_id)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found") from exc
            existing_stmt = existing_stmt.where(TutorSession.card_id == existing_cuuid)
        else:
            try:
                existing_duuid = uuid.UUID(str(deck_id))
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deck not found") from exc
            existing_stmt = existing_stmt.where(TutorSession.deck_id == existing_duuid)
        existing_stmt = existing_stmt.order_by(TutorSession.updated_at.desc()).limit(1)
        existing = (await db.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None:
            return existing

    if card_id:
        scope = "card"
        try:
            cuuid = uuid.UUID(card_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found") from exc
        ctx = await _load_card_context(db, user.id, str(cuuid))
        if not ctx:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
        resolved_card_id = cuuid
        resolved_deck_id = uuid.UUID(ctx["deck_id"])
        branches, subskills, topic = build_card_curriculum(
            str(cuuid), ctx["front"], ctx["back"], ctx.get("lesson_body"), ctx.get("key_points")
        )
    else:
        scope = "deck"
        try:
            duuid = uuid.UUID(str(deck_id))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deck not found") from exc
        deck, items, subdeck_names = await _collect_deck_subtree_cards(db, user.id, duuid)
        if not items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This deck has no cards yet.",
            )
        resolved_deck_id = deck.id
        topic = deck.name
        branches, subskills = build_deck_curriculum(deck.name, items, subdeck_names)

    safe_branch = max(0, min(branch_index, max(0, len(branches) - 1)))
    difficulty_bias = 0
    phase = "teaching" if (skip_diagnostic or bool(resume_state)) else "diagnostic"
    diag_queue: list[dict[str, Any]] = []
    focus_id: str | None = None

    if resume_state:
        subskills, meta = parse_resume_state(resume_state, subskills)
        target_level = meta.get("target_level", target_level)
        safe_branch = max(0, min(meta.get("active_branch_index", safe_branch), max(0, len(branches) - 1)))
        difficulty_bias = meta.get("difficulty_bias", 0)
        focus_id = meta.get("current_subskill_id") or _next_focus_subskill_id(
            subskills, safe_branch, target_level, prefer_lowest=True
        )
    elif skip_diagnostic:
        focus_id = _next_focus_subskill_id(subskills, safe_branch, target_level, prefer_lowest=True)
    else:
        diag_queue = build_diagnostic_queue(subskills, safe_branch)
        focus_id = diag_queue[0]["subskill_id"] if diag_queue else None

    if focus_id is None and subskills:
        branch_subs = [s for s in subskills if int(s.get("branch_index", 0)) == safe_branch] or subskills
        focus_id = branch_subs[0]["id"]

    focus_sub = next((s for s in subskills if s["id"] == focus_id), subskills[0])
    ctx = await _load_card_context(db, user.id, focus_sub.get("card_id"))
    ref_material = _format_reference_material(ctx, focus_sub["title"])
    svc = GradingService.for_user(user, requested_model=effective_model)
    svc.default_feature = "socratic_tutor"

    if phase == "diagnostic" and diag_queue:
        diff = diag_queue[0]["difficulty"]
        first_q = await _generate_diagnostic_question(
            svc, effective_model, topic, focus_sub["title"], diff, ref_material, ctx.get("back")
        )
        intro = (
            f"Starting diagnostic for **{topic}** ({len(diag_queue)} quick calibration checks, no hints yet).\n\n"
            f"**[{focus_sub['title']}]**\n{first_q}"
        )
        messages = [
            {
                "role": "tutor",
                "text": intro,
                "phase": "diagnostic",
                "subskill_id": focus_sub["id"],
                "turn_mode": "diagnostic",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        ]
    else:
        phase = "teaching"
        opening = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=topic,
            subskill=focus_sub,
            target_level=target_level,
            difficulty_bias=difficulty_bias,
            turn_mode="opening",
            ref_material=ref_material,
            history="(resumed or direct teaching start)",
            student_message="",
            user_code=None,
            back=ctx.get("back"),
        )
        skill_map = render_skill_map(topic, branches, safe_branch, subskills, focus_sub["id"], target_level)
        messages = [
            {
                "role": "tutor",
                "text": f"```\n{skill_map}\n```\n\n{opening['reply']}",
                "phase": "teaching",
                "subskill_id": focus_sub["id"],
                "turn_mode": "opening",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        ]

    session = TutorSession(
        user_id=user.id,
        deck_id=resolved_deck_id,
        card_id=resolved_card_id,
        scope=scope,
        topic=topic,
        target_level=target_level,
        phase=phase,
        difficulty_bias=difficulty_bias,
        branches=branches,
        active_branch_index=safe_branch,
        subskills=subskills,
        current_subskill_id=focus_id,
        diagnostic_queue=diag_queue,
        final_queue=[],
        turn_count=0,
        turns_since_review=0,
        awaiting_devils_advocate=False,
        messages=messages,
        model_used=svc.last_used_model or effective_model,
    )
    db.add(session)
    await db.flush()
    return session


async def process_tutor_turn(
    db: AsyncSession,
    user: User,
    session: TutorSession,
    *,
    message: str,
    user_code: str | None = None,
    model: str | None = None,
) -> tuple[TutorSession, dict[str, Any]]:
    cmd, payload = detect_command(message)
    now = _now_iso()
    messages = list(session.messages or [])
    messages.append(
        {
            "role": "student",
            "text": message.strip(),
            "phase": session.phase,
            "subskill_id": session.current_subskill_id,
            "turn_mode": None,
            "verdict": None,
            "misconception": None,
            "created_at": now,
        }
    )

    if cmd == "show_progress":
        skill_map = render_skill_map(
            session.topic,
            list(session.branches or []),
            session.active_branch_index,
            list(session.subskills or []),
            session.current_subskill_id,
            session.target_level,
        )
        messages.append(
            {
                "role": "tutor",
                "text": f"```\n{skill_map}\n```",
                "phase": session.phase,
                "subskill_id": session.current_subskill_id,
                "turn_mode": "show_progress",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.updated_at = utcnow()
        await db.flush()
        return session, {"command": "show_progress"}

    if cmd == "save_state":
        saved = serialize_save_state(
            topic=session.topic,
            scope=session.scope,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            branches=list(session.branches or []),
            active_branch_index=session.active_branch_index,
            subskills=list(session.subskills or []),
            current_subskill_id=session.current_subskill_id,
        )
        messages.append(
            {
                "role": "tutor",
                "text": f"```\n{saved}\n```",
                "phase": session.phase,
                "subskill_id": session.current_subskill_id,
                "turn_mode": "save_state",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.updated_at = utcnow()
        await db.flush()
        return session, {"command": "save_state"}

    _require_llm_consent(user)
    effective_model = model or session.model_used or user.grading_model
    svc = GradingService.for_user(user, requested_model=effective_model)
    svc.default_feature = "socratic_tutor"
    subskills = list(session.subskills or [])
    branches = list(session.branches or [])

    if cmd in {"harder", "easier"}:
        delta = 1 if cmd == "harder" else -1
        session.difficulty_bias = max(-2, min(2, int(session.difficulty_bias) + delta))
        session.phase = "teaching" if session.phase == "completed" else session.phase
        focus = next((s for s in subskills if s["id"] == session.current_subskill_id), subskills[0])
        ctx = await _load_card_context(db, user.id, focus.get("card_id"))
        turn = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=session.topic,
            subskill=focus,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            turn_mode="opening",
            ref_material=_format_reference_material(ctx, focus["title"]),
            history=_format_history(messages),
            student_message=f"Adjust difficulty ({cmd}) and pose one question on {focus['title']}.",
            user_code=user_code,
            back=ctx.get("back"),
        )
        messages.append(
            {
                "role": "tutor",
                "text": f"[Difficulty set to {session.difficulty_bias:+d}] {turn['reply']}",
                "phase": session.phase,
                "subskill_id": focus["id"],
                "turn_mode": cmd,
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.model_used = svc.last_used_model or effective_model
        session.updated_at = utcnow()
        await db.flush()
        return session, {"command": cmd}

    if cmd == "resume_from":
        updated_subs, meta = parse_resume_state(payload, subskills)
        session.subskills = updated_subs
        if "target_level" in meta:
            session.target_level = meta["target_level"]
        if "active_branch_index" in meta:
            session.active_branch_index = max(0, min(meta["active_branch_index"], max(0, len(branches) - 1)))
        if "difficulty_bias" in meta:
            session.difficulty_bias = meta["difficulty_bias"]
        session.phase = "teaching"
        session.diagnostic_queue = []
        session.final_queue = []
        next_focus = meta.get("current_subskill_id") or _next_focus_subskill_id(
            updated_subs, session.active_branch_index, session.target_level, prefer_lowest=True
        )
        if not next_focus and updated_subs:
            next_focus = updated_subs[0]["id"]
        session.current_subskill_id = next_focus
        focus = next((s for s in updated_subs if s["id"] == next_focus), updated_subs[0])
        ctx = await _load_card_context(db, user.id, focus.get("card_id"))
        opening = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=session.topic,
            subskill=focus,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            turn_mode="opening",
            ref_material=_format_reference_material(ctx, focus["title"]),
            history="(resumed state)",
            student_message="",
            user_code=user_code,
            back=ctx.get("back"),
        )
        skill_map = render_skill_map(
            session.topic, branches, session.active_branch_index, updated_subs, focus["id"], session.target_level
        )
        messages.append(
            {
                "role": "tutor",
                "text": f"State restored.\n\n```\n{skill_map}\n```\n\n{opening['reply']}",
                "phase": "teaching",
                "subskill_id": focus["id"],
                "turn_mode": "resume_from",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.model_used = svc.last_used_model or effective_model
        session.updated_at = utcnow()
        await db.flush()
        return session, {"command": "resume_from"}

    # Active phase evaluation + next prompt
    weakness_recorded: str | None = None
    weakness_card_id: str | None = None

    if session.phase == "diagnostic" and session.diagnostic_queue:
        diag_queue = list(session.diagnostic_queue or [])
        curr_item = diag_queue[0]
        curr_sub = next((s for s in subskills if s["id"] == curr_item["subskill_id"]), subskills[0])
        ctx = await _load_card_context(db, user.id, curr_sub.get("card_id"))
        ref_material = _format_reference_material(ctx, curr_sub["title"])
        last_q = next((m["text"] for m in reversed(messages[:-1]) if m["role"] == "tutor"), "")
        code_sec = f"\nStudent's code:\n```\n{user_code.strip()[:4000]}\n```" if user_code and user_code.strip() else ""
        eval_raw = await svc._generate(
            TUTOR_DIAGNOSTIC_EVAL_PROMPT.format(
                topic=session.topic,
                subskill_title=curr_sub["title"],
                question=last_q,
                reference_material=ref_material,
                student_message=message.strip(),
                code_section=code_sec,
            ),
            model=effective_model,
            allow_smaller_model=False,
        )
        eval_data = parse_json(eval_raw)
        verdict = str(eval_data.get("verdict") or "partial").lower().strip()
        if verdict not in {"correct", "partial", "wrong"}:
            verdict = "partial"
        try:
            est = round(float(eval_data.get("estimated_level") or 0))
        except (TypeError, ValueError):
            est = 0
        misc = str(eval_data.get("misconception")).strip()[:160] if eval_data.get("misconception") else None

        if verdict == "wrong" and misc:
            weakness_recorded = await sync_tutor_weakness_to_card(db, user.id, curr_sub.get("card_id"), misc)
            if weakness_recorded:
                weakness_card_id = curr_sub.get("card_id")

        new_subs, new_q, next_phase, next_focus_id, final_q = apply_diagnostic_eval(
            subskills,
            diag_queue,
            session.active_branch_index,
            session.target_level,
            curr_sub["id"],
            verdict,
            est,
            misc,
        )
        session.subskills = new_subs
        session.diagnostic_queue = new_q
        session.phase = next_phase
        session.current_subskill_id = next_focus_id
        session.final_queue = final_q
        session.turn_count = int(session.turn_count) + 1

        next_sub = next((s for s in new_subs if s["id"] == next_focus_id), new_subs[0])
        nxt_ctx = await _load_card_context(db, user.id, next_sub.get("card_id"))
        nxt_ref = _format_reference_material(nxt_ctx, next_sub["title"])

        if next_phase == "diagnostic" and new_q:
            q_text = await _generate_diagnostic_question(
                svc,
                effective_model,
                session.topic,
                next_sub["title"],
                new_q[0]["difficulty"],
                nxt_ref,
                nxt_ctx.get("back"),
            )
            reply_text = f"**[{next_sub['title']}]**\n{q_text}"
            turn_mode_out = "diagnostic"
        else:
            opening = await _generate_teaching_turn(
                svc,
                effective_model,
                topic=session.topic,
                subskill=next_sub,
                target_level=session.target_level,
                difficulty_bias=session.difficulty_bias,
                turn_mode="opening" if next_phase == "teaching" else "final_assessment",
                ref_material=nxt_ref,
                history=_format_history(messages),
                student_message="",
                user_code=None,
                back=nxt_ctx.get("back"),
            )
            skill_map = render_skill_map(
                session.topic,
                branches,
                session.active_branch_index,
                new_subs,
                next_sub["id"],
                session.target_level,
            )
            reply_text = (
                f"Diagnostic complete. Starting on **{next_sub['title']}**.\n\n"
                f"```\n{skill_map}\n```\n\n{opening['reply']}"
            )
            turn_mode_out = "diagnostic_complete"

        messages.append(
            {
                "role": "tutor",
                "text": reply_text,
                "phase": next_phase,
                "subskill_id": next_sub["id"],
                "turn_mode": turn_mode_out,
                "verdict": verdict,
                "misconception": misc,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.model_used = svc.last_used_model or effective_model
        session.updated_at = utcnow()
        await db.flush()
        return session, {
            "verdict": verdict,
            "weakness_recorded": weakness_recorded,
            "weakness_card_id": weakness_card_id,
            "turn_mode": turn_mode_out,
        }

    # Teaching / Final Assessment / Completed restart
    if session.phase == "completed":
        session.phase = "teaching"

    last_tutor = next((m for m in reversed(messages[:-1]) if m["role"] == "tutor"), None)
    prior_mode = (last_tutor or {}).get("turn_mode") or "normal"
    eval_sub_id = (last_tutor or {}).get("subskill_id") or session.current_subskill_id or subskills[0]["id"]
    eval_sub = next((s for s in subskills if s["id"] == eval_sub_id), subskills[0])
    eval_ctx = await _load_card_context(db, user.id, eval_sub.get("card_id"))
    eval_ref = _format_reference_material(eval_ctx, eval_sub["title"])

    if cmd == "just_tell_me":
        llm_turn = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=session.topic,
            subskill=eval_sub,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            turn_mode="just_tell_me",
            ref_material=eval_ref,
            history=_format_history(messages),
            student_message=message.strip(),
            user_code=user_code,
            back=eval_ctx.get("back"),
        )
        transition = apply_teaching_eval(
            subskills,
            session.current_subskill_id,
            session.active_branch_index,
            session.target_level,
            session.turn_count,
            session.turns_since_review,
            bool(session.awaiting_devils_advocate),
            prior_mode,
            eval_sub["id"],
            "none",
            is_just_tell_me=True,
        )
        session.subskills = transition["subskills"]
        session.turn_count = transition["turn_count"]
        session.turns_since_review = transition["turns_since_review"]
        session.awaiting_devils_advocate = transition["awaiting_devils_advocate"]
        messages.append(
            {
                "role": "tutor",
                "text": llm_turn["reply"],
                "phase": session.phase,
                "subskill_id": eval_sub["id"],
                "turn_mode": "just_tell_me",
                "verdict": None,
                "misconception": None,
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.model_used = svc.last_used_model or effective_model
        session.updated_at = utcnow()
        await db.flush()
        return session, {"command": "just_tell_me", "turn_mode": "just_tell_me"}

    if session.phase == "final_assessment":
        fq = list(session.final_queue or [])
        curr_fq = fq[0] if fq else {"subskill_id": eval_sub["id"], "integrative": False}
        active_mode = "integrative_final" if curr_fq.get("integrative") else "final_assessment"
        llm_turn = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=session.topic,
            subskill=eval_sub,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            turn_mode=active_mode,
            ref_material=eval_ref,
            history=_format_history(messages),
            student_message=message.strip(),
            user_code=user_code,
            back=eval_ctx.get("back"),
        )
        new_subs, new_fq, next_phase, next_focus_id, rec_w = apply_final_eval(
            subskills,
            fq,
            session.target_level,
            curr_fq.get("subskill_id") or eval_sub["id"],
            llm_turn["verdict"],
            llm_turn["misconception"],
        )
        session.subskills = new_subs
        session.final_queue = new_fq
        session.phase = next_phase
        session.current_subskill_id = next_focus_id
        session.turn_count = int(session.turn_count) + 1

        if rec_w:
            weakness_recorded = await sync_tutor_weakness_to_card(
                db, user.id, eval_sub.get("card_id"), rec_w
            )
            if weakness_recorded:
                weakness_card_id = eval_sub.get("card_id")

        if next_phase == "completed":
            skill_map = render_skill_map(
                session.topic, branches, session.active_branch_index, new_subs, None, session.target_level
            )
            reply_text = (
                f"Final assessment passed. Mastery reached ({session.target_level}/5 target).\n\n"
                f"```\n{skill_map}\n```"
            )
            turn_mode_out = "completed"
        elif next_phase == "teaching":
            failed_sub = next((s for s in new_subs if s["id"] == next_focus_id), new_subs[0])
            reply_text = (
                f"Final check exposed a gap in **{failed_sub['title']}** — dropping back to strengthen it.\n\n"
                f"{llm_turn['reply']}"
            )
            turn_mode_out = "narrow_contradiction"
        else:
            nxt_sub = next((s for s in new_subs if s["id"] == next_focus_id), new_subs[0])
            nxt_mode = "integrative_final" if (new_fq and new_fq[0].get("integrative")) else "final_assessment"
            nxt_ctx = await _load_card_context(db, user.id, nxt_sub.get("card_id"))
            nxt_prompt = await _generate_teaching_turn(
                svc,
                effective_model,
                topic=session.topic,
                subskill=nxt_sub,
                target_level=session.target_level,
                difficulty_bias=session.difficulty_bias,
                turn_mode=nxt_mode,
                ref_material=_format_reference_material(nxt_ctx, nxt_sub["title"]),
                history=_format_history(messages),
                student_message="",
                user_code=None,
                back=nxt_ctx.get("back"),
            )
            label = "Integrative Final Problem" if nxt_mode == "integrative_final" else f"Final Check · {nxt_sub['title']}"
            reply_text = f"**[{label}]**\n{nxt_prompt['reply']}"
            turn_mode_out = nxt_mode

        messages.append(
            {
                "role": "tutor",
                "text": reply_text,
                "phase": next_phase,
                "subskill_id": next_focus_id,
                "turn_mode": turn_mode_out,
                "verdict": llm_turn["verdict"],
                "misconception": llm_turn["misconception"],
                "created_at": _now_iso(),
            }
        )
        session.messages = messages
        session.model_used = svc.last_used_model or effective_model
        session.updated_at = utcnow()
        await db.flush()
        return session, {
            "verdict": llm_turn["verdict"],
            "weakness_recorded": weakness_recorded,
            "weakness_card_id": weakness_card_id,
            "turn_mode": turn_mode_out,
        }

    # Standard teaching turn: 1) evaluate student's latest answer on eval_sub
    eval_turn = await _generate_teaching_turn(
        svc,
        effective_model,
        topic=session.topic,
        subskill=eval_sub,
        target_level=session.target_level,
        difficulty_bias=session.difficulty_bias,
        turn_mode=prior_mode if prior_mode in {"normal", "devils_advocate", "spaced_review"} else "normal",
        ref_material=eval_ref,
        history=_format_history(messages),
        student_message=message.strip(),
        user_code=user_code,
        back=eval_ctx.get("back"),
    )
    transition = apply_teaching_eval(
        subskills,
        session.current_subskill_id,
        session.active_branch_index,
        session.target_level,
        session.turn_count,
        session.turns_since_review,
        bool(session.awaiting_devils_advocate),
        prior_mode,
        eval_sub["id"],
        eval_turn["verdict"],
        eval_turn["misconception"],
        eval_turn["edge_case_demonstrated"],
        eval_turn["teaching_clarity"],
    )

    session.subskills = transition["subskills"]
    session.turn_count = transition["turn_count"]
    session.turns_since_review = transition["turns_since_review"]
    session.awaiting_devils_advocate = transition["awaiting_devils_advocate"]
    session.phase = transition["phase"]
    session.current_subskill_id = transition["next_focus_id"]
    session.final_queue = transition["final_queue"]

    if transition["recorded_weakness"]:
        weakness_recorded = await sync_tutor_weakness_to_card(
            db, user.id, eval_sub.get("card_id"), transition["recorded_weakness"]
        )
        if weakness_recorded:
            weakness_card_id = eval_sub.get("card_id")

    next_mode = transition["next_mode"]
    next_focus_id = transition["next_focus_id"] or eval_sub["id"]
    next_sub = next((s for s in session.subskills if s["id"] == next_focus_id), session.subskills[0])

    # Generate next reply tuned specifically if mode escalated or focus switched
    if next_mode in {"direct_explain_and_retest", "devils_advocate", "spaced_review", "final_assessment"} or next_sub["id"] != eval_sub["id"]:
        nxt_ctx = await _load_card_context(db, user.id, next_sub.get("card_id"))
        nxt_turn = await _generate_teaching_turn(
            svc,
            effective_model,
            topic=session.topic,
            subskill=next_sub,
            target_level=session.target_level,
            difficulty_bias=session.difficulty_bias,
            turn_mode=next_mode,
            ref_material=_format_reference_material(nxt_ctx, next_sub["title"]),
            history=_format_history(messages),
            student_message=message.strip() if next_sub["id"] == eval_sub["id"] else "",
            user_code=user_code if next_sub["id"] == eval_sub["id"] else None,
            back=nxt_ctx.get("back"),
        )
        reply_body = nxt_turn["reply"]
    else:
        reply_body = eval_turn["reply"]

    prefix_notes: list[str] = []
    if transition["leveled_up"]:
        new_lvl = int(eval_sub.get("level", 0)) + 1
        prefix_notes.append(f"**[{eval_sub['title']} -> {new_lvl}/5 ({LEVEL_LABELS.get(new_lvl, '')})]**")
    elif transition["leveled_down"]:
        prefix_notes.append(f"**[Spaced Review Miss: {eval_sub['title']} dropped to {next_sub['level']}/5]**")
    elif next_mode == "spaced_review":
        prefix_notes.append(f"**[Interleaved Spaced Review: {next_sub['title']}]**")
    elif transition["phase"] == "final_assessment":
        prefix_notes.append(f"**[All subskills reached target! Entering Final Assessment — {next_sub['title']}]**")
    elif next_sub["id"] != eval_sub["id"]:
        prefix_notes.append(f"**[Focus -> {next_sub['title']}]**")

    full_reply = ("\n".join(prefix_notes) + "\n\n" + reply_body) if prefix_notes else reply_body
    messages.append(
        {
            "role": "tutor",
            "text": full_reply,
            "phase": session.phase,
            "subskill_id": next_sub["id"],
            "turn_mode": next_mode,
            "verdict": eval_turn["verdict"],
            "misconception": eval_turn["misconception"],
            "created_at": _now_iso(),
        }
    )
    session.messages = messages
    session.model_used = svc.last_used_model or effective_model
    session.updated_at = utcnow()
    await db.flush()

    return session, {
        "verdict": eval_turn["verdict"],
        "leveled_up": transition["leveled_up"],
        "leveled_down": transition["leveled_down"],
        "weakness_recorded": weakness_recorded,
        "weakness_card_id": weakness_card_id,
        "turn_mode": next_mode,
    }


async def patch_session(
    db: AsyncSession,
    session: TutorSession,
    *,
    current_subskill_id: str | None = None,
    active_branch_index: int | None = None,
    target_level: int | None = None,
    difficulty_bias: int | None = None,
) -> TutorSession:
    subskills = list(session.subskills or [])
    branches = list(session.branches or [])

    if target_level is not None:
        session.target_level = target_level
    if difficulty_bias is not None:
        session.difficulty_bias = difficulty_bias

    if active_branch_index is not None:
        safe_b = max(0, min(active_branch_index, max(0, len(branches) - 1)))
        session.active_branch_index = safe_b
        if current_subskill_id is None:
            session.current_subskill_id = _next_focus_subskill_id(
                subskills, safe_b, session.target_level, prefer_lowest=True
            ) or (next((s["id"] for s in subskills if int(s.get("branch_index", 0)) == safe_b), session.current_subskill_id))

    if current_subskill_id is not None:
        match = next((s for s in subskills if s["id"] == current_subskill_id), None)
        if match is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subskill not found")
        session.current_subskill_id = match["id"]
        session.active_branch_index = int(match.get("branch_index", 0))
        if session.phase == "completed":
            session.phase = "teaching"

    session.updated_at = utcnow()
    await db.flush()
    return session
