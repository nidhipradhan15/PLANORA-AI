from app.core.config import settings
from .conftest import auth, register


def test_registration_login_and_profile(client):
    created = register(client, "Alex Morgan", "alex@example.edu")
    assert created["user"]["name"] == "Alex Morgan"
    assert client.post("/api/auth/register", json={"name": "Alex Morgan", "email": "alex@example.edu", "password": "strong-password-123"}).status_code == 409
    login = client.post("/api/auth/login", json={"email": "alex@example.edu", "password": "strong-password-123"})
    assert login.status_code == 200
    token = login.json()["access_token"]
    assert client.get("/api/auth/me", headers=auth(token)).json()["email"] == "alex@example.edu"
    assert client.get("/api/auth/me").status_code == 401


def test_team_invite_project_task_and_comments(client):
    owner = register(client, "Team Lead", "lead@example.edu")
    member = register(client, "Team Member", "member@example.edu")
    owner_headers = auth(owner["access_token"]); member_headers = auth(member["access_token"])
    team = client.post("/api/teams", headers=owner_headers, json={"name": "Studio", "description": "Product team"}).json()
    invitation = client.post(f"/api/teams/{team['id']}/invite", headers=owner_headers, json={"email": "member@example.edu"})
    assert invitation.status_code == 201
    joined = client.post(f"/api/teams/join/{invitation.json()['token']}", headers=member_headers)
    assert joined.status_code == 200
    invited_notices = client.get("/api/notifications", headers=member_headers).json()
    assert any(n["title"] == "Team invitation" and invitation.json()["token"] in n["body"] for n in invited_notices)
    project = client.post("/api/projects", headers=owner_headers, json={"name": "Campus Connect", "description": "Student collaboration", "team_id": team["id"], "status": "Active", "priority": "High"})
    assert project.status_code == 201, project.text
    assert any(n["title"] == "New team project" for n in client.get("/api/notifications", headers=member_headers).json())
    task = client.post("/api/tasks", headers=owner_headers, json={"project_id": project.json()["id"], "title": "Design onboarding", "assignee_id": member["user"]["id"], "priority": "High"})
    assert task.status_code == 201, task.text
    assert any(n["title"] == "New task assigned" for n in client.get("/api/notifications", headers=member_headers).json())
    changed = client.patch(f"/api/tasks/{task.json()['id']}/status", headers=member_headers, json={"status": "In Progress"})
    assert changed.status_code == 200
    comment = client.post(f"/api/tasks/{task.json()['id']}/comments", headers=member_headers, json={"body": "I have started the wireframes."})
    assert comment.status_code == 201
    listed = client.get(f"/api/tasks/{task.json()['id']}/comments", headers=owner_headers)
    assert listed.json()[0]["body"] == "I have started the wireframes."


def test_project_access_is_enforced(client):
    owner = register(client, "Owner User", "owner@example.edu")
    stranger = register(client, "Outside User", "outside@example.edu")
    project = client.post("/api/projects", headers=auth(owner["access_token"]), json={"name": "Private plan", "status": "Planning"}).json()
    result = client.get(f"/api/projects/{project['id']}", headers=auth(stranger["access_token"]))
    assert result.status_code == 403
    assert client.get("/api/projects", headers=auth(stranger["access_token"])).json() == []


def test_ai_endpoint_fails_closed_without_credentials(client, monkeypatch):
    user = register(client, "AI Tester", "ai@example.edu")
    monkeypatch.setattr(settings, "gemini_api_key", None)
    response = client.post("/api/ai/generate-plan", headers=auth(user["access_token"]), json={"project_name":"Research app","description":"A study organizer","team_size":4,"duration_days":20})
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]


