from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import Notification, ProjectMember, Task, TaskComment, TaskDependency, User
from app.schemas.api import AssignmentInput, CommentInput, StatusInput, TaskInput
from app.services.access import log_activity, project_access

router = APIRouter(prefix="/tasks", tags=["tasks"])
STATUSES = {"To Do", "In Progress", "In Review", "Completed"}
PRIORITIES = {"Low", "Medium", "High", "Critical"}


def task_view(task, db):
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    comments = db.query(TaskComment).filter_by(task_id=task.id).count()
    return {"id": task.id, "project_id": task.project_id, "title": task.title, "description": task.description, "assignee_id": task.assignee_id, "assignee_name": assignee.name if assignee else None, "status": task.status, "priority": task.priority, "start_date": task.start_date, "deadline": task.deadline, "estimated_effort": task.estimated_effort, "actual_effort": task.actual_effort, "comment_count": comments, "created_at": task.created_at}


def validate_task(payload, db, user, task=None):
    project = project_access(db, payload.project_id, user, write=True)
    if payload.status not in STATUSES or payload.priority not in PRIORITIES:
        raise HTTPException(422, "Invalid task status or priority")
    if payload.assignee_id is not None:
        member = db.query(ProjectMember).filter_by(project_id=project.id, user_id=payload.assignee_id).first()
        if not member and project.owner_id != payload.assignee_id:
            raise HTTPException(422, "Assignee must be a member of this project")


@router.get("")
def list_tasks(project_id: int | None = None, status: str | None = None, assignee_id: int | None = None, q: str = "", limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_ids = [p.project_id for p in db.query(ProjectMember.project_id).filter_by(user_id=user.id).all()]
    from app.models.entities import Project
    project_ids.extend(p.id for p in db.query(Project).filter_by(owner_id=user.id).all())
    query = db.query(Task).filter(Task.project_id.in_(project_ids or [-1]))
    if project_id is not None:
        project_access(db, project_id, user); query = query.filter_by(project_id=project_id)
    if status: query = query.filter_by(status=status)
    if assignee_id is not None: query = query.filter_by(assignee_id=assignee_id)
    if q: query = query.filter(Task.title.ilike(f"%{q}%"))
    return [task_view(t, db) for t in query.order_by(Task.deadline.asc()).offset(offset).limit(limit).all()]


@router.post("", status_code=201)
def create_task(payload: TaskInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    validate_task(payload, db, user)
    task = Task(**payload.model_dump()); db.add(task); db.flush()
    log_activity(db, user, "created task", task.title, task.project_id)
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    if assignee and assignee.id != user.id and assignee.notifications_enabled:
        db.add(Notification(user_id=assignee.id, title="New task assigned", body=task.title, kind="assignment"))
    db.commit(); db.refresh(task)
    return task_view(task, db)


@router.get("/{task_id}")
def get_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user)
    return task_view(task, db)


@router.put("/{task_id}")
def update_task(task_id: int, payload: TaskInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user, write=True)
    validate_task(payload, db, user, task)
    old_assignee = task.assignee_id
    for key, value in payload.model_dump().items(): setattr(task, key, value)
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    if assignee and task.assignee_id != old_assignee and task.assignee_id != user.id and assignee.notifications_enabled:
        db.add(Notification(user_id=task.assignee_id, title="Task assigned to you", body=task.title, kind="assignment"))
    log_activity(db, user, "updated task", task.title, task.project_id)
    db.commit(); db.refresh(task)
    return task_view(task, db)


@router.patch("/{task_id}/status")
def update_status(task_id: int, payload: StatusInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if payload.status not in STATUSES: raise HTTPException(422, "Invalid task status")
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user)
    if task.assignee_id != user.id:
        project_access(db, task.project_id, user, write=True)
    task.status = payload.status
    log_activity(db, user, "changed task status", f"{task.title} → {payload.status}", task.project_id)
    from app.models.entities import Project
    project = db.get(Project, task.project_id)
    if payload.status == "Completed" and project and project.owner_id != user.id:
        owner = db.get(User, project.owner_id)
        if owner and owner.notifications_enabled:
            db.add(Notification(user_id=owner.id, title="Task completed", body=task.title, kind="completion"))
    db.commit(); db.refresh(task)
    return task_view(task, db)


@router.patch("/{task_id}/assignment")
def assign_task(task_id: int, payload: AssignmentInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user, write=True)
    if payload.assignee_id is not None:
        if not db.query(ProjectMember).filter_by(project_id=task.project_id, user_id=payload.assignee_id).first():
            raise HTTPException(422, "Assignee must be a project member")
    previous_assignee = task.assignee_id
    task.assignee_id = payload.assignee_id
    assignee = db.get(User, payload.assignee_id) if payload.assignee_id else None
    if assignee and assignee.id != previous_assignee and assignee.id != user.id and assignee.notifications_enabled:
        db.add(Notification(user_id=assignee.id, title="Task assigned to you", body=task.title, kind="assignment"))
    log_activity(db, user, "assigned task", task.title, task.project_id)
    db.commit(); db.refresh(task)
    return task_view(task, db)


@router.delete("/{task_id}", status_code=204)
def delete_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user, write=True)
    db.delete(task); db.commit()


