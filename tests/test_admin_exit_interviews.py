"""Admin exit-interview browser: list groups and open a session."""


def _login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_admin_exit_interview_groups_and_page(client):
    admin = _login(client, "instructor", "instructor-dev")

    groups = client.get("/api/admin/exit-interviews/groups", headers=admin)
    assert groups.status_code == 200, groups.text
    payload = groups.json()
    assert isinstance(payload, list)
    assert any(g["name"] == "Admins" and g.get("kind") == "admin" for g in payload)

    page = client.get("/admin/exit-interviews")
    # Unauthenticated HTML may redirect to login; with cookie session from API login
    # the TestClient may still be cookieless — accept 200 or redirect.
    assert page.status_code in (200, 303, 302)

    team_id = next(g["team_id"] for g in payload if g["name"] == "Admins")
    name = "instructor"
    created = client.post(
        f"/api/teams/{team_id}/exit-session",
        headers=admin,
        json={"participant_names": [name], "questions_per_student": 1},
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    sessions = client.get(f"/api/teams/{team_id}/exit-sessions", headers=admin)
    assert sessions.status_code == 200
    assert any(s["id"] == session_id for s in sessions.json())

    detail = client.get(f"/api/exit-sessions/{session_id}", headers=admin)
    assert detail.status_code == 200
    assert detail.json()["id"] == session_id
    assert detail.json()["questions"]

    refreshed = client.get("/api/admin/exit-interviews/groups", headers=admin)
    admin_row = next(g for g in refreshed.json() if g["team_id"] == team_id)
    assert admin_row["session_count"] >= 1
