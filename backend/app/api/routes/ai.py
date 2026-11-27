from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.deps import get_current_user
from app.database import get_db
from app.models.entities import ChatConversation, ChatMessage, MeetingNote, Milestone, Notification, Project, ProjectMember, Task, TeamMember, User
from app.schemas.api import ChatActionConfirmInput, ChatInput, NotesInput, PlanInput, TaskInput
from app.services.access import log_activity, project_access
from app.services.gemini import generate_json

router = APIRouter(prefix="/ai", tags=["generative AI"])
_hits: dict[str, deque[float]] = defaultdict(deque)


def rate_limit(request: Request, user: User):
    now = monotonic(); key = str(user.id); hits = _hits[key]
    while hits and hits[0] < now - 60: hits.popleft()
    if len(hits) >= settings.ai_requests_per_minute:
        raise HTTPException(429, "AI request limit reached. Wait a minute and try again.")
    hits.append(now)


def own_conversation(db: Session, conversation_id: int | None, user: User, project_id: int | None = None) -> ChatConversation:
    if conversation_id:
        conversation = db.query(ChatConversation).filter_by(id=conversation_id, user_id=user.id).first()
        if not conversation: raise HTTPException(404, "Conversation not found")
        return conversation
    conversation = ChatConversation(user_id=user.id, project_id=project_id)
    db.add(conversation); db.flush()
    return conversation


def project_context(db: Session, project_id: int, user: User) -> tuple[Project, list[Task], list[dict]]:
    project = project_access(db, project_id, user)
    tasks = db.query(Task).filter_by(project_id=project_id).order_by(Task.deadline.asc()).limit(120).all()
    members = []
    if project.team_id:
        rows = db.query(TeamMember, User).join(User, User.id == TeamMember.user_id).filter(TeamMember.team_id == project.team_id).all()
        for m, member in rows:
            workload = db.query(Task).filter_by(project_id=project_id, assignee_id=member.id).filter(Task.status != "Completed").count()
            members.append({"id": member.id, "name": member.name, "skills": member.skills, "role": m.role, "open_tasks": workload})
    return project, tasks, members


TASK_SCHEMA = {"type":"object","properties":{"tasks":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"description":{"type":"string"},"priority":{"type":"string","enum":["Low","Medium","High","Critical"]},"estimated_effort":{"type":"integer"}},"required":["title","description","priority","estimated_effort"]}}},"required":["tasks"]}
PLAN_SCHEMA = {"type":"object","properties":{"phases":{"type":"array","items":{"type":"object","properties":{"name":{"type":"string"},"description":{"type":"string"},"start_offset_days":{"type":"integer"},"duration_days":{"type":"integer"},"tasks":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"description":{"type":"string"},"priority":{"type":"string","enum":["Low","Medium","High","Critical"]},"estimated_effort":{"type":"integer"},"depends_on":{"type":"array","items":{"type":"string"}}},"required":["title","description","priority","estimated_effort","depends_on"]}}},"required":["name","description","start_offset_days","duration_days","tasks"]}},"milestones":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"offset_days":{"type":"integer"}},"required":["title","offset_days"]}},"assumptions":{"type":"array","items":{"type":"string"}}},"required":["phases","milestones","assumptions"]}
CHAT_SCHEMA = {"type":"object","properties":{"reply":{"type":"string"},"proposed_tasks":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"description":{"type":"string"},"priority":{"type":"string","enum":["Low","Medium","High","Critical"]},"estimated_effort":{"type":"integer"}},"required":["title","description","priority","estimated_effort"]}},"action":{"type":"object","properties":{"operation":{"type":"string","enum":["none","update_task_status","assign_task","update_task_deadline"]},"task_id":{"type":"integer"},"status":{"type":"string","enum":["none","To Do","In Progress","In Review","Completed"]},"assignee_id":{"type":"integer"},"deadline":{"type":"string"}},"required":["operation","task_id","status","assignee_id","deadline"]}},"required":["reply","proposed_tasks","action"]}


