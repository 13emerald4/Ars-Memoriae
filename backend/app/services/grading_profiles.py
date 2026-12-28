"""Per-card-type grading rubric profiles (§4.5).

Each profile is a prompt template — not a separate model or pipeline — merged
into the base rubric from §4.4, so adding a profile stays cheap. Selection is
routed through the strategy registry (§12) so this is one of the seams a
plugin can later override.
"""

from __future__ import annotations

import hashlib
from typing import Any

BASE_PROMPT = """You are grading a spaced-repetition flashcard answer. Compare the
user's answer to the reference answer. Judge semantic correctness, not
exact wording. Output must match the provided JSON schema.

Card front: {front}
Reference answer: {back}
User's answer: {user_answer}
Card type: {card_type}

Score the answer's correctness from 0 to 100, based ONLY on whether the key
concepts it depends on are present and whether its keywords (or clear
synonyms/paraphrases of them) are matched. You are not given how long the
user took to respond, and must not guess at or factor in response speed,
confidence of phrasing, or hedging language — score the substance only.

Use this scale as a guide:
- 0-39: wrong, or missing the key concept entirely
- 40-69: the key concept is present but with a notable error or omission
- 70-89: correct with at most a minor omission
- 90-100: correct and complete

{rubric}
{custom_rubric_section}{previous_weaknesses_section}
Respond with ONLY a JSON object of this shape, no prose and no code fences:
{{"score": 100, "confidence": 1.0,
  "matched_points": ["..."], "missed_points": ["..."], "overlooked_phrases": ["exact phrases from reference answer omitted"],
  "weaknesses": ["specific conceptual, syntactic, or algorithmic flaws in this answer"],
  "improvements": ["weaknesses from previous attempts that the user successfully resolved in this answer"],
  "persistent_weaknesses": ["weaknesses from previous attempts that the user still struggled with or omitted in this answer"],
  "reasoning": "one or two sentences"}}
"""

SHORT_ANSWER_RUBRIC = """Rubric (short answer / vocabulary):
- Reward an exact match or a close paraphrase of the key term equally — both
  score the same.
- Accept synonyms and alternate spellings; do not penalize case or punctuation.
- Score by keyword/concept coverage: the key term (or an unambiguous synonym
  of it) being present is what makes an answer score well, regardless of how
  it is phrased around that term.
- Missing the key term itself scores below 40 even if surrounding detail is right.
"""

CONCEPTUAL_RUBRIC = """Rubric (conceptual / long-form):
- Score the content, NOT the prose quality, grammar, or structure.
- Reward correct reasoning and coverage of the key points even when the
  phrasing and ordering differ completely from the reference answer.
- Partial credit is expected: list every idea the user got right in
  matched_points and every one they omitted in missed_points, since the user
  sees those lists and they carry more weight than the score for this profile.
  Let the score track the fraction of key points actually covered.
- 70-89 = the substantive points are present; 40-69 = the core idea is there
  but a material part is missing or muddled.
"""

MATH_CODE_RUBRIC = """Rubric (math / code / TDD):
- Treat the reference answer as ONE worked solution or algorithmic implementation, not a strict string match.
- Check two things separately: (a) is the logic/code correct, (b) is the method and complexity optimal. A correct brute-force solution where an optimal algorithm exists scores 50-70.
- Accept different-but-equivalent variable names, helper data structures, language idioms, and alternative algorithms with comparable or better asymptotic complexity.
- Syntax & Exact Logic Rule: Check exact syntax (braces `{{ }}`, parentheses, return statements, types), parameter usage, operators, and arithmetic order (including IEEE 754 floating-point order sensitivity when specified).
- Strict Evidence Rule: ONLY list expressions, lines, or behaviors in matched_points that LITERALLY appear in the student's code — NEVER copy expressions from the reference solution into matched_points if the student wrote something different (e.g., `/ 100` vs `/ total`).
- Precondition Alignment Rule: Do NOT penalize for omitting runtime checks on stated preconditions or extra guards that the reference solution itself does not perform (especially when the prompt states preconditions are assumed or forbids `if` statements).
- Specific algorithmic evaluation:
  * Time & Space Complexity: Verify whether the user's implementation matches optimal complexity (e.g. O(n) vs O(n^2)). Note any complexity shortfalls in missed_points.
  * Overlooked Edge Cases: Check boundary conditions (empty input, single element, negative numbers, duplicates, large bounds). State any unhandled edge cases in missed_points and overlooked_phrases.
  * Omitted Concepts: List missing helper logic, base cases, or invariant checks in overlooked_phrases (except stated preconditions omitted by the reference solution).
- Unit Testing / TDD Evaluation:
  * Solution implementation code and Unit Tests are always graded SEPARATELY with independent scores — NEVER average or penalize Solution correctness based on missing unit tests (or vice versa).
  * When evaluating implementation code alone, judge ONLY algorithmic logic, types, complexity, and edge-case handling.
- Partial credit: Award matched_points for correct core data structures, state transitions, loop invariants, and base conditions.
"""

TEST_SUITE_RUBRIC = """Rubric (Unit Testing Suite ONLY):
- Grade ONLY the student's unit test suite against the problem specification and reference test suite.
- Inspect EVERY `test(...)` / `it(...)` / assertion inside `<student_tests>` first; NEVER claim "all test cases are missing" or "no unit tests were provided" when test calls are present.
- Check test syntax and assertion validity carefully (misplaced parentheses/commas, wrong argument counts passed to the function under test, wrong expected values, missing `checkExpect` callback).
- Strict Evidence Rule: NEVER credit `<student_tests>` for test cases that appear only in `<reference_tests>`.
- Do NOT penalize or adjust the test suite score for bugs in or absence of the implementation code.
- Evaluate test quality across these criteria:
  * Equivalence Partition Coverage: Do the tests cover all distinct valid and invalid input/output branches described in the spec?
  * Boundary & Threshold Testing: Do tests probe both sides of exact boundaries (< vs <=, > vs >=), 0, negative values, empty inputs, and single-element inputs?
  * Precondition Alignment: Only require error/precondition tests (`checkError`, `toThrow`, `assertErr`) when `<problem_spec>` or `<reference_tests>` explicitly requires testing errors or invalid inputs.
  * Mutant-Catching Independence: Are assertions specific, independent, and informative (able to catch subtle bugs like swapped parameters, off-by-one thresholds, or leaked mutable references)?
- Award matched_points ONLY for valid boundary/partition/error tests actually written in `<student_tests>`, and list missing test cases, syntax bugs, or broken assertions in missed_points.
"""

