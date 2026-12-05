"""Tests for the real-time Antigravity IDE bridge (/api/ide/*)."""

from __future__ import annotations

import json

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.services.ide_bridge_service import ide_bridge_service


async def _register_and_create_card(client: AsyncClient, email: str) -> tuple[dict[str, str], str, str]:
    reg = await client.post("/api/auth/register", json={"email": email, "password": "test-password-123"})
    assert reg.status_code in (200, 201), reg.text
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    deck_resp = await client.post("/api/decks", json={"name": f"Deck for {email}"}, headers=headers)
    assert deck_resp.status_code == 201, deck_resp.text
    deck_id = deck_resp.json()["id"]

    note_resp = await client.post(
        "/api/notes",
        json={
            "deck_id": deck_id,
            "template_kind": "basic",
            "field_values": {
                "Front": "Why must assert(account.balance >= 0) run before if (amount > account.balance)?",
                "Back": "Corrupted negative state must fail fast rather than returning an overdraft Result.",
            },
        },
        headers=headers,
    )
    assert note_resp.status_code == 201, note_resp.text
    card_id = note_resp.json()["cards"][0]["id"]
    return headers, deck_id, card_id


@pytest.mark.asyncio
async def test_ide_context_sync_feedback_and_confirm(client: AsyncClient, tmp_path, monkeypatch):
    ctx_file = tmp_path / "ide_context.json"
    tok_file = tmp_path / "ide_token"
    monkeypatch.setattr(settings, "ide_bridge_enabled", True)
    monkeypatch.setattr(settings, "ide_bridge_context_file", str(ctx_file))
    monkeypatch.setattr(settings, "ide_bridge_token_file", str(tok_file))
    ide_bridge_service._contexts.clear()

    headers, deck_id, card_id = await _register_and_create_card(client, "ide-owner@example.com")

    sync_resp = await client.put(
        "/api/ide/context",
        json={
            "kind": "card",
            "card_id": card_id,
            "deck_id": deck_id,
            "deck_name": "TypeScript Safety",
            "revealed": False,
            "typed_answer": "So corrupted negative balances throw immediately instead of returning overdraft.",
            "highlighted_text": "assert(account.balance >= 0)",
            "highlight_context": "Why must assert(account.balance >= 0) run before if (amount > account.balance)?",
            "highlight_source": "prose",
            "pending_request": "Explain this highlight",
        },
        headers=headers,
    )
    assert sync_resp.status_code == 200, sync_resp.text
    assert ctx_file.is_file()
    assert tok_file.is_file()

    disk_data = json.loads(ctx_file.read_text(encoding="utf-8"))
    assert disk_data["card_id"] == card_id
    assert disk_data["highlighted_text"] == "assert(account.balance >= 0)"
    assert disk_data["back"] == "Corrupted negative state must fail fast rather than returning an overdraft Result."

    bridge_token = tok_file.read_text(encoding="utf-8").strip()
    bridge_headers = {"X-IDE-Bridge-Token": bridge_token}

    get_resp = await client.get("/api/ide/context", headers=bridge_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["card_id"] == card_id

    bad_token_resp = await client.get("/api/ide/context", headers={"X-IDE-Bridge-Token": "wrong-token"})
    assert bad_token_resp.status_code == 401

    proxied_resp = await client.get(
        "/api/ide/context",
        headers={**bridge_headers, "X-Forwarded-For": "203.0.113.5"},
    )
    assert proxied_resp.status_code == 401

    fb_resp = await client.post(
        "/api/ide/feedback",
        json={
            "card_id": card_id,
            "kind": "grade",
            "score": 92,
            "reasoning": "Accurate fail-fast explanation.",
            "matched_points": ["Fail fast on corrupted invariant"],
            "missed_points": [],
        },
        headers=bridge_headers,
    )
    assert fb_resp.status_code == 200, fb_resp.text
    fb_payload = fb_resp.json()["payload"]
    assert fb_payload["result"]["suggested_grade"] == "easy"
    assert fb_payload["result"]["model_used"] == "antigravity-ide"

    updated_disk = json.loads(ctx_file.read_text(encoding="utf-8"))
    assert updated_disk["pending_request"] is None
    assert updated_disk["grading_result"]["score"] == 92

    confirm_resp = await client.post(
        "/api/ide/confirm",
        json={"card_id": card_id, "final_grade": "good"},
        headers=bridge_headers,
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    assert confirm_resp.json()["state"] in ("learning", "review", "relearning")


@pytest.mark.asyncio
async def test_ide_bridge_tenant_isolation(client: AsyncClient, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ide_bridge_enabled", True)
    monkeypatch.setattr(settings, "ide_bridge_context_file", str(tmp_path / "ctx.json"))
    monkeypatch.setattr(settings, "ide_bridge_token_file", str(tmp_path / "tok"))
    monkeypatch.setattr(settings, "allow_registration", True)
    ide_bridge_service._contexts.clear()

    owner_headers, _, owner_card_id = await _register_and_create_card(client, "owner2@example.com")
    other_headers, _, _ = await _register_and_create_card(client, "other2@example.com")

    sync_other = await client.put(
        "/api/ide/context",
        json={"kind": "card", "card_id": owner_card_id},
        headers=other_headers,
    )
    assert sync_other.status_code == 404

    fb_other = await client.post(
        "/api/ide/feedback",
        json={"card_id": owner_card_id, "kind": "discuss", "reply_markdown": "hijack"},
        headers=other_headers,
    )
    assert fb_other.status_code == 404

    ok = await client.put(
        "/api/ide/context",
        json={"kind": "card", "card_id": owner_card_id},
        headers=owner_headers,
    )
    assert ok.status_code == 200
