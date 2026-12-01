"""Post-grading interactive Q&A about a student's graded answer, tests, and score."""

from __future__ import annotations

import uuid

import pytest

import app.routers.review as review_router
from app.services.grading_service import GradingService


class TestDiscussGradedAnswerService:
    @pytest.mark.asyncio
    async def test_prompt_formats_xml_sections_history_grade_summary_and_spanish(self):
        captured: dict = {}

        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            captured["prompt"] = prompt
            captured["model"] = model
            return '{"reply": "Your second `test(...)` closed its parenthesis too early."}'

        svc = GradingService("qwen2.5-coder:7b")
        svc._generate = fake_generate.__get__(svc, GradingService)

        res = await svc.discuss_graded_answer(
            front="Implement `percentage(points, total)`",
            back="export function percentage(points: number, total: number): number { return (points * 100) / total; }",
            user_answer="export function percentage(points: number, total: number): number { return (points * 100) / total; }",
            question="Why did my unit tests fail?",
            history=[
                ("student", "Is my formula right?"),
                ("assistant", "Yes, `(points * 100) / total` multiplies before dividing."),
            ],
            reference_tests='test("swapped", checkExpect(() => percentage(35, 50), 70));',
            test_code='test("full"), checkExpect(() => percentage(21, 21, 100));',
            execution_summary="1/2 student tests passed.",
            grade_summary={
                "score": 45,
                "suggested_grade": "hard",
                "solution_score": 89,
                "tests_score": 0,
                "missed_points": ["Missing swapped parameter test"],
            },
        )
        assert "closed its parenthesis" in res["reply"]
        p = captured["prompt"]
        assert "<problem_spec>" in p
        assert "<reference_answer>" in p
        assert "<reference_tests>" in p
        assert "<student_answer>" in p
        assert "<student_tests>" in p
        assert "<execution_results>" in p
        assert "<grader_assessment>" in p
        assert "Overall Score: 45% (hard)" in p
        assert "Solution Score: 89%" in p
        assert "Tests Score: 0%" in p
        assert "Student: Is my formula right?" in p
        assert "Instructor: Yes, `(points * 100) / total` multiplies before dividing." in p
        assert "<student_question>\nWhy did my unit tests fail?\n</student_question>" in p

        # Spanish card triggers Spanish language directive
        await svc.discuss_graded_answer(
            front="¿Cuál es la diferencia entre el arte visigodo y el islámico?",
            back="La arquitectura visigoda usa sillares de piedra mientras que la islámica emplea arcos de herradura.",
            user_answer="Los visigodos usan piedra.",
            question="¿Qué faltó en mi respuesta?",
        )
        assert "100% in Spanish" in captured["prompt"]

    @pytest.mark.asyncio
    async def test_plain_text_fallback_when_model_skips_json(self):
        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            return "<think>checking</think>\n```markdown\nYou passed 21, 21, 100 to `percentage`, which takes only 2 arguments.\n```"

        svc = GradingService("qwen2.5-coder:7b")
        svc._generate = fake_generate.__get__(svc, GradingService)

        res = await svc.discuss_graded_answer(
            front="Implement percentage",
            back="return (points * 100) / total;",
            user_answer="return (points * 100) / total;",
            question="What is wrong on line 6?",
        )
        assert res["reply"] == "You passed 21, 21, 100 to `percentage`, which takes only 2 arguments."


async def _create_code_card(auth_client, *, consent: bool = True) -> str:
    await auth_client.patch("/api/me", json={"llm_grading_consent": consent})
    res = await auth_client.post(
        "/api/import/json",
        json={
            "deck": "Discuss Deck",
            "notes": [
                {
                    "kind": "code",
                    "title": "percentage",
                    "front": "Implement `percentage(points: number, total: number): number`",
                    "back": "export function percentage(points: number, total: number): number {\n  return (points * 100) / total;\n}",
                    "reference_tests": 'test("swapped", checkExpect(() => percentage(35, 50), 70));',
                    "language": "typescript",
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    deck_id = res.json()["deck_id"]
    cards = (await auth_client.get(f"/api/cards?deck_id={deck_id}")).json()
    return cards[0]["id"]


class TestDiscussEndpoint:
    @pytest.mark.asyncio
    async def test_degrades_without_consent(self, auth_client):
        card_id = await _create_code_card(auth_client, consent=False)
        resp = await auth_client.post(
            f"/api/review/{card_id}/discuss",
            json={"question": "Why did I get this score?"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["degraded"] is True
        assert data["degraded_reason"] == "consent_not_given"
        assert data["reply"] == ""

    @pytest.mark.asyncio
    async def test_multi_turn_discuss_passes_code_tests_and_grade_summary(self, auth_client, monkeypatch):
        captured: dict = {}

        async def fake_discuss(self, **kwargs):
            captured.update(kwargs)
            return {
                "reply": "Your solution logic is correct, but `test(...)` had a misplaced parenthesis before `checkExpect`.",
                "model_used": "qwen2.5-coder:7b",
            }

        monkeypatch.setattr(
            review_router.GradingService, "discuss_graded_answer", fake_discuss, raising=True
        )

        card_id = await _create_code_card(auth_client, consent=True)
        resp = await auth_client.post(
            f"/api/review/{card_id}/discuss",
            json={
                "question": "Why did tests get 0%?",
                "history": [
                    {"role": "student", "text": "Is my formula right?"},
                    {"role": "assistant", "text": "Yes, your formula is right."},
                ],
                "user_answer": "export function percentage(points: number, total: number): number { return (points * 100) / total; }",
                "test_code": 'test("full"), checkExpect(() => percentage(21, 21, 100));',
                "execution_summary": "0/1 passed",
                "grade_summary": {"score": 45, "solution_score": 89, "tests_score": 0},
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["degraded"] is False
        assert "misplaced parenthesis" in data["reply"]
        assert data["model_used"] == "qwen2.5-coder:7b"
        assert captured["question"] == "Why did tests get 0%?"
        assert captured["history"] == [
            ("student", "Is my formula right?"),
            ("assistant", "Yes, your formula is right."),
        ]
        assert "checkExpect(() => percentage(21, 21, 100))" in captured["test_code"]
        assert captured["reference_tests"] == 'test("swapped", checkExpect(() => percentage(35, 50), 70));'
        assert captured["grade_summary"]["tests_score"] == 0

    @pytest.mark.asyncio
    async def test_unknown_card_returns_404(self, auth_client):
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})
        resp = await auth_client.post(
            f"/api/review/{uuid.uuid4()}/discuss",
            json={"question": "Why?"},
        )
        assert resp.status_code == 404