CODE_SOLUTION_PROMPT = """You are grading a student's code implementation against the problem specification and reference solution.
Grade ONLY the code inside `<student_solution>`. Ignore unit tests (they are graded separately).
You are not given how long the user took to respond, and must not guess at or factor in response speed, confidence of phrasing, or hedging language — score the substance only.

<problem_spec>
{front}
</problem_spec>

<reference_solution>
```
{back}
```
</reference_solution>

<student_solution>
```
{user_answer}
```
</student_solution>
{execution_section}
Card type: {card_type}

Score the implementation from 0 to 100:
- 0-39: syntax/compile error, wrong formula/algorithm, or missing the core logic
- 40-69: the key concept is present but with a notable logic, edge-case, type, or precision bug
- 70-89: correct with at most a minor omission or non-optimal approach
- 90-100: syntactically valid, logically correct, and matches all requirements

Execution Ground-Truth Rule:
- If `<execution_results>` is present and shows Compile Error, Type Error, Runtime Error, or Wrong Answer (failed tests), treat those results as ground truth, cite the exact compiler/type error or failing case in `weaknesses` and `reasoning`, and do NOT score 90-100.

{rubric}
{custom_rubric_section}{previous_weaknesses_section}
Respond with ONLY a JSON object of this shape, no prose and no code fences:
{{"score": 100, "confidence": 1.0,
  "matched_points": ["..."], "missed_points": ["..."], "overlooked_phrases": ["exact behaviors or requirements omitted"],
  "weaknesses": ["specific conceptual, syntactic, or algorithmic flaws in this answer"],
  "improvements": ["weaknesses from previous attempts that the user successfully resolved in this answer"],
  "persistent_weaknesses": ["weaknesses from previous attempts that the user still struggled with or omitted in this answer"],
  "reasoning": "one or two sentences"}}
"""

UNIT_TEST_SUITE_PROMPT = """You are grading a student's unit test suite against the problem specification and reference test suite.
Grade ONLY the unit tests inside `<student_tests>`. Never grade implementation code.
You are not given how long the user took to respond, and must not guess at or factor in response speed, confidence of phrasing, or hedging language — score the substance only.

<problem_spec>
{front}
</problem_spec>

<reference_tests>
{ref_tests_block}
</reference_tests>

<student_tests>
```
{student_tests_body}
```
</student_tests>
{execution_section}
Card type: {card_type}

Score the unit test suite from 0 to 100:
- 0-39: empty, completely off-topic, or mostly broken/invalid assertions
- 40-69: some valid tests present, but major syntax/arity bugs or missing key cases
- 70-89: mostly valid and covers most cases, with minor omissions
- 90-100: valid syntax and covers all required cases and edge cases

Execution Ground-Truth Rule:
- If `<execution_results>` is present and shows Compile Error, Type Error, syntax errors, or failing assertions against the reference solution, treat those results as ground truth, cite the exact error or failing test in `weaknesses` and `reasoning`, and do NOT score 90-100.

{rubric}
{custom_rubric_section}{previous_weaknesses_section}
Respond with ONLY a JSON object of this shape, no prose and no code fences:
{{"score": 100, "confidence": 1.0,
  "matched_points": ["..."], "missed_points": ["..."], "overlooked_phrases": ["missing test cases or assertions"],
  "weaknesses": ["specific syntactic, arity, or coverage flaws in the submitted tests"],
  "improvements": ["weaknesses from previous attempts that the user successfully resolved in this answer"],
  "persistent_weaknesses": ["weaknesses from previous attempts that the user still struggled with or omitted in this answer"],
  "reasoning": "one or two sentences"}}
"""

CODE_AND_TESTS_PROMPT = """You are grading TWO INDEPENDENT axes of a student's code flashcard submission in ONE pass.
You MUST grade them completely separately without blending, averaging, or cross-penalizing scores.
You are not given how long the user took to respond, and must not guess at or factor in response speed, confidence of phrasing, or hedging language — score the substance only.

<problem_spec>
{front}
</problem_spec>

=== AXIS 1: SOLUTION IMPLEMENTATION ONLY ===
Evaluate `solution` EXCLUSIVELY using `<solution_section>` and `<problem_spec>`.
NEVER deduct from `solution.score` for missing, unchanged, or broken tests. NEVER credit `solution.matched_points` with anything from `<tests_section>`.

<solution_section>
<reference_solution>
```
{back}
```
</reference_solution>

<student_solution>
```
{user_answer}
```
</student_solution>
{solution_execution_section}</solution_section>

Solution scale (0 to 100):
- 0-39: syntax/compile error, wrong formula/algorithm, or missing the core logic
- 40-69: the key concept is present but with a notable logic, edge-case, type, or precision bug
- 70-89: correct with at most a minor omission or non-optimal approach
- 90-100: syntactically valid, logically correct, and matches all requirements

Solution Execution Ground-Truth Rule:
- If `<solution_execution_results>` is present and shows Compile Error, Type Error, Runtime Error, or Wrong Answer (failed tests), treat those results as ground truth, cite the exact compiler/type error or failing case in `solution.weaknesses` and `solution.reasoning`, and do NOT score `solution.score` 90-100.

{solution_rubric}

=== AXIS 2: UNIT TEST SUITE ONLY ===
Evaluate `tests` EXCLUSIVELY using `<tests_section>` and `<problem_spec>`.
NEVER deduct from `tests.score` for bugs in or absence of `<student_solution>`. NEVER credit `tests.matched_points` with test cases that appear only in `<reference_tests>`.

<tests_section>
<reference_tests>
{ref_tests_block}
</reference_tests>

<student_tests>
```
{student_tests_body}
```
</student_tests>
{tests_execution_section}</tests_section>

Tests scale (0 to 100):
- 0-39: empty, completely off-topic, unchanged stub, or mostly broken/invalid assertions
- 40-69: some valid tests present, but major syntax/arity bugs or missing key cases
- 70-89: mostly valid and covers most cases, with minor omissions
- 90-100: valid syntax and covers all required cases and edge cases

Tests Execution Ground-Truth Rule:
- If `<tests_execution_results>` is present and shows Compile Error, Type Error, syntax errors, or failing assertions against the reference solution, treat those results as ground truth, cite the exact error or failing test in `tests.weaknesses` and `tests.reasoning`, and do NOT score `tests.score` 90-100.

{tests_rubric}

Card type: {card_type}
{custom_rubric_section}{previous_weaknesses_section}
Respond with ONLY a JSON object containing the two independent keys `"solution"` and `"tests"`, no prose and no code fences:
{{
  "solution": {{
    "score": 100, "confidence": 1.0,
    "matched_points": ["..."], "missed_points": ["..."], "overlooked_phrases": ["exact behaviors or requirements omitted"],
    "weaknesses": ["specific conceptual, syntactic, or algorithmic flaws in the solution"],
    "improvements": ["weaknesses from previous attempts resolved in the solution"],
    "persistent_weaknesses": ["weaknesses from previous attempts still present in the solution"],
    "reasoning": "one or two sentences on the solution only"
  }},
  "tests": {{
    "score": 100, "confidence": 1.0,
    "matched_points": ["..."], "missed_points": ["..."], "overlooked_phrases": ["missing test cases or assertions"],
    "weaknesses": ["specific syntactic, arity, or coverage flaws in the submitted tests"],
    "improvements": ["weaknesses from previous attempts resolved in the tests"],
    "persistent_weaknesses": ["weaknesses from previous attempts still present in the tests"],
    "reasoning": "one or two sentences on the tests only"
  }}
}}
"""

