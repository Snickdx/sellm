"""Parse COMP 3613 sprint-report PDFs into team/member contribution facts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

PR_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/[\w.-]+/[\w.-]+/pull/\d+",
    re.IGNORECASE,
)
# Markdown / wiki style: [Title](url) or raw URLs.
LINK_MD_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
TASK_NUM_RE = re.compile(r"#?\s*(\d+)\s*(.*)$")
SPRINT_NUM_RE = re.compile(
    r"sprint\s*(?:number\s*)?(\d+)",
    re.IGNORECASE,
)

_NON_IMPL_HINTS = (
    "diagram",
    "class diagram",
    "sequence diagram",
    "readme",
    "wiki",
    "documentation",
    "docs",
    "setup repository",
    "setup heroku",
    "setup project",
    "planning",
    "report",
    "presentation",
    "slide",
)


@dataclass
class SprintTask:
    section: str  # planning | review
    owner: str
    task_number: int | None
    title: str
    link: str | None = None
    status: str | None = None
    comments: str | None = None
    pr_urls: list[str] = field(default_factory=list)
    is_implementation: bool = False
    id: str | None = None


@dataclass
class SprintParseResult:
    sprint_number: int | None
    tasks: list[SprintTask] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    parse_status: str = "ok"  # ok | error
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sprint_number": self.sprint_number,
            "parse_status": self.parse_status,
            "error": self.error,
            "warnings": list(self.warnings),
            "tasks": [task_to_dict(t) for t in self.tasks],
        }


def task_to_dict(t: SprintTask) -> dict[str, Any]:
    return {
        "id": t.id,
        "section": t.section,
        "owner": t.owner,
        "task_number": t.task_number,
        "title": t.title,
        "link": t.link,
        "status": t.status,
        "comments": t.comments,
        "pr_urls": list(t.pr_urls),
        "is_implementation": t.is_implementation,
    }


def _norm_header(cell: Any) -> str:
    return re.sub(r"\s+", " ", str(cell or "").strip().lower())


def _cell(row: list[Any], idx: int) -> str:
    if idx < 0 or idx >= len(row):
        return ""
    return str(row[idx] or "").strip()


def _extract_link_and_title(raw: str) -> tuple[str, str | None]:
    text = (raw or "").strip()
    if not text:
        return "", None
    md = LINK_MD_RE.search(text)
    if md:
        return md.group(1).strip(), unquote(md.group(2).strip())
    urls = re.findall(r"https?://[^\s\]>|]+", text)
    if urls:
        title = text
        for u in urls:
            title = title.replace(u, "").strip(" -|")
        return (title or urls[0]), urls[0]
    return text, None


def _parse_task_number_title(raw: str) -> tuple[int | None, str, str | None]:
    title, link = _extract_link_and_title(raw)
    m = TASK_NUM_RE.match(title.strip())
    if m:
        rest = (m.group(2) or "").strip(" -–—:")
        return int(m.group(1)), rest or title, link
    return None, title, link


def _find_prs(*parts: str | None) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        for m in PR_URL_RE.finditer(part):
            url = m.group(0)
            key = url.lower().rstrip("/")
            if key not in seen:
                seen.add(key)
                found.append(url.rstrip("/"))
    return found


def is_implementation_task(title: str, *, section: str) -> bool:
    """Review tasks are implementation unless clearly docs/setup/diagram."""
    if section != "review":
        return False
    t = (title or "").strip().lower()
    if not t:
        return False
    return not any(h in t for h in _NON_IMPL_HINTS)


def _match_owner(owner: str, enrolled: list[str]) -> tuple[str, bool]:
    raw = (owner or "").strip()
    if not raw:
        return "", False
    if not enrolled:
        return raw, True
    lower = {n.strip().lower(): n.strip() for n in enrolled if (n or "").strip()}
    hit = lower.get(raw.lower())
    if hit:
        return hit, True
    # First-name / substring soft match
    for key, canon in lower.items():
        if raw.lower() in key or key in raw.lower():
            return canon, True
    return raw, False


def _header_map(row: list[Any]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for i, cell in enumerate(row):
        h = _norm_header(cell)
        if not h:
            continue
        if "owner" in h:
            mapping["owner"] = i
        elif "task" in h or "title" in h or "number" in h:
            mapping.setdefault("task", i)
        elif "status" in h:
            mapping["status"] = i
        elif "comment" in h:
            mapping["comments"] = i
        elif "link" in h or "url" in h or "pr" in h:
            mapping.setdefault("link", i)
    return mapping


def _row_looks_like_header(row: list[Any]) -> bool:
    joined = " ".join(_norm_header(c) for c in row)
    return "owner" in joined and ("task" in joined or "title" in joined)


def detect_sprint_number(text: str, hint: int | None = None) -> int | None:
    if hint and 1 <= hint <= 3:
        # Prefer explicit heading when present; else use hint.
        m = SPRINT_NUM_RE.search(text or "")
        if m:
            n = int(m.group(1))
            if 1 <= n <= 9:
                return n
        return hint
    m = SPRINT_NUM_RE.search(text or "")
    if m:
        n = int(m.group(1))
        if 1 <= n <= 9:
            return n
    return hint


def _section_from_context(text_before: str) -> str | None:
    chunk = (text_before or "")[-400:].lower()
    # Prefer the most recent section heading.
    plan_i = max(chunk.rfind("planning"), chunk.rfind("## planning"), chunk.rfind("### planning"))
    rev_i = max(chunk.rfind("review"), chunk.rfind("## review"), chunk.rfind("### review"))
    if plan_i < 0 and rev_i < 0:
        return None
    if rev_i > plan_i:
        return "review"
    return "planning"


def parse_markdown_tables(text: str) -> list[list[list[str]]]:
    """Extract GitHub-flavored markdown pipe tables from plain text."""
    lines = (text or "").splitlines()
    tables: list[list[list[str]]] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if "|" in line and not set(line.replace("|", "").replace("-", "").replace(":", "").strip()):
            i += 1
            continue
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{3,}", lines[i + 1].strip()):
            header = [c.strip() for c in line.strip("|").split("|")]
            i += 2
            rows = [header]
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            tables.append(rows)
            continue
        i += 1
    return tables


def _tasks_from_table(
    table: list[list[Any]],
    *,
    section: str,
    enrolled: list[str],
) -> tuple[list[SprintTask], list[str]]:
    if not table:
        return [], []
    start = 0
    mapping = _header_map(table[0]) if table else {}
    if mapping.get("owner") is not None and mapping.get("task") is not None:
        start = 1
    elif len(table) > 1 and _row_looks_like_header(table[0]):
        mapping = _header_map(table[0])
        start = 1
    else:
        # Assume Owner | Task [| Status | Comments]
        mapping = {"owner": 0, "task": 1}
        if table and len(table[0]) >= 4:
            mapping["status"] = 2
            mapping["comments"] = 3
        elif table and len(table[0]) >= 3:
            mapping["status"] = 2

    tasks: list[SprintTask] = []
    warnings: list[str] = []
    for row in table[start:]:
        if not row or all(not str(c or "").strip() for c in row):
            continue
        if _row_looks_like_header(row):
            continue
        owner_raw = _cell(row, mapping.get("owner", 0))
        task_raw = _cell(row, mapping.get("task", 1))
        if not owner_raw and not task_raw:
            continue
        status = _cell(row, mapping["status"]) if "status" in mapping else None
        comments = _cell(row, mapping["comments"]) if "comments" in mapping else None
        extra_link = _cell(row, mapping["link"]) if "link" in mapping else None
        num, title, link = _parse_task_number_title(task_raw)
        link = link or (extra_link or None)
        owner, matched = _match_owner(owner_raw, enrolled)
        if owner_raw and not matched and enrolled:
            warnings.append(f"Owner {owner_raw!r} not in enrolled group members")
        prs = _find_prs(link, title, comments, extra_link, task_raw)
        impl = is_implementation_task(title, section=section)
        if impl and not prs:
            warnings.append(
                f"Implementation task #{num or '?'} {title!r} ({owner or owner_raw}) has no GitHub PR URL"
            )
        tasks.append(
            SprintTask(
                section=section,
                owner=owner or owner_raw,
                task_number=num,
                title=title,
                link=link,
                status=status or None,
                comments=comments or None,
                pr_urls=prs,
                is_implementation=impl,
            )
        )
    return tasks, warnings


def parse_sprint_report_content(
    text: str,
    tables: list[list[list[Any]]] | None = None,
    *,
    enrolled_names: list[str] | None = None,
    sprint_hint: int | None = None,
) -> SprintParseResult:
    """Parse extracted PDF text + optional table matrices into tasks/facts."""
    enrolled = [n.strip() for n in (enrolled_names or []) if (n or "").strip()]
    result = SprintParseResult(sprint_number=detect_sprint_number(text or "", sprint_hint))
    all_tables = list(tables or [])
    if not all_tables:
        all_tables = parse_markdown_tables(text or "")

    if not all_tables:
        # Last-chance: lines that look like "Owner | #1 Title | Status | Comments"
        loose: list[list[str]] = []
        for line in (text or "").splitlines():
            if line.count("|") >= 1 and not re.match(r"^\s*\|?\s*-{3,}", line):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) >= 2 and cells[0] and cells[1]:
                    loose.append(cells)
        if loose:
            # Split into planning (2 cols) vs review (3+ cols) heuristically
            plan_rows = [r for r in loose if len(r) == 2]
            rev_rows = [r for r in loose if len(r) >= 3]
            if plan_rows:
                all_tables.append(plan_rows)
            if rev_rows:
                all_tables.append(rev_rows)

    if not all_tables:
        result.parse_status = "error"
        result.error = "No Planning/Review tables found in sprint report"
        result.warnings.append(result.error)
        return result

    # Assign sections: first 2-col-ish table → planning, 3+/status table → review
    lower_text = (text or "").lower()
    for table in all_tables:
        if not table:
            continue
        header = " ".join(_norm_header(c) for c in table[0])
        section: str | None = None
        if "status" in header or "comment" in header:
            section = "review"
        elif "owner" in header and ("task" in header or "title" in header):
            # Ambiguous — use surrounding text order via column count
            width = max(len(r) for r in table)
            section = "review" if width >= 3 else "planning"
        else:
            width = max(len(r) for r in table)
            section = "review" if width >= 3 else "planning"
        # If document order mentions Review after this table's content, keep heuristic
        if "planning" in lower_text and "review" in lower_text and section == "planning":
            # Prefer planning for 2-col
            if max(len(r) for r in table) >= 4:
                section = "review"

        tasks, warns = _tasks_from_table(table, section=section or "review", enrolled=enrolled)
        result.tasks.extend(tasks)
        result.warnings.extend(warns)

    if not result.tasks:
        result.parse_status = "error"
        result.error = "Tables found but no task rows could be parsed"
        result.warnings.append(result.error)
    return result


def extract_pdf_text_and_tables(path: Path) -> tuple[str, list[list[list[Any]]]]:
    import pdfplumber

    texts: list[str] = []
    tables: list[list[list[Any]]] = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            texts.append(page_text)
            for table in page.extract_tables() or []:
                if table:
                    tables.append(table)
    return "\n".join(texts), tables


def parse_sprint_report_pdf(
    path: Path | str,
    *,
    enrolled_names: list[str] | None = None,
    sprint_hint: int | None = None,
) -> SprintParseResult:
    pdf_path = Path(path)
    try:
        text, tables = extract_pdf_text_and_tables(pdf_path)
    except Exception as exc:  # noqa: BLE001 — surface as parse error
        return SprintParseResult(
            sprint_number=sprint_hint,
            parse_status="error",
            error=f"Failed to read PDF: {exc}",
            warnings=[f"Failed to read PDF: {exc}"],
        )
    return parse_sprint_report_content(
        text,
        tables,
        enrolled_names=enrolled_names,
        sprint_hint=sprint_hint,
    )


def rollup_facts(
    reports: list[dict[str, Any]],
    *,
    tasks_verified: bool = False,
    tasks_verified_at: str | None = None,
) -> dict[str, Any]:
    """Merge per-sprint report dicts into planner-facing facts_json."""
    team_outputs: list[dict[str, Any]] = []
    by_member: dict[str, list[dict[str, Any]]] = {}
    pr_warnings: list[str] = []

    for report in reports:
        sprint = report.get("sprint_number")
        for w in report.get("warnings") or []:
            if "PR URL" in str(w) or "not in enrolled" in str(w):
                pr_warnings.append(f"Sprint {sprint}: {w}")
            else:
                pr_warnings.append(f"Sprint {sprint}: {w}")
        for task in report.get("tasks") or []:
            entry = {
                "id": task.get("id"),
                "sprint_number": sprint,
                "section": task.get("section"),
                "owner": task.get("owner"),
                "task_number": task.get("task_number"),
                "title": task.get("title"),
                "link": task.get("link"),
                "status": task.get("status"),
                "comments": task.get("comments"),
                "pr_urls": list(task.get("pr_urls") or []),
                "is_implementation": bool(task.get("is_implementation")),
            }
            team_outputs.append(entry)
            owner = (task.get("owner") or "").strip()
            if owner:
                by_member.setdefault(owner, []).append(entry)

    return {
        "team_outputs": team_outputs,
        "by_member": by_member,
        "pr_warnings": pr_warnings,
        "tasks_verified": bool(tasks_verified),
        "tasks_verified_at": tasks_verified_at,
    }


def bundle_parsed(reports: list[dict[str, Any]]) -> bool:
    """True when sprints 1–3 each have a successful parse."""
    ok = {
        int(r["sprint_number"])
        for r in reports
        if r.get("sprint_number") in (1, 2, 3) and r.get("parse_status") == "ok"
    }
    return ok == {1, 2, 3}


def bundle_is_ready(reports: list[dict[str, Any]], *, tasks_verified: bool = False) -> bool:
    """Ready for exit interviews: three parsed reports + student-verified tasks."""
    return bundle_parsed(reports) and bool(tasks_verified)


def member_facts_for(facts: dict[str, Any] | None, display_name: str) -> list[dict[str, Any]]:
    if not facts:
        return []
    by_member = facts.get("by_member") or {}
    key = (display_name or "").strip().lower()
    for name, rows in by_member.items():
        if str(name).strip().lower() == key:
            return list(rows)
    for name, rows in by_member.items():
        n = str(name).strip().lower()
        if key and (key in n or n in key):
            return list(rows)
    return []
