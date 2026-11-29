import pytest


@pytest.mark.asyncio
async def test_list_cards_direct_only_and_title(auth_client):
    parent = (await auth_client.post("/api/decks", json={"name": "Parent Deck"})).json()
    child = (
        await auth_client.post("/api/decks", json={"name": "Child Subdeck", "parent_id": parent["id"]})
    ).json()

    await auth_client.post(
        "/api/notes",
        json={
            "deck_id": parent["id"],
            "template_kind": "basic",
            "field_values": {"title": "Parent Direct Card", "Front": "Parent Q", "Back": "Parent A"},
        },
    )
    await auth_client.post(
        "/api/notes",
        json={
            "deck_id": child["id"],
            "template_kind": "basic",
            "field_values": {"title": "Child Task 1", "Front": "Child Q1", "Back": "Child A1"},
        },
    )
    await auth_client.post(
        "/api/notes",
        json={
            "deck_id": child["id"],
            "template_kind": "basic",
            "field_values": {"title": "Child Task 2", "Front": "Child Q2", "Back": "Child A2"},
        },
    )

    # Recursive (default) returns all 3 cards under parent
    recursive_cards = (await auth_client.get(f"/api/cards?deck_id={parent['id']}")).json()
    assert len(recursive_cards) == 3

    # direct_only=true on parent returns ONLY its 1 direct card + exposes title
    parent_direct = (
        await auth_client.get(f"/api/cards?deck_id={parent['id']}&direct_only=true")
    ).json()
    assert len(parent_direct) == 1
    assert parent_direct[0]["title"] == "Parent Direct Card"

    # direct_only=true on child returns both child cards with titles
    child_direct = (
        await auth_client.get(f"/api/cards?deck_id={child['id']}&direct_only=true")
    ).json()
    assert [c["title"] for c in child_direct] == ["Child Task 1", "Child Task 2"]