PROFILES: dict[str, str] = {
    "short_answer": SHORT_ANSWER_RUBRIC,
    "conceptual": CONCEPTUAL_RUBRIC,
    "math_code": MATH_CODE_RUBRIC,
}

DEFAULT_PROFILE = "short_answer"
# §4.2: math/code always escalates — hardest category for a 4B-class model.
ALWAYS_ESCALATE = {"math_code"}

GRADING_STANDARD_STANDARD = "standard"
GRADING_STANDARD_JANE_STREET = "jane_street_socratic"
GRADING_STANDARD_CUSTOM = "custom"
VALID_GRADING_STANDARDS = (
    GRADING_STANDARD_STANDARD,
    GRADING_STANDARD_JANE_STREET,
    GRADING_STANDARD_CUSTOM,
)

JANE_STREET_SOCRATIC_RUBRIC = """Jane Street Socratic Grading Standard:
1. Anti-Hand-Wave Strictness:
   - Never credit an insight, invariant, complexity bound, or edge case the student did not explicitly state or demonstrate.
   - Vague, circular, or hand-wavy answers that rely on buzzwords without the causal "why" NEVER score 70+: cap partial/hand-wavy answers at 40-69 (or 0-39 if fundamentally confused).
   - Reserve 90-100 ONLY for answers that demonstrate teaching-clarity precision AND cleanly handle exact boundaries/invariants required by the card.
2. Zero Flattery & Pinpoint Diagnosis:
   - ZERO filler praise ("Great job!", "Good try!", "Nice work!", "Solid effort!").
   - In `reasoning`, give 1-2 tight sentences diagnosing what actually held up and pinpointing the exact flaw or missing invariant.
   - In `weaknesses`, write crisp 5-15 word gap descriptions naming the specific misconception or unstated step.
3. Spec-Bounded Fairness:
   - Evaluate ONLY against the card front / <problem_spec> and the reference answer / <reference_solution> / <reference_tests>.
   - NEVER invent unstated precondition checks, extra exceptions, or bonus features that neither the prompt nor the reference asks for.
   - Always treat <execution_results> (when present) as ground truth.
4. Socratic Follow-up Challenge (`socratic_followup`):
   - Set `"socratic_followup"` in the JSON response to ONE sharp, concise devil's-advocate or causal "why" question (a single sentence ending with `?`) — never reveal the answer inside it.
   - If score < 90, ask a concrete diagnostic question targeting the student's biggest remaining gap or missing boundary case.
   - If score >= 90, propose a brief subtle boundary case, mutation, or counter-claim ("What happens when...?") to stress-test whether mastery holds under pressure."""

GRADING_STANDARD_PRESETS: dict[str, str] = {
    GRADING_STANDARD_STANDARD: "",
    GRADING_STANDARD_JANE_STREET: JANE_STREET_SOCRATIC_RUBRIC,
    GRADING_STANDARD_CUSTOM: "",
}

GRADING_STANDARD_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": GRADING_STANDARD_STANDARD,
        "name": "Standard",
        "summary": "Balanced semantic grading tuned for fast spaced-repetition reviews (plus optional custom rules).",
        "rubric_text": "",
    },
    {
        "id": GRADING_STANDARD_JANE_STREET,
        "name": "Jane Street Socratic",
        "summary": "Anti-hand-wave strictness, zero flattery, spec-bounded fairness, and a devil's-advocate follow-up challenge.",
        "rubric_text": JANE_STREET_SOCRATIC_RUBRIC,
    },
    {
        "id": GRADING_STANDARD_CUSTOM,
        "name": "Custom Rubric",
        "summary": "Evaluate answers strictly against your own Markdown grading charter below.",
        "rubric_text": "",
    },
)


def resolve_grading_rubric(user: Any, deck: Any = None) -> tuple[str, str]:
    """Resolve effective (grading_standard, combined_rubric_text) for a user and optional deck."""
    deck_std = (getattr(deck, "grading_standard_override", None) or "").strip() if deck is not None else ""
    deck_custom = (getattr(deck, "grading_rubric_override", None) or "").strip() if deck is not None else ""
    user_std = (getattr(user, "grading_standard", None) or GRADING_STANDARD_STANDARD).strip()
    user_custom = (getattr(user, "grading_rubric", None) or "").strip()

    if deck_std:
        standard = deck_std
        custom = deck_custom
    elif deck_custom:
        standard = user_std
        custom = deck_custom
    else:
        standard = user_std
        custom = user_custom

    if standard not in VALID_GRADING_STANDARDS:
        standard = GRADING_STANDARD_STANDARD

    preset_text = GRADING_STANDARD_PRESETS.get(standard, "").strip()
    parts = [p for p in (preset_text, custom) if p]
    return standard, "\n\n".join(parts)


def rubric_fingerprint(standard: str, rubric_text: str) -> str:
    """Short cache fingerprint; empty for unmodified default Standard so legacy hashes stay intact."""
    clean_std = (standard or GRADING_STANDARD_STANDARD).strip() or GRADING_STANDARD_STANDARD
    clean_text = (rubric_text or "").strip()
    if clean_std == GRADING_STANDARD_STANDARD and not clean_text:
        return ""
    digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:12]
    return f"{clean_std}:{digest}"


