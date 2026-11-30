"""Persist and summarize team sprint-report PDF bundles."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from app.examiner.sprint_reports import (
    bundle_is_ready,
    parse_sprint_report_pdf,
    rollup_facts,
)
from app.models.exit import (
    GroupClaim,
    SprintReportBundle,
    SprintReportStatus,
    Team,
)
from app.settings import get_settings


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def enrolled_names_for_team(db: Session, team: Team) -> list[str]:
    claim = db.exec(select(GroupClaim).where(GroupClaim.team_id == team.id)).first()
    if claim and claim.member_names:
        return [str(n).strip() for n in claim.member_names if str(n).strip()]
    return [str(n).strip() for n in (team.participant_names or []) if str(n).strip()]


def get_bundle(db: Session, team_id: str) -> SprintReportBundle | None:
    return db.exec(
        select(SprintReportBundle).where(SprintReportBundle.team_id == team_id)
    ).first()


def ensure_bundle(db: Session, team_id: str) -> SprintReportBundle:
    row = get_bundle(db, team_id)
    if row is not None:
        return row
    row = SprintReportBundle(
        team_id=team_id,
        status=SprintReportStatus.incomplete.value,
        reports_json=[],
        facts_json={"team_outputs": [], "by_member": {}, "pr_warnings": []},
    )
    db.add(row)
    db.flush()
    return row


def storage_dir_for(team_id: str) -> Path:
    root = Path(get_settings().storage_sprint_reports_dir)
    path = root / team_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _refresh_bundle_status(row: SprintReportBundle) -> None:
    reports = list(row.reports_json or [])
    row.facts_json = rollup_facts(reports)
    if bundle_is_ready(reports):
        row.status = SprintReportStatus.ready.value
    elif any(r.get("parse_status") == "error" for r in reports):
        # Still incomplete until all three ok; mark error only if we have failed attempts and none ready path
        row.status = SprintReportStatus.incomplete.value
    else:
        row.status = SprintReportStatus.incomplete.value
    row.updated_at = _utc_now()
    flag_modified(row, "reports_json")
    flag_modified(row, "facts_json")


def bundle_summary(row: SprintReportBundle | None) -> dict[str, Any]:
    if row is None:
        return {
            "status": SprintReportStatus.incomplete.value,
            "ready": False,
            "reports": [],
            "pr_warnings": [],
            "facts": None,
        }
    reports = []
    for r in row.reports_json or []:
        reports.append(
            {
                "sprint_number": r.get("sprint_number"),
                "filename": r.get("filename"),
                "uploaded_at": r.get("uploaded_at"),
                "parse_status": r.get("parse_status"),
                "error": r.get("error"),
                "warnings": list(r.get("warnings") or []),
                "task_count": len(r.get("tasks") or []),
            }
        )
    facts = row.facts_json or {}
    return {
        "status": row.status,
        "ready": row.status == SprintReportStatus.ready.value,
        "reports": sorted(reports, key=lambda x: x.get("sprint_number") or 0),
        "pr_warnings": list(facts.get("pr_warnings") or []),
        "facts": {
            "team_output_count": len(facts.get("team_outputs") or []),
            "members": sorted((facts.get("by_member") or {}).keys()),
        },
    }


def save_sprint_pdf(
    db: Session,
    *,
    team: Team,
    sprint_number: int,
    filename: str,
    data: bytes,
) -> SprintReportBundle:
    if sprint_number not in (1, 2, 3):
        raise ValueError("sprint_number must be 1, 2, or 3")
    settings = get_settings()
    if len(data) > settings.sprint_report_upload_max_bytes:
        raise ValueError(
            f"PDF exceeds max size ({settings.sprint_report_upload_max_bytes} bytes)"
        )
    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF sprint reports are accepted")
    if not data.startswith(b"%PDF"):
        raise ValueError("File does not look like a PDF")

    dest_dir = storage_dir_for(team.id)
    dest = dest_dir / f"sprint-{sprint_number}.pdf"
    dest.write_bytes(data)

    enrolled = enrolled_names_for_team(db, team)
    parsed = parse_sprint_report_pdf(
        dest, enrolled_names=enrolled, sprint_hint=sprint_number
    )
    # Force slot number to the upload target (file named sprint-N).
    sprint_n = sprint_number
    report_row = {
        "sprint_number": sprint_n,
        "filename": filename,
        "stored_path": str(dest),
        "uploaded_at": _utc_now().isoformat(),
        "parse_status": parsed.parse_status,
        "error": parsed.error,
        "warnings": list(parsed.warnings),
        "tasks": parsed.to_dict()["tasks"],
    }

    row = ensure_bundle(db, team.id)
    reports = [r for r in (row.reports_json or []) if int(r.get("sprint_number") or 0) != sprint_n]
    reports.append(report_row)
    reports.sort(key=lambda r: int(r.get("sprint_number") or 0))
    row.reports_json = reports
    _refresh_bundle_status(row)
    db.add(row)
    db.flush()
    return row


def _sample_report(
    sprint_number: int,
    *,
    owner: str,
    with_pr: bool = True,
) -> dict[str, Any]:
    # Distinct per-sprint titles so exit prompts visibly change with fixtures.
    titles = {
        1: "Implement workshop booking conflict check",
        2: "Implement booking confirmation emails",
        3: "Implement admin override for waitlist",
    }
    title = titles.get(sprint_number, f"Implement feature sprint {sprint_number}")
    diagram = f"Sprint {sprint_number} class diagram for booking domain"
    pr = f"https://github.com/org/demo/pull/{sprint_number}" if with_pr else None
    warnings: list[str] = []
    if not with_pr:
        warnings.append(
            f"Implementation task #{sprint_number} {title!r} ({owner}) has no GitHub PR URL"
        )
    return {
        "sprint_number": sprint_number,
        "filename": f"sample-sprint-{sprint_number}.pdf",
        "stored_path": "",
        "uploaded_at": _utc_now().isoformat(),
        "parse_status": "ok",
        "error": None,
        "warnings": warnings,
        "tasks": [
            {
                "section": "planning",
                "owner": owner,
                "task_number": sprint_number,
                "title": f"Plan {title}",
                "link": "https://trello.com/c/sample",
                "status": None,
                "comments": None,
                "pr_urls": [],
                "is_implementation": False,
            },
            {
                "section": "review",
                "owner": owner,
                "task_number": sprint_number,
                "title": title,
                "link": pr,
                "status": "Completed",
                "comments": "sample fixture",
                "pr_urls": [pr] if pr else [],
                "is_implementation": True,
            },
            {
                "section": "review",
                "owner": owner,
                "task_number": 10 + sprint_number,
                "title": diagram,
                "link": None,
                "status": "Completed",
                "comments": "sample fixture",
                "pr_urls": [],
                "is_implementation": False,
            },
        ],
    }


def seed_sample_ready_bundle(
    db: Session,
    team: Team,
    *,
    owners: list[str] | None = None,
    with_pr: bool = True,
    force: bool = False,
) -> SprintReportBundle:
    """Install three ready sample sprint reports (for admin/test teams)."""
    names = [n for n in (owners or enrolled_names_for_team(db, team)) if str(n).strip()]
    if not names:
        names = ["Admin"]
    row = get_bundle(db, team.id)
    if (
        row is not None
        and row.status == SprintReportStatus.ready.value
        and not force
        and len(row.reports_json or []) >= 3
    ):
        # Refresh stale admin samples that still use the old generic titles.
        titles = " ".join(
            str(t.get("title") or "")
            for r in (row.reports_json or [])
            for t in (r.get("tasks") or [])
        )
        if "Implement feature sprint" not in titles:
            return row
    reports = [
        _sample_report(n, owner=names[(n - 1) % len(names)], with_pr=with_pr)
        for n in (1, 2, 3)
    ]
    facts = rollup_facts(reports)
    if with_pr:
        facts["pr_warnings"] = []
    if row is None:
        row = SprintReportBundle(
            team_id=team.id,
            status=SprintReportStatus.ready.value,
            reports_json=reports,
            facts_json=facts,
        )
        db.add(row)
    else:
        row.reports_json = reports
        row.facts_json = facts
        row.status = SprintReportStatus.ready.value
        row.updated_at = _utc_now()
        flag_modified(row, "reports_json")
        flag_modified(row, "facts_json")
        db.add(row)
    db.flush()
    return row
