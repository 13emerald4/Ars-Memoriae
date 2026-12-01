"""Tests for orthogonal Grading Standards (Jane Street Socratic & Custom Rubrics)."""

from __future__ import annotations

import types
import uuid

import pytest
from sqlalchemy import select

import app.routers.review as review_router
from app.db import SessionLocal
from app.models import ReviewLog
from app.services.grading_profiles import (
    GRADING_STANDARD_CUSTOM,
    GRADING_STANDARD_JANE_STREET,
    GRADING_STANDARD_STANDARD,
    JANE_STREET_SOCRATIC_RUBRIC,
    build_prompt,
    resolve_grading_rubric,
    rubric_fingerprint,
)
from app.services.grading_service import GradingService, _normalize_result
from app.services.review_service import grading_cache_key


class TestPromptAndRubricResolution:
    def test_build_prompt_injects_rubric_across_profiles_and_preserves_default(self):
        custom = "Always verify tight upper bounds."
        for profile in ("short_answer", "conceptual", "math_code"):
            plain = build_prompt(
                profile,
                front="What is binary search complexity?",
                back="O(log n)",
                user_answer="O(log n)",
                card_type="basic",
            )
            assert "<grading_rubric>" not in plain

            with_rubric = build_prompt(
                profile,
                front="What is binary search complexity?",
                back="O(log n)",
                user_answer="O(log n)",
                card_type="basic",
                custom_rubric=custom,
            )
            assert "<grading_rubric>\nAlways verify tight upper bounds.\n</grading_rubric>" in with_rubric

        sol_prompt = build_prompt(
            "math_code",
            front="Implement f",
            back="export function f() { return 1; }",
            user_answer="export function f() { return 1; }",
            card_type="basic",
            grade_scope="solution",
            custom_rubric=JANE_STREET_SOCRATIC_RUBRIC,
        )
        assert "<grading_rubric>" in sol_prompt
        assert "Anti-Hand-Wave Strictness" in sol_prompt

        test_prompt = build_prompt(
            "math_code",
            front="Test f",
            back="return 1;",
            user_answer="test('f', () => {})",
            card_type="basic",
            test_code="test('f', () => {})",
            grade_scope="tests",
            reference_tests="test('f', checkExpect(() => f(), 1));",
            custom_rubric=JANE_STREET_SOCRATIC_RUBRIC,
        )
        assert "<grading_rubric>" in test_prompt
        assert "Spec-Bounded Fairness" in test_prompt

    def test_resolve_grading_rubric_precedence_and_fingerprint(self):
        u = types.SimpleNamespace(grading_standard="standard", grading_rubric=None)
        assert resolve_grading_rubric(u) == ("standard", "")
        assert rubric_fingerprint("standard", "") == ""
        assert grading_cache_key("ans", None, code_card=False) == grading_cache_key(
            "ans", None, code_card=False, rubric_signature=""
        )

        u.grading_standard = GRADING_STANDARD_JANE_STREET
        std, txt = resolve_grading_rubric(u)
        assert std == "jane_street_socratic"
        assert "Anti-Hand-Wave Strictness" in txt
        assert "Spec-Bounded Fairness" in txt
        assert rubric_fingerprint(std, txt).startswith("jane_street_socratic:")

        # User custom layered on Jane Street
        u.grading_rubric = "Reject hand-wavy proofs."
        std, txt = resolve_grading_rubric(u)
        assert "Anti-Hand-Wave Strictness" in txt
        assert "Reject hand-wavy proofs." in txt

        # Deck rubric override alone keeps user's standard
        d = types.SimpleNamespace(grading_standard_override=None, grading_rubric_override="Deck rule")
        std, txt = resolve_grading_rubric(u, d)
        assert std == "jane_street_socratic"
        assert "Anti-Hand-Wave Strictness" in txt
        assert "Deck rule" in txt
        assert "Reject hand-wavy proofs." not in txt

        # Deck standard override takes full precedence
        d.grading_standard_override = GRADING_STANDARD_CUSTOM
        std, txt = resolve_grading_rubric(u, d)
        assert std == "custom"
        assert txt == "Deck rule"

        # Deck overriding back to standard clears Jane Street preset
        d.grading_standard_override = GRADING_STANDARD_STANDARD
        d.grading_rubric_override = None
        assert resolve_grading_rubric(u, d) == ("standard", "")

        # Clearing deck overrides falls back to user
        d.grading_standard_override = None
        std, txt = resolve_grading_rubric(u, d)
        assert std == "jane_street_socratic"
        assert "Reject hand-wavy proofs." in txt

    def test_normalize_result_handles_socratic_followup(self):
        assert _normalize_result({"score": 80, "confidence": 0.9, "reasoning": "ok"})["socratic_followup"] is None
        assert (
            _normalize_result(
                {"score": 80, "confidence": 0.9, "reasoning": "ok", "socratic_followup": "null"}
            )["socratic_followup"]
            is None
        )
        assert (
            _normalize_result(
                {
                    "score": 85,
                    "confidence": 0.9,
                    "reasoning": "ok",
                    "socratic_followup": "What happens if total is negative?",
                }
            )["socratic_followup"]
            == "What happens if total is negative?"
        )