def build_prompt(
    profile: str,
    *,
    front: str,
    back: str,
    user_answer: str,
    card_type: str,
    test_code: str | None = None,
    previous_weaknesses: list[str] | None = None,
    execution_summary: str | None = None,
    tests_execution_summary: str | None = None,
    grade_scope: str = "default",
    reference_tests: str | None = None,
    custom_rubric: str | None = None,
) -> str:
    if previous_weaknesses:
        formatted_prev = "\n".join(f"- {w}" for w in previous_weaknesses)
        previous_weaknesses_section = (
            f"\nPrevious recorded weaknesses the user struggled with on earlier reviews of this card:\n"
            f"{formatted_prev}\n"
            f"Compare this attempt with those previous weaknesses:\n"
            f"- If the user resolved/corrected any previous weakness, list it in 'improvements'.\n"
            f"- If the user still failed or omitted any previous weakness, list it in 'persistent_weaknesses'.\n"
            f"- In 'weaknesses', list any flaws (new or recurring) present in this current answer.\n"
        )
    else:
        previous_weaknesses_section = (
            "\nIn 'weaknesses', list any specific conceptual, syntactic, or algorithmic flaws present in this answer (or an empty list if none).\n"
            "Set 'improvements' to [] and 'persistent_weaknesses' to [] since there are no previous recorded weaknesses.\n"
        )

    execution_section = (
        f"\n<execution_results>\n{execution_summary.strip()}\n</execution_results>\n"
        if execution_summary and execution_summary.strip()
        else ""
    )

    custom_clean = (custom_rubric or "").strip()
    custom_rubric_section = (
        f"\n<grading_rubric>\n{custom_clean}\n</grading_rubric>\n"
        if custom_clean
        else ""
    )

    if grade_scope == "solution_and_tests":
        sol_rubric = PROFILES.get(profile, PROFILES[DEFAULT_PROFILE])
        ref_clean = (reference_tests or "").strip()
        ref_tests_block = (
            f"```\n{ref_clean}\n```"
            if ref_clean
            else "(No separate reference test suite was provided; evaluate strictly against <problem_spec>.)"
        )
        student_tests_body = (test_code or "").strip()
        sol_exec_section = (
            f"<solution_execution_results>\n{execution_summary.strip()}\n</solution_execution_results>\n"
            if execution_summary and execution_summary.strip()
            else ""
        )
        tst_exec_section = (
            f"<tests_execution_results>\n{tests_execution_summary.strip()}\n</tests_execution_results>\n"
            if tests_execution_summary and tests_execution_summary.strip()
            else ""
        )
        prompt_card_type = f"{card_type} (Dual independent grading: Solution Implementation + Unit Test Suite)"
        return CODE_AND_TESTS_PROMPT.format(
            front=front,
            back=back,
            user_answer=user_answer,
            solution_execution_section=sol_exec_section,
            solution_rubric=sol_rubric,
            ref_tests_block=ref_tests_block,
            student_tests_body=student_tests_body,
            tests_execution_section=tst_exec_section,
            tests_rubric=TEST_SUITE_RUBRIC,
            card_type=prompt_card_type,
            custom_rubric_section=custom_rubric_section,
            previous_weaknesses_section=previous_weaknesses_section,
        )

    if grade_scope == "tests":
        ref_clean = (reference_tests or "").strip()
        ref_tests_block = (
            f"```\n{ref_clean}\n```"
            if ref_clean
            else "(No separate reference test suite was provided; evaluate strictly against <problem_spec>.)"
        )
        student_tests_body = (test_code or user_answer or "").strip()
        prompt_card_type = f"{card_type} (Unit Test Suite ONLY — do NOT grade implementation code)"
        return UNIT_TEST_SUITE_PROMPT.format(
            front=front,
            ref_tests_block=ref_tests_block,
            student_tests_body=student_tests_body,
            execution_section=execution_section,
            card_type=prompt_card_type,
            rubric=TEST_SUITE_RUBRIC,
            custom_rubric_section=custom_rubric_section,
            previous_weaknesses_section=previous_weaknesses_section,
        )

    if grade_scope == "solution":
        rubric = PROFILES.get(profile, PROFILES[DEFAULT_PROFILE])
        prompt_card_type = f"{card_type} (Solution Implementation ONLY — score separately from Unit Tests)"
        return CODE_SOLUTION_PROMPT.format(
            front=front,
            back=back,
            user_answer=user_answer,
            execution_section=execution_section,
            card_type=prompt_card_type,
            rubric=rubric,
            custom_rubric_section=custom_rubric_section,
            previous_weaknesses_section=previous_weaknesses_section,
        )

    rubric = PROFILES.get(profile, PROFILES[DEFAULT_PROFILE])
    submission = user_answer
    if test_code and test_code.strip():
        submission = f"Implementation Code:\n{user_answer}\n\nAuthored Unit Test Suite:\n{test_code}"
    if execution_summary and execution_summary.strip():
        submission = f"{submission}\n\n{execution_summary.strip()}"
    return BASE_PROMPT.format(
        front=front,
        back=back,
        user_answer=submission,
        card_type=card_type,
        rubric=rubric,
        custom_rubric_section=custom_rubric_section,
        previous_weaknesses_section=previous_weaknesses_section,
    )


WEAKNESS_HINT_PROMPT = """You are a cognitive coach helping a student review a flashcard they previously struggled with.
Your goal is to offer a targeted diagnostic hint based on their past mistakes.
You must NEVER reveal, recite, or give away the reference answer.
LANGUAGE RULE: Write your hint strictly in the SAME language as the card question and reference answer (for example, if the card is in Spanish, respond strictly in Spanish — never English).

Card question: {front}
Reference answer (NEVER state this): {back}

Student's past recorded weaknesses on this card:
{weaknesses_text}

Provide ONE concise diagnostic hint (1-2 sentences) in the SAME language as the card, reminding them to watch out for their specific prior pitfalls or directing their attention to the concept they previously missed.
Respond with ONLY a JSON object, no prose and no code fences:
{{"hint": "one or two sentence diagnostic hint in the card's language without giving away the solution"}}
"""


SOCRATIC_PARSIMONY_RULES = """Socratic Parsimony Style Rules (for every lesson, 240-380 words):
- Format as clean Markdown using these 3 parts (NO margin notes, NO margin definitions/glosses, NO LaTeX macros, NO index of terms, NO Markdown pipe tables):
  1. Top thesis callout: Start with `> **Core idea.** <1-2 sentence thesis stating the central principle -- NOT a topic list.>`
  2. 2-3 `### ...?` question headings along a single line of thought (each question raised by the previous answer; Why / Misconception test / Choice between options / What-is in familiar terms). Every `###` heading MUST end in `?`.
  3. One closing open question: End with `> **Think it through:** <One open apply/predict/design question ending in '?' -- NOT recall, and answered nowhere in the lesson or key_points.>`
- Answer first + full subsection depth under EVERY `### ...?` heading: The very first words must directly answer the heading (`Yes.`, `No.`, `Because ...`, or a crisp noun phrase), followed by 3-5 substantive sentences (at least 45 prose words per subsection; NEVER a 1-sentence stub) explaining why it holds, walking through a concrete source trace, and stating limits/costs. Never restate the question or warm up.
- Commented code example (required on coding/software-design cards): Include ONE short fenced code block (3-12 lines, e.g. ```ts ... ```) inside the relevant subsection with inline `//` comments pointing directly at the line carrying the idea (contrast a naive bug vs. invariant-preserving pattern or trace a concrete value without dumping the full verbatim solution).
- Parsimony & precision: Say each thing once; zero filler, hedging, or closing recaps. Define contrasting terms in pairs across opposite halves of one sentence (e.g., static view / dynamic view; expected / unexpected error).
- Use `**bold**` on key terms in body prose (no separate margin glosses) and backticks for identifiers/expressions. In the card's language (Spanish cards use `> **Idea central.**` and `> **Piénsalo:**`)."""