@router.get("/{task_id}/comments")
def list_comments(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user)
    rows = db.query(TaskComment, User).join(User, User.id == TaskComment.user_id).filter(TaskComment.task_id == task_id).order_by(TaskComment.created_at.asc()).all()
    return [{"id": c.id, "body": c.body, "created_at": c.created_at, "user_id": u.id, "user_name": u.name} for c, u in rows]


@router.post("/{task_id}/comments", status_code=201)
def add_comment(task_id: int, payload: CommentInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user)
    comment = TaskComment(task_id=task_id, user_id=user.id, body=payload.body)
    db.add(comment); db.commit(); db.refresh(comment)
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    if assignee and assignee.id != user.id and assignee.notifications_enabled:
        db.add(Notification(user_id=assignee.id, title="New task comment", body=task.title, kind="comment")); db.commit()
    return {"id": comment.id, "body": comment.body, "created_at": comment.created_at, "user_id": user.id, "user_name": user.name}


@router.get("/{task_id}/dependencies")
def list_dependencies(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user)
    rows = db.query(TaskDependency, Task).join(Task, Task.id == TaskDependency.depends_on_task_id).filter(TaskDependency.task_id == task_id).all()
    return [{"id": rel.id, "depends_on_task_id": dep.id, "title": dep.title, "status": dep.status} for rel, dep in rows]


@router.post("/{task_id}/dependencies", status_code=201)
def add_dependency(task_id: int, body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user, write=True)
    dependency_id = int(body.get("depends_on_task_id", 0))
    dependency = db.get(Task, dependency_id)
    if not dependency or dependency.project_id != task.project_id: raise HTTPException(422, "Dependency must be another task in this project")
    if dependency.id == task.id: raise HTTPException(422, "A task cannot depend on itself")
    if db.query(TaskDependency).filter_by(task_id=task.id, depends_on_task_id=dependency.id).first(): raise HTTPException(409, "This dependency already exists")
    # Check whether the new edge would introduce a cycle.
    pending = [dependency.id]; visited = set()
    while pending:
        current = pending.pop()
        if current == task.id: raise HTTPException(422, "This dependency would create a cycle")
        if current in visited: continue
        visited.add(current)
        pending.extend(row.depends_on_task_id for row in db.query(TaskDependency).filter_by(task_id=current).all())
    relation = TaskDependency(task_id=task.id, depends_on_task_id=dependency.id)
    db.add(relation); db.commit(); db.refresh(relation)
    return {"id": relation.id, "task_id": task.id, "depends_on_task_id": dependency.id, "title": dependency.title}


@router.delete("/{task_id}/dependencies/{dependency_id}", status_code=204)
def remove_dependency(task_id: int, dependency_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.get(Task, task_id)
    if not task: raise HTTPException(404, "Task not found")
    project_access(db, task.project_id, user, write=True)
    relation = db.query(TaskDependency).filter_by(task_id=task_id, depends_on_task_id=dependency_id).first()
    if not relation: raise HTTPException(404, "Dependency not found")
    db.delete(relation); db.commit()

