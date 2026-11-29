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


async def _create_code_card(auth_client, *, back: str, starter_code: str = "", starter_tests: str = "", reference_tests: str = "", test_cases: list | None = None):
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
        if kwargs.get("grade_scope") == "tests":
            return {
                "score": 35,
                "grade": "again",
                "confidence": 0.9,
                "matched_points": ["Tested one happy path"],
                "missed_points": ["Missing lower/upper bounds"],
                "reasoning": "Missing boundary checks.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            }
        return {
            "score": 95,
            "grade": "easy",
            "confidence": 0.96,
            "matched_points": ["Correct clamp logic"],
            "missed_points": [],
            "reasoning": "Exact solution logic.",
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(review_router.GradingService, "grade_with_escalation", fake_grade, raising=True)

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

    assert [c.get("grade_scope") for c in calls] == ["solution", "tests"]
    assert data["solution_score"] == 95
    assert data["solution_grade"] == "easy"
    assert data["solution_reasoning"] == "Exact solution logic."
    assert data["tests_score"] == 35
    assert data["tests_grade"] == "again"
    assert data["tests_reasoning"] == "Missing boundary checks."
    assert data["tests_skipped_reason"] is None
    assert data["score"] == 65
    assert data["suggested_grade"] == "hard"


@pytest.mark.asyncio
async def test_unchanged_starter_tests_skips_test_grading_without_penalizing_solution(auth_client, monkeypatch):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        return {
            "score": 92,
            "grade": "easy",
            "confidence": 0.95,
            "matched_points": ["Correct implementation"],
            "missed_points": [],
            "reasoning": "Clean solution.",
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(review_router.GradingService, "grade_with_escalation", fake_grade, raising=True)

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

    assert len(calls) == 1
    assert calls[0].get("grade_scope") == "solution"
    assert data["solution_score"] == 92
    assert data["solution_grade"] == "easy"
    assert data["tests_score"] is None
    assert data["tests_grade"] is None
    assert data["tests_skipped_reason"] == "unchanged_starter"
    assert data["score"] == 92
    assert data["suggested_grade"] == "easy"


@pytest.mark.asyncio
async def test_editing_tests_invalidates_cache_and_grade_target_isolates_axes(auth_client, monkeypatch):
    calls: list[dict] = []

    async def fake_grade(self, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("grade_scope") == "tests":
            return {
                "score": 88 if "boundary" in (kwargs.get("test_code") or "") else 40,
                "grade": "good" if "boundary" in (kwargs.get("test_code") or "") else "hard",
                "confidence": 0.9,
                "matched_points": [],
                "missed_points": [],
                "reasoning": "Test evaluation.",
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            }
        return {
            "score": 90,
            "grade": "easy",
            "confidence": 0.95,
            "matched_points": [],
            "missed_points": [],
            "reasoning": "Sol evaluation.",
            "model_used": "qwen2.5-coder:7b",
            "escalated": False,
        }

    monkeypatch.setattr(review_router.GradingService, "grade_with_escalation", fake_grade, raising=True)

    card_id = await _create_code_card(
        auth_client,
        back="export function clamp(v: number, lo: number, hi: number): number { return v; }",
        reference_tests="test('boundary', checkExpect(() => clamp(0, 0, 10), 0));",
    )

    r1 = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={"typed_answer": "sol", "test_code": "test('v1', () => {});", "latency_ms": 800, "grade_target": "tests"},
    )
    assert r1.status_code == 200
    assert r1.json()["tests_score"] == 40
    assert r1.json()["solution_score"] is None

    # Updating test_code with same typed_answer must NOT hit stale cache
    r2 = await auth_client.post(
        f"/api/review/{card_id}/answer",
        json={"typed_answer": "sol", "test_code": "test('boundary', () => {});", "latency_ms": 800, "grade_target": "tests"},
    )
    assert r2.status_code == 200
    assert r2.json()["cached"] is False
    assert r2.json()["tests_score"] == 88
    assert r2.json()["tests_grade"] == "good"
    assert [c.get("grade_scope") for c in calls] == ["tests", "tests"]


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

    monkeypatch.setattr(review_router.GradingService, "grade_with_escalation", fake_grade, raising=True)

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