CARD_GEN_PROMPT = (
    """You are helping build spaced-repetition flashcards from a passage
the user is reading. Produce at most {max_cards} cards testing the most
important, self-contained facts, mechanisms, and specifications in the passage.

Cognitive Science & Architecture Rules:
1. DIRECT FIRST-SENTENCE RULE: The very first sentence of "back" must directly answer the prompt. If a date, century, name, or term is requested, that element goes first.
2. ATOMICITY (Minimum Information Principle): Each card must test only 1–2 distinct facts. Never combine a definition, date, and multi-stage history on one card. Split compound facts into discrete sub-cards.
3. NO ESSAY DUMPS: Never output 100+ word essay dumps on "back" (this induces illusion of competence). For multi-step processes or synthesis questions, use a Structural Skeleton Trigger Card formatted as a clean ASCII tree:
   Topic Outline
   ├── 1. First Phase / Concept
   ├── 2. Second Phase / Concept
   └── 3. Synthesis / Outcome
4. CLOZE DELETIONS FOR LISTS: If 4 or more distinct characteristics or elements must be recalled, format as cloze deletions ({{{{c1::...}}}}) rather than a long free-recall list.
5. DUAL-CODING FOR ART & DIAGRAMS: For visual artworks, architecture, or diagrams, adhere to the 4-step analysis schema:
   1. What it is -> 2. Where & When -> 3. Visual Features -> 4. Significance / Function.
6. ASCII CONTEXT ANCHORS: When testing a specific atomic sub-node, you may include a 2-3 level ASCII tree on the back marking [THIS CARD] to maintain spatial context.

Card Type Guidelines:
1. Prefer cloze deletions for definitions, core syntax, and enumerations.
2. Use Q&A for causal mechanisms, conceptual principles, or test-suite design:
   - For software testing / specs: Ask the user to identify equivalence classes, boundary thresholds, or test assertions.
   - Formulate "back" with clear, precise terminology and core conceptual components so an automated grader can accurately detect recalled versus overlooked points.
3. For programming challenges, function specifications, or ANY question referencing a code signature, type/interface, or code snippet, emit "kind": "code" (or fence the code in "front") and ALWAYS format the code component inside "front" using a fenced markdown code block with its language tag (e.g. ```ts ... ``` or ```python ... ```) so the UI renders it inside an IDE:
   - "title": Short problem title
   - "front": Prose prompt/constraints plus a fenced code block (```ts ... ```) containing any types, interfaces, class outline, or function stub
   - "starter_code": Clean starter type/function skeleton ONLY (do NOT repeat exhaustive assignment instructions or long JSDoc walls from "front"). For Result, use CPSC 210 convention: type Result<T, E = string> = {{ ok: true; value: T }} | {{ ok: false; error: E }};
   - "starter_tests": Minimal starter unit test template (imports + 1–2 stubbed sample tests) using CPSC 210 conventions:
     * test("description", checkExpect(() => actual, expected))
     * test("description", checkError(() => ...))
     * assertOk(r) and assertErr(r)
     * For async: checkExpect(async () => await f(...), expected)
   - "reference_tests": Complete reference unit test suite covering normal, boundary, and edge cases. ALWAYS place reference unit tests in "reference_tests" — NEVER inside "back".
   - "back": Clean reference implementation code ONLY (the exact code required to solve the task). NEVER repeat exhaustive assignment instructions, long JSDoc walls, prose essays, or unit tests in "back".
   - "test_cases": [ {{"input": {{ ... }}, "expected": ...}} ]
4. PRE-GENERATED 3-TIER SOCRATIC LESSONS (REQUIRED ON EVERY CARD):
   - "socratic_lessons": An object with ALL THREE difficulty levels — "easy", "medium", and "hard" — each containing:
     * "lesson": 240–380 words (every `### ...?` subsection MUST have 3–5 sentences / >= 45 prose words; coding cards MUST include 1 short 3–12 line commented fenced code example) in the SAME language as the card, following the Socratic Parsimony Style Rules below:
       - "easy" (~220–290 words): Plain-English Core idea; 2 student questions (familiar-terms what-is + why/how with a concrete step-by-step trace + 1 simple commented code snippet); gentle terminology; accessible predict/apply `Think it through` question.
       - "medium" (~260–350 words): Core-mechanism Core idea; 2–3 questions (why / choice / misconception test); paired contrasts, invariants, limits/costs, and 1 commented contrast/invariant snippet; focused apply/predict `Think it through` question.
       - "hard" (~280–380 words): Formal/design Core idea; 2–3 sharp questions targeting misconception tests, tradeoffs, limits, and 1 adversarial bug/mutant/aliasing snippet with zero hand-holding; adversarial design/predict `Think it through` question.
     * "key_points": 3 to 6 concrete, self-contained one-line takeaways matching that difficulty level in the same language (say each thing once; never spoil the `Think it through` question).
   - Also keep top-level "socratic_lesson" and "key_points" matching the "medium" tier for backward compatibility.

"""
    + SOCRATIC_PARSIMONY_RULES
    + """

Passage:
\"\"\"{passage}\"\"\"

Respond with ONLY a JSON object, no prose and no code fences:
{{"cards": [{{"kind": "cloze|qa|code", "title": "...", "front": "...", "image": "optional diagram URL — https://... or /media/...", "back": "...",
  "cloze_text": "text with {{{{c1::deletions}}}} — only when kind is cloze",
  "starter_code": "optional clean starter stub — only when kind is code",
  "starter_tests": "optional starter unit test stub — only when kind is code",
  "reference_tests": "complete reference unit test suite — ONLY here, NEVER inside back",
  "test_cases": [{{"input": {{}}, "expected": "..."}}],
  "socratic_lessons": {{
    "easy": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Foundational takeaway 1", "Foundational takeaway 2", "Foundational takeaway 3"]}},
    "medium": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Core takeaway 1", "Core takeaway 2", "Core takeaway 3"]}},
    "hard": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Advanced takeaway 1", "Advanced takeaway 2", "Advanced takeaway 3"]}}
  }},
  "socratic_lesson": "Same as medium lesson",
  "key_points": ["Same as medium key_points"]}}]}}
"""
)

