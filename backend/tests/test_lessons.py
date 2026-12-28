"""Learn & Practice — teach from the card's citations before testing recall.

The property that matters most: a lesson is only ever offered when there is a
real source behind it. The user reads a lesson *because* they don't know the
material, which is the worst possible moment to hand them a fabrication.
"""

from __future__ import annotations

import io

MARKDOWN = """# Balance Sheet Recessions

## The Behavioral Shift

During such a recession the private sector shifts from profit maximization to
debt minimization. Instead of maximizing profit, businesses and households
prioritize paying down debt and repairing their balance sheets.
"""


async def _card_with_citation(client) -> tuple[str, str]:
    """(card_id, deck_id) for a card carrying a real document citation."""
    doc = (
        await client.post(
            "/api/documents",
            files={"file": ("notes.md", io.BytesIO(MARKDOWN.encode()), "text/markdown")},
        )
    ).json()
    extracts = (await client.get(f"/api/sources/{doc['source_id']}/extracts")).json()
    cited = next(e for e in extracts if e["locator"] == "The Behavioral Shift")

    accepted = (
        await client.post(
            f"/api/documents/{doc['source_id']}/accept-deck",
            json={
                "deck": "Macro",
                "cards": [
                    {
                        "kind": "qa",
                        "front": "What replaces profit maximization after a bubble bursts?",
                        "back": "Debt minimization.",
                        "quote": "shifts from profit maximization to debt minimization",
                        "quote_verified": True,
                        "locator": cited["locator"],
                        "extract_id": cited["id"],
                    }
                ],
            },
        )
    ).json()
    cards = (await client.get(f"/api/cards?deck_id={accepted['deck_id']}")).json()
    return cards[0]["id"], accepted["deck_id"]


async def _plain_card(client) -> str:
    """A hand-made card with no citations behind it."""
    deck_id = (await client.post("/api/decks", json={"name": "Plain"})).json()["id"]
    note = (
        await client.post(
            "/api/notes",
            json={
                "deck_id": deck_id,
                "template_kind": "basic",
                "field_values": {"Front": "2 + 2?", "Back": "4"},
            },
        )
    ).json()
    return note["cards"][0]["id"]


class TestRequiresCitations:
    async def test_a_card_with_no_source_is_not_teachable(self, auth_client):
        card_id = await _plain_card(auth_client)
        resp = await auth_client.get(f"/api/review/{card_id}/lesson")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["available"] is False
        assert body["reason"] == "no_citations"
        assert body["body"] == ""
        assert body["citations"] == []

    async def test_a_cited_card_is_teachable(self, auth_client):
        card_id, _ = await _card_with_citation(auth_client)
        body = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()
        assert body["available"] is True
        assert len(body["citations"]) == 1
        assert body["citations"][0]["locator"] == "The Behavioral Shift"


class TestSourceFallback:
    async def test_without_consent_the_passage_itself_is_the_lesson(self, auth_client):
        """No key is a full path, not an error — you still get something to
        read, just labelled as the raw source rather than a written lesson."""
        card_id, _ = await _card_with_citation(auth_client)
        body = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()

        assert body["available"] is True
        assert body["reason"] == "consent_not_given"
        assert body["generated"] is False
        assert body["model_used"] is None
        assert "debt minimization" in body["body"]
        assert body["key_points"] == []

    async def test_the_fallback_is_not_cached(self, auth_client, monkeypatch):
        """Adding a key later must produce a real lesson, not replay the
        stand-in forever."""
        card_id, _ = await _card_with_citation(auth_client)
        first = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()
        assert first["generated"] is False

        import app.services.lesson_service as svc

        async def fake_lesson(self, **kwargs):
            return {"lesson": "Written lesson.", "key_points": ["a point"]}

        monkeypatch.setattr(svc.GradingService, "generate_lesson", fake_lesson)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        second = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()
        assert second["generated"] is True
        assert second["body"] == "Written lesson."


