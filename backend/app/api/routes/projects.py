from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import Milestone, Notification, Project, ProjectMember, Task, TeamMember, User
from app.schemas.api import ProjectInput
from app.services.access import log_activity, project_access, require_team_member

router = APIRouter(prefix="/projects", tags=["projects"])
STATUSES = {"Planning", "Active", "On Hold", "Completed"}
PRIORITIES = {"Low", "Medium", "High", "Critical"}


def serialize(project, db, user_id):
    tasks = db.query(Task).filter_by(project_id=project.id).all()
    team = db.get(__import__("app.models.entities", fromlist=["Team"]).Team, project.team_id) if project.team_id else None
    return {"id": project.id, "name": project.name, "description": project.description, "category": project.category, "status": project.status, "priority": project.priority, "start_date": project.start_date, "deadline": project.deadline, "team_id": project.team_id, "team_name": team.name if team else None, "owner_id": project.owner_id, "completion": round(100 * sum(t.status == "Completed" for t in tasks) / len(tasks)) if tasks else 0, "task_count": len(tasks), "overdue_count": sum(bool(t.deadline and str(t.deadline) < __import__("datetime").date.today().isoformat() and t.status != "Completed") for t in tasks)}


@router.get("")
def list_projects(db: Session = Depends(get_db), user: User = Depends(get_current_user), limit: int = Query(100, ge=1, le=250), offset: int = Query(0, ge=0)):
    ids = [r.project_id for r in db.query(ProjectMember.project_id).filter_by(user_id=user.id).all()]
    projects = db.query(Project).filter((Project.owner_id == user.id) | Project.id.in_(ids or [-1])).order_by(Project.created_at.desc()).offset(offset).limit(limit).all()
    return [serialize(project, db, user.id) for project in projects]


@router.post("", status_code=201)
def create_project(payload: ProjectInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if payload.status not in STATUSES or payload.priority not in PRIORITIES:
        raise HTTPException(422, "Invalid project status or priority")
    if payload.team_id is not None:
        require_team_member(db, payload.team_id, user, leader=True)
    project = Project(**payload.model_dump(), owner_id=user.id)
    db.add(project); db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=user.id))
    if project.team_id:
        for m in db.query(TeamMember).filter_by(team_id=project.team_id).all():
            if m.user_id != user.id and not db.query(ProjectMember).filter_by(project_id=project.id, user_id=m.user_id).first():
                db.add(ProjectMember(project_id=project.id, user_id=m.user_id))
            if m.user_id != user.id:
                teammate = db.get(User, m.user_id)
                if teammate and teammate.notifications_enabled:
                    db.add(Notification(user_id=teammate.id, title="New team project", body=project.name, kind="project"))
    log_activity(db, user, "created project", project.name, project.id)
    db.commit(); db.refresh(project)
    return serialize(project, db, user.id)


@router.get("/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user)
    members = db.query(ProjectMember, User).join(User, User.id == ProjectMember.user_id).filter(ProjectMember.project_id == project_id).all()
    milestones = db.query(Milestone).filter_by(project_id=project_id).order_by(Milestone.due_date.asc()).all()
    return {**serialize(project, db, user.id), "tasks": db.query(Task).filter_by(project_id=project_id).order_by(Task.deadline.asc()).all(), "members": [{"id": u.id, "name": u.name, "email": u.email, "skills": u.skills} for _, u in members], "milestones": milestones}


@router.put("/{project_id}")
def update_project(project_id: int, payload: ProjectInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user, write=True)
    if payload.status not in STATUSES or payload.priority not in PRIORITIES:
        raise HTTPException(422, "Invalid project status or priority")
    if payload.team_id is not None:
        require_team_member(db, payload.team_id, user, leader=True)
    if payload.team_id != project.team_id:
        db.query(ProjectMember).filter(ProjectMember.project_id == project.id, ProjectMember.user_id != project.owner_id).delete(synchronize_session=False)
        if payload.team_id is not None:
            for member in db.query(TeamMember).filter_by(team_id=payload.team_id).all():
                if member.user_id != project.owner_id:
                    db.add(ProjectMember(project_id=project.id, user_id=member.user_id))
    for key, value in payload.model_dump().items():
        setattr(project, key, value)
    log_activity(db, user, "updated project", project.name, project.id)
    for member in db.query(ProjectMember).filter_by(project_id=project.id).all():
        if member.user_id != user.id:
            teammate = db.get(User, member.user_id)
            if teammate and teammate.notifications_enabled:
                db.add(Notification(user_id=teammate.id, title="Project updated", body=project.name, kind="project"))
    db.commit(); db.refresh(project)
    return serialize(project, db, user.id)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user, write=True)
    db.delete(project); db.commit()


@router.post("/{project_id}/members/{member_id}", status_code=201)
def add_member(project_id: int, member_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user, write=True)
    member = db.get(User, member_id)
    if not member: raise HTTPException(404, "User not found")
    if project.team_id and not db.query(TeamMember).filter_by(team_id=project.team_id, user_id=member_id).first():
        raise HTTPException(422, "Project members must belong to the project team")
    row = db.query(ProjectMember).filter_by(project_id=project_id, user_id=member_id).first()
    if not row: db.add(ProjectMember(project_id=project_id, user_id=member_id)); db.commit()
    return {"user_id": member_id, "project_id": project_id}


@router.post("/{project_id}/milestones", status_code=201)
def create_milestone(project_id: int, body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user, write=True)
    title = str(body.get("title", "")).strip()
    if not title or len(title) > 180: raise HTTPException(422, "Milestone title must be 1–180 characters")
    try: due_date = __import__("datetime").date.fromisoformat(body["due_date"]) if body.get("due_date") else None
    except ValueError: raise HTTPException(422, "Use an ISO date for the milestone deadline")
    item = Milestone(project_id=project.id, title=title, due_date=due_date)
    db.add(item); db.commit(); db.refresh(item)
    return item


@router.patch("/{project_id}/milestones/{milestone_id}")
def update_milestone(project_id: int, milestone_id: int, body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_access(db, project_id, user, write=True)
    item = db.query(Milestone).filter_by(id=milestone_id, project_id=project_id).first()
    if not item: raise HTTPException(404, "Milestone not found")
    if "title" in body:
        title = str(body["title"]).strip()
        if not title or len(title) > 180: raise HTTPException(422, "Milestone title must be 1–180 characters")
        item.title = title
    if "completed" in body: item.completed = bool(body["completed"])
    if "due_date" in body:
        try: item.due_date = __import__("datetime").date.fromisoformat(body["due_date"]) if body["due_date"] else None
        except ValueError: raise HTTPException(422, "Use an ISO date for the milestone deadline")
    db.commit(); db.refresh(item)
    return item


@router.delete("/{project_id}/milestones/{milestone_id}", status_code=204)
def delete_milestone(project_id: int, milestone_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_access(db, project_id, user, write=True)
    item = db.query(Milestone).filter_by(id=milestone_id, project_id=project_id).first()
    if not item: raise HTTPException(404, "Milestone not found")
    db.delete(item); db.commit()

