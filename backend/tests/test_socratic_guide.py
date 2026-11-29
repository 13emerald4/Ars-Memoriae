"""Socratic AI Guide: one diagnostic question at a time, never the answer.

Two layers get tested separately: the service method's answer-leak guard in
isolation (no transport, no HTTP), and the endpoint's consent gating the
same way test_grading.py exercises the grading path."""

from __future__ import annotations

from app.services.grading_service import GradingService


class TestLeakGuard:
    """§Socratic AI Guide's defense-in-depth: the prompt says never reveal the
    answer, but the reply is also checked, same as §4.3 cross-checks a grade."""

    @staticmethod
    def _service(raw_response: str) -> GradingService:
        svc = GradingService("qwen2.5-coder:3b")

        async def fake_generate(prompt, model, schema=None, **kwargs):
            return raw_response

        svc._generate = fake_generate
        return svc

    async def test_a_genuine_hint_passes_through_unchanged(self):
        svc = self._service('{"message": "What do you call the capital of a country?", "on_track": false}')
        result = await svc.ask_socratic_question("Capital of France?", "Paris", [], "")
        assert result["message"] == "What do you call the capital of a country?"
        assert result["on_track"] is False

    async def test_a_reply_that_echoes_the_answer_is_replaced(self):
        svc = self._service('{"message": "The answer is Paris, the capital of France.", "on_track": true}')
        result = await svc.ask_socratic_question("Capital of France?", "Paris", [], "")
        assert "Paris" not in result["message"]
        assert "hold off" in result["message"]

    async def test_history_is_passed_through_as_guide_and_student_turns(self):
        svc = self._service('{"message": "ok", "on_track": false}')
        captured = {}

        async def fake_generate(prompt, model, schema=None, **kwargs):
            captured["prompt"] = prompt
            return '{"message": "ok", "on_track": false}'

        svc._generate = fake_generate
        await svc.ask_socratic_question(
            "Capital of France?",
            "Paris",
            [("guide", "What continent is it in?"), ("student", "Europe")],
            "I think it starts with P",
        )
        assert "Guide: What continent is it in?" in captured["prompt"]
        assert "Student: Europe" in captured["prompt"]
        assert "I think it starts with P" in captured["prompt"]

    async def test_spanish_card_retries_english_guide_reply(self):
        svc = GradingService("qwen3.5:9b")
        calls: list[str] = []

        async def fake_generate(prompt, model, schema=None, **kwargs):
            calls.append(prompt)
            if len(calls) == 1:
                return '{"message": "What material do the Visigothic walls use while the mosque uses mosaic?", "on_track": false}'
            return '{"message": "¿Qué material contrasta entre los muros visigodos y el mihrab de Córdoba?", "on_track": false}'

        svc._generate = fake_generate
        result = await svc.ask_socratic_question(
            "COMPARAR (Imagen): ¿En qué se diferencian San Juan de Baños y el Mihrab de Córdoba?",
            "La iglesia visigoda usa piedra pesada mientras que el mihrab emplea mosaico polícromo.",
            [],
            "",
        )
        assert len(calls) == 2
        assert "ESTRICTAMENTE EN ESPAÑOL" in calls[1]
        assert result["message"].startswith("¿Qué material")


