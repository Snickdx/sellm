"""Helpers to seed sprint-report bundles in tests."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO

from sqlmodel import Session

from app.examiner.sprint_reports import rollup_facts
from app.models.exit import SprintReportBundle, SprintReportStatus


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def ready_report(
    sprint_number: int,
    *,
    owner: str = "Alex Rivera",
    with_pr: bool = True,
    impl_title: str | None = None,
) -> dict:
    title = impl_title or f"Implement feature sprint {sprint_number}"
    pr = f"https://github.com/org/demo/pull/{sprint_number}" if with_pr else None
    warnings = []
    if not with_pr:
        warnings.append(
            f"Implementation task #{sprint_number} {title!r} ({owner}) has no GitHub PR URL"
        )
    return {
        "sprint_number": sprint_number,
        "filename": f"sprint-{sprint_number}.pdf",
        "stored_path": f"/tmp/sprint-{sprint_number}.pdf",
        "uploaded_at": _utc(),
        "parse_status": "ok",
        "error": None,
        "warnings": warnings,
        "tasks": [
            {
                "section": "planning",
                "owner": owner,
                "task_number": sprint_number,
                "title": f"Plan {title}",
                "link": "https://trello.com/c/abc",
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
                "comments": "done" if with_pr else "still coding",
                "pr_urls": [pr] if pr else [],
                "is_implementation": True,
            },
            {
                "section": "review",
                "owner": owner,
                "task_number": 10 + sprint_number,
                "title": "Sprint 1 class diagram",
                "link": None,
                "status": "Completed",
                "comments": "updated",
                "pr_urls": [],
                "is_implementation": False,
            },
        ],
    }


def seed_sprint_bundle(
    engine,
    team_id: str,
    *,
    owners: list[str] | None = None,
    with_pr: bool = True,
    tasks_verified: bool = True,
) -> SprintReportBundle:
    from uuid import uuid4

    names = [n for n in (owners or ["Alex Rivera"]) if str(n).strip()] or ["Alex Rivera"]
    reports = []
    for n in (1, 2, 3):
        owner = names[(n - 1) % len(names)]
        report = ready_report(n, owner=owner, with_pr=with_pr)
        for task in report["tasks"]:
            task["id"] = str(uuid4())
        reports.append(report)
    from sqlalchemy.orm.attributes import flag_modified
    from sqlmodel import select

    facts = rollup_facts(
        reports,
        tasks_verified=tasks_verified,
        tasks_verified_at=_utc() if tasks_verified else None,
    )
    status = (
        SprintReportStatus.ready.value
        if tasks_verified
        else SprintReportStatus.incomplete.value
    )
    with Session(engine) as db:
        row = db.exec(
            select(SprintReportBundle).where(SprintReportBundle.team_id == team_id)
        ).first()
        if row is None:
            row = SprintReportBundle(
                team_id=team_id,
                status=status,
                reports_json=reports,
                facts_json=facts,
            )
            db.add(row)
        else:
            row.status = status
            row.reports_json = reports
            row.facts_json = facts
            flag_modified(row, "reports_json")
            flag_modified(row, "facts_json")
            db.add(row)
        db.commit()
        db.refresh(row)
        return row


def markdown_sprint_text(sprint_number: int = 1) -> str:
    return f"""# 5. Sprints

## Sprint Number {sprint_number}

### Planning (done at the beginning)

| Owner | Task Number & Title |
| --- | --- |
| Sally | [#1 Setup Repository](https://trello.com/c/repo) |
| Chris | [#2 Implement booking API](https://trello.com/c/api) |

### Review (done at the end)

| Owner | Task Number & Title | Status | Comments |
| --- | --- | --- | --- |
| Sally | [#1 Setup Repository](https://trello.com/c/repo) | Completed | GG easy |
| Chris | [#2 Implement booking API](https://github.com/org/demo/pull/12) | Completed | merged |
| Chris | #3 Implement notifications | Incomplete | Halfway — still need tests |
"""


def minimal_pdf_bytes(text: str) -> bytes:
    """Build a tiny one-page PDF containing `text` (enough for pdfplumber extract_text)."""
    # Simple Type1 Helvetica page; wrap long lines.
    lines = []
    for raw in text.splitlines() or [""]:
        chunk = raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        while chunk:
            lines.append(chunk[:90])
            chunk = chunk[90:]
        if not raw:
            lines.append("")
    y = 750
    content_ops = ["BT", "/F1 10 Tf", "50 750 Td"]
    first = True
    for line in lines[:60]:
        if not first:
            content_ops.append("0 -12 Td")
        content_ops.append(f"({line}) Tj")
        first = False
        y -= 12
        if y < 50:
            break
    content_ops.append("ET")
    stream = "\n".join(content_ops).encode("latin-1", errors="replace")
    objs: list[bytes] = []
    objs.append(b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n")
    objs.append(b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n")
    objs.append(
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
    )
    objs.append(
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode() + stream + b"\nendstream\nendobj\n"
    )
    objs.append(b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n")
    out = BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(offsets)}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return out.getvalue()
