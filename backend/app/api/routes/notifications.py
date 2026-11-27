from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import Notification, Project, ProjectMember, Task, User

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
def list_notifications(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(Notification).filter_by(user_id=user.id).order_by(Notification.created_at.desc()).limit(100).all()


@router.patch("/{notification_id}/read")
def mark_read(notification_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    item = db.query(Notification).filter_by(id=notification_id, user_id=user.id).first()
    if not item: raise HTTPException(404, "Notification not found")
    item.read = True; db.commit()
    return {"id": item.id, "read": item.read}


@router.post("/refresh-deadlines")
def refresh_deadlines(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # Idempotent reminder refresh, suitable for a scheduled job or manual refresh.
    project_ids = [p.project_id for p in db.query(ProjectMember.project_id).filter_by(user_id=user.id).all()]
    tasks = db.query(Task).filter(Task.assignee_id == user.id, Task.project_id.in_(project_ids or [-1]), Task.status != "Completed", Task.deadline <= date.today() + timedelta(days=3)).all()
    created = 0
    if not user.notifications_enabled:
        return {"created": 0, "notifications_enabled": False}
    for task in tasks:
        title = "Task overdue" if task.deadline and task.deadline < date.today() else "Deadline approaching"
        exists = db.query(Notification).filter_by(user_id=user.id, title=title, body=task.title, read=False).first()
        if not exists:
            db.add(Notification(user_id=user.id, title=title, body=task.title, kind="deadline")); created += 1
    db.commit()
    return {"created": created}