class TestGeneration:
    async def test_lesson_is_generated_then_cached(self, auth_client, monkeypatch):
        import app.services.lesson_service as svc

        calls = {"n": 0}
        seen: dict = {}

        async def fake_lesson(self, **kwargs):
            calls["n"] += 1
            seen.update(kwargs)
            return {
                "lesson": "When a bubble bursts, firms switch to paying down debt.",
                "key_points": ["Profit maximization gives way to debt minimization"],
            }

        monkeypatch.setattr(svc.GradingService, "generate_lesson", fake_lesson)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        card_id, _ = await _card_with_citation(auth_client)
        first = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()

        assert first["available"] is True
        assert first["generated"] is True
        assert first["cached"] is False
        assert first["body"].startswith("When a bubble bursts")
        assert first["key_points"] == ["Profit maximization gives way to debt minimization"]

        # The model teaches from the surrounding passage, not the answer-span
        # quote — a quote is too narrow to explain anything.
        assert any("prioritize paying down debt" in p for p in seen["passages"])

        second = (await auth_client.get(f"/api/review/{card_id}/lesson")).json()
        assert second["cached"] is True
        assert second["body"] == first["body"]
        assert calls["n"] == 1, "a cached lesson must not re-hit the model"

    async def test_generation_failure_raises_503_without_fallback(self, auth_client, monkeypatch):
        import app.services.lesson_service as svc
        from app.services.grading_service import GradingUnavailable

        async def boom(self, **kwargs):
            raise GradingUnavailable("429 quota exceeded")

        monkeypatch.setattr(svc.GradingService, "generate_lesson", boom)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        card_id, _ = await _card_with_citation(auth_client)
        resp = await auth_client.get(f"/api/review/{card_id}/lesson")

        assert resp.status_code == 503, resp.text
        assert "quota" in resp.json()["detail"]


class TestLessonPrompt:
    def test_prompt_forbids_going_beyond_the_passages(self):
        from app.services.grading_profiles import LESSON_PROMPT

        prompt = LESSON_PROMPT.format(
            front="q", back="a", passages="some source text", max_words=380
        )
        lowered = prompt.lower()
        assert "only the source passage" in lowered
        assert "do not add" in lowered
        # The answer belongs in the lesson: the student reads it, then recalls it.
        assert "do include the answer" in lowered

    def test_prompts_enforce_socratic_parsimony_without_margin_notes(self):
        from app.services.grading_profiles import (
            CARD_GEN_PROMPT,
            DOC_CARD_GEN_PROMPT,
            LESSON_DIFFICULTY_GUIDES,
            LESSON_PROMPT,
        )

        formatted_prompts = [
            CARD_GEN_PROMPT.format(passage="Sample passage.", max_cards=3),
            DOC_CARD_GEN_PROMPT.format(
                passage="Sample passage.", max_cards=3, locator="Ch. 1"
            ),
            LESSON_PROMPT.format(
                front="q", back="a", passages="Sample passage.", max_words=380
            ),
        ]
        for prompt in formatted_prompts:
            assert "Core idea." in prompt
            assert "### ...?" in prompt
            assert "Answer first" in prompt
            assert "45 prose words" in prompt
            assert "Think it through:" in prompt
            assert "NO margin notes" in prompt
            assert "NO margin definitions" in prompt

        for tier in ("easy", "medium", "hard"):
            guide = LESSON_DIFFICULTY_GUIDES[tier]
            assert "Core idea." in guide
            assert "Think it through:" in guide
            assert "45+" in guide

    async def test_generate_lesson_refuses_with_no_passages(self):
        import pytest

        from app.services.grading_service import GradingService, GradingUnavailable

        with pytest.raises(GradingUnavailable, match="no source passages"):
            await GradingService().generate_lesson("q", "a", [])


class TestTenantIsolation:
    async def test_another_users_card_lesson_is_not_reachable(self, client):
        import uuid

        async def register() -> str:
            email = f"lesson-{uuid.uuid4().hex[:8]}@example.com"
            resp = await client.post(
                "/api/auth/register", json={"email": email, "password": "hunter2hunter2"}
            )
            return resp.json()["access_token"]

        alice, bob = await register(), await register()

        client.headers["Authorization"] = f"Bearer {alice}"
        card_id, _ = await _card_with_citation(client)

        client.headers["Authorization"] = f"Bearer {bob}"
        assert (await client.get(f"/api/review/{card_id}/lesson")).status_code == 404


