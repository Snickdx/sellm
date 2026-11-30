"""Keep admin accounts in one group so they can use exit interviews.

Exit interviews and the group page both require a team membership. Admin
accounts are not created through the class-roster claim flow, so without
this they land on an empty exit hub.

The admin team also gets sample sprint reports + a fixture://demo repo so
instructors can exercise the exit flow without real PDFs or GitHub PRs.
"""

from __future__ import annotations

import secrets

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from app.models.exit import RepoIndexStatus, RepositorySubmission, Team, TeamMember
from app.providers.github import get_repository_provider, parse_repo_url
from app.settings import get_settings
from app.storage.conversation_store import ROLE_ADMIN, User, normalize_role

ADMIN_GROUP_NAME = "Admins"
ADMIN_TEAM_KIND = "admin"
ADMIN_FIXTURE_REPO = "fixture://demo"
ADMIN_DEFAULT_SCENARIO = "library"


def _invite_code(db: Session) -> str:
    code = secrets.token_hex(4).upper()
    while db.exec(select(Team).where(Team.invite_code == code)).first() is not None:
        code = secrets.token_hex(4).upper()
    return code


def _is_admin(user: User) -> bool:
    role = normalize_role(getattr(user, "role", None), is_admin=bool(getattr(user, "is_admin", False)))
    return role == ROLE_ADMIN and user.id is not None


def _admin_team(db: Session) -> Team | None:
    return db.exec(
        select(Team).where(Team.kind == ADMIN_TEAM_KIND).order_by(Team.created_at)
    ).first()


def ensure_admin_exit_fixtures(db: Session, team: Team | None = None) -> Team | None:
    """Attach sample sprint reports + indexed fixture repo to the admin team."""
    team = team or _admin_team(db)
    if team is None:
        return None

    if not (team.scenario_slug or "").strip():
        team.scenario_slug = ADMIN_DEFAULT_SCENARIO
        db.add(team)

    owners = [str(n).strip() for n in (team.participant_names or []) if str(n).strip()]
    if not owners:
        owners = ["instructor"]
        team.participant_names = owners
        flag_modified(team, "participant_names")
        db.add(team)

    from app.services.sprint_report_store import seed_sample_ready_bundle

    # Sample reports include fake PR URLs — PR warnings stay empty for admin tests.
    seed_sample_ready_bundle(db, team, owners=owners, with_pr=True, force=False)

    settings = get_settings()
    ref = parse_repo_url(ADMIN_FIXTURE_REPO)
    provider = get_repository_provider(settings, ref)
    head = provider.resolve_head(ref, "main")
    sha = str(head.get("sha") or "").strip().lower()
    if not sha:
        raise RuntimeError("fixture://demo did not resolve a commit SHA")

    row = db.exec(
        select(RepositorySubmission).where(RepositorySubmission.team_id == team.id)
    ).first()
    if row is None:
        row = RepositorySubmission(
            team_id=team.id,
            github_url=ADMIN_FIXTURE_REPO,
            owner=ref.owner,
            repo=ref.repo,
            branch="main",
            commit_sha=sha,
            index_status=RepoIndexStatus.pending.value,
        )
        db.add(row)
        db.flush()
    else:
        needs_refresh = (
            row.github_url != ADMIN_FIXTURE_REPO
            or row.commit_sha != sha
            or row.index_status != RepoIndexStatus.ready.value
            or not row.index_json
        )
        if needs_refresh:
            row.github_url = ADMIN_FIXTURE_REPO
            row.owner = ref.owner
            row.repo = ref.repo
            row.branch = "main"
            row.commit_sha = sha
            row.index_status = RepoIndexStatus.pending.value
            row.index_error = None
            db.add(row)
            db.flush()

    if row.index_status != RepoIndexStatus.ready.value or not row.index_json:
        from app.repo.ingest import analyze_submission

        analyze_submission(db, row.id, settings=settings)
        db.refresh(row)

    return team


def ensure_admin_group(engine) -> None:
    """Create the admin group if needed and sync its members to current admin accounts."""
    with Session(engine) as db:
        users = list(db.exec(select(User)).all())
        admins = [u for u in users if _is_admin(u)]
        admin_ids = {int(u.id) for u in admins}

        teams = list(
            db.exec(select(Team).where(Team.kind == ADMIN_TEAM_KIND).order_by(Team.created_at)).all()
        )
        if not teams:
            if not admins:
                return
            team = Team(
                name=ADMIN_GROUP_NAME,
                kind=ADMIN_TEAM_KIND,
                invite_code=_invite_code(db),
                scenario_slug=ADMIN_DEFAULT_SCENARIO,
            )
            db.add(team)
            db.flush()
        else:
            team = teams[0]

        label = (team.name or ADMIN_GROUP_NAME).strip() or ADMIN_GROUP_NAME
        clear_labels = {ADMIN_GROUP_NAME, label}

        members = list(db.exec(select(TeamMember).where(TeamMember.team_id == team.id)).all())
        member_ids = {int(m.user_id) for m in members}

        for member in members:
            if int(member.user_id) in admin_ids:
                continue
            db.delete(member)
        for admin in admins:
            uid = int(admin.id)
            if uid not in member_ids:
                db.add(TeamMember(team_id=team.id, user_id=uid))

        names = sorted((a.username or "").strip() for a in admins if (a.username or "").strip())
        if list(team.participant_names or []) != names:
            team.participant_names = names
            flag_modified(team, "participant_names")
            db.add(team)

        for user in users:
            if user.id is None:
                continue
            uid = int(user.id)
            current = (user.group_name or "").strip()
            if uid in admin_ids:
                if current != label:
                    user.group_name = label
                    db.add(user)
            elif uid in member_ids and current in clear_labels:
                user.group_name = None
                db.add(user)

        db.commit()

        try:
            ensure_admin_exit_fixtures(db, team)
            db.commit()
        except Exception as exc:  # noqa: BLE001 — startup must not die on fixture issues
            db.rollback()
            print(f"⚠ Admin exit fixtures not ready: {exc}")
