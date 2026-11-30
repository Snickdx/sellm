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
