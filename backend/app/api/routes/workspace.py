from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from io import BytesIO
import csv
import io
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import ActivityLog, Milestone, Notification, Project, ProjectMember, Task, Team, TeamMember, User
from app.services.access import project_access

router = APIRouter(tags=["workspace", "reports", "calendar"])


def visible_projects(db, user):
    ids = [m.project_id for m in db.query(ProjectMember.project_id).filter_by(user_id=user.id).all()]
    return db.query(Project).filter((Project.owner_id == user.id) | Project.id.in_(ids or [-1])).all()


@router.get("/calendar")
def calendar_view(start: date | None = None, end: date | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    start = start or date.today() - timedelta(days=30); end = end or date.today() + timedelta(days=90)
    projects = visible_projects(db, user); ids = [p.id for p in projects]
    tasks = db.query(Task).filter(Task.project_id.in_(ids or [-1]), Task.deadline >= start, Task.deadline <= end).all()
    milestones = db.query(Milestone).filter(Milestone.project_id.in_(ids or [-1]), Milestone.due_date >= start, Milestone.due_date <= end).all()
    return [{"id": f"task-{t.id}", "kind": "task", "title": t.title, "date": t.deadline, "status": t.status, "project_id": t.project_id} for t in tasks] + [{"id": f"milestone-{m.id}", "kind": "milestone", "title": m.title, "date": m.due_date, "completed": m.completed, "project_id": m.project_id} for m in milestones]


@router.get("/reports/dashboard")
def dashboard_report(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    projects = visible_projects(db, user); ids = [p.id for p in projects]
    tasks = db.query(Task).filter(Task.project_id.in_(ids or [-1])).all()
    overdue = [t for t in tasks if t.deadline and t.deadline < date.today() and t.status != "Completed"]
    members = {}
    for task in tasks:
        key = task.assignee_id or 0
        members.setdefault(key, {"user_id": key or None, "name": "Unassigned", "total": 0, "completed": 0})
        members[key]["total"] += 1; members[key]["completed"] += task.status == "Completed"
    for key, row in members.items():
        user_row = db.get(User, key) if key else None
        if user_row: row["name"] = user_row.name
    done = sum(t.status == "Completed" for t in tasks)
    statuses = {name: sum(t.status == name for t in tasks) for name in ["To Do", "In Progress", "In Review", "Completed"]}
    today = date.today()
    trend_start = today - timedelta(days=13)
    trend = {trend_start + timedelta(days=i): {"created": 0, "completed": 0} for i in range(14)}
    trend_start_utc = datetime.combine(trend_start, datetime.min.time(), tzinfo=timezone.utc)
    activity = db.query(ActivityLog).filter(ActivityLog.project_id.in_(ids or [-1]), ActivityLog.created_at >= trend_start_utc).all()
    for event in activity:
        day = event.created_at.date()
        if day not in trend:
            continue
        if event.action == "created task":
            trend[day]["created"] += 1
        elif event.action == "changed task status" and "→ Completed" in event.detail:
            trend[day]["completed"] += 1
    risks = []
    for project in projects:
        p_tasks = [t for t in tasks if t.project_id == project.id]
        late = sum(bool(t.deadline and t.deadline < date.today() and t.status != "Completed") for t in p_tasks)
        if late: risks.append({"project_id": project.id, "project": project.name, "kind": "overdue", "count": late})
    return {"projects": len(projects), "tasks": len(tasks), "completed": done, "completion": round(done * 100 / len(tasks)) if tasks else 0, "overdue": len(overdue), "status_counts": statuses, "members": list(members.values()), "risks": risks, "productivity": [{"date": day.isoformat(), **trend[day]} for day in trend], "project_rows": [{"id": p.id, "name": p.name, "status": p.status, "deadline": p.deadline, "completion": round(100 * sum(t.status == "Completed" for t in tasks if t.project_id == p.id) / sum(t.project_id == p.id for t in tasks)) if any(t.project_id == p.id for t in tasks) else 0} for p in projects]}


@router.get("/reports/project/{project_id}")
def project_report(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, project_id, user)
    tasks = db.query(Task).filter_by(project_id=project_id).all()
    return {"project": project, "total": len(tasks), "completed": sum(t.status == "Completed" for t in tasks), "overdue": [t for t in tasks if t.deadline and t.deadline < date.today() and t.status != "Completed"], "tasks_by_status": {name: sum(t.status == name for t in tasks) for name in ["To Do", "In Progress", "In Review", "Completed"]}}


@router.get("/reports/member/{user_id}")
def member_report(user_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user_id != user.id:
        member_projects = {p.id for p in visible_projects(db, user)}
        target = db.get(User, user_id)
        if not target or not db.query(Task).filter(Task.assignee_id == user_id, Task.project_id.in_(member_projects or [-1])).first():
            raise HTTPException(403, "You cannot view this member report")
    rows = db.query(Task).filter_by(assignee_id=user_id).all()
    rows = [t for t in rows if t.project_id in {p.id for p in visible_projects(db, user)}]
    return {"user_id": user_id, "total": len(rows), "completed": sum(t.status == "Completed" for t in rows), "overdue": sum(t.deadline and t.deadline < date.today() and t.status != "Completed" for t in rows), "tasks": rows}


@router.get("/reports/export.csv")
def export_csv(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    projects = visible_projects(db, user); ids = [p.id for p in projects]
    tasks = db.query(Task).filter(Task.project_id.in_(ids or [-1])).all()
    buffer = io.StringIO(); writer = csv.writer(buffer)
    writer.writerow(["Project", "Task", "Status", "Priority", "Assignee", "Deadline", "Estimated effort"])
    for task in tasks:
        project = db.get(Project, task.project_id); assignee = db.get(User, task.assignee_id) if task.assignee_id else None
        writer.writerow([project.name if project else "", task.title, task.status, task.priority, assignee.name if assignee else "Unassigned", task.deadline or "", task.estimated_effort])
    return Response(buffer.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=planora-report.csv"})


@router.get("/reports/export.pdf")
def export_pdf(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = dashboard_report(db, user)
    buffer = BytesIO(); pdf = canvas.Canvas(buffer, pagesize=letter); width, height = letter
    pdf.setTitle("PLANORA AI Project Report")
    pdf.setFillColorRGB(.15, .16, .31); pdf.setFont("Helvetica-Bold", 22); pdf.drawString(48, height - 56, "PLANORA AI  /  Project report")
    pdf.setFillColorRGB(.35, .35, .45); pdf.setFont("Helvetica", 10); pdf.drawString(48, height - 76, f"Generated {date.today().isoformat()} · {report['projects']} projects · {report['tasks']} tasks")
    y = height - 124
    for project in report["project_rows"]:
        if y < 80: pdf.showPage(); y = height - 60
        pdf.setFillColorRGB(.15, .16, .31); pdf.setFont("Helvetica-Bold", 12); pdf.drawString(48, y, project["name"][:62])
        pdf.setFillColorRGB(.4, .4, .5); pdf.setFont("Helvetica", 10); pdf.drawString(48, y - 16, f"{project['status']} · {project['completion']}% complete · deadline {project['deadline'] or 'not set'}")
        y -= 48
    pdf.save(); buffer.seek(0)
    return Response(buffer.getvalue(), media_type="application/pdf", headers={"Content-Disposition": "attachment; filename=planora-report.pdf"})


@router.get("/activity")
def activity_feed(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ids = [p.id for p in visible_projects(db, user)]
    return db.query(ActivityLog).filter(ActivityLog.project_id.in_(ids or [-1])).order_by(ActivityLog.created_at.desc()).limit(20).all()

