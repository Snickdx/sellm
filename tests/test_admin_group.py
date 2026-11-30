"""Admin accounts share one group so exit interviews are available to them."""


def _login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_admin_accounts_share_a_group_for_exit_interviews(client):
    instructor = _login(client, "instructor", "instructor-dev")

    group = client.get("/api/me/group", headers=instructor)
    assert group.status_code == 200, group.text
    body = group.json()
    assert body["group_name"] == "Admins"
    assert body["participant_names"] == ["instructor"]
    assert body["team_id"]
    assert body.get("kind") == "admin"
    assert body.get("scenario_slug") == "library"
    assert body.get("sprint_reports_ready") is True
    assert (body.get("sprint_reports") or {}).get("pr_warnings") in (None, [])
    repo = body.get("repository") or {}
    assert repo.get("index_status") == "ready"
    assert "fixture://" in (repo.get("github_url") or "")

    teams = client.get("/api/me/teams", headers=instructor)
    assert teams.status_code == 200, teams.text
    assert any(t["id"] == body["team_id"] and t["name"] == "Admins" for t in teams.json())

    student = _login(client, "studenta", "password123")
    assert client.get("/api/me/group", headers=student).status_code == 404
    student_teams = client.get("/api/me/teams", headers=student)
    assert student_teams.status_code == 200
    assert student_teams.json() == []

    created = client.post(
        "/api/admin/users",
        headers=instructor,
        json={"username": "ada", "password": "ada-pass-1", "role": "admin"},
    )
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body["group_name"] == "Admins"
    assert created_body["role"] == "admin"

    ada = _login(client, "ada", "ada-pass-1")
    ada_group = client.get("/api/me/group", headers=ada)
    assert ada_group.status_code == 200, ada_group.text
    assert ada_group.json()["team_id"] == body["team_id"]
    assert ada_group.json()["participant_names"] == ["ada", "instructor"]

    demoted = client.patch(
        f"/api/admin/users/{created_body['id']}",
        headers=instructor,
        json={"role": "student"},
    )
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["role"] == "student"
    assert not demoted.json()["group_name"]
    assert client.get("/api/me/group", headers=ada).status_code == 404

    still = client.get("/api/me/group", headers=instructor)
    assert still.status_code == 200
    assert still.json()["participant_names"] == ["instructor"]


def test_admin_can_start_exit_interview_without_uploads(client):
    instructor = _login(client, "instructor", "instructor-dev")
    group = client.get("/api/me/group", headers=instructor)
    assert group.status_code == 200, group.text
    team_id = group.json()["team_id"]
    name = group.json()["participant_names"][0]

    created = client.post(
        f"/api/teams/{team_id}/exit-session",
        headers=instructor,
        json={"participant_names": [name], "questions_per_student": 1},
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"]
