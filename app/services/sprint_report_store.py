"""Persist and summarize team sprint-report PDF bundles."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from app.examiner.sprint_reports import (
    bundle_is_ready,
    bundle_parsed,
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
        facts_json={
            "team_outputs": [],
            "by_member": {},
            "pr_warnings": [],
            "tasks_verified": False,
            "tasks_verified_at": None,
        },
    )
    db.add(row)
    db.flush()
    return row


def storage_dir_for(team_id: str) -> Path:
    root = Path(get_settings().storage_sprint_reports_dir)
    path = root / team_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ensure_task_ids(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in tasks or []:
        row = dict(raw or {})
        if not str(row.get("id") or "").strip():
            row["id"] = str(uuid4())
        out.append(row)
    return out


def _normalize_task(raw: dict[str, Any], *, sprint_number: int) -> dict[str, Any]:
    section = str(raw.get("section") or "review").strip().lower()
    if section not in {"planning", "review"}:
        section = "review"
    owner = str(raw.get("owner") or "").strip()
    title = str(raw.get("title") or "").strip()
    task_number = raw.get("task_number")
    if task_number is not None and str(task_number).strip() != "":
        try:
            task_number = int(task_number)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid task_number for sprint {sprint_number}") from exc
    else:
        task_number = None
    pr_urls = []
    seen: set[str] = set()
    for url in raw.get("pr_urls") or []:
        u = str(url or "").strip().rstrip("/")
        if not u:
            continue
        key = u.lower()
        if key in seen:
            continue
        seen.add(key)
        pr_urls.append(u)
    link = str(raw.get("link") or "").strip() or None
    status = str(raw.get("status") or "").strip() or None
    comments = str(raw.get("comments") or "").strip() or None
    return {
        "id": str(raw.get("id") or "").strip() or str(uuid4()),
        "section": section,
        "owner": owner,
        "task_number": task_number,
        "title": title,
        "link": link,
        "status": status,
        "comments": comments,
        "pr_urls": pr_urls,
        "is_implementation": bool(raw.get("is_implementation")),
    }


def _match_enrolled(owner: str, enrolled: list[str]) -> str | None:
    raw = (owner or "").strip()
    if not raw or not enrolled:
        return None
    lower = {n.strip().lower(): n.strip() for n in enrolled if (n or "").strip()}
    hit = lower.get(raw.lower())
    if hit:
        return hit
    for key, canon in lower.items():
        if raw.lower() in key or key in raw.lower():
            return canon
    return None


def _refresh_bundle_status(
    row: SprintReportBundle,
    *,
    mark_verified: bool = False,
    clear_verified: bool = False,
) -> None:
    reports = list(row.reports_json or [])
    for report in reports:
        report["tasks"] = _ensure_task_ids(list(report.get("tasks") or []))
    prev = row.facts_json or {}
    verified = bool(prev.get("tasks_verified"))
    verified_at = prev.get("tasks_verified_at")
    if clear_verified:
        verified = False
        verified_at = None
    if mark_verified:
        verified = True
        verified_at = _utc_now().isoformat()
    facts = rollup_facts(
        reports,
        tasks_verified=verified,
        tasks_verified_at=verified_at if verified else None,
    )
    row.reports_json = reports
    row.facts_json = facts
    parsed = bundle_parsed(reports)
    if bundle_is_ready(reports, tasks_verified=verified):
        row.status = SprintReportStatus.ready.value
    elif parsed:
        # Three PDFs parsed; waiting on student task verification.
        row.status = SprintReportStatus.incomplete.value
    elif any(r.get("parse_status") == "error" for r in reports):
        row.status = SprintReportStatus.incomplete.value
    else:
        row.status = SprintReportStatus.incomplete.value
    row.updated_at = _utc_now()
    flag_modified(row, "reports_json")
    flag_modified(row, "facts_json")


def _flat_tasks(row: SprintReportBundle) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for report in row.reports_json or []:
        sprint = report.get("sprint_number")
        for task in report.get("tasks") or []:
            entry = dict(task)
            entry["sprint_number"] = sprint
            tasks.append(entry)
    tasks.sort(
        key=lambda t: (
            int(t.get("sprint_number") or 0),
            0 if t.get("section") == "planning" else 1,
            int(t.get("task_number") or 10_000),
            str(t.get("title") or ""),
        )
    )
    return tasks


def bundle_summary(
    row: SprintReportBundle | None,
    *,
    member_names: list[str] | None = None,
) -> dict[str, Any]:
    if row is None:
        return {
            "status": SprintReportStatus.incomplete.value,
            "ready": False,
            "parsed": False,
            "tasks_verified": False,
            "tasks_verified_at": None,
            "reports": [],
            "tasks": [],
            "member_names": list(member_names or []),
            "pr_warnings": [],
            "facts": None,
        }
    facts = row.facts_json or {}
    verified = bool(facts.get("tasks_verified"))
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
                "tasks": list(r.get("tasks") or []),
            }
        )
    return {
        "status": row.status,
        "ready": row.status == SprintReportStatus.ready.value and verified,
        "parsed": bundle_parsed(list(row.reports_json or [])),
        "tasks_verified": verified,
        "tasks_verified_at": facts.get("tasks_verified_at"),
        "reports": sorted(reports, key=lambda x: x.get("sprint_number") or 0),
        "tasks": _flat_tasks(row),
        "member_names": list(member_names or sorted((facts.get("by_member") or {}).keys())),
        "pr_warnings": list(facts.get("pr_warnings") or []),
        "facts": {
            "team_output_count": len(facts.get("team_outputs") or []),
            "members": sorted((facts.get("by_member") or {}).keys()),
            "tasks_verified": verified,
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
        "tasks": _ensure_task_ids(parsed.to_dict()["tasks"]),
    }

    row = ensure_bundle(db, team.id)
    reports = [r for r in (row.reports_json or []) if int(r.get("sprint_number") or 0) != sprint_n]
    reports.append(report_row)
    reports.sort(key=lambda r: int(r.get("sprint_number") or 0))
    row.reports_json = reports
    # Re-upload invalidates prior verification — students must re-check owners.
    _refresh_bundle_status(row, clear_verified=True)
    db.add(row)
    db.flush()
    return row


def update_bundle_tasks(
    db: Session,
    *,
    team: Team,
    tasks: list[dict[str, Any]],
    verify: bool = False,
) -> SprintReportBundle:
    """Replace editable sprint tasks and optionally mark them verified."""
    row = get_bundle(db, team.id)
    if row is None or not (row.reports_json or []):
        raise ValueError("Upload sprint report PDFs before editing tasks")
    if not bundle_parsed(list(row.reports_json or [])):
        raise ValueError("All 3 sprint reports must parse successfully before verifying tasks")

    enrolled = enrolled_names_for_team(db, team)
    by_sprint: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: []}
    for raw in tasks or []:
        try:
            sprint_n = int(raw.get("sprint_number"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Each task needs sprint_number 1, 2, or 3") from exc
        if sprint_n not in by_sprint:
            raise ValueError("Each task needs sprint_number 1, 2, or 3")
        task = _normalize_task(raw, sprint_number=sprint_n)
        if not task["owner"] or not task["title"]:
            raise ValueError(f"Sprint {sprint_n} tasks need both owner and title")
        if verify:
            matched = _match_enrolled(task["owner"], enrolled)
            if not matched:
                raise ValueError(
                    f"Owner {task['owner']!r} is not a group member — "
                    "pick a classmate name so exit questions match the interviewee"
                )
            task["owner"] = matched
        by_sprint[sprint_n].append(task)

    reports = list(row.reports_json or [])
    present = {int(r.get("sprint_number") or 0) for r in reports}
    for sprint_n in (1, 2, 3):
        if sprint_n not in present:
            continue
        if verify and not by_sprint[sprint_n]:
            raise ValueError(f"Sprint {sprint_n} needs at least one task before verification")

    for report in reports:
        sprint_n = int(report.get("sprint_number") or 0)
        if sprint_n in by_sprint:
            report["tasks"] = by_sprint[sprint_n]
            # Clear owner-mismatch warnings; students corrected owners in the editor.
            report["warnings"] = [
                w
                for w in (report.get("warnings") or [])
                if "not in enrolled" not in str(w)
            ]
            # Recompute missing-PR warnings for implementation tasks.
            pr_warns = []
            for task in report["tasks"]:
                if task.get("is_implementation") and not (task.get("pr_urls") or []):
                    pr_warns.append(
                        f"Implementation task #{task.get('task_number') or '?'} "
                        f"{task.get('title')!r} ({task.get('owner')}) has no GitHub PR URL"
                    )
            # Keep non-PR parse warnings, replace PR ones.
            kept = [
                w
                for w in (report.get("warnings") or [])
                if "no GitHub PR URL" not in str(w)
            ]
            report["warnings"] = kept + pr_warns

    row.reports_json = reports
    _refresh_bundle_status(row, mark_verified=verify, clear_verified=not verify)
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
        "tasks": _ensure_task_ids(
            [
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
            ]
        ),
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
        and bool((row.facts_json or {}).get("tasks_verified"))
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
    facts = rollup_facts(
        reports,
        tasks_verified=True,
        tasks_verified_at=_utc_now().isoformat(),
    )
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