class TestKeyPointsRobustness:
    async def test_generate_lesson_enriches_sparse_key_points(self, monkeypatch):
        import json

        from app.services.grading_service import GradingService

        calls: list[str] = []

        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                return json.dumps(
                    {
                        "lesson": "El Islam respetaba otras religiones a cambio de tributos. Los muladíes se convirtieron y los mozárabes mantuvieron su fe.",
                        "key_points": ["El Islam permitía otras religiones a cambio de tributos."],
                    }
                )
            return json.dumps(
                {
                    "key_points": [
                        "El Islam respetaba otras religiones a cambio de tributos.",
                        "Muladíes: hispanovisigodos convertidos al Islam por ventajas y cultura superior.",
                        "Mozárabes: cristianos arabizados con libertad religiosa.",
                        "Judíos: perseguidos con los visigodos, integrados en Al-Ándalus (siglo X de oro).",
                    ]
                }
            )

        monkeypatch.setattr(GradingService, "_generate", fake_generate)
        svc = GradingService("qwen3.5:9b")
        out = await svc.generate_lesson(
            front="ENSAYO: Explica la convivencia religiosa en Al-Ándalus",
            back="Introducción: tributos\nPárrafo 1: muladíes\nPárrafo 2: mozárabes\nPárrafo 3: judíos",
            passages=["Respecto por la pluralidad religiosa."],
        )
        assert len(calls) == 2
        assert len(out["key_points"]) == 4

    async def test_generate_lesson_deterministic_fallback_when_retry_still_sparse(self, monkeypatch):
        import json

        from app.services.grading_service import GradingService

        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            return json.dumps(
                {
                    "lesson": "Resumen breve de la convivencia.",
                    "key_points": ["Solo un punto."],
                }
            )

        monkeypatch.setattr(GradingService, "_generate", fake_generate)
        svc = GradingService("qwen3.5:9b")
        out = await svc.generate_lesson(
            front="Pregunta",
            back="├── Rama uno: primer concepto clave\n├── Rama dos: segundo concepto clave\n└── Rama tres: tercer concepto clave",
            passages=["Texto fuente."],
        )
        assert len(out["key_points"]) >= 3

    async def test_generate_lesson_retries_when_spanish_card_gets_english_response(self, monkeypatch):
        import json

        from app.services.grading_service import GradingService

        calls: list[str] = []

        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                return json.dumps(
                    {
                        "lesson": "To compare both monuments, first note that both use the horseshoe arch and columns.",
                        "key_points": [
                            "Both monuments use the horseshoe arch and columns.",
                            "The Visigothic church has bare stone walls while the mosque uses mosaic.",
                            "The Generalife capital features fine filigree and Arabic script.",
                        ],
                    }
                )
            return json.dumps(
                {
                    "lesson": "Para comparar ambos monumentos, observa que tanto San Juan de Baños como el Mihrab de Córdoba emplean el arco de herradura sobre columnas.",
                    "key_points": [
                        "Ambos monumentos emplean el arco de herradura sobre columnas.",
                        "San Juan de Baños muestra piedra desnuda mientras que Córdoba añade mosaico y alfiz.",
                        "El capitel del Generalife presenta lacerías y caligrafía árabe.",
                    ],
                }
            )

        monkeypatch.setattr(GradingService, "_generate", fake_generate)
        svc = GradingService("qwen3.5:9b")
        out = await svc.generate_lesson(
            front="COMPARAR (Imagen): Mihrab de Córdoba frente a San Juan de Baños de Cerrato.",
            back="Semejanza: ambos usan el arco de herradura sobre columnas. Diferencia: piedra austera frente a mosaico polícromo y alfiz.",
            passages=["Tanto el Mihrab de Córdoba como San Juan de Baños emplean el arco de herradura."],
        )
        assert len(calls) == 2
        assert "CORRECCIÓN OBLIGATORIA DE IDIOMA" in calls[1]
        assert out["lesson"].startswith("Para comparar ambos monumentos")
        assert all("arquitectura" in kp or "arco" in kp or "San Juan" in kp or "Generalife" in kp for kp in out["key_points"])