def test_chat_actions_require_confirmation_and_recheck_permissions(client, monkeypatch):
    owner = register(client, "Action Owner", "action-owner@example.edu")
    assigned = register(client, "Assigned Member", "assigned@example.edu")
    teammate = register(client, "Another Member", "another@example.edu")
    owner_headers = auth(owner["access_token"])
    assigned_headers = auth(assigned["access_token"])
    teammate_headers = auth(teammate["access_token"])
    team = client.post("/api/teams", headers=owner_headers, json={"name": "Action Team"}).json()
    for email, headers in [("assigned@example.edu", assigned_headers), ("another@example.edu", teammate_headers)]:
        invite = client.post(f"/api/teams/{team['id']}/invite", headers=owner_headers, json={"email": email}).json()
        assert client.post(f"/api/teams/join/{invite['token']}", headers=headers).status_code == 200
    project = client.post("/api/projects", headers=owner_headers, json={"name": "Action Project", "team_id": team["id"]}).json()
    task = client.post("/api/tasks", headers=owner_headers, json={"project_id": project["id"], "title": "Finish login", "assignee_id": assigned["user"]["id"]}).json()
    monkeypatch.setattr("app.api.routes.ai.generate_json", lambda *args, **kwargs: {
        "reply": "I can mark Finish login complete after you confirm.",
        "proposed_tasks": [],
        "action": {"operation": "update_task_status", "task_id": task["id"], "status": "Completed", "assignee_id": 0, "deadline": "none"},
    })
    chat = client.post("/api/ai/chat", headers=assigned_headers, json={"message": "Mark Finish login complete", "project_id": project["id"]})
    assert chat.status_code == 200
    pending = chat.json()["pending_action"]
    assert pending["task_id"] == task["id"]
    assert client.get(f"/api/tasks/{task['id']}", headers=assigned_headers).json()["status"] == "To Do"

    confirmation = {key: pending[key] for key in ("project_id", "operation", "task_id", "status", "assignee_id", "deadline") if key in pending}
    denied = client.post("/api/ai/confirm-action", headers=teammate_headers, json=confirmation)
    assert denied.status_code == 403
    allowed = client.post("/api/ai/confirm-action", headers=assigned_headers, json=confirmation)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "Completed"

    assignment = {"project_id": project["id"], "operation": "assign_task", "task_id": task["id"], "assignee_id": teammate["user"]["id"]}
    assert client.post("/api/ai/confirm-action", headers=assigned_headers, json=assignment).status_code == 403
    reassigned = client.post("/api/ai/confirm-action", headers=owner_headers, json=assignment)
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["assignee_id"] == teammate["user"]["id"]

    deadline = {"project_id": project["id"], "operation": "update_task_deadline", "task_id": task["id"], "deadline": "2026-12-20"}
    assert client.post("/api/ai/confirm-action", headers=assigned_headers, json=deadline).status_code == 403
    rescheduled = client.post("/api/ai/confirm-action", headers=owner_headers, json=deadline)
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["deadline"] == "2026-12-20"


def test_team_edit_delete_and_role_management_are_leader_only(client):
    owner = register(client, "Team Owner", "team-owner@example.edu")
    member = register(client, "Team Peer", "team-peer@example.edu")
    owner_headers = auth(owner["access_token"])
    member_headers = auth(member["access_token"])
    team = client.post("/api/teams", headers=owner_headers, json={"name": "Original"}).json()
    invitation = client.post(f"/api/teams/{team['id']}/invite", headers=owner_headers, json={"email": "team-peer@example.edu"}).json()
    assert client.post(f"/api/teams/join/{invitation['token']}", headers=member_headers).status_code == 200

    assert client.patch(f"/api/teams/{team['id']}", headers=member_headers, json={"name": "No", "description": ""}).status_code == 403
    updated = client.patch(f"/api/teams/{team['id']}", headers=owner_headers, json={"name": "Updated team", "description": "New details"})
    assert updated.status_code == 200
    role = client.patch(f"/api/teams/{team['id']}/members/{member['user']['id']}", headers=owner_headers, json={"role": "leader"})
    assert role.status_code == 200 and role.json()["role"] == "leader"
    assert client.patch(f"/api/teams/{team['id']}/members/{owner['user']['id']}", headers=owner_headers, json={"role": "member"}).status_code == 422
    assert client.patch(f"/api/teams/{team['id']}/members/{member['user']['id']}", headers=member_headers, json={"role": "member"}).status_code == 200

    project = client.post("/api/projects", headers=owner_headers, json={"name": "Retained project", "team_id": team["id"]}).json()
    assert client.delete(f"/api/teams/{team['id']}", headers=member_headers).status_code == 403
    assert client.delete(f"/api/teams/{team['id']}", headers=owner_headers).status_code == 204
    assert client.get(f"/api/projects/{project['id']}", headers=owner_headers).status_code == 200
    assert client.get(f"/api/projects/{project['id']}", headers=member_headers).status_code == 403