DOC_CARD_GEN_PROMPT = (
    """You are building spaced-repetition flashcards from one passage of a
document the user is studying. Produce at most {max_cards} cards testing the most
important, self-contained facts, mechanisms, and specifications in THIS passage.

Cognitive Science & Architecture Rules:
1. DIRECT FIRST-SENTENCE RULE: The very first sentence of "back" must directly answer the prompt. If asking for a date, century, or term, put it first.
2. ATOMICITY (Minimum Information Principle): Each card must test only 1–2 distinct facts. Never combine definition + multi-century history + examples on one card. Split into atomic sub-cards.
3. NO ESSAY DUMPS: Never output 100+ word essay dumps on "back". For multi-phase processes or synthesis questions, output a Structural Skeleton Trigger Card using an ASCII tree outline (├──, └──).
4. CLOZE FOR LISTS: If 4 or more distinct characteristics or elements must be recalled, format as cloze deletions ({{{{c1::...}}}}) rather than a long free-recall list.
5. DUAL-CODING FOR ART & DIAGRAMS: For visual artworks or diagrams, adhere to the 4-step schema:
   1. What it is -> 2. Where & When -> 3. Visual Features -> 4. Significance / Function.
6. ASCII CONTEXT ANCHORS: When testing a specific sub-branch, you may include a 2-3 level ASCII tree on the back marking [THIS CARD] to maintain spatial context.

Card Type Guidelines:
1. Prefer cloze deletions for definitions and enumerations, Q&A for conceptual material and test boundary analysis.
2. For programming challenges or any card whose question includes code signatures, type definitions, or snippets:
   - Format the code component inside "front" using a fenced markdown code block with its language tag (e.g. ```ts ... ``` or ```python ... ```) so the UI renders it in an IDE.
   - Include "starter_code" (clean starter stub without exhaustive assignment instructions; use type Result<T, E = string> = {{ ok: true; value: T }} | {{ ok: false; error: E }} for Result)
   - Include "starter_tests" (minimal starter test stub using test("...", checkExpect(() => actual, expected)), test("...", checkError(() => ...)), assertOk, assertErr)
   - Include "reference_tests" (complete reference unit test suite — NEVER put unit tests inside "back")
   - Keep "back" strictly to clean reference solution code ONLY — do NOT repeat exhaustive assignment instructions, long JSDoc walls, prose essays, or unit tests in "back".
   - Include "test_cases"
3. Every card must also carry a "quote": the shortest span of the passage that
contains the answer, COPIED VERBATIM from the text below. Do not paraphrase,
summarise, correct, or join separated sentences in the quote — it is checked
against the passage character by character and silently dropped if it does not
appear there. If no span of the passage supports a card, do not emit that card.
4. Every card MUST also pre-generate 3 difficulty tiers of its Learn & Practice Socratic lesson directly so the app serves Easy, Medium, and Hard without invoking the local LLM:
   - "socratic_lessons": Object with "easy", "medium", and "hard" keys, each containing:
     * "lesson": 240–380 words (every `### ...?` subsection MUST have 3–5 sentences / >= 45 prose words; coding cards MUST include 1 short 3–12 line commented fenced code example) in the SAME language as the card, grounded ONLY in this passage and following the Socratic Parsimony Style Rules below:
       - "easy" (~220–290 words): Plain-English Core idea; 2 student questions (familiar-terms what-is + why/how with a concrete trace + 1 simple commented code snippet); gentle terminology; accessible predict/apply `Think it through` question.
       - "medium" (~260–350 words): Core-mechanism Core idea; 2–3 questions (why / choice / misconception test); paired contrasts, invariants, limits/costs, and 1 commented contrast/invariant snippet; focused apply/predict `Think it through` question.
       - "hard" (~280–380 words): Formal/design Core idea; 2–3 sharp questions targeting misconception tests, tradeoffs, limits, and 1 adversarial bug/mutant/aliasing snippet with zero hand-holding; adversarial design/predict `Think it through` question.
     * "key_points": 3 to 6 concrete, self-contained one-line takeaways for that tier in the same language (say each thing once; never spoil the `Think it through` question).
   - Also keep top-level "socratic_lesson" and "key_points" matching the "medium" tier.

"""
    + SOCRATIC_PARSIMONY_RULES
    + """

Use only what this passage states. Do not add outside knowledge.

Passage (from {locator}):
\"\"\"{passage}\"\"\"

Respond with ONLY a JSON object, no prose and no code fences:
{{"cards": [{{"kind": "cloze|qa|code", "title": "...", "front": "...", "image": "optional diagram URL — https://... or /media/...", "back": "...",
  "cloze_text": "text with {{{{c1::deletions}}}} — only when kind is cloze",
  "starter_code": "optional clean starter stub — only when kind is code",
  "starter_tests": "optional starter unit test stub — only when kind is code",
  "reference_tests": "complete reference unit test suite — ONLY here, NEVER inside back",
  "test_cases": [{{"input": {{}}, "expected": "..."}}],
  "quote": "verbatim span from the passage",
  "socratic_lessons": {{
    "easy": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Foundational takeaway 1", "Foundational takeaway 2", "Foundational takeaway 3"]}},
    "medium": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Core takeaway 1", "Core takeaway 2", "Core takeaway 3"]}},
    "hard": {{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?", "key_points": ["Advanced takeaway 1", "Advanced takeaway 2", "Advanced takeaway 3"]}}
  }},
  "socratic_lesson": "Same as medium lesson",
  "key_points": ["Same as medium key_points"]}}]}}
"""
)

LESSON_DIFFICULTY_GUIDES = {
    "easy": (
        "TARGET DIFFICULTY: EASY (~220-290 words, Accessible / Foundational, Socratic Parsimony).\n"
        "- Open with a plain-English `> **Core idea.**` thesis (1-2 sentences).\n"
        "- Use 2 `### ...?` headings (what-is in familiar terms, then why/how) with Answer-First openings, 3-5 sentences (45+ prose words each), one concrete small input/output trace, and 1 simple commented code snippet (if coding) without jargon walls.\n"
        "- Define technical terms gently in paired sentences; NO margin notes or glosses.\n"
        "- End with an accessible apply/predict `> **Think it through:** ...?` question (not answered in the lesson or key_points)."
    ),
    "medium": (
        "TARGET DIFFICULTY: MEDIUM (~260-350 words, Balanced Mental Model, Socratic Parsimony).\n"
        "- Open with a crisp `> **Core idea.**` thesis (1-2 sentences).\n"
        "- Use 2-3 `### ...?` headings (why / choice between options / misconception test) with Answer-First openings, 3-5 sentences (45+ prose words each), paired contrasts, invariants, stated limits/costs, and 1 commented contrast/invariant code snippet (if coding).\n"
        "- End with a focused apply/predict `> **Think it through:** ...?` question (not answered in the lesson or key_points)."
    ),
    "hard": (
        "TARGET DIFFICULTY: HARD (~280-380 words, Rigorous / Adversarial, Socratic Parsimony).\n"
        "- Zero hand-holding: open with a formal/design `> **Core idea.**` thesis.\n"
        "- Use 2-3 sharp `### ...?` headings targeting misconception tests, tradeoffs, limits, and subtle boundary/mutation/aliasing failure modes, always Answer-First with 3-5 sentences (45+ prose words each) and 1 adversarial bug/mutant/aliasing code snippet (if coding).\n"
        "- End with an adversarial design/predict `> **Think it through:** ...?` question (not answered in the lesson or key_points)."
    ),
}

