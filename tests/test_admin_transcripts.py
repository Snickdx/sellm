"""Admin transcripts browser: groups → chats → chat."""


def _login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_transcript_groups_and_conversations(client):
    admin = _login(client, "instructor", "instructor-dev")
    student = _login(client, "studenta", "password123")

    # Create a chat on the student account (ungrouped by default).
    created = client.post(
        "/api/conversations",
        headers=student,
        json={"title": "Req chat", "scenario_slug": "library"},
    )
    assert created.status_code in (200, 201), created.text
    convo_id = created.json()["id"]

    groups = client.get("/api/admin/transcripts/groups", headers=admin)
    assert groups.status_code == 200, groups.text
    names = [g["name"] for g in groups.json()]
    assert "Admins" in names
    assert "(ungrouped)" in names

    ungrouped = client.get(
        "/api/admin/transcripts/conversations",
        headers=admin,
        params={"group": "(ungrouped)"},
    )
    assert ungrouped.status_code == 200, ungrouped.text
    chats = ungrouped.json()
    assert any(c["id"] == convo_id for c in chats)
    hit = next(c for c in chats if c["id"] == convo_id)
    assert hit["username"] == "studenta"
    assert hit["user_id"]

    page = client.get("/admin/transcripts", headers=admin)
    assert page.status_code == 200
    assert b'data-view="transcripts"' in page.content

    deep = client.get("/admin/transcripts?group=Admins", headers=admin)
    assert deep.status_code == 200

    dump = client.get(
        "/api/admin/transcripts/dump",
        headers=admin,
        params={"group": "(ungrouped)", "format": "txt"},
    )
    assert dump.status_code == 200, dump.text
    assert "Req chat" in dump.text
    assert "studenta" in dump.text
    assert "attachment" in (dump.headers.get("content-disposition") or "").lower()

    dump_json = client.get(
        "/api/admin/transcripts/dump",
        headers=admin,
        params={"group": "(ungrouped)", "format": "json"},
    )
    assert dump_json.status_code == 200, dump_json.text
    payload = dump_json.json()
    assert payload["group"] == "(ungrouped)"
    assert payload["conversation_count"] >= 1
    assert any(c.get("conversation_id") == convo_id for c in payload["conversations"])