@router.get("/conversations")
def conversations(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(ChatConversation).filter_by(user_id=user.id).order_by(ChatConversation.created_at.desc()).limit(50).all()
    return [{"id": c.id, "title": c.title, "project_id": c.project_id, "created_at": c.created_at} for c in rows]


@router.get("/conversations/{conversation_id}")
def conversation_detail(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = db.query(ChatConversation).filter_by(id=conversation_id, user_id=user.id).first()
    if not conversation: raise HTTPException(404, "Conversation not found")
    messages = db.query(ChatMessage).filter_by(conversation_id=conversation.id).order_by(ChatMessage.created_at.asc()).all()
    return {"id": conversation.id, "title": conversation.title, "messages": [{"role": m.role, "content": m.content, "created_at": m.created_at} for m in messages]}


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conversation = db.query(ChatConversation).filter_by(id=conversation_id, user_id=user.id).first()
    if not conversation: raise HTTPException(404, "Conversation not found")
    db.delete(conversation); db.commit()


@router.post("/chat")
def chat(payload: ChatInput, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project = None; context = "No project is selected. Answer general questions about project collaboration."
    if payload.project_id:
        project, tasks, members = project_context(db, payload.project_id, user)
        context = {"project": {"name": project.name, "description": project.description, "deadline": str(project.deadline), "status": project.status}, "tasks": [{"id": t.id, "title": t.title, "status": t.status, "priority": t.priority, "assignee_id": t.assignee_id, "deadline": str(t.deadline)} for t in tasks], "members": members}
    conversation = own_conversation(db, payload.conversation_id, user, payload.project_id)
    history = db.query(ChatMessage).filter_by(conversation_id=conversation.id).order_by(ChatMessage.created_at.desc()).limit(12).all()[::-1]
    prompt = f"Current project data (authoritative; do not invent records): {context}\nRecent conversation:\n" + "\n".join(f"{m.role}: {m.content}" for m in history) + f"\nUser: {payload.message}"
    response = generate_json(prompt, CHAT_SCHEMA, "You are PLANORA AI, a practical project collaboration assistant. Ground statements in the supplied project and member data. For a direct request to change an existing task status, assign an existing task to a listed member, or change an existing task deadline, return one structured action with its exact task and member IDs from context. Never guess IDs or claim a change already happened. Set action.operation to none for questions, suggestions, missing matches, ambiguous requests, create/delete requests, or when no project is selected. For task creation, return proposed_tasks for explicit review. Keep reply concise and say the suggested change awaits confirmation.")
    reply = str(response.get("reply", ""))[:12000]
    proposals = response.get("proposed_tasks", [])[:40]
    action = response.get("action") or {"operation": "none"}
    pending_action = None
    operation = action.get("operation")
    if payload.project_id and operation in {"update_task_status", "assign_task", "update_task_deadline"}:
        task = db.get(Task, action.get("task_id"))
        if task and task.project_id == payload.project_id:
            pending_action = {"operation": operation, "project_id": payload.project_id, "task_id": task.id, "task_title": task.title}
            if operation == "update_task_status" and action.get("status") in {"To Do", "In Progress", "In Review", "Completed"}:
                pending_action["status"] = action["status"]
            elif operation == "assign_task":
                member = db.get(User, action.get("assignee_id"))
                if member and (member.id == project.owner_id or db.query(ProjectMember).filter_by(project_id=project.id, user_id=member.id).first()):
                    pending_action.update({"assignee_id": member.id, "assignee_name": member.name})
            elif operation == "update_task_deadline":
                try:
                    pending_action["deadline"] = date.fromisoformat(action.get("deadline", "")).isoformat()
                except (TypeError, ValueError):
                    pending_action = None
            if operation == "update_task_status" and "status" not in pending_action:
                pending_action = None
            if operation == "assign_task" and "assignee_id" not in pending_action:
                pending_action = None
    db.add(ChatMessage(conversation_id=conversation.id, role="user", content=payload.message))
    db.add(ChatMessage(conversation_id=conversation.id, role="assistant", content=reply))
    if conversation.title == "New conversation": conversation.title = payload.message[:80]
    db.commit()
    return {"conversation_id": conversation.id, "reply": reply, "proposed_tasks": proposals, "pending_action": pending_action}


@router.post("/confirm-action")
def confirm_chat_action(payload: ChatActionConfirmInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_access(db, payload.project_id, user)
    task = db.get(Task, payload.task_id)
    if not task or task.project_id != project.id:
        raise HTTPException(404, "Task not found in this project")
    if payload.operation == "update_task_status":
        if payload.status is None:
            raise HTTPException(422, "A status is required")
        if task.assignee_id != user.id:
            project_access(db, project.id, user, write=True)
        task.status = payload.status
        detail = f"{task.title} → {payload.status}"
        log_activity(db, user, "changed task status", detail, project.id)
        if payload.status == "Completed" and project.owner_id != user.id:
            owner = db.get(User, project.owner_id)
            if owner and owner.notifications_enabled:
                db.add(Notification(user_id=owner.id, title="Task completed", body=task.title, kind="completion"))
        result = {"message": f"Updated {task.title} to {payload.status}.", "task_id": task.id, "status": task.status}
    elif payload.operation == "assign_task":
        project_access(db, project.id, user, write=True)
        if payload.assignee_id is None:
            raise HTTPException(422, "Choose a project member")
        member = db.get(User, payload.assignee_id)
        if not member or (member.id != project.owner_id and not db.query(ProjectMember).filter_by(project_id=project.id, user_id=member.id).first()):
            raise HTTPException(422, "Assignee must be a member of this project")
        task.assignee_id = member.id
        log_activity(db, user, "assigned task", f"{task.title} → {member.name}", project.id)
        if member.id != user.id and member.notifications_enabled:
            db.add(Notification(user_id=member.id, title="Task assigned to you", body=task.title, kind="assignment"))
        result = {"message": f"Assigned {task.title} to {member.name}.", "task_id": task.id, "assignee_id": member.id}
    else:
        project_access(db, project.id, user, write=True)
        if payload.deadline is None:
            raise HTTPException(422, "A valid deadline is required")
        task.deadline = payload.deadline
        log_activity(db, user, "changed task deadline", f"{task.title} → {payload.deadline.isoformat()}", project.id)
        result = {"message": f"Changed the deadline for {task.title} to {payload.deadline.isoformat()}.", "task_id": task.id, "deadline": task.deadline}
    db.commit()
    return result


@router.post("/generate-plan")
def generate_plan(payload: PlanInput, request: Request, user: User = Depends(get_current_user)):
    rate_limit(request, user)
    deadline = payload.deadline.isoformat() if payload.deadline else "not specified"
    prompt = f"Create a feasible, student-team project schedule. Project={payload.project_name}; description={payload.description}; team size={payload.team_size}; duration={payload.duration_days} days; final deadline={deadline}. Provide practical phases and manageable tasks. Dependencies must reference task titles. Use relative day offsets from today."
    data = generate_json(prompt, PLAN_SCHEMA, "You are a senior project planner. Return concise, actionable, realistic work. Align durations and deadlines with the given overall timeframe; include testing, documentation, review, and a buffer. Do not invent team member names.")
    data["project_name"] = payload.project_name
    data["duration_days"] = payload.duration_days
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    return data


@router.post("/generate-tasks")
def generate_tasks(body: dict, request: Request, user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_name = str(body.get("project_name", ""))[:180]
    description = str(body.get("description", ""))[:4000]
    if not project_name and not description: raise HTTPException(422, "Provide a project name or description")
    data = generate_json(f"Generate a complete but focused set of tasks for this project. Name: {project_name}. Description: {description}. Include discovery, design, implementation, testing, documentation, and delivery where relevant. Avoid duplicates.", TASK_SCHEMA, "You generate actionable project tasks. Keep each task independently verifiable. Effort is estimated person-days as a positive integer.")
    return {"tasks": data.get("tasks", [])[:50]}


@router.post("/assign-tasks")
def assign_tasks(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_id = int(body.get("project_id", 0)); project, tasks, members = project_context(db, project_id, user)
    if not tasks or not members: raise HTTPException(422, "The project needs tasks and team members before assignments can be suggested")
    schema = {"type":"object","properties":{"assignments":{"type":"array","items":{"type":"object","properties":{"task_id":{"type":"integer"},"member_id":{"type":"integer"},"reason":{"type":"string"}},"required":["task_id","member_id","reason"]}},"notes":{"type":"array","items":{"type":"string"}}},"required":["assignments","notes"]}
    data = generate_json(f"Project {project.name}. Tasks={[(t.id,t.title,t.priority,t.estimated_effort,t.assignee_id) for t in tasks if t.status != 'Completed']}. Team members and current open workloads={members}. Suggest balanced skill-aware allocations. Only use listed task and member IDs.", schema, "You are a fair workload planner. Use member skills and current open task counts. Do not change assignments; return suggestions for a team leader to review.")
    valid_task_ids = {t.id for t in tasks}; valid_member_ids = {m['id'] for m in members}
    data["assignments"] = [a for a in data.get("assignments", []) if a.get("task_id") in valid_task_ids and a.get("member_id") in valid_member_ids]
    return data


@router.post("/deadlines")
def suggest_deadlines(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_id = int(body.get("project_id", 0)); project, tasks, members = project_context(db, project_id, user)
    schema = {"type":"object","properties":{"suggestions":{"type":"array","items":{"type":"object","properties":{"task_id":{"type":"integer"},"deadline":{"type":"string"},"rationale":{"type":"string"}},"required":["task_id","deadline","rationale"]}},"warnings":{"type":"array","items":{"type":"string"}}},"required":["suggestions","warnings"]}
    data = generate_json(f"Project deadline: {project.deadline or 'not set'}. Start: {project.start_date or 'not set'}. Task data: {[(t.id,t.title,t.status,t.priority,t.estimated_effort) for t in tasks]}. Set a plausible ISO YYYY-MM-DD date per open task, respecting dependencies inferred from titles and leaving a buffer.", schema, "Return task deadlines as ISO dates. Do not propose dates after a known project deadline. Explain uncertainty in warnings.")
    valid_ids = {t.id for t in tasks if t.status != "Completed"}
    data["suggestions"] = [s for s in data.get("suggestions", []) if s.get("task_id") in valid_ids]
    return data


@router.post("/project-summary")
def project_summary(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_id = int(body.get("project_id", 0)); project, tasks, members = project_context(db, project_id, user)
    schema = {"type":"object","properties":{"summary":{"type":"string"},"wins":{"type":"array","items":{"type":"string"}},"next_steps":{"type":"array","items":{"type":"string"}},"risks":{"type":"array","items":{"type":"string"}}},"required":["summary","wins","next_steps","risks"]}
    return generate_json(f"Analyze actual project data. Project={project.name}, status={project.status}, deadline={project.deadline}. Tasks={[(t.title,t.status,t.priority,str(t.deadline)) for t in tasks]}. Members={members}.", schema, "Be candid and evidence-based. Do not claim project facts that aren't present.")


@router.post("/risk-analysis")
def risk_analysis(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_id = int(body.get("project_id", 0)); project, tasks, members = project_context(db, project_id, user)
    schema = {"type":"object","properties":{"overall_risk":{"type":"string","enum":["Low","Medium","High","Critical"]},"risks":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"severity":{"type":"string","enum":["Low","Medium","High","Critical"]},"evidence":{"type":"string"},"mitigation":{"type":"string"}},"required":["title","severity","evidence","mitigation"]}},"data_gaps":{"type":"array","items":{"type":"string"}}},"required":["overall_risk","risks","data_gaps"]}
    return generate_json(f"Assess project risks using only these facts. Project={project.name}, deadline={project.deadline}, status={project.status}. Tasks={[(t.title,t.status,t.priority,str(t.deadline),t.assignee_id) for t in tasks]}. Team={members}.", schema, "You are a pragmatic project risk analyst. Tie every risk to supplied evidence. Mark missing information as a data gap; do not infer personal availability or skill beyond provided fields.")


@router.post("/meeting-notes")
def meeting_notes(payload: NotesInput, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rate_limit(request, user)
    project_access(db, payload.project_id, user)
    schema = {"type":"object","properties":{"summary":{"type":"string"},"decisions":{"type":"array","items":{"type":"string"}},"tasks":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"description":{"type":"string"},"priority":{"type":"string","enum":["Low","Medium","High","Critical"]},"assignee_name":{"type":"string"},"deadline":{"type":"string"}},"required":["title","description","priority","assignee_name","deadline"]}}},"required":["summary","decisions","tasks"]}
    data = generate_json(f"Extract decisions and actionable tasks from these meeting notes. Notes title: {payload.title}. Text:\n{payload.content}", schema, "Extract only commitments explicitly present. Never invent a person's name or date; use an empty string when unknown.")
    note = MeetingNote(project_id=payload.project_id, user_id=user.id, title=payload.title, content=payload.content)
    db.add(note); db.commit(); db.refresh(note)
    return {**data, "note_id": note.id}


@router.post("/save-tasks", status_code=201)
def save_tasks(body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_id = int(body.get("project_id", 0)); project_access(db, project_id, user, write=True)
    items = body.get("tasks", [])
    if not isinstance(items, list) or not items or len(items) > 50: raise HTTPException(422, "Select between 1 and 50 tasks to save")
    created = []
    for item in items:
        payload = TaskInput(project_id=project_id, title=item.get("title", ""), description=item.get("description", ""), priority=item.get("priority", "Medium"), estimated_effort=max(1, int(item.get("estimated_effort", 1))))
        if payload.priority not in {"Low", "Medium", "High", "Critical"}: payload.priority = "Medium"
        task = Task(**payload.model_dump()); db.add(task); created.append(task)
    db.commit()
    for task in created: db.refresh(task)
    return [{"id": t.id, "title": t.title, "priority": t.priority, "status": t.status} for t in created]


@router.post("/save-plan", status_code=201)
def save_plan(body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_id = int(body.get("project_id", 0)); project = project_access(db, project_id, user, write=True)
    phases = body.get("phases", [])
    if not isinstance(phases, list) or not phases or len(phases) > 20: raise HTTPException(422, "A project plan must include between 1 and 20 phases")
    anchor = date.today(); created = []; title_map = {}
    for phase in phases:
        if not isinstance(phase, dict): continue
        due = anchor + timedelta(days=max(0, min(730, int(phase.get("start_offset_days", 0)) + int(phase.get("duration_days", 1)))))
        for item in phase.get("tasks", [])[:50]:
            try:
                payload = TaskInput(project_id=project_id, title=str(item.get("title", "")).strip(), description=str(item.get("description", ""))[:5000], priority=item.get("priority", "Medium"), deadline=due, estimated_effort=max(1, min(1000, int(item.get("estimated_effort", 1)))))
            except Exception as exc: raise HTTPException(422, "The plan includes a task with invalid fields") from exc
            if payload.priority not in {"Low", "Medium", "High", "Critical"}: payload.priority = "Medium"
            task = Task(**payload.model_dump()); db.add(task); db.flush(); created.append(task)
            title_map[payload.title.casefold()] = task
    if len(created) > 200: raise HTTPException(422, "A saved plan may contain at most 200 tasks")
    for phase in phases:
        for item in phase.get("tasks", [])[:50]:
            task = title_map.get(str(item.get("title", "")).casefold())
            for title in item.get("depends_on", []):
                dependency = title_map.get(str(title).casefold())
                if task and dependency and task.id != dependency.id:
                    # Generated plans are proposals; skip self and forward edges to keep dependencies acyclic.
                    if created.index(dependency) < created.index(task): db.add(__import__("app.models.entities", fromlist=["TaskDependency"]).TaskDependency(task_id=task.id, depends_on_task_id=dependency.id))
    milestones = []
    for item in body.get("milestones", [])[:30]:
        title = str(item.get("title", "")).strip()
        if title: 
            milestone = Milestone(project_id=project_id, title=title[:180], due_date=anchor + timedelta(days=max(0, min(730, int(item.get("offset_days", 1))))))
            db.add(milestone); milestones.append(milestone)
    db.commit()
    return {"task_ids": [t.id for t in created], "tasks_created": len(created), "milestones_created": len(milestones)}


@router.post("/save-deadlines")
def save_deadlines(body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_id = int(body.get("project_id", 0)); project_access(db, project_id, user, write=True)
    changed = []
    for item in body.get("suggestions", []):
        task = db.query(Task).filter_by(id=item.get("task_id"), project_id=project_id).first()
        if task and task.status != "Completed":
            try: task.deadline = date.fromisoformat(item.get("deadline", "")); changed.append(task.id)
            except ValueError: continue
    db.commit()
    return {"updated_task_ids": changed}


@router.post("/save-assignments")
def save_assignments(body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project_id = int(body.get("project_id", 0)); project_access(db, project_id, user, write=True)
    changed = []
    for item in body.get("assignments", []):
        task = db.query(Task).filter_by(id=item.get("task_id"), project_id=project_id).first()
        member = db.query(ProjectMember).filter_by(project_id=project_id, user_id=item.get("member_id")).first()
        if task and member: task.assignee_id = member.user_id; changed.append(task.id)
    db.commit()
    return {"updated_task_ids": changed}