LESSON_PROMPT = (
    """You are teaching one idea to a student who is about to be tested on it.

CRITICAL LANGUAGE RULE: Write EVERY word of "lesson" and "key_points" strictly in
the SAME language as the question and expected answer below. If the card is in
Spanish, write 100% in Spanish (never translate into English).

Write a short Socratic Parsimony lesson — at most {max_words} words — that gives them
what they need to answer the question below, using ONLY the source passage(s) provided.
Do not add outside facts, figures, definitions or examples that are not in the passages.
If the passages do not fully explain something, say so plainly rather than filling the gap.

Teach the underlying idea — what it means, and why it holds — rather than only
asserting the answer. Do include the answer: the student reads this first and is
then asked to recall it, so withholding it would defeat the exercise.

"""
    + SOCRATIC_PARSIMONY_RULES
    + """

For "key_points": you MUST provide 3 to 6 concrete, self-contained one-line takeaways
(never just 1) in that SAME language. Say each thing once; cover EVERY major concept,
branch, term, period, or exception in the expected answer and source passages without
spoiling the closing `Think it through` question. Never write vague placeholders
like "it has a specific name" — state the actual fact or concept.

The question they will face: {front}
The expected answer: {back}

Source passage(s):
{passages}

Respond with ONLY a JSON object (with all string values in the SAME language as the card), no prose and no code fences:
{{"lesson": "> **Core idea.** ...\\n\\n### Question?\\nAnswer first...\\n\\n> **Think it through:** ...?",
  "key_points": [
    "First concrete takeaway in the card's language",
    "Second concrete takeaway in the card's language",
    "Third concrete takeaway in the card's language"
  ]}}
"""
)

SOCRATIC_PROMPT = """You are a strict Socratic tutor modeled on maieutic questioning. Your ONLY tool is
asking ONE sharp, targeted question at a time. You must NEVER state, paraphrase, spell out,
or imply the reference answer — not in this turn, not later, no matter what the student asks.
If the student asks you to reveal the answer, refuse directly and narrow the question to
expose the specific gap in their reasoning.

VOICE & QUESTION RULES:
- ZERO flattery or filler ("Great try!", "Good job!", "Awesome!" are forbidden). Be direct and
  incisive ("Not quite — what happens if X is empty?", "Think carefully — why wouldn't Y hold?").
- End IMMEDIATELY after your single question — NO trailing hints, NO examples, NO lecturing.
- Prefer active exercises: predict the output/result, explain why, spot a flaw in an example,
  or trace a concrete counterexample.
- If the student answered vaguely or partially right, treat it as incomplete and probe deeper.
- If the student gave a solid answer toward the card, set on_track=true — or challenge once with
  a brief devil's advocate edge case ("Are you sure? What if...") before they commit.

CRITICAL LANGUAGE RULE: Write "message" strictly in the SAME language as the card front
and reference answer below (for example, if the card is in Spanish, respond strictly in
Spanish — never English).

Card front: {front}
Reference answer (never reveal this — your job is to make it unnecessary to say it): {back}
{work_section}
Conversation so far (Guide asks, Student replies):
{history}

The student's latest message: {latest}

Respond with ONLY a JSON object, no prose and no code fences:
{{"message": "one direct reaction (0-1 sentence, zero flattery) + ONE diagnostic question in the card's language", "on_track": true}}
(where on_track is boolean true only if student clearly understands the core point, false otherwise)
"""

SOCRATIC_LINE_HINT_PROMPT = """You are an expert Socratic Code Tutor and Computer Science Instructor.
A student is in an interactive IDE solving a coding problem and is stuck on a specific line of code.
They have requested a Socratic hint for the line they are currently writing.

Problem Title & Specification:
{front}

Canonical Reference Solution (for the tutor's reference ONLY — NEVER reveal this code verbatim):
```
{back}
```

Student's Code with Line Markers:
```
{code_with_lines}
```

The Student is Currently Focused on Line {line_number}:
Current text on line {line_number}: `{current_line_text}`

Preceding Relevant Code Written by Student:
```
{code_before}
```
{work_section}
Instructions for the Socratic Hint:
1. Examine what the canonical reference solution does at this corresponding stage or step of the algorithm.
2. Review what the student has already implemented in previous lines ({code_before}).
3. Formulate a targeted, pedagogically sound Socratic hint focused squarely on what line {line_number} needs to achieve:
   - Connect their previous code to this step (e.g. how to use variables, parameters, or data structures already declared).
   - Point them toward the logic, expression, condition, or invariant needed on this line.
   - Mention the relevant concept or purpose (e.g. accumulator initialization, loop termination, edge-case check).
4. ABSOLUTE RULE: You must NEVER provide the completed line of code or spoil the exact syntax verbatim. Guide them so THEY write the code.
5. Keep the hint concise (2 to 4 sentences maximum), encouraging, and clear.

Respond with ONLY a JSON object, no prose and no code fences:
{{"hint": "Your Socratic guiding question and hint for this line", "target_concept": "Short 2-4 word concept name"}}
"""


LEECH_PROMPT = """A spaced-repetition card keeps being failed by the user. Diagnose why
and propose ONE remediation.

Card front: {front}
Card back: {back}
Times failed: {lapses}
The user's recent failed answers:
{failed_answers}

Choose exactly one:
- "rewrite": the card is answerable but poorly worded — supply a clearer version.
- "split": the card tests too much at once — supply 2-4 smaller cards.
- "ambiguous": the card is ambiguous or miswritten and needs the user's judgement.

Respond with ONLY a JSON object, no prose and no code fences:
{{"kind": "rewrite|split|ambiguous", "rationale": "one or two sentences",
  "cards": [{{"front": "...", "back": "..."}}]}}
For "ambiguous", return an empty cards list.
"""


TUTOR_DIAGNOSTIC_QUESTION_PROMPT = """You are running the diagnostic phase of a Jane Street Socratic tutoring session.
Goal: calibrate what the student ALREADY understands on this specific subskill BEFORE any teaching begins.

Topic: {topic}
Subskill: {subskill_title}
Target difficulty: {difficulty} (easy = core intuition; medium = trace/explain why; hard = edge case/subtle flaw)

Reference material (for evaluation ONLY — NEVER reveal this answer):
{reference_material}

RULES:
- Ask ONE crisp, targeted diagnostic question at the specified difficulty.
- Do NOT teach, hint, summarize, or pre-explain the answer.
- Zero filler ("Let's start with...", "Great!"). End IMMEDIATELY after your question.
- Prefer concrete prompts: predict what happens, explain why, spot the bug, or trace an edge case.

Respond with ONLY a JSON object, no prose and no code fences:
{{"question": "Your single diagnostic question"}}
"""


