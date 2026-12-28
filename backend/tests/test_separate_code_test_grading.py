import pytest

import app.routers.review as review_router
from app.services.grading_profiles import build_prompt


def test_build_prompt_solution_and_tests_scopes_are_isolated():
    sol_prompt = build_prompt(
        "math_code",
        front="Write clamp",
        back="export function clamp(v: number, lo: number, hi: number) { return v; }",
        user_answer="export function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }",
        card_type="basic",
        test_code="test('SECRET_TEST_MARKER', () => {})",
        grade_scope="solution",
        reference_tests="test('REF_TEST_MARKER', () => {})",
    )
    assert "SECRET_TEST_MARKER" not in sol_prompt
    assert "REF_TEST_MARKER" not in sol_prompt
    assert "Solution Implementation ONLY" in sol_prompt

    tests_prompt = build_prompt(
        "math_code",
        front="Write clamp",
        back="export function clamp(v: number, lo: number, hi: number) { return v; }",
        user_answer="export function clamp() { return 0; }",
        card_type="basic",
        test_code="test('STUDENT_BOUNDARY_TEST', checkExpect(() => clamp(0, 0, 10), 0));",
        grade_scope="tests",
        reference_tests="test('REF_TEST_BOUNDARY', checkExpect(() => clamp(10, 0, 10), 10));",
    )
    assert "STUDENT_BOUNDARY_TEST" in tests_prompt
    assert "REF_TEST_BOUNDARY" in tests_prompt
    assert "return 0;" not in tests_prompt
    assert "Unit Test Suite ONLY" in tests_prompt


async def _create_code_card(
    auth_client,
    *,
    back: str,
    starter_code: str = "",
    starter_tests: str = "",
    reference_tests: str = "",
    test_cases: list | None = None,
):
    await auth_client.patch("/api/me", json={"llm_grading_consent": True})
    res = await auth_client.post(
        "/api/import/json",
        json={
            "deck": "Separate Grading Deck",
            "notes": [
                {
                    "kind": "code",
                    "title": "clamp task",
                    "front": "Write `clamp(value, min, max)` and test boundaries.",
                    "back": back,
                    "starter_code": starter_code,
                    "starter_tests": starter_tests,
                    "reference_tests": reference_tests,
                    "test_cases": test_cases or [],
                    "language": "typescript",
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    deck_id = res.json()["deck_id"]
    cards = (await auth_client.get(f"/api/cards?deck_id={deck_id}")).json()
    return cards[0]["id"]


@pytest.mark.asyncio
async def test_solution_and_tests_receive_independent_scores_and_grades(auth_client, monkeypatch):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("grade_scope") == "solution_and_tests":
            return {
                "solution": {
                    "score": 95,
                    "grade": "easy",
                    "confidence": 0.96,
                    "matched_points": ["Correct clamp logic"],
                    "missed_points": [],
                    "reasoning": "Exact solution logic.",
                    "model_used": "qwen2.5-coder:7b",
                    "escalated": False,
                },
                "tests": {
                    "score": 35,
                    "grade": "again",
                    "confidence": 0.9,
                    "matched_points": ["Tested one happy path"],
                    "missed_points": ["Missing lower/upper bounds"],
                    "reasoning": "Missing boundary checks.",
                    "model_used": "qwen2.5-coder:7b",
                    "escalated": False,
                },
                "confidence": 0.9,
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            }
        raise AssertionError(f"Expected single dual grading call, got {kwargs.get('grade_scope')}")

    monkeypatch.setattr(
        review_router.GradingService, "grade_with_escalation", fake_grade, raising=True
    )

    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return Math.min(hi, Math.max(lo, v)); }",
        starter_code="",
        starter_tests="test('stub', checkExpect(() => clamp(5, 0, 10), 5));",
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )

    resp = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": "export function clamp(v: number, lo: number, hi: number): number { return Math.min(hi, Math.max(lo, v)); }",
            "test_code": "test('happy', checkExpect(() => clamp(5, 0, 10), 5));",
            "latency_ms": 1200,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert [c.get("grade_scope") for c in calls] == ["solution_and_tests"]
    assert data["solution_score"] == 95
    assert data["solution_grade"] == "easy"
    assert data["solution_reasoning"] == "Exact solution logic."
    assert data["tests_score"] == 35
    assert data["tests_grade"] == "again"
    assert data["tests_reasoning"] == "Missing boundary checks."
    assert data["tests_skipped_reason"] is None
    # Never averaged: FSRS gets the weaker part (Tests, 35).
    assert data["score"] == 35
    assert data["suggested_grade"] == "again"


def _scoped_fake(calls: list[dict], *, solution: tuple[int, str, str], tests: tuple[int, str, str]):
    def _pack(pair: tuple[int, str, str]) -> dict:
        score, grade, reasoning = pair
        return {
            "score": score,
            "grade": grade,
            "confidence": 0.95,
            "matched_points": [],
            "missed_points": [],
            "reasoning": reasoning,
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("grade_scope") == "solution_and_tests":
            return {
                "solution": _pack(solution),
                "tests": _pack(tests),
                "confidence": 0.95,
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            }
        return _pack(tests if kwargs.get("grade_scope") == "tests" else solution)

    return fake_grade


@pytest.mark.asyncio
async def test_unchanged_starter_tests_are_still_graded(auth_client, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(
            calls, solution=(92, "easy", "Clean solution."), tests=(20, "again", "Only the stub.")
        ),
        raising=True,
    )

    starter_tests = "test('stub', checkExpect(() => clamp(5, 0, 10), 5));"
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        starter_tests=starter_tests,
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )

    resp = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": "export function clamp(v: number, lo: number, hi: number): number { return v; }",
            "test_code": starter_tests,
            "latency_ms": 900,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert [c.get("grade_scope") for c in calls] == ["solution_and_tests"]
    # The grader is told the tests were left as the starter stub inside tests_execution_summary.
    assert "unchanged starter stub" in calls[0]["tests_execution_summary"]
    assert data["solution_score"] == 92
    assert data["solution_reasoning"] == "Clean solution."
    assert data["tests_score"] == 20
    assert data["tests_grade"] == "again"
    assert data["tests_reasoning"] == "Only the stub."
    assert data["tests_skipped_reason"] is None
    assert data["score"] == 20


@pytest.mark.asyncio
async def test_empty_tests_score_zero_with_their_own_comment(auth_client, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(calls, solution=(90, "easy", "Correct."), tests=(99, "easy", "unused")),
        raising=True,
    )
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )

    data = (
        await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "export function clamp() {}", "test_code": "", "latency_ms": 500},
        )
    ).json()

    # Nothing to send the model for the empty suite.
    assert [c.get("grade_scope") for c in calls] == ["solution"]
    assert data["solution_score"] == 90
    assert data["tests_score"] == 0
    assert data["tests_grade"] == "again"
    assert "No unit tests" in data["tests_reasoning"]
    assert data["tests_skipped_reason"] is None
    assert data["score"] == 0