async def _create_conceptual_card(auth_client, *, deck_name: str = "Rubric Deck") -> tuple[str, str]:
    deck = (await auth_client.post("/api/decks", json={"name": deck_name})).json()
    note_types = (await auth_client.get("/api/note-types")).json()
    conceptual_nt = next(nt for nt in note_types if nt["grading_profile"] == "conceptual")
    note = await auth_client.post(
        "/api/notes",
        json={
            "deck_id": deck["id"],
            "note_type_id": conceptual_nt["id"],
            "field_values": {
                "Front": "Why does hash table lookup degrade to O(n) in the worst case?",
                "Back": "All keys can collide into the same bucket, forming a chain or probe sequence of length n.",
            },
        },
    )
    assert note.status_code == 201, note.text
    return deck["id"], note.json()["cards"][0]["id"]


class TestGradingRubricsEndpointsAndFlow:
    @pytest.mark.asyncio
    async def test_settings_and_deck_override_crud(self, auth_client):
        presets_resp = await auth_client.get("/api/grading-standards")
        assert presets_resp.status_code == 200
        presets = presets_resp.json()
        assert [p["id"] for p in presets] == ["standard", "jane_street_socratic", "custom"]
        js_preset = next(p for p in presets if p["id"] == "jane_street_socratic")
        assert "Spec-Bounded Fairness" in js_preset["rubric_text"]
        assert "Anti-Hand-Wave Strictness" in js_preset["rubric_text"]

        # Update user grading standard + custom rubric
        me_upd = await auth_client.patch(
            "/api/me",
            json={
                "grading_standard": "jane_street_socratic",
                "grading_rubric": "Require collision-chain explanation.",
            },
        )
        assert me_upd.status_code == 200
        assert me_upd.json()["grading_standard"] == "jane_street_socratic"
        assert me_upd.json()["grading_rubric"] == "Require collision-chain explanation."

        # Clear grading_rubric via null and reset standard
        me_clr = await auth_client.patch(
            "/api/me",
            json={"grading_standard": "standard", "grading_rubric": None},
        )
        assert me_clr.status_code == 200
        assert me_clr.json()["grading_standard"] == "standard"
        assert me_clr.json()["grading_rubric"] is None

        # Deck override CRUD
        deck = (
            await auth_client.post(
                "/api/decks",
                json={
                    "name": "Quant Interviews",
                    "grading_standard_override": "jane_street_socratic",
                    "grading_rubric_override": "Verify invariant on empty input.",
                },
            )
        ).json()
        assert deck["grading_standard_override"] == "jane_street_socratic"
        assert deck["grading_rubric_override"] == "Verify invariant on empty input."

        deck_clr = (
            await auth_client.patch(
                f"/api/decks/{deck['id']}",
                json={"grading_standard_override": None, "grading_rubric_override": None},
            )
        ).json()
        assert deck_clr["grading_standard_override"] is None
        assert deck_clr["grading_rubric_override"] is None

    @pytest.mark.asyncio
    async def test_rubric_switch_invalidates_cache_deck_override_wins_and_confirm_logs(
        self, auth_client, monkeypatch
    ):
        await auth_client.patch(
            "/api/me",
            json={"llm_grading_consent": True, "grading_standard": "standard", "grading_rubric": None},
        )
        deck_id, card_id = await _create_conceptual_card(auth_client)

        calls: list[dict] = []

        async def fake_grade_with_escalation(self, *args, **kwargs):
            calls.append(dict(kwargs))
            is_js = "Anti-Hand-Wave Strictness" in (kwargs.get("custom_rubric") or "")
            return {
                "score": 58 if is_js else 85,
                "grade": "hard" if is_js else "good",
                "confidence": 0.92,
                "matched_points": ["Mentions collisions"],
                "missed_points": ["Did not explain chain traversal"] if is_js else [],
                "overlooked_phrases": [],
                "weaknesses": ["Hand-waves collision resolution impact"] if is_js else [],
                "improvements": [],
                "persistent_weaknesses": [],
                "reasoning": (
                    "Named collisions without tracing linear scan across the bucket."
                    if is_js
                    else "Covers collisions."
                ),
                "socratic_followup": (
                    "What happens to probe length if every key hashes to slot 0?" if is_js else None
                ),
                "model_used": "qwen2.5-coder:7b",
                "escalated": False,
            }

        monkeypatch.setattr(
            review_router.GradingService,
            "grade_with_escalation",
            fake_grade_with_escalation,
            raising=True,
        )

        # 1. Submit under Standard -> omits custom_rubric, returns grading_standard="standard"
        r1 = await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "Because of collisions.", "latency_ms": 1200},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["score"] == 85
        assert d1["grading_standard"] == "standard"
        assert d1["socratic_followup"] is None
        assert "custom_rubric" not in calls[-1]

        # 2. Switch user to Jane Street Socratic -> must NOT hit Standard cache
        await auth_client.patch("/api/me", json={"grading_standard": "jane_street_socratic"})
        r2 = await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "Because of collisions.", "latency_ms": 1200},
        )
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["cached"] is False
        assert d2["score"] == 58
        assert d2["grading_standard"] == "jane_street_socratic"
        assert d2["socratic_followup"] == "What happens to probe length if every key hashes to slot 0?"
        assert "Anti-Hand-Wave Strictness" in calls[-1]["custom_rubric"]

        # 3. Confirm under Jane Street Socratic -> finds rubric-keyed GradingCache row for ReviewLog
        conf = await auth_client.post(
            f"/api/review/{card_id}/confirm",
            json={
                "final_grade": "hard",
                "typed_answer": "Because of collisions.",
                "latency_ms": 1200,
                "overridden": False,
            },
        )
        assert conf.status_code == 200, conf.text
        async with SessionLocal() as db:
            log_row = await db.scalar(
                select(ReviewLog).where(ReviewLog.card_id == uuid.UUID(card_id))
            )
            assert log_row is not None
            assert log_row.llm_grade == "hard"
            assert "linear scan" in (log_row.llm_reasoning or "")

        # 4. Deck override back to standard overrides user's jane_street_socratic
        await auth_client.patch(
            f"/api/decks/{deck_id}",
            json={"grading_standard_override": "standard"},
        )
        r3 = await auth_client.post(
            f"/api/review/{card_id}/answer",
            json={"typed_answer": "Because of collisions.", "latency_ms": 1200},
        )
        assert r3.status_code == 200, r3.text
        d3 = r3.json()
        # Hits the standard cache bucket directly
        assert d3["cached"] is True
        assert d3["score"] == 85
        assert d3["grading_standard"] == "standard"

    @pytest.mark.asyncio
    async def test_discuss_endpoint_and_service_receive_effective_rubric(self, auth_client, monkeypatch):
        await auth_client.patch(
            "/api/me",
            json={
                "llm_grading_consent": True,
                "grading_standard": "jane_street_socratic",
                "grading_rubric": "Check asymptotic argument.",
            },
        )
        _, card_id = await _create_conceptual_card(auth_client, deck_name="Discuss Rubric Deck")

        captured: dict = {}

        async def fake_discuss(self, **kwargs):
            captured.update(kwargs)
            return {"reply": "Your claim skips why collisions cost O(n).", "model_used": "qwen2.5-coder:7b"}

        monkeypatch.setattr(
            review_router.GradingService, "discuss_graded_answer", fake_discuss, raising=True
        )

        resp = await auth_client.post(
            f"/api/review/{card_id}/discuss",
            json={
                "question": "If all hashes go to slot 0, the linked list has length n.",
                "history": [
                    {"role": "assistant", "text": "What happens if every key hashes to slot 0?"},
                ],
                "user_answer": "Collisions slow down lookup.",
            },
        )
        assert resp.status_code == 200
        assert "Anti-Hand-Wave Strictness" in captured["custom_rubric"]
        assert "Check asymptotic argument." in captured["custom_rubric"]

    @pytest.mark.asyncio
    async def test_discuss_service_injects_grading_rubric(self):
        prompt_holder: dict = {}

        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            prompt_holder["prompt"] = prompt
            return '{"reply": "Valid defense."}'

        svc = GradingService("qwen2.5-coder:7b")
        svc._generate = fake_generate.__get__(svc, GradingService)
        await svc.discuss_graded_answer(
            front="Front",
            back="Back",
            user_answer="Ans",
            question="Defense",
            custom_rubric="Require tight O(n) invariant.",
        )
        assert "<grading_rubric>\nRequire tight O(n) invariant.\n</grading_rubric>" in prompt_holder["prompt"]
