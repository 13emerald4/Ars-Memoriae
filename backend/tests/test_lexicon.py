"""Tests for the Concordance / Lexicon subsystem."""

from __future__ import annotations

import json

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_lookup_binary_approximations_curated(auth_client: AsyncClient):
    """Verifies user's exact test case: looking up 'binary approximations'."""
    resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={
            "term": "binary approximations",
            "context": "When dealing with numbers that are stored as binary approximations, it's important to order your arithmetic correctly.",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["term"] == "binary approximations"
    assert "binary" in data["definition"].lower()
    assert "0.1 + 0.2" in data["example"]
    assert "floating-point" in data["related_terms"]
    assert data["cached"] is False

    # Second lookup must hit the database cache
    cached_resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={"term": "binary approximations"},
    )
    assert cached_resp.status_code == 200
    assert cached_resp.json()["cached"] is True


@pytest.mark.asyncio
async def test_lookup_custom_term_with_mocked_llm(auth_client: AsyncClient, monkeypatch):
    from app.services.grading_service import GradingService

    await auth_client.patch("/api/me", json={"llm_grading_consent": True})

    async def mock_generate(self, prompt, model=None, thinking_budget=None):
        return json.dumps({
            "definition": "Amortized analysis averages the running time over a sequence of operations.",
            "context_explanation": "For dynamic arrays, occasionally doubling the array takes O(n), but over n insertions it averages to O(1) per operation.",
            "example": "vector.push_back() in C++ or list.append() in Python.",
            "domain": "Algorithms & Data Structures",
            "related_terms": ["dynamic array", "potential method", "aggregate analysis"],
        })

    monkeypatch.setattr(GradingService, "_generate", mock_generate)

    resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={
            "term": "amortized analysis",
            "context": "Dynamic array resizing has O(1) amortized time.",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["term"] == "amortized analysis"
    assert "Amortized analysis averages" in data["definition"]
    assert data["domain"] == "Algorithms & Data Structures"
    assert "dynamic array" in data["related_terms"]

    # Verify recent terms endpoint
    recent_resp = await auth_client.get("/api/lexicon/recent")
    assert recent_resp.status_code == 200
    terms = [item["term"] for item in recent_resp.json()]
    assert "amortized analysis" in terms


@pytest.mark.asyncio
async def test_lookup_non_cs_deck_does_not_force_programming(auth_client: AsyncClient, monkeypatch):
    from app.services.grading_service import GradingService

    await auth_client.patch("/api/me", json={"llm_grading_consent": True})

    captured_prompts = []

    async def mock_generate(self, prompt, model=None, thinking_budget=None):
        captured_prompts.append(prompt)
        return json.dumps({
            "definition": "Un asentamiento es un lugar donde se establece una persona o una comunidad.",
            "context_explanation": "En el contexto de la historia y la geografía española e hispanoamericana, los asentamientos coloniales determinaron la distribución urbana y territorial.",
            "example": "El asentamiento de Santa Fe fue fundado a orillas del río en 1573.",
            "domain": "Historia y Lengua Española",
            "related_terms": ["colonia", "encomienda", "urbanización", "población"],
        })

    monkeypatch.setattr(GradingService, "_generate", mock_generate)

    # Create a non-CS deck (e.g. Spanish 321)
    deck_resp = await auth_client.post(
        "/api/decks",
        json={"name": "SPAN 321 - Cultura y Civilización", "thematic_nature": "Spanish Colonial History"},
    )
    assert deck_resp.status_code == 201
    deck_id = deck_resp.json()["id"]

    note_resp = await auth_client.post(
        "/api/notes",
        json={
            "deck_id": deck_id,
            "template_kind": "basic",
            "field_values": {"Front": "¿Qué es un asentamiento?", "Back": "Un lugar donde se establece una comunidad."},
        },
    )
    card_id = note_resp.json()["cards"][0]["id"]

    resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={
            "term": "asentamiento",
            "card_id": card_id,
            "deck_name": "SPAN 321 - Cultura y Civilización",
            "context": "Durante el siglo XVI, los primeros asentamientos españoles en América se organizaron siguiendo el modelo de cuadrícula.",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["term"] == "asentamiento"
    assert "programming" not in data["definition"].lower()
    assert "python" not in (data["example"] or "").lower()
    assert "Historia" in data["domain"]

    # Verify the system prompt captured had non-CS instructions and deck name
    assert len(captured_prompts) == 1
    prompt = captured_prompts[0]
    assert "CRITICAL DOMAIN & RELEVANCE RULES" in prompt
    assert "SPAN 321" in prompt


@pytest.mark.asyncio
async def test_lexicon_unauthenticated_rejected(client: AsyncClient):
    """Verifies that unauthenticated requests to lexicon endpoints return 401."""
    resp = await client.post(
        "/api/lexicon/lookup",
        json={"term": "binary approximations"},
    )
    assert resp.status_code == 401

    recent_resp = await client.get("/api/lexicon/recent")
    assert recent_resp.status_code == 401


@pytest.mark.asyncio
async def test_lexicon_cross_tenant_card_rejected(auth_client: AsyncClient, client: AsyncClient):
    """Verifies that a user cannot access another user's card via lexicon lookup."""
    import uuid

    # Register second user (User B)
    email_b = f"user-{uuid.uuid4().hex[:8]}@example.com"
    reg_b = await client.post(
        "/api/auth/register", json={"email": email_b, "password": "hunter2hunter2"}
    )
    assert reg_b.status_code == 201
    token_b = reg_b.json()["access_token"]

    # User B creates a deck and a card with confidential content
    deck_b_resp = await client.post(
        "/api/decks",
        json={"name": "Confidential Research Deck"},
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert deck_b_resp.status_code == 201
    deck_b_id = deck_b_resp.json()["id"]

    note_b_resp = await client.post(
        "/api/notes",
        json={
            "deck_id": deck_b_id,
            "template_kind": "basic",
            "field_values": {"Front": "Confidential Front", "Back": "Confidential Back"},
        },
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert note_b_resp.status_code == 201
    card_b_id = note_b_resp.json()["cards"][0]["id"]

    # User A attempts to look up a term referencing User B's card
    resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={
            "term": "test",
            "card_id": card_b_id,
        },
    )
    assert resp.status_code == 404
    assert "Card not found" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_lexicon_nonexistent_and_invalid_card_rejected(auth_client: AsyncClient):
    """Verifies that non-existent and malformed card IDs return 404 to avoid enumeration oracle."""
    import uuid

    # Random non-existent UUID
    resp_missing = await auth_client.post(
        "/api/lexicon/lookup",
        json={"term": "binary search", "card_id": str(uuid.uuid4())},
    )
    assert resp_missing.status_code == 404
    assert "Card not found" in resp_missing.json()["detail"]

    # Malformed card_id string
    resp_malformed = await auth_client.post(
        "/api/lexicon/lookup",
        json={"term": "binary search", "card_id": "not-a-valid-uuid"},
    )
    assert resp_malformed.status_code == 404
    assert "Card not found" in resp_malformed.json()["detail"]


@pytest.mark.asyncio
async def test_lexicon_requires_consent_for_non_curated_terms(auth_client: AsyncClient):
    """Non-curated lookups must not reach Wikipedia or LLM without explicit user consent."""
    resp = await auth_client.post(
        "/api/lexicon/lookup",
        json={"term": "obscure_uncached_concept_xyz"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_lexicon_cache_and_recent_are_tenant_isolated(
    auth_client: AsyncClient, client: AsyncClient, monkeypatch
):
    """User A's cached LLM definition & recent lookup history must never leak to User B."""
    import uuid

    from app.services.grading_service import GradingService

    await auth_client.patch("/api/me", json={"llm_grading_consent": True})

    async def mock_generate(self, prompt, model=None, thinking_budget=None):
        return json.dumps({
            "definition": "Tenant-A private definition",
            "context_explanation": "Secret deck context A",
            "example": "Example A",
            "domain": "Private Study",
            "related_terms": [],
        })

    monkeypatch.setattr(GradingService, "_generate", mock_generate)
    resp_a = await auth_client.post(
        "/api/lexicon/lookup",
        json={"term": "tenant_isolated_term"},
    )
    assert resp_a.status_code == 200
    assert resp_a.json()["definition"] == "Tenant-A private definition"

    email_b = f"user-{uuid.uuid4().hex[:8]}@example.com"
    reg_b = await client.post(
        "/api/auth/register", json={"email": email_b, "password": "hunter2hunter2"}
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
    await client.patch("/api/me", json={"llm_grading_consent": True}, headers=headers_b)

    recent_b = await client.get("/api/lexicon/recent", headers=headers_b)
    assert recent_b.status_code == 200
    assert all(item["term"] != "tenant_isolated_term" for item in recent_b.json())

    async def mock_generate_b(self, prompt, model=None, thinking_budget=None):
        return json.dumps({
            "definition": "Tenant-B fresh definition",
            "context_explanation": "Context B",
            "example": "Example B",
            "domain": "Private Study",
            "related_terms": [],
        })

    monkeypatch.setattr(GradingService, "_generate", mock_generate_b)
    resp_b = await client.post(
        "/api/lexicon/lookup",
        json={"term": "tenant_isolated_term"},
        headers=headers_b,
    )
    assert resp_b.status_code == 200
    assert resp_b.json()["cached"] is False
    assert resp_b.json()["definition"] == "Tenant-B fresh definition"