class TestGuideEndpoint:
    async def test_degrades_without_consent(self, auth_client):
        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "q", "Back": "a"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        resp = await auth_client.post(f"/api/review/{card_id}/guide", json={"history": []})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["degraded"] is True
        assert body["degraded_reason"] == "consent_not_given"

    async def test_raises_503_when_engine_unavailable(self, auth_client, monkeypatch):
        import app.routers.review as review_router
        from app.services.grading_service import GradingUnavailable

        async def fail_ask(*args, **kwargs):
            raise GradingUnavailable("engine offline")

        monkeypatch.setattr(review_router.GradingService, "ask_socratic_question", fail_ask)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})
        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "q", "Back": "a"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        resp = await auth_client.post(f"/api/review/{card_id}/guide", json={"history": []})
        assert resp.status_code == 503, resp.text
        assert "engine offline" in resp.json()["detail"]

    async def test_a_hint_reaches_the_response(self, auth_client, monkeypatch):
        import app.routers.review as review_router

        async def fake_ask(self, **kwargs):
            return {"message": "What continent has Paris?", "on_track": False}

        monkeypatch.setattr(review_router.GradingService, "ask_socratic_question", fake_ask)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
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

        resp = await auth_client.post(f"/api/review/{card_id}/guide", json={"history": []})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["degraded"] is False
        assert body["message"] == "What continent has Paris?"

    async def test_endpoint_respects_model_override(self, auth_client, monkeypatch):
        import app.routers.review as review_router

        captured = {}

        async def fake_ask(self, **kwargs):
            captured["model"] = kwargs.get("model")
            captured["allow_smaller_model"] = kwargs.get("allow_smaller_model")
            return {"message": "Hint", "on_track": False}

        monkeypatch.setattr(review_router.GradingService, "ask_socratic_question", fake_ask)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True, "grading_model": "qwen2.5-coder:7b"})

        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "Q", "Back": "A"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        resp = await auth_client.post(
            f"/api/review/{card_id}/guide",
            json={"history": [], "model": "qwen2.5-coder:3b", "allow_smaller_model": True},
        )
        assert resp.status_code == 200, resp.text
        assert captured["model"] == "qwen2.5-coder:3b"
        assert captured["allow_smaller_model"] is False

    async def test_a_stranger_cannot_ask_about_someone_elses_card(self, auth_client, client):
        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "q", "Back": "a"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        stranger = await client.post(
            "/api/auth/register",
            json={"email": "stranger-guide@example.com", "password": "hunter2hunter2"},
        )
        assert stranger.status_code == 201, stranger.text
        headers = {"Authorization": f"Bearer {stranger.json()['access_token']}"}

        resp = await client.post(
            f"/api/review/{card_id}/guide", json={"history": []}, headers=headers
        )
        assert resp.status_code == 404, resp.text


class TestSocraticLineHint:
    @staticmethod
    def _service(raw_response: str) -> GradingService:
        svc = GradingService("qwen2.5-coder:3b")

        async def fake_generate(prompt, model, schema=None, **kwargs):
            return raw_response

        svc._generate = fake_generate
        return svc

    async def test_line_hint_passes_through(self):
        svc = self._service('{"hint": "Think about what initial value current should have.", "target_concept": "State Initialization"}')
        result = await svc.ask_socratic_line_hint(
            front="Longest Muggy Streak",
            back="let current = 0;\nreturn current;",
            code="function streak() {\nlet current =\nreturn 0;\n}",
            line_number=2,
            language="typescript",
        )
        assert result["hint"] == "Think about what initial value current should have."
        assert result["target_concept"] == "State Initialization"
        assert result["line_number"] == 2
        assert result["current_line_text"] == "let current ="

    async def test_line_hint_leak_guard_replaces_verbatim_echo(self):
        svc = self._service('{"hint": "Just write let current = 0; exactly as shown.", "target_concept": "Variable"}')
        result = await svc.ask_socratic_line_hint(
            front="Longest Muggy Streak",
            back="let current = 0;\nreturn current;",
            code="function streak() {\nlet current =\nreturn 0;\n}",
            line_number=2,
            language="typescript",
        )
        assert "exactly as shown" not in result["hint"]
        assert "Focus on line 2" in result["hint"]

    async def test_endpoint_degrades_without_consent(self, auth_client):
        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "Question", "Back": "Answer"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        resp = await auth_client.post(
            f"/api/review/{card_id}/line-hint",
            json={"code": "line1\nline2", "line_number": 2, "language": "python"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["degraded"] is True
        assert body["degraded_reason"] == "consent_not_given"
        assert body["line_number"] == 2
        assert body["current_line_text"] == "line2"


    async def test_endpoint_returns_503_when_the_model_call_crashes(self, auth_client, monkeypatch):
        """An unexpected error (not GradingUnavailable) still returns a 503
        error rather than silently substituting a canned hint."""
        from app.routers import review as review_router

        async def boom(self, **kwargs):
            raise RuntimeError("model returned garbage")

        monkeypatch.setattr(review_router.GradingService, "ask_socratic_line_hint", boom)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        deck_id = (await auth_client.post("/api/decks", json={"name": "D"})).json()["id"]
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck_id,
                    "template_kind": "basic",
                    "field_values": {"Front": "Question", "Back": "Answer"},
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]

        resp = await auth_client.post(
            f"/api/review/{card_id}/line-hint",
            json={"code": "line1\nline2", "line_number": 2, "language": "python"},
        )
        assert resp.status_code == 503, resp.text
        detail = resp.json()["detail"]
        assert "hint_generation_failed" in detail
        assert "model returned garbage" not in detail