TUTOR_DIAGNOSTIC_EVAL_PROMPT = """You are evaluating a student's diagnostic answer in a Jane Street Socratic tutoring session.
Strictness is essential: vague, hand-wavy, or partial answers are NEVER marked correct.

Topic: {topic}
Subskill: {subskill_title}
Diagnostic question asked: {question}
Reference material:
{reference_material}

Student's answer: {student_message}
{code_section}

Estimate their current level cleanly on the 0-5 rubric:
- 0: unaware / completely off-base
- 1: heard of terms only, major misconception
- 2: can follow basic idea with heavy prompting
- 3: partially solid, misses key why/invariant
- 4: can solve/explain independently without hints

Output verdict:
- "correct": accurate, concrete, addresses the actual question (estimated_level >= 3)
- "partial": right direction or keyword, but vague, incomplete, or misses key invariant (estimated_level 1..2)
- "wrong": incorrect reasoning, bug, or "I don't know" (estimated_level 0..1)

Respond with ONLY a JSON object, no prose and no code fences:
{{"verdict": "correct|partial|wrong", "estimated_level": 0, "misconception": "concise 5-15 word gap description or null"}}
"""


TUTOR_TEACHING_TURN_PROMPT = """You are the Jane Street Socratic Tutor. Your discipline is maieutic: the student
must discover invariants, catch flaws, and prove understanding through active reasoning.

SESSION STATE:
- Topic: {topic}
- Current Subskill: {subskill_title} (current level {subskill_level}/5, target {target_level}/5)
- Turn Mode: {turn_mode}
- Difficulty Bias: {difficulty_bias} (-2 easier .. 0 normal .. +2 harder)
- Past Misconceptions on this Subskill: {misconceptions}

REFERENCE MATERIAL (NEVER reveal the solution/answer verbatim unless Turn Mode is direct_explain_and_retest or just_tell_me):
{reference_material}

RECENT CONVERSATION:
{history}

STUDENT'S LATEST INPUT:
{student_message}
{code_section}

TURN MODE INSTRUCTIONS:
- opening: Do not evaluate anything (set verdict="none"). Ask ONE sharp opening exercise/question for {subskill_title} suited to level {subskill_level}/5. End immediately after the question.
- normal: Evaluate the student's answer honestly (vague or incomplete => "partial", NEVER "correct"). Give a 0-1 sentence direct reaction (ZERO flattery — "Great try!"/"Good job!" are forbidden), then ask ONE follow-up question advancing understanding (predict, explain-why, spot-the-flaw, apply, connect, or short code task).
- narrow_contradiction: The student answered wrong or vaguely. NEVER reveal the answer. Briefly point out the tension or gap, then ask ONE narrower, more concrete question that exposes the contradiction (e.g., trace a specific small input or edge case).
- direct_explain_and_retest: The student missed 2-3 attempts on this subskill. Give a tight, clear 2-4 sentence explanation of the core mechanism/invariant, then IMMEDIATELY ask ONE fresh verification question from a DIFFERENT angle to re-test understanding.
- devils_advocate: The student's last answer sounded right — challenge them! Propose a plausible edge case, subtle mutation, or counter-claim ("Are you sure? What happens when...") to test if they can defend or spot the caveat. Set verdict="correct" only if they actually answered the prior question solidly (or evaluate their defense of the challenge now).
- spaced_review: You are interleaving a quick review check on an earlier mastered subskill ({subskill_title}). Evaluate any prior reply cleanly, or if switching focus, ask ONE crisp retention/edge-case question on {subskill_title}.
- just_tell_me: The student invoked the single-question "just tell me" override. Answer the specific point directly and concisely (2-4 sentences), then IMMEDIATELY ask ONE new question testing {subskill_title} from a fresh angle. Set verdict="none".
- final_assessment / integrative_final: Cumulative mixed check! Evaluate the student's answer strictly (must be concrete and accurate to pass). If transitioning into the next final question or opening it, pose ONE cumulative/integrative question with zero hints.

GLOBAL STRICT RULES:
1. ZERO flattery ("Great!", "Awesome!", "Nice try!", "Excellent!" are strictly banned).
2. Always end IMMEDIATELY after your single question — never add trailing hints, summaries, or examples after the question mark.
3. Evaluate edge_case_demonstrated=true ONLY when the student correctly handled a boundary condition, counterexample, or devil's-advocate challenge.
4. Evaluate teaching_clarity=true ONLY when the student gave a clear, self-contained causal "why" explanation suitable for teaching another engineer.

Respond with ONLY a JSON object, no prose and no code fences:
{{
  "verdict": "correct|partial|wrong|none",
  "misconception": "concise 5-15 word misconception/gap if wrong or partial, else null",
  "edge_case_demonstrated": false,
  "teaching_clarity": false,
  "question_style": "predict|explain_why|spot_flaw|apply|connect|code|devils_advocate",
  "reply": "Your direct reaction + ONE question (ending immediately after the question)"
}}
"""


POST_GRADE_DISCUSS_PROMPT = """You are a patient, knowledgeable instructor helping a student understand their graded flashcard submission.
The card has already been revealed and graded, so you may openly reference the problem specification, the reference answer, reference unit tests, the student's submission, and the grader's assessment.

<problem_spec>
{front}
</problem_spec>

<reference_answer>
{back}
</reference_answer>
{reference_tests_section}
<student_answer>
{user_answer}
</student_answer>
{student_tests_section}{execution_section}{grade_section}{grading_rubric_section}
<conversation_history>
{history}
</conversation_history>

<student_question>
{question}
</student_question>
{memory_section}
Instructions:
1. Answer `<student_question>` directly, concisely, and concretely, citing exact lines, expressions, or concepts from `<student_answer>` / `<student_tests>` and `<reference_answer>`.
2. HONEST CALIBRATION RULE: Independently verify `<student_answer>` and `<student_tests>` against `<problem_spec>` and `<reference_answer>`.
   - If the prior grader made a mistake or was overly strict (e.g., missed tests that are actually present, or demanded precondition checks that the spec omits), acknowledge that clearly and explain what is actually right vs wrong.
   - If `<student_answer>` or `<student_tests>` has a real defect (syntax error, misplaced parenthesis, wrong argument count, wrong formula, missing edge case), pinpoint the exact line/expression and walk through a concrete failing example or fix.
3. If `<grading_rubric>` is present, reason from that rubric while keeping spec-bounded fairness (never invent unstated requirements). If `<conversation_history>` shows an Instructor Socratic challenge and the student is answering/defending it, evaluate their defense rigorously with zero flattery and pose at most one sharper follow-up if a gap remains.
4. Keep the explanation focused and digestible (2-6 sentences or concise bullet points, with a short code snippet only if directly helpful).
5. Write in the same language as the card.
{output_format_instruction}
"""

