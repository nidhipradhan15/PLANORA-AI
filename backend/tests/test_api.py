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
    project = client.post("/api/projects", headers=owner_headers, json={"name": "Campus Connect", "description": "Student collaboration", "team_id": team["id"], "status": "Active", "priority": "High"})
    assert project.status_code == 201, project.text
    task = client.post("/api/tasks", headers=owner_headers, json={"project_id": project.json()["id"], "title": "Design onboarding", "assignee_id": member["user"]["id"], "priority": "High"})
    assert task.status_code == 201, task.text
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

