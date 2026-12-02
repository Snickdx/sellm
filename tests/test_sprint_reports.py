"""Sprint report parse + upload gate for exit interviews."""

from __future__ import annotations

from app.examiner.planner import generate_question_plan
from app.examiner.sprint_reports import (
    bundle_is_ready,
    parse_sprint_report_content,
    rollup_facts,
)
from tests.helpers_sprint_reports import (
    markdown_sprint_text,
    minimal_pdf_bytes,
    ready_report,
    seed_sprint_bundle,
)


def _login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_parse_markdown_sprint_tables_extracts_tasks_and_pr_warning():
    text = markdown_sprint_text(1)
    result = parse_sprint_report_content(
        text,
        enrolled_names=["Sally", "Chris"],
        sprint_hint=1,
    )
    assert result.parse_status == "ok"
    assert result.sprint_number == 1
    owners = {t.owner for t in result.tasks}
    assert "Sally" in owners and "Chris" in owners
    impl = [t for t in result.tasks if t.is_implementation]
    assert any(t.pr_urls for t in impl)
    assert any("no GitHub PR URL" in w for w in result.warnings)


def test_rollup_and_ready_requires_three_ok_reports_and_verification():
    from app.examiner.sprint_reports import bundle_parsed

    reports = [ready_report(1), ready_report(2)]
    assert bundle_parsed(reports) is False
    assert bundle_is_ready(reports, tasks_verified=True) is False
    reports.append(ready_report(3))
    assert bundle_parsed(reports) is True
    assert bundle_is_ready(reports) is False
    assert bundle_is_ready(reports, tasks_verified=True) is True
    facts = rollup_facts(reports, tasks_verified=True)
    assert "Alex Rivera" in facts["by_member"]
    assert facts["team_outputs"]
    assert facts["tasks_verified"] is True


def test_planner_uses_member_sprint_task_in_ownership_prompt():
    facts = rollup_facts(
        [ready_report(n, owner="Alex Rivera") for n in (1, 2, 3)],
        tasks_verified=True,
    )
    plan = generate_question_plan(
        participant_user_ids=[-1],
        index={"commit_sha": "abc", "files": [{"path": "app/main.py", "language": "python", "line_count": 40}]},
        questions_per_student=3,
        scenario_slug="library",
        sprint_facts=facts,
        participant_names=["Alex Rivera"],
    )
    # With sprint facts, ownership is asked first so short interviews cite report tasks.
    assert plan["questions"][0]["competency"] == "feature_ownership"
    ownership = plan["questions"][0]
    assert "Sprint report task" in ownership["prompt"]
    assert "Implement feature sprint" in ownership["prompt"]
    assert any("github.com/org/demo/pull" in f for f in ownership["follow_ups"])
    assert plan.get("sprint_context", {}).get("by_participant", {}).get("-1", {}).get("task_count", 0) > 0
    pattern = next(q for q in plan["questions"] if q["competency"] == "special_feature_pattern")
    assert "sprint report task" in pattern["prompt"].lower()
    assert plan["planner_version"].startswith("comp3613-planner-v5")


def test_planner_does_not_cite_teammate_tasks_for_unmatched_interviewee():
    reports = [
        ready_report(1, owner="Alex Rivera"),
        ready_report(2, owner="Alex Rivera"),
        ready_report(3, owner="Alex Rivera"),
    ]
    facts = rollup_facts(reports, tasks_verified=True)
    plan = generate_question_plan(
        participant_user_ids=[-1],
        index={"commit_sha": "abc", "files": [{"path": "app/main.py", "language": "python", "line_count": 40}]},
        questions_per_student=3,
        scenario_slug="library",
        sprint_facts=facts,
        participant_names=["Sam Lee"],
    )
    ownership = plan["questions"][0]
    assert ownership["competency"] == "feature_ownership"
    assert "Sprint report task" not in ownership["prompt"]
    assert plan["sprint_context"]["by_participant"]["-1"]["matched_member"] is False


def test_exit_session_requires_verified_sprint_tasks(client):
    admin = _login(client, "instructor", "instructor-dev")
    student = _login(client, "studenta", "password123")
    team = client.post(
        "/api/admin/teams",
        headers=admin,
        json={
            "name": "Sprint Gate",
            "scenario_slug": "library",
            "owner_username": "studenta",
            "github_url": "fixture://demo",
            "participant_names": ["Alex Rivera"],
        },
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]

    blocked = client.post(
        f"/api/teams/{team_id}/exit-session",
        headers=student,
        json={"questions_per_student": 1},
    )
    assert blocked.status_code == 400
    assert "sprint" in blocked.json()["detail"].lower()

    # Upload only two → still blocked
    for n in (1, 2):
        pdf = minimal_pdf_bytes(markdown_sprint_text(n))
        up = client.post(
            f"/api/teams/{team_id}/sprint-reports/{n}",
            headers=student,
            files={"file": (f"sprint-{n}.pdf", pdf, "application/pdf")},
        )
        assert up.status_code == 200, up.text
        assert up.json()["ready"] is False

    still = client.post(
        f"/api/teams/{team_id}/exit-session",
        headers=student,
        json={"questions_per_student": 1},
    )
    assert still.status_code == 400

    pdf = minimal_pdf_bytes(markdown_sprint_text(3))
    up3 = client.post(
        f"/api/teams/{team_id}/sprint-reports/3",
        headers=student,
        files={"file": ("sprint-3.pdf", pdf, "application/pdf")},
    )
    assert up3.status_code == 200, up3.text
    # Parser may or may not extract tables from minimal PDF text; seed verified bundle.
    import app.api.app as app_module

    if not up3.json().get("ready"):
        seed_sprint_bundle(
            app_module.conversation_store.engine,
            team_id,
            owners=["Alex Rivera"],
            tasks_verified=True,
        )

    ok = client.post(
        f"/api/teams/{team_id}/exit-session",
        headers=student,
        json={"questions_per_student": 1},
    )
    assert ok.status_code == 201, ok.text