@pytest.mark.asyncio
async def test_empty_solution_scores_zero_while_tests_are_graded(auth_client, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(
            calls, solution=(99, "easy", "unused"), tests=(80, "good", "Good boundaries.")
        ),
        raising=True,
    )
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )

    data = (
        await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "", "test_code": "test('lo', () => {});", "latency_ms": 500},
        )
    ).json()

    assert [c.get("grade_scope") for c in calls] == ["tests"]
    assert data["solution_score"] == 0
    assert "No solution code" in data["solution_reasoning"]
    assert data["tests_score"] == 80
    assert data["score"] == 0


@pytest.mark.asyncio
async def test_card_without_a_test_suite_has_no_tests_axis(auth_client, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(calls, solution=(88, "good", "Fine."), tests=(0, "again", "unused")),
        raising=True,
    )
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
    )

    data = (
        await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "export function clamp() {}", "latency_ms": 500},
        )
    ).json()

    assert [c.get("grade_scope") for c in calls] == ["solution"]
    assert data["solution_score"] == 88
    assert data["tests_score"] is None
    assert data["tests_skipped_reason"] == "not_applicable"
    assert data["score"] == 88


@pytest.mark.asyncio
async def test_review_log_keeps_both_axes(auth_client, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(
            calls, solution=(90, "easy", "Solid logic."), tests=(40, "hard", "Misses bounds.")
        ),
        raising=True,
    )
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )
    answer = "export function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }"
    tests = "test('happy', () => {});"

    graded = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={"typed_answer": answer, "test_code": tests, "latency_ms": 700},
    )
    assert graded.json()["score"] == 40

    confirm = await auth_client.post(
        f"/api/review/{card_id}/confirm",
        json={"final_grade": "hard", "typed_answer": answer, "test_code": tests, "latency_ms": 700},
    )
    assert confirm.status_code == 200, confirm.text

    analytics = (await auth_client.get(f"/api/cards/{card_id}/analytics")).json()
    entry = analytics["review_logs"][0]
    assert entry["llm_grade"] == "hard"
    assert entry["solution_score"] == 90
    assert entry["solution_grade"] == "easy"
    assert entry["solution_reasoning"] == "Solid logic."
    assert entry["tests_score"] == 40
    assert entry["tests_grade"] == "hard"
    assert entry["tests_reasoning"] == "Misses bounds."

    exported = next(
        x
        for x in (await auth_client.get("/api/export")).json()["review_logs"]
        if x["card_id"] == card_id
    )
    assert exported["tests_reasoning"] == "Misses bounds."


