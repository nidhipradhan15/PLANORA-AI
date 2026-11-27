from datetime import datetime, timedelta, timezone
import secrets
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import Invitation, Notification, Project, ProjectMember, Task, Team, TeamMember, User
from app.schemas.api import InviteInput, TeamInput, TeamRoleInput
from app.services.access import require_team_member, team_role

router = APIRouter(prefix="/teams", tags=["teams"])


@router.get("")
def list_teams(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ids = [row.team_id for row in db.query(TeamMember.team_id).filter_by(user_id=user.id).all()]
    return db.query(Team).filter((Team.owner_id == user.id) | Team.id.in_(ids or [-1])).all()


@router.post("", status_code=201)
def create_team(payload: TeamInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = Team(name=payload.name, description=payload.description, owner_id=user.id)
    db.add(team); db.flush()
    db.add(TeamMember(team_id=team.id, user_id=user.id, role="leader"))
    db.commit(); db.refresh(team)
    return team


@router.get("/{team_id}")
def get_team(team_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = require_team_member(db, team_id, user)
    members = db.query(TeamMember, User).join(User, User.id == TeamMember.user_id).filter(TeamMember.team_id == team_id).all()
    project_ids = [p.id for p in db.query(Project.id).filter_by(team_id=team_id).all()]
    return {"team": team, "members": [{"id": u.id, "name": u.name, "email": u.email, "skills": u.skills, "role": m.role, "open_tasks": db.query(Task).filter(Task.project_id.in_(project_ids or [-1]), Task.assignee_id == u.id, Task.status != "Completed").count()} for m, u in members]}


@router.patch("/{team_id}")
def update_team(team_id: int, payload: TeamInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = require_team_member(db, team_id, user, leader=True)
    team.name = payload.name; team.description = payload.description
    db.commit(); db.refresh(team)
    return team


@router.delete("/{team_id}", status_code=204)
def delete_team(team_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = require_team_member(db, team_id, user, leader=True)
    projects = db.query(Project).filter_by(team_id=team_id).all()
    for project in projects:
        db.query(ProjectMember).filter(ProjectMember.project_id == project.id, ProjectMember.user_id != project.owner_id).delete(synchronize_session=False)
        project.team_id = None
    db.query(TeamMember).filter_by(team_id=team_id).delete(synchronize_session=False)
    db.delete(team); db.commit()


@router.patch("/{team_id}/members/{member_id}")
def update_member_role(team_id: int, member_id: int, payload: TeamRoleInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = require_team_member(db, team_id, user, leader=True)
    if member_id == team.owner_id:
        raise HTTPException(422, "The team owner must remain a leader")
    member = db.query(TeamMember).filter_by(team_id=team_id, user_id=member_id).first()
    if not member:
        raise HTTPException(404, "Team member not found")
    member.role = payload.role
    db.commit()
    return {"team_id": team_id, "user_id": member_id, "role": member.role}


@router.post("/{team_id}/invite", status_code=201)
def invite(team_id: int, payload: InviteInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    team = require_team_member(db, team_id, user, leader=True)
    email = payload.email.lower()
    if db.query(TeamMember).join(User).filter(TeamMember.team_id == team_id, User.email == email).first():
        raise HTTPException(409, "This person is already on the team")
    invite = Invitation(team_id=team_id, email=email, token=secrets.token_urlsafe(32), expires_at=datetime.now(timezone.utc) + timedelta(days=7))
    db.add(invite); db.commit(); db.refresh(invite)
    invited_user = db.query(User).filter_by(email=email).first()
    if invited_user and invited_user.notifications_enabled:
        db.add(Notification(user_id=invited_user.id, title="Team invitation", body=f"You were invited to {team.name}. Invitation token: {invite.token}", kind="invitation"))
        db.commit()
    return {"id": invite.id, "email": invite.email, "token": invite.token, "expires_at": invite.expires_at, "note": "Share this invitation token securely; email delivery is not configured."}


@router.post("/join/{token}")
def join_team(token: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    invitation = db.query(Invitation).filter_by(token=token, accepted=False).first()
    expires_at = invitation.expires_at if invitation else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if not invitation or expires_at < datetime.now(timezone.utc):
        raise HTTPException(404, "Invitation is invalid or expired")
    if invitation.email != user.email:
        raise HTTPException(403, "This invitation was issued to a different email address")
    if not db.query(TeamMember).filter_by(team_id=invitation.team_id, user_id=user.id).first():
        db.add(TeamMember(team_id=invitation.team_id, user_id=user.id, role="member"))
        project_ids = [p.id for p in db.query(Project).filter_by(team_id=invitation.team_id).all()]
        for project_id in project_ids:
            if not db.query(ProjectMember).filter_by(project_id=project_id, user_id=user.id).first():
                db.add(ProjectMember(project_id=project_id, user_id=user.id))
    invitation.accepted = True; db.commit()
    return {"message": "You joined the team", "team_id": invitation.team_id}


@router.delete("/{team_id}/members/{member_id}", status_code=204)
def remove_member(team_id: int, member_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_team_member(db, team_id, user, leader=True)
    if member_id == user.id:
        raise HTTPException(400, "Team leaders cannot remove themselves")
    member = db.query(TeamMember).filter_by(team_id=team_id, user_id=member_id).first()
    if not member: raise HTTPException(404, "Team member not found")
    project_ids = [p.id for p in db.query(Project).filter_by(team_id=team_id).all()]
    db.query(ProjectMember).filter(ProjectMember.project_id.in_(project_ids or [-1]), ProjectMember.user_id == member_id).delete(synchronize_session=False)
    db.delete(member); db.commit()