class TestPreseededGeneratedLessons:
    def test_generation_prompts_require_socratic_lesson_and_key_points(self):
        from app.services.grading_profiles import CARD_GEN_PROMPT, DOC_CARD_GEN_PROMPT

        for prompt in (CARD_GEN_PROMPT, DOC_CARD_GEN_PROMPT):
            assert '"socratic_lesson"' in prompt
            assert '"key_points"' in prompt

    def test_normalize_generated_card_preserves_socratic_lesson_and_key_points(self):
        from app.services.grading_service import _normalize_generated_card

        item = _normalize_generated_card(
            {
                "kind": "qa",
                "front": "Why use an invariant?",
                "back": "To keep state valid.",
                "socratic_lesson": "  Think about invalid states. Ask yourself: what breaks first?  ",
                "key_points": ["  First rule  ", "", "Second rule"],
            }
        )
        assert item["socratic_lesson"] == "Think about invalid states. Ask yourself: what breaks first?"
        assert item["key_points"] == ["First rule", "Second rule"]

        alias_item = _normalize_generated_card(
            {
                "kind": "qa",
                "front": "Q?",
                "back": "A.",
                "lesson": "Lesson via alias.",
                "key_points": ["Point 1"],
            }
        )
        assert alias_item["socratic_lesson"] == "Lesson via alias."
        assert alias_item["key_points"] == ["Point 1"]

    async def test_accept_deck_persists_preseeded_lesson_served_without_llm(self, auth_client, monkeypatch):
        from app.services.grading_service import GradingService

        async def boom(self, *args, **kwargs):
            raise AssertionError("generate_lesson should not be called for preseeded lessons")

        monkeypatch.setattr(GradingService, "generate_lesson", boom)

        doc = (
            await auth_client.post(
                "/api/documents",
                files={"file": ("notes.md", io.BytesIO(MARKDOWN.encode()), "text/markdown")},
            )
        ).json()
        extracts = (await auth_client.get(f"/api/sources/{doc['source_id']}/extracts")).json()
        cited = next(e for e in extracts if e["locator"] == "The Behavioral Shift")

        accepted = (
            await auth_client.post(
                f"/api/documents/{doc['source_id']}/accept-deck",
                json={
                    "deck": "Macro Preseeded",
                    "cards": [
                        {
                            "kind": "qa",
                            "front": "What replaces profit maximization after a bubble bursts?",
                            "back": "Debt minimization.",
                            "quote": "shifts from profit maximization to debt minimization",
                            "quote_verified": True,
                            "locator": cited["locator"],
                            "extract_id": cited["id"],
                            "socratic_lesson": "Consider why firms stop chasing profit when balance sheets break.\n\nAsk yourself: what takes priority instead?",
                            "key_points": [
                                "Private sector shifts from profit maximization to debt minimization.",
                                "Paying down debt takes priority over expansion.",
                                "Balance sheet repair drives deleveraging.",
                            ],
                        }
                    ],
                },
            )
        ).json()
        cards = (await auth_client.get(f"/api/cards?deck_id={accepted['deck_id']}")).json()
        resp = await auth_client.get(f"/api/review/{cards[0]['id']}/lesson")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["available"] is True
        assert body["generated"] is True
        assert body["cached"] is True
        assert body["model_used"] == "preseeded"
        assert "balance sheets break" in body["body"]
        assert len(body["key_points"]) == 3

    async def test_accept_cards_persists_preseeded_lesson_served_without_llm(self, auth_client, monkeypatch):
        from app.services.grading_service import GradingService

        async def boom(self, *args, **kwargs):
            raise AssertionError("generate_lesson should not be called for preseeded lessons")

        monkeypatch.setattr(GradingService, "generate_lesson", boom)

        deck_id = (await auth_client.post("/api/decks", json={"name": "IR Preseeded"})).json()["id"]
        src = (
            await auth_client.post(
                "/api/sources",
                json={"title": "Recessions", "raw_text": MARKDOWN},
            )
        ).json()
        extracts = (await auth_client.get(f"/api/sources/{src['id']}/extracts")).json()
        resp = await auth_client.post(
            f"/api/extracts/{extracts[0]['id']}/accept-cards",
            json={
                "deck_id": deck_id,
                "cards": [
                    {
                        "kind": "qa",
                        "front": "Why does monetary policy lose traction in a balance-sheet recession?",
                        "back": "Debt minimization replaces borrowing.",
                        "socratic_lesson": "Think about who borrows when rates fall.\n\nAsk yourself: what happens if firms only want to pay down debt?",
                        "key_points": [
                            "Households and firms prioritize debt repayment.",
                            "Lower rates fail to stimulate borrowing when balance sheets are underwater.",
                            "Focus shifts from profit maximization to debt minimization.",
                        ],
                    }
                ],
            },
        )
        assert resp.status_code == 201, resp.text
        cards = (await auth_client.get(f"/api/cards?deck_id={deck_id}")).json()
        lesson_resp = await auth_client.get(f"/api/review/{cards[0]['id']}/lesson")
        assert lesson_resp.status_code == 200, lesson_resp.text
        lesson_body = lesson_resp.json()
        assert lesson_body["available"] is True
        assert lesson_body["cached"] is True
        assert lesson_body["model_used"] == "preseeded"
        assert "who borrows when rates fall" in lesson_body["body"]
        assert len(lesson_body["key_points"]) == 3

    async def test_three_tier_lessons_preseeded_and_regenerated_independently(
        self, auth_client, client, monkeypatch
    ):
        import app.services.lesson_service as svc

        calls: list[str] = []

        async def fake_generate(self, **kwargs):
            diff = kwargs.get("difficulty", "medium")
            calls.append(diff)
            return {
                "lesson": f"Fresh regenerated {diff} explanation.",
                "key_points": [f"{diff} takeaway 1", f"{diff} takeaway 2", f"{diff} takeaway 3"],
            }

        monkeypatch.setattr(svc.GradingService, "generate_lesson", fake_generate)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        # 1. Import JSON card carrying all 3 preseeded tiers (easy, medium, hard)
        imp = await auth_client.post(
            "/api/import/json",
            json={
                "deck": "Three Tier Deck",
                "notes": [
                    {
                        "front": "What does clamp(v, min, max) return?",
                        "back": "min if v < min, max if v > max, else v.",
                        "quote": "Clamp restricts a value to [min, max].",
                        "socratic_lessons": {
                            "easy": {
                                "lesson": "Think of clamp like bumper rails in bowling.\n\nAsk yourself: what if v is below min?",
                                "key_points": ["Below min -> min", "Above max -> max", "Inside -> v"],
                            },
                            "medium": {
                                "lesson": "Clamp enforces the closed interval [min, max].\n\nAsk yourself: what if min === max?",
                                "key_points": ["Closed bounds [min, max]", "Handles min === max", "Pure function"],
                            },
                            "hard": {
                                "lesson": "Check precondition min <= max and IEEE -0/NaN edge behavior.\n\nAsk yourself: what happens if min > max?",
                                "key_points": ["Precondition min <= max", "Boundary equality", "Parameter swap mutant"],
                            },
                        },
                    }
                ],
            },
        )
        assert imp.status_code == 201, imp.text
        deck_id = imp.json()["deck_id"]
        cards = (await auth_client.get(f"/api/cards?deck_id={deck_id}")).json()
        card_id = cards[0]["id"]

        # 2. All 3 tiers serve from cache with ZERO LLM calls
        for tier, expected_snip in [
            ("easy", "bumper rails"),
            ("medium", "closed interval"),
            ("hard", "IEEE -0/NaN"),
        ]:
            r = await auth_client.get(f"/api/review/{card_id}/lesson?difficulty={tier}")
            assert r.status_code == 200, r.text
            data = r.json()
            assert data["cached"] is True
            assert data["difficulty"] == tier
            assert data["available_difficulties"] == ["easy", "medium", "hard"]
            assert expected_snip in data["body"]
        assert calls == []

        # 3. Regenerating hard returns an ephemeral view without overwriting the default
        regen = await auth_client.post(
            f"/api/review/{card_id}/lesson/regenerate",
            json={"difficulty": "hard"},
        )
        assert regen.status_code == 200, regen.text
        rdata = regen.json()
        assert rdata["cached"] is False
        assert rdata["is_temporary"] is True
        assert rdata["difficulty"] == "hard"
        assert "Fresh regenerated hard explanation." in rdata["body"]
        assert "bumper rails" in rdata["variants"]["easy"]["body"]
        assert "closed interval" in rdata["variants"]["medium"]["body"]
        assert calls == ["hard"]

        # Re-entering the card later restores the untouched default hard lesson without calling LLM
        reenter = await auth_client.get(f"/api/review/{card_id}/lesson?difficulty=hard")
        assert reenter.status_code == 200, reenter.text
        reenter_data = reenter.json()
        assert reenter_data["cached"] is True
        assert reenter_data["is_temporary"] is False
        assert "IEEE -0/NaN" in reenter_data["body"]
        assert calls == ["hard"]

        # 4. Tenant isolation: stranger gets 404 on regenerate
        stranger = await client.post(
            "/api/auth/register",
            json={"email": "stranger-lesson@example.com", "password": "hunter2hunter2"},
        )
        assert stranger.status_code == 201
        headers = {"Authorization": f"Bearer {stranger.json()['access_token']}"}
        denied = await client.post(
            f"/api/review/{card_id}/lesson/regenerate",
            json={"difficulty": "easy"},
            headers=headers,
        )
        assert denied.status_code == 404