@pytest.mark.asyncio
async def test_editing_tests_invalidates_cache_and_regrades_both_axes(auth_client, monkeypatch):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        has_boundary = "boundary" in (kwargs.get("test_code") or "")
        return {
            "solution": {
                "score": 90,
                "grade": "easy",
                "confidence": 0.95,
                "matched_points": [],
                "missed_points": [],
                "reasoning": "Sol evaluation.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "tests": {
                "score": 88 if has_boundary else 40,
                "grade": "good" if has_boundary else "hard",
                "confidence": 0.9,
                "matched_points": [],
                "missed_points": [],
                "reasoning": "Test evaluation.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "confidence": 0.9,
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(
        review_router.GradingService, "grade_with_escalation", fake_grade, raising=True
    )

    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('boundary', checkExpect(() => clamp(0, 0, 10), 0));",
    )

    sol_code = "export function clamp(v: number, lo: number, hi: number): number { return v; }"
    r1 = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={"typed_answer": sol_code, "test_code": "test('v1', () => {});", "latency_ms": 800},
    )
    assert r1.status_code == 200
    assert r1.json()["tests_score"] == 40
    assert r1.json()["solution_score"] == 90

    # Updating test_code with same typed_answer must NOT hit stale cache
    r2 = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={"typed_answer": sol_code, "test_code": "test('boundary', () => {});", "latency_ms": 800},
    )
    assert r2.status_code == 200
    assert r2.json()["cached"] is False
    assert r2.json()["tests_score"] == 88
    assert r2.json()["tests_grade"] == "good"
    assert r2.json()["solution_score"] == 90
    assert [c.get("grade_scope") for c in calls] == ["solution_and_tests", "solution_and_tests"]

    # An old client still sending grade_target is accepted and ignored.
    r3 = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": sol_code,
            "test_code": "test('boundary', () => {});",
            "latency_ms": 800,
            "grade_target": "tests",
        },
    )
    assert r3.status_code == 200
    assert r3.json()["cached"] is True
    assert r3.json()["solution_score"] == 90


