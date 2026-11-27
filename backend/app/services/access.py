from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.models.entities import Project, ProjectMember, Team, TeamMember, User


def team_role(db: Session, team_id: int, user: User) -> str | None:
    team = db.get(Team, team_id)
    if team and team.owner_id == user.id:
        return "leader"
    membership = db.query(TeamMember).filter_by(team_id=team_id, user_id=user.id).first()
    return membership.role if membership else None


def require_team_member(db: Session, team_id: int, user: User, leader: bool = False) -> Team:
    team = db.get(Team, team_id)
    role = team_role(db, team_id, user)
    if not team or not role or (leader and role != "leader"):
        raise HTTPException(404 if not team else 403, "You do not have access to this team")
    return team


def project_access(db: Session, project_id: int, user: User, write: bool = False) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    membership = db.query(ProjectMember).filter_by(project_id=project_id, user_id=user.id).first()
    is_member = project.owner_id == user.id or membership is not None
    is_leader = project.owner_id == user.id or (project.team_id is not None and team_role(db, project.team_id, user) == "leader")
    if not is_member:
        raise HTTPException(403, "You do not have access to this project")
    if write and not is_leader:
        raise HTTPException(403, "Only the project owner or team leader can make this change")
    return project


def log_activity(db: Session, user: User, action: str, detail: str = "", project_id: int | None = None):
    from app.models.entities import ActivityLog
    db.add(ActivityLog(user_id=user.id, project_id=project_id, action=action, detail=detail))

