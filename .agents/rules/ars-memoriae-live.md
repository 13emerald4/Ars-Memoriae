---
trigger: always_on
description: Automatically read the live Ars Memoriae browser review snapshot when the user asks about the current card, highlighted text, typed answer/code, or grading.
---

## Ars Memoriae Live Card & Highlight Bridge

When the user asks a question about **"this card"**, **"current card"**, **"what I'm looking at"**, **"highlighted text/code"**, **"my answer/code"**, **"grade this"**, or **"record Again/Hard/Good/Easy"**:
1. Immediately read `backend/.ide_live_context.json` (or run `python scripts/ide_bridge.py status`) to get the live browser state (`front`, `back`, `revealed`, `highlighted_text`, `typed_answer`, `test_code`, `code_run_result`, `grading_result`, `guide_history`, `discuss_history`, `qa_history`, `lesson_summary`, `pending_request`).
2. Follow `.agents/skills/ars-memoriae-live/SKILL.md`: respect `revealed: false` (do not spoil `back` unless asked to grade/reveal), answer right here in Antigravity IDE chat, and when asked to grade, send an explanation/hint, or record a rating, push it back to the browser via `python scripts/ide_bridge.py`.
3. Use the user's shorthand for the live review UI: **`p1`** (Panel 1, left panel: code editor/tests), **`p2`** (Panel 2, right panel: card prompt/solution/lesson), **`l<n>`** (e.g. `l1`, `l12`) for line numbers, and **`H`** for highlighted code/text (`highlighted_text`).
