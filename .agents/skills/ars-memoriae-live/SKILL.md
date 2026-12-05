---
name: ars-memoriae-live
description: >-
  Read the user's live Ars Memoriae browser card, highlighted text, typed code/answer,
  grading feedback, and lesson context in real time, and optionally push grades,
  explanations, Socratic hints, or FSRS confirmations back to the browser.
---

# Ars Memoriae Live IDE Bridge

Use this workflow whenever the user is reviewing in the browser and asks a question about:
- the current card or reading extract on screen,
- highlighted text or code (`highlighted_text`),
- their typed answer or code editor draft (`typed_answer`, `test_code`, `code_run_result`),
- grading their current answer, explaining a highlight, giving a Socratic hint, or recording an FSRS grade (`again` / `hard` / `good` / `easy`).

## 1. Read the Live Browser Snapshot First

Run:
```bash
python scripts/ide_bridge.py status
```
(Or read `backend/.ide_live_context.json` directly via `read_file`.)

- **Spoiler rule:** If `revealed` is `false`, do **not** reveal `back` or `reference_tests` unless the user explicitly asks to see the solution or asks you to grade/reveal their answer. When running `status` without `--show-back`, `back` is masked automatically unless `revealed` is `true`; pass `--show-back` only when grading or when the user asks for the answer.
- Pay attention to `highlighted_text`, `highlight_context`, `highlight_source`, `pending_request`, `typed_answer`, `test_code`, `code_run_result`, `grading_result`, `guide_history`, `discuss_history`, `qa_history`, and `lesson_summary`.

## 2. Answer Directly in Antigravity IDE Chat

- Always output the complete answer, explanation, or grade analysis right here in the Antigravity IDE chat response (respecting the Spartan style in `CLAUDE.md` when appropriate).
- If `highlighted_text` is populated and the user asks *"explain this"* / *"what does this mean"* / *"why"*, anchor your answer directly to `highlighted_text` and its surrounding `highlight_context` + card `front`.

## 3. Push Grades, Replies, or FSRS Confirmations Back to the Browser (When Requested)

Only push back to the browser when the user asks you to grade their answer, send an explanation/hint to the card, or record a rating (`again`/`hard`/`good`/`easy`):

- **Push a grade to the browser UI** (populates the grading card & reveals the answer without recording to FSRS yet):
  ```bash
  python scripts/ide_bridge.py grade --score 85 --grade good --reasoning "..." --matched "..." --missed "..."
  ```
- **Push a discussion reply, highlight explanation, or Socratic hint to the browser UI**:
  ```bash
  python scripts/ide_bridge.py reply --kind discuss --question "..." --reply "..."
  # or --kind socratic_hint / --kind explanation
  ```
- **Record an FSRS grade directly** (schedules the card via `review_service.record_review()` and updates the browser tab):
  ```bash
  python scripts/ide_bridge.py confirm --grade good
  ```
