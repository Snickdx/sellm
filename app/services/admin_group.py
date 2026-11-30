"""Keep admin accounts in one group so they can use exit interviews.

Exit interviews and the group page both require a team membership. Admin
accounts are not created through the class-roster claim flow, so without
this they land on an empty exit hub.
"""

from __future__ import annotations

import secrets

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from app.models.exit import Team, TeamMember
from app.storage.conversation_store import ROLE_ADMIN, User, normalize_role

ADMIN_GROUP_NAME = "Admins"
ADMIN_TEAM_KIND = "admin"


def _invite_code(db: Session) -> str:
    code = secrets.token_hex(4).upper()
    while db.exec(select(Team).where(Team.invite_code == code)).first() is not None:
        code = secrets.token_hex(4).upper()
    return code


def _is_admin(user: User) -> bool:
    role = normalize_role(getattr(user, "role", None), is_admin=bool(getattr(user, "is_admin", False)))
    return role == ROLE_ADMIN and user.id is not None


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