@pytest.mark.asyncio
async def test_pure_test_authoring_card_grades_only_tests(auth_client, monkeypatch):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        return {
            "score": 84,
            "grade": "good",
            "confidence": 0.92,
            "matched_points": ["Covers status partitions"],
            "missed_points": [],
            "reasoning": "Strong partition coverage.",
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(
        review_router.GradingService, "grade_with_escalation", fake_grade, raising=True
    )

    card_id = await _create_code_card(
        auth_client,
        back="// Implementation is provided unmodified.\n// See the Tests Solution tab for the completed unit tests.",
        starter_tests="describe('reactor', () => {});",
        reference_tests="describe('reactor', () => { it('stable', () => {}); });",
    )

    resp = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": "",
            "test_code": "describe('reactor', () => { it('stable', () => {}); });",
            "latency_ms": 1100,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(calls) == 1
    assert calls[0].get("grade_scope") == "tests"
    assert data["solution_score"] is None
    assert data["tests_score"] == 84
    assert data["tests_grade"] == "good"
    assert data["score"] == 84


@pytest.mark.asyncio
async def test_solution_and_tests_scores_are_tracked_separately(auth_client, monkeypatch):
    scores = iter([(70, 20), (85, 60)])
    current: dict = {}

    async def fake_grade(self, **kwargs):
        sol_score, tst_score = next(scores)
        return {
            "solution": {
                "score": sol_score,
                "grade": "good",
                "confidence": 0.9,
                "matched_points": [],
                "missed_points": [],
                "reasoning": "ok",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "tests": {
                "score": tst_score,
                "grade": "good",
                "confidence": 0.9,
                "matched_points": [],
                "missed_points": [],
                "reasoning": "ok",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "confidence": 0.9,
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(
        review_router.GradingService, "grade_with_escalation", fake_grade, raising=True
    )
    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('min', checkExpect(() => clamp(-1, 0, 10), 0));",
    )

    async def submit(tests: str) -> dict:
        res = await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={
                "typed_answer": "export function clamp() {}",
                "test_code": tests,
                "latency_ms": 500,
            },
        )
        assert res.status_code == 200, res.text
        return res.json()

    first = await submit("test('a', () => {});")
    assert first["code_score_history"]["solution"]["latest"] == 70
    assert first["code_score_history"]["tests"]["latest"] == 20
    assert len(first["code_score_history"]["attempts"]) == 1

    second = await submit("test('b', () => {});")
    history = second["code_score_history"]
    assert [a["solution_score"] for a in history["attempts"]] == [70, 85]
    assert [a["tests_score"] for a in history["attempts"]] == [20, 60]
    assert history["solution"] == {"latest": 85, "previous": 70, "best": 85, "attempts": 2}
    assert history["tests"] == {"latest": 60, "previous": 20, "best": 60, "attempts": 2}

    # Resubmitting the same answer is served from cache and adds no attempt.
    again = await submit("test('b', () => {});")
    assert again["cached"] is True
    assert len(again["code_score_history"]["attempts"]) == 2

    analytics = (await auth_client.get(f"/api/cards/{card_id}/analytics")).json()
    assert analytics["code_score_history"]["tests"]["best"] == 60


@pytest.mark.asyncio
async def test_plain_cards_have_no_code_score_history(auth_client, monkeypatch):
    async def fake_grade(self, **kwargs):
        return {
            "score": 80,
            "grade": "good",
            "confidence": 0.9,
            "matched_points": [],
            "missed_points": [],
            "reasoning": "ok",
            "model_used": "m",
            "escalated": False,
        }

    monkeypatch.setattr(
        review_router.GradingService, "grade_with_escalation", fake_grade, raising=True
    )
    await auth_client.patch("/api/me", json={"llm_grading_consent": True})
    deck_id = (await auth_client.post("/api/decks", json={"name": "Plain"})).json()["id"]
    note = (
        await auth_client.post(
            "/api/notes",
            json={
                "deck_id": deck_id,
                "template_kind": "basic",
                "field_values": {"Front": "Capital of France?", "Back": "Paris"},
            },
        )
    ).json()
    card_id = note["cards"][0]["id"]
    res = await auth_client.post(
        f"/api/review/{card_id}/answer", json={"typed_answer": "Paris", "latency_ms": 100}
    )
    assert res.json()["code_score_history"] is None
    analytics = (await auth_client.get(f"/api/cards/{card_id}/analytics")).json()
    assert analytics["code_score_history"] is None


def test_build_prompt_uses_xml_delimiters_and_never_puts_solution_in_reference_tests():
    sol_prompt = build_prompt(
        "math_code",
        front="Implement percentage(points, total)",
        back="export function percentage(points: number, total: number): number { return (points * 100) / total; }",
        user_answer="export function percentage(points: number, total: number): number\n  return (points * 100 / 100);",
        card_type="basic",
        grade_scope="solution",
    )
    assert "<problem_spec>" in sol_prompt
    assert "<reference_solution>" in sol_prompt
    assert "<student_solution>" in sol_prompt
    assert "PRECONDITION" in sol_prompt.upper()
    assert "latency" not in sol_prompt.lower()
    assert "response time" not in sol_prompt.lower()

    tests_prompt_no_ref = build_prompt(
        "math_code",
        front="Implement percentage(points, total)",
        back="SECRET_IMPLEMENTATION_CODE_MARKER",
        user_answer="test('zero', checkExpect(() => percentage(0, 20), 0));",
        card_type="basic",
        test_code="test('zero', checkExpect(() => percentage(0, 20), 0));",
        grade_scope="tests",
        reference_tests=None,
    )
    assert "<reference_tests>" in tests_prompt_no_ref
    assert "<student_tests>" in tests_prompt_no_ref
    assert "SECRET_IMPLEMENTATION_CODE_MARKER" not in tests_prompt_no_ref
    assert "No separate reference test suite was provided" in tests_prompt_no_ref


@pytest.mark.asyncio
async def test_decoupled_execution_catches_broken_solution_and_broken_tests_without_cross_contamination(
    auth_client, monkeypatch
):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        return {
            "solution": {
                # Deliberately optimistic score to verify compile-error guardrail caps <= 39
                "score": 85,
                "grade": "good",
                "confidence": 0.9,
                "matched_points": [],
                "missed_points": ["Missing braces and wrong denominator"],
                "reasoning": "Broken syntax and logic.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "tests": {
                "score": 30,
                "grade": "again",
                "confidence": 0.9,
                "matched_points": ["zero points"],
                "missed_points": ["swapped params"],
                "reasoning": "Test suite has syntax/arity errors.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            },
            "confidence": 0.9,
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(review_router.GradingService, "grade_with_escalation", fake_grade, raising=True)

    card_id = await _create_code_card(
        auth_client,
        back="export function percentage(points: number, total: number): number { return (points * 100) / total; }",
        starter_code="export function percentage(points: number, total: number): number { return NaN; }",
        starter_tests='import { checkExpect, test } from "@ubccpsc/210-toolkit";\n',
        reference_tests=(
            'import { checkExpect, test } from "@ubccpsc/210-toolkit";\n'
            'import { percentage } from "../src/index";\n'
            'test("zero", checkExpect(() => percentage(0, 20), 0));\n'
            'test("swapped", checkExpect(() => percentage(35, 50), 70));\n'
            'test("drift", checkExpect(() => percentage(11, 20), 55));\n'
        ),
        test_cases=[],
    )

    broken_solution = (
        "export function percentage(points: number, total: number): number\n"
        "    return (points * 100 / 100);"
    )
    broken_tests = (
        'import { checkExpect, test } from "@ubccpsc/210-toolkit";\n'
        'import { percentage } from "../src/index";\n'
        'test("zero", checkExpect(() => percentage(0, 20), 0));\n'
        'test("full"), checkExpect(() => percentage(21, 21, 100));\n'
    )

    resp = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": broken_solution,
            "test_code": broken_tests,
            "language": "typescript",
            "latency_ms": 1500,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert [c.get("grade_scope") for c in calls] == ["solution_and_tests"]
    # Solution execution saw Compile Error (not poisoned by student tests) and capped 85 -> 39
    assert "Compile Error" in (calls[0].get("execution_summary") or "")
    assert data["solution_score"] <= 39
    assert data["solution_grade"] == "again"
    # Tests execution ran student tests against sol_back (not broken_solution) and caught the 1 PASS + broken test
    tst_exec = calls[0].get("tests_execution_summary") or ""
    assert "Reference Solution" in tst_exec
    assert "PASS: zero" in tst_exec
    assert "FAIL: full" in tst_exec


@pytest.mark.asyncio
async def test_code_runner_falls_back_to_sync_popen_on_selector_event_loop(monkeypatch):
    """Under Windows SelectorEventLoop (`uvicorn --reload`), create_subprocess_exec
    raises NotImplementedError; code_runner_service must transparently execute via
    a worker thread instead of reporting a Node.js spawn Runtime Error."""
    import asyncio

    from app.services import code_runner_service

    async def raise_not_impl(*args, **kwargs):
        raise NotImplementedError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", raise_not_impl)

    res = await code_runner_service.run_code(
        code="export function add(a: number, b: number): number { return a + b; }",
        test_cases=[],
        language="typescript",
        type_check=True,
    )
    assert res["status"] == "Accepted", res
    assert res.get("type_check") == "passed"


@pytest.mark.asyncio
async def test_worker_spawn_failure_never_penalizes_student_grade(auth_client, monkeypatch):
    """If the host cannot spawn a worker at all (e.g. missing Node.js), review grading
    must omit execution_summary and preserve the LLM grade instead of capping to 0/39."""
    calls: list[dict] = []

    async def fake_run_code(*args, **kwargs):
        return {
            "status": "Runtime Error",
            "passed_count": 0,
            "total_count": 0,
            "runtime_ms": 0.0,
            "error": "Failed to spawn Node execution worker (is Node.js installed?): FileNotFoundError",
            "results": [],
        }

    monkeypatch.setattr(review_router, "run_code", fake_run_code, raising=True)
    monkeypatch.setattr(
        review_router.GradingService,
        "grade_with_escalation",
        _scoped_fake(calls, solution=(95, "easy", "Matches reference."), tests=(80, "good", "Solid tests.")),
        raising=True,
    )

    card_id = await _create_code_card(
        auth_client,
        back="export function f(x: number): number { return x + 1; }",
        reference_tests='test("inc", checkExpect(() => f(1), 2));',
    )

    resp = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={
            "typed_answer": "export function f(x: number): number { return x + 1; }",
            "test_code": 'test("inc", checkExpect(() => f(1), 2));',
            "language": "typescript",
            "latency_ms": 1000,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [c.get("grade_scope") for c in calls] == ["solution_and_tests"]
    assert data["solution_score"] == 95
    assert data["tests_score"] == 80
    assert calls[0].get("execution_summary") is None
    assert calls[0].get("tests_execution_summary") is None


def test_build_prompt_dual_scope_keeps_solution_and_tests_sections_isolated():
    dual_prompt = build_prompt(
        "math_code",
        front="Implement percentage(points, total)",
        back="export function percentage(p: number, t: number): number { return (p * 100) / t; }",
        user_answer="export function percentage(p: number, t: number): number { return p / t; }",
        card_type="basic",
        test_code="test('swapped', checkExpect(() => percentage(35, 50), 70));",
        reference_tests="test('zero', checkExpect(() => percentage(0, 20), 0));",
        execution_summary="Solution failed 1/2 tests",
        tests_execution_summary="PASS: swapped",
        grade_scope="solution_and_tests",
    )
    assert "<solution_section>" in dual_prompt
    assert "<tests_section>" in dual_prompt
    assert "<solution_execution_results>" in dual_prompt
    assert "<tests_execution_results>" in dual_prompt
    assert "Solution failed 1/2 tests" in dual_prompt
    assert "PASS: swapped" in dual_prompt
    assert "NEVER deduct from `solution.score`" in dual_prompt
    assert "NEVER deduct from `tests.score`" in dual_prompt


@pytest.mark.asyncio
async def test_grading_service_dual_scope_makes_single_generate_call_with_both_schema(monkeypatch):
    import json

    from app.services.grading_service import BOTH_SCORE_SCHEMA, GradingService, GradingUnavailable

    seen_calls: list[dict] = []

    async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
        seen_calls.append({"prompt": prompt, "model": model, "schema": schema})
        return json.dumps({
            "solution": {
                "score": 88,
                "confidence": 0.9,
                "matched_points": ["Correct formula"],
                "missed_points": [],
                "reasoning": "Good implementation.",
            },
            "tests": {
                "score": 45,
                "confidence": 0.85,
                "matched_points": ["Tested zero"],
                "missed_points": ["Missing asymmetric case"],
                "reasoning": "Missing swapped-arg test.",
            },
        })

    svc = GradingService(model="antigravity:gemini-helium-low", allow_antigravity=True)
    monkeypatch.setattr(GradingService, "_generate", fake_generate)

    res = await svc.grade_with_escalation(
        front="Write percentage",
        back="return (p * 100) / t;",
        user_answer="return (p * 100) / t;",
        profile="math_code",
        card_type="basic",
        test_code="test('zero', () => {});",
        reference_tests="test('asym', () => {});",
        grade_scope="solution_and_tests",
    )
    assert len(seen_calls) == 1
    assert seen_calls[0]["schema"] is BOTH_SCORE_SCHEMA
    assert res["solution"]["score"] == 88
    assert res["solution"]["grade"] == "good"
    assert res["solution"]["model_used"] == "antigravity:gemini-helium-low"
    assert res["tests"]["score"] == 45
    assert res["tests"]["grade"] == "hard"
    assert res["tests"]["model_used"] == "antigravity:gemini-helium-low"
    assert res["confidence"] == 0.85

    async def fake_bad_generate(self, prompt, model=None, schema=None, **kwargs):
        return json.dumps({"solution": {"score": 90, "confidence": 0.9, "reasoning": "ok"}})

    monkeypatch.setattr(GradingService, "_generate", fake_bad_generate)
    with pytest.raises(GradingUnavailable, match="dual grading response"):
        await svc.grade_with_escalation(
            front="Write percentage",
            back="return (p * 100) / t;",
            user_answer="return (p * 100) / t;",
            profile="math_code",
            card_type="basic",
            test_code="test('zero', () => {});",
            grade_scope="solution_and_tests",
        )