def test_students_can_edit_and_verify_sprint_tasks(client):
    admin = _login(client, "instructor", "instructor-dev")
    student = _login(client, "studenta", "password123")
    team = client.post(
        "/api/admin/teams",
        headers=admin,
        json={
            "name": "Task Review",
            "scenario_slug": "library",
            "owner_username": "studenta",
            "github_url": "fixture://demo",
            "participant_names": ["Alex Rivera", "Sam Lee"],
        },
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]
    import app.api.app as app_module

    seed_sprint_bundle(
        app_module.conversation_store.engine,
        team_id,
        owners=["Alex Rivera"],
        tasks_verified=False,
    )

    listed = client.get(f"/api/teams/{team_id}/sprint-reports", headers=student)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["parsed"] is True
    assert body["ready"] is False
    assert body["tasks_verified"] is False
    assert body["tasks"]
    assert "Alex Rivera" in (body.get("member_names") or [])

    tasks = []
    for task in body["tasks"]:
        row = dict(task)
        # Reassign every other task to Sam so ownership matching is testable.
        if int(row.get("task_number") or 0) % 2 == 0:
            row["owner"] = "Sam Lee"
        else:
            row["owner"] = "Alex Rivera"
        tasks.append(row)

    saved = client.put(
        f"/api/teams/{team_id}/sprint-reports/tasks",
        headers=student,
        json={"tasks": tasks, "verify": True},
    )
    assert saved.status_code == 200, saved.text
    verified = saved.json()
    assert verified["ready"] is True
    assert verified["tasks_verified"] is True
    owners = {t["owner"] for t in verified["tasks"]}
    assert owners == {"Alex Rivera", "Sam Lee"}

    bad = client.put(
        f"/api/teams/{team_id}/sprint-reports/tasks",
        headers=student,
        json={
            "tasks": [
                {
                    **tasks[0],
                    "owner": "Not A Member",
                    "title": "Broken ownership",
                }
            ],
            "verify": True,
        },
    )
    assert bad.status_code == 400


def test_group_payload_includes_sprint_reports(client):
    admin = _login(client, "instructor", "instructor-dev")
    student = _login(client, "studenta", "password123")
    team = client.post(
        "/api/admin/teams",
        headers=admin,
        json={
            "name": "Sprint Group",
            "scenario_slug": "library",
            "owner_username": "studenta",
            "github_url": "fixture://demo",
            "participant_names": ["Alex Rivera"],
        },
    )
    team_id = team.json()["id"]
    import app.api.app as app_module

    seed_sprint_bundle(app_module.conversation_store.engine, team_id, owners=["Alex Rivera"])
    group = client.get("/api/me/group", headers=student)
    assert group.status_code == 200, group.text
    body = group.json()
    assert body["sprint_reports_ready"] is True
    assert body["sprint_reports"]["ready"] is True


def test_admin_can_view_and_download_sprint_reports(client, tmp_path):
    admin = _login(client, "instructor", "instructor-dev")
    team = client.post(
        "/api/admin/teams",
        headers=admin,
        json={
            "name": "Admin Sprint View",
            "scenario_slug": "library",
            "owner_username": "studenta",
            "github_url": "fixture://demo",
            "participant_names": ["Alex Rivera"],
        },
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]

    # Real upload so a PDF exists on disk for download.
    pdf = minimal_pdf_bytes(markdown_sprint_text(1))
    up = client.post(
        f"/api/teams/{team_id}/sprint-reports/1",
        headers=admin,
        files={"file": ("sprint-1.pdf", pdf, "application/pdf")},
    )
    assert up.status_code == 200, up.text

    listed = client.get(f"/api/admin/teams", headers=admin)
    assert listed.status_code == 200
    row = next(t for t in listed.json() if t["id"] == team_id)
    assert row.get("sprint_reports") is not None
    assert any(r.get("sprint_number") == 1 for r in (row["sprint_reports"].get("reports") or []))

    dl = client.get(f"/api/teams/{team_id}/sprint-reports/1/file", headers=admin)
    assert dl.status_code == 200, dl.text
    assert dl.content.startswith(b"%PDF")
    assert "pdf" in (dl.headers.get("content-type") or "").lower()
