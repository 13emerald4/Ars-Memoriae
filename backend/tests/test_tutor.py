"""Tests for the Jane Street Socratic Tutor: state machine, endpoints, weakness sync, and isolation."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Card, CardLesson, ReviewLog
from app.services import tutor_service
from app.services.grading_service import GradingService


class TestCurriculumAndSkillMap:
    def test_build_deck_curriculum_chunks_large_decks_and_skips_not_captured(self):
        cards = [
            {
                "card_id": f"c{i}",
                "deck_id": "d1",
                "front": f"LA{i:02d}.1 — Topic {i}",
                "back": f"solution {i}",
                "key_points": [],
            }
            for i in range(1, 19)
        ]
        # Add two blank [NOT CAPTURED] placeholders (like LA18.2 / LA19.2)
        cards.append(
            {
                "card_id": "c19",
                "deck_id": "d1",
                "front": "LA18.2\n[NOT CAPTURED]",
                "back": "",
                "key_points": [],
            }
        )
        cards.append(
            {
                "card_id": "c20",
                "deck_id": "d1",
                "front": "LA19.2\n[NOT CAPTURED]",
                "back": "",
                "key_points": [],
            }
        )

        branches, subs = tutor_service.build_deck_curriculum("Lecture Activities", cards)
        assert len(subs) == 18
        assert len(branches) == 3
        assert all(6 <= len(b["subskill_ids"]) <= 9 for b in branches)
        assert all(s["card_id"] not in {"c19", "c20"} for s in subs)

    def test_build_card_curriculum_uses_preseeded_key_points(self):
        branches, subs, topic = tutor_service.build_card_curriculum(
            card_id="card-1",
            front="# LA01.1 — Longest Muggy Streak\nFind longest streak.",
            back="function longestMuggyStreak() {}",
            key_points=[
                "State tracking invariant",
                "Boundary check at >= 20C",
                "Empty array handling",
                "Streak reset condition",
            ],
        )
        assert topic.startswith("LA01.1")
        assert len(branches) == 1
        assert len(subs) == 4
        assert subs[0]["title"] == "State tracking invariant"
        assert all(s["card_id"] == "card-1" for s in subs)

    def test_render_skill_map_and_save_resume_roundtrip(self):
        subs = [
            tutor_service._make_subskill("s1", "Interfaces & Types", "c1", 0),
            tutor_service._make_subskill("s2", "Subtyping Rules", "c2", 0),
        ]
        subs[0]["level"] = 4
        subs[1]["level"] = 2
        branches = [{"index": 0, "title": "Core TS", "subskill_ids": ["s1", "s2"]}]

        ascii_map = tutor_service.render_skill_map("Core TS", branches, 0, subs, "s2", 4)
        assert "\u2588\u2588\u2588\u2588\u2591" in ascii_map
        assert "4/5 can do independently *" in ascii_map
        assert "<- current focus" in ascii_map
        assert "60%" in ascii_map

        saved = tutor_service.serialize_save_state(
            topic="Core TS",
            scope="deck",
            target_level=5,
            difficulty_bias=1,
            branches=branches,
            active_branch_index=0,
            subskills=subs,
            current_subskill_id="s2",
        )
        fresh = [
            tutor_service._make_subskill("s1", "Interfaces & Types", "c1", 0),
            tutor_service._make_subskill("s2", "Subtyping Rules", "c2", 0),
        ]
        restored, meta = tutor_service.parse_resume_state(saved, fresh)
        assert restored[0]["level"] == 4
        assert restored[1]["level"] == 2
        assert meta["target_level"] == 5
        assert meta["difficulty_bias"] == 1
        assert meta["current_subskill_id"] == "s2"


class TestStateMachineRules:
    def test_diagnostic_caps_initial_placement_and_transitions_to_teaching(self):
        subs = [tutor_service._make_subskill(f"s{i}", f"Sub {i}", f"c{i}", 0) for i in range(1, 5)]
        dq = tutor_service.build_diagnostic_queue(subs, 0)
        assert len(dq) == 3

        s_id = dq[0]["subskill_id"]
        subs, dq, phase, focus, _ = tutor_service.apply_diagnostic_eval(
            subs, dq, 0, 4, s_id, "correct", 5
        )
        placed = next(s for s in subs if s["id"] == s_id)
        assert placed["level"] == 4  # never placed at 5 from diagnostic alone
        assert phase == "diagnostic"

        # Finish remaining diagnostic items
        while dq:
            item_id = dq[0]["subskill_id"]
            subs, dq, phase, focus, _ = tutor_service.apply_diagnostic_eval(
                subs, dq, 0, 4, item_id, "wrong", 3, "confused base case"
            )
        assert phase == "teaching"
        assert focus is not None

    def test_teaching_requires_two_checks_and_unprompted_recall_and_blocks_partial(self):
        subs = [tutor_service._make_subskill("s1", "Topic 1", "c1", 0)]
        # Partial answer must not increment checks or level
        res = tutor_service.apply_teaching_eval(
            subs, "s1", 0, 4, 0, 0, False, "normal", "s1", "partial", "vague explanation"
        )
        assert res["subskills"][0]["level"] == 0
        assert res["subskills"][0]["checks_passed"] == 0
        assert res["next_mode"] == "narrow_contradiction"

        # 1st correct gives 1/2 check (no level-up yet)
        res = tutor_service.apply_teaching_eval(
            res["subskills"], "s1", 0, 4, 1, 1, False, "normal", "s1", "correct"
        )
        assert res["subskills"][0]["level"] == 0
        assert res["leveled_up"] is False

        # 2nd correct reaches 2 checks with unprompted recall -> levels up to 1
        res = tutor_service.apply_teaching_eval(
            res["subskills"], "s1", 0, 4, 2, 2, False, "normal", "s1", "correct"
        )
        assert res["subskills"][0]["level"] == 1
        assert res["leveled_up"] is True

    def test_three_misses_triggers_explain_and_blocks_immediate_level_up(self):
        subs = [tutor_service._make_subskill("s1", "Topic 1", "c1", 0)]
        res = {"subskills": subs, "turn_count": 0, "turns_since_review": 0, "awaiting_devils_advocate": False}
        for _ in range(3):
            res = tutor_service.apply_teaching_eval(
                res["subskills"],
                "s1",
                0,
                4,
                res["turn_count"],
                res["turns_since_review"],
                res["awaiting_devils_advocate"],
                "normal",
                "s1",
                "wrong",
                "off-by-one bug",
            )
        assert res["next_mode"] == "direct_explain_and_retest"
        assert res["subskills"][0]["needs_retest"] is True
        assert res["recorded_weakness"] == "off-by-one bug"

        # First retest after direct explanation clears needs_retest without granting unprompted recall
        res = tutor_service.apply_teaching_eval(
            res["subskills"], "s1", 0, 4, res["turn_count"], 1, False, "direct_explain_and_retest", "s1", "correct"
        )
        assert res["subskills"][0]["needs_retest"] is False
        assert res["subskills"][0]["unprompted_checks"] == 0
        assert res["leveled_up"] is False

    def test_level_five_requires_edge_case_and_teaching_clarity(self):
        subs = [tutor_service._make_subskill("s1", "Topic 1", "c1", 0)]
        subs[0]["level"] = 4
        subs[0]["checks_passed"] = 1
        subs[0]["unprompted_checks"] = 1
        # Missing edge_case_passed & teaching_clarity -> stays level 4 and triggers devil's advocate
        res = tutor_service.apply_teaching_eval(
            subs, "s1", 0, 5, 2, 0, False, "normal", "s1", "correct",
            edge_case_demonstrated=False, teaching_clarity=False,
        )
        assert res["subskills"][0]["level"] == 4
        assert res["next_mode"] == "devils_advocate"
        assert res["awaiting_devils_advocate"] is True

        # Passing devil's advocate + teaching_clarity -> level 5 & final assessment
        res2 = tutor_service.apply_teaching_eval(
            res["subskills"], "s1", 0, 5, 3, 1, True, "devils_advocate", "s1", "correct",
            edge_case_demonstrated=True, teaching_clarity=True,
        )
        assert res2["subskills"][0]["level"] == 5
        assert res2["phase"] == "final_assessment"
        assert len(res2["final_queue"]) == 2

    def test_spaced_review_miss_drops_level_and_just_tell_me_sets_retest(self):
        subs = [
            tutor_service._make_subskill("s1", "Sub 1", "c1", 0),
            tutor_service._make_subskill("s2", "Sub 2", "c2", 0),
        ]
        subs[0]["level"] = 3
        res = tutor_service.apply_teaching_eval(
            subs, "s2", 0, 4, 5, 4, False, "spaced_review", "s1", "wrong", "forgot aliasing"
        )
        assert res["subskills"][0]["level"] == 2
        assert res["leveled_down"] is True
        assert res["next_focus_id"] == "s1"

        jtm = tutor_service.apply_teaching_eval(
            res["subskills"], "s1", 0, 4, 6, 1, False, "normal", "s1", "none", is_just_tell_me=True
        )
        assert jtm["subskills"][0]["needs_retest"] is True
        assert jtm["subskills"][0]["level"] == 2  # never raises level

    def test_final_assessment_pass_vs_fail(self):
        subs = [tutor_service._make_subskill("s1", "Sub 1", "c1", 0)]
        subs[0]["level"] = 4
        fq = [{"subskill_id": "s1", "integrative": False}, {"subskill_id": None, "integrative": True}]

        subs, fq, phase, focus, _ = tutor_service.apply_final_eval(subs, fq, 4, "s1", "wrong", "bad invariant")
        assert phase == "teaching"
        assert subs[0]["level"] == 3
        assert focus == "s1"

        # Passing remaining queue finishes session
        fq2 = [{"subskill_id": None, "integrative": True}]
        subs, fq2, phase, _, _ = tutor_service.apply_final_eval(subs, fq2, 4, None, "correct")
        assert phase == "completed"


class TestTutorAPI:
    async def test_requires_consent(self, auth_client):
        deck = (await auth_client.post("/api/decks", json={"name": "CPSC"})).json()
        await auth_client.post(
            "/api/notes",
            json={"deck_id": deck["id"], "template_kind": "basic", "field_values": {"Front": "Q", "Back": "A"}},
        )
        resp = await auth_client.post("/api/tutor/sessions", json={"deck_id": deck["id"]})
        assert resp.status_code == 403

    async def test_full_deck_and_card_tutor_lifecycle_without_mutating_fsrs(self, auth_client, client, monkeypatch):
        async def fake_generate(self, prompt, model=None, schema=None, **kwargs):
            if "TUTOR_DIAGNOSTIC_QUESTION" in prompt or "Calibrate" in prompt or "diagnostic phase" in prompt:
                return json.dumps({"question": "What happens if the array is empty?"})
            if "diagnostic answer" in prompt:
                return json.dumps({"verdict": "wrong", "estimated_level": 0, "misconception": "misses empty array base case"})
            return json.dumps(
                {
                    "verdict": "wrong",
                    "misconception": "confuses undefined return with 0",
                    "edge_case_demonstrated": False,
                    "teaching_clarity": False,
                    "question_style": "narrow_contradiction",
                    "reply": "Wait — what does nums[0] evaluate to when length is 0?",
                }
            )

        monkeypatch.setattr(GradingService, "_generate", fake_generate)
        await auth_client.patch("/api/me", json={"llm_grading_consent": True})

        deck = (await auth_client.post("/api/decks", json={"name": "TS Deck"})).json()
        note = (
            await auth_client.post(
                "/api/notes",
                json={
                    "deck_id": deck["id"],
                    "template_kind": "basic",
                    "field_values": {
                        "Front": "LA01.1 — Muggy Streak\nReturn longest streak.",
                        "Back": "function longest() { return 0; }",
                    },
                },
            )
        ).json()
        card_id = note["cards"][0]["id"]
        card_uuid = uuid.UUID(card_id)

        # Attach pre-generated key_points to test card-level curriculum breakdown
        async with SessionLocal() as db:
            db.add(
                CardLesson(
                    card_id=card_uuid,
                    body="Key lesson body",
                    key_points=["Empty input handling", "Streak reset", "Max update order", "Type annotations"],
                    model_used="preseeded",
                )
            )
            await db.commit()

        # 1. Start single-card tutor session
        create_resp = await auth_client.post("/api/tutor/sessions", json={"card_id": card_id})
        assert create_resp.status_code == 201, create_resp.text
        sess = create_resp.json()
        assert sess["scope"] == "card"
        assert sess["subskill_count"] == 4
        assert sess["phase"] == "diagnostic"

        # 2. Submit wrong diagnostic answer -> syncs weakness WITHOUT touching FSRS fields
        t_resp = await auth_client.post(
            f"/api/tutor/sessions/{sess['id']}/turn",
            json={"message": "It returns nums[0]"},
        )
        assert t_resp.status_code == 200, t_resp.text
        body = t_resp.json()
        assert body["last_turn_meta"]["weakness_recorded"] == "misses empty array base case"

        async with SessionLocal() as db:
            card_row = (await db.execute(select(Card).where(Card.id == card_uuid))).scalar_one()
            logs_count = (
                await db.execute(select(func.count(ReviewLog.id)).where(ReviewLog.card_id == card_uuid))
            ).scalar_one()
            assert card_row.state == "new"
            assert card_row.due is None
            assert card_row.stability is None
            assert card_row.lapse_count == 0
            assert logs_count == 0
            assert "misses empty array base case" in (card_row.active_weaknesses or [])

        # 3. Test "show progress" & "save state" commands
        prog = await auth_client.post(f"/api/tutor/sessions/{sess['id']}/turn", json={"message": "show progress"})
        assert prog.status_code == 200
        assert "\u2591" in prog.json()["messages"][-1]["text"]

        saved = await auth_client.post(f"/api/tutor/sessions/{sess['id']}/turn", json={"message": "save state"})
        assert saved.status_code == 200
        saved_block = saved.json()["messages"][-1]["text"]
        assert "SAVED SOCRATIC TUTOR STATE" in saved_block

        # 4. Patch target_level & focus subskill
        patched = await auth_client.patch(
            f"/api/tutor/sessions/{sess['id']}",
            json={"target_level": 5, "current_subskill_id": "s2"},
        )
        assert patched.status_code == 200
        assert patched.json()["target_level"] == 5
        assert patched.json()["current_subskill_id"] == "s2"

        # 5. Tenant isolation: stranger gets 404 on every endpoint
        stranger = await client.post(
            "/api/auth/register",
            json={"email": "stranger-tutor@example.com", "password": "hunter2hunter2"},
        )
        assert stranger.status_code == 201
        headers = {"Authorization": f"Bearer {stranger.json()['access_token']}"}
        assert (await client.get(f"/api/tutor/sessions/{sess['id']}", headers=headers)).status_code == 404
        assert (
            await client.post(
                f"/api/tutor/sessions/{sess['id']}/turn", json={"message": "hi"}, headers=headers
            )
        ).status_code == 404
        assert (
            await client.patch(f"/api/tutor/sessions/{sess['id']}", json={"target_level": 4}, headers=headers)
        ).status_code == 404
        assert (await client.delete(f"/api/tutor/sessions/{sess['id']}", headers=headers)).status_code == 404

        # 6. Delete works for owner
        assert (await auth_client.delete(f"/api/tutor/sessions/{sess['id']}")).status_code == 204


class TestOllamaRepeatRecovery:
    async def test_qwen3_uses_repeat_penalty_1_and_recovers_on_token_repeat_abort(self, monkeypatch):
        import httpx

        svc = GradingService("qwen3.5:9b")

        async def noop_evict(*args, **kwargs):
            return None

        monkeypatch.setattr(svc, "_evict_other_ollama_models", noop_evict)
        calls: list[dict] = []

        class FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None, **kwargs):
                calls.append({"url": url, "json": json})
                req = httpx.Request("POST", url)
                if len(calls) == 1:
                    return httpx.Response(
                        500,
                        request=req,
                        json={"error": "prediction aborted, token repeat limit reached"},
                    )
                return httpx.Response(200, request=req, json={"response": '{"question": "Why?"}'})

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
        out = await svc._generate_ollama("Ask one question", "qwen3.5:9b", num_predict=450)
        assert out == '{"question": "Why?"}'
        assert len(calls) == 2
        assert calls[0]["json"]["options"]["repeat_penalty"] == 1.0
        assert calls[0]["json"]["options"]["num_predict"] == 450
        assert calls[1]["json"]["options"]["repeat_penalty"] == 1.0
        assert calls[1]["json"]["options"]["temperature"] >= 0.3

    async def test_qwen25_coder_persists_to_cpu_fallback_after_gpu_repeat_aborts(self, monkeypatch):
        import httpx

        from app.services import grading_service

        monkeypatch.setattr(grading_service, "_CPU_FALLBACK_UNTIL", {})
        svc = GradingService("qwen2.5-coder:1.5b")

        async def noop_evict(*args, **kwargs):
            return None

        monkeypatch.setattr(svc, "_evict_other_ollama_models", noop_evict)
        calls: list[dict] = []

        class FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                self.timeout = kwargs.get("timeout")

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None, **kwargs):
                calls.append({"url": url, "json": json, "timeout": self.timeout})
                req = httpx.Request("POST", url)
                # Unload calls succeed immediately
                if json and json.get("keep_alive") == 0:
                    return httpx.Response(200, request=req, json={"done": True})
                opts = (json or {}).get("options") or {}
                # Simulate Ollama CUDA bug: GPU calls always abort on token repeat limit,
                # while CPU (`num_gpu=0`) succeeds cleanly.
                if opts.get("num_gpu") != 0:
                    return httpx.Response(
                        500,
                        request=req,
                        json={"error": "prediction aborted, token repeat limit reached"},
                    )
                return httpx.Response(200, request=req, json={"response": '{"score": 92, "confidence": 0.9, "reasoning": "ok"}'})

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

        # First call: tries GPU (attempts 0, 1, 2), then persists onto CPU (num_gpu=0) and succeeds.
        out = await svc._generate_ollama("Grade this answer", "qwen2.5-coder:1.5b")
        assert '"score": 92' in out
        gen_calls = [c for c in calls if c["json"].get("keep_alive") != 0]
        assert len(gen_calls) == 4
        # Attempt 1 on non-Qwen3 keeps repeat_penalty > 1.0 instead of disabling it
        assert gen_calls[1]["json"]["options"]["repeat_penalty"] > 1.0
        # Attempt 2 switched to /api/chat on GPU
        assert gen_calls[2]["url"].endswith("/api/chat")
        # Attempt 3 fell back to CPU with extended timeout
        assert gen_calls[3]["json"]["options"]["num_gpu"] == 0
        assert gen_calls[3]["timeout"] >= 120.0

        # Second call on the same model reuses the warm CPU fallback immediately (1 call, no GPU thrashing).
        calls.clear()
        out2 = await svc._generate_ollama("Grade next answer", "qwen2.5-coder:1.5b")
        assert '"score": 92' in out2
        assert len(calls) == 1
        assert calls[0]["json"]["options"]["num_gpu"] == 0

    async def test_cuda_illegal_memory_access_jumps_to_cpu_fallback(self, monkeypatch):
        import httpx

        from app.services import grading_service

        monkeypatch.setattr(grading_service, "_CPU_FALLBACK_UNTIL", {})
        svc = GradingService("qwen2.5-coder:1.5b")

        async def noop_evict(*args, **kwargs):
            return None

        monkeypatch.setattr(svc, "_evict_other_ollama_models", noop_evict)
        calls: list[dict] = []

        class FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None, **kwargs):
                calls.append({"url": url, "json": json})
                req = httpx.Request("POST", url)
                if json and json.get("keep_alive") == 0:
                    return httpx.Response(200, request=req, json={"done": True})
                opts = (json or {}).get("options") or {}
                if opts.get("num_gpu") != 0:
                    return httpx.Response(
                        500,
                        request=req,
                        json={"error": "an error was encountered while running the model: CUDA error: an illegal memory access was encountered"},
                    )
                return httpx.Response(200, request=req, json={"response": '{"score": 88}'})

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
        out = await svc._generate_ollama("Grade this", "qwen2.5-coder:1.5b")
        assert out == '{"score": 88}'
        gen_calls = [c for c in calls if c["json"].get("keep_alive") != 0]
        assert len(gen_calls) == 2
        assert gen_calls[1]["json"]["options"]["num_gpu"] == 0
