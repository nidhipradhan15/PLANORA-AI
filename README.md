# PLANORA AI

**Your intelligent workspace for smarter team collaboration.**

PLANORA AI combines group project planning, task tracking, team collaboration, and a Gemini-powered project assistant in one responsive workspace.

## Problem and objectives

Student teams often coordinate deadlines, ownership, meeting notes, and project status across disconnected chats and documents. PLANORA AI gives each team a shared source of truth, then uses generative AI to turn project context into reviewable plans, tasks, and recommendations.

The project aims to make team work visible, help members balance workload, surface deadlines and risks early, and keep AI changes accountable through explicit review and server-side authorization.

## Features

- Email and password registration, JWT sessions, secure Argon2 password hashing, profile settings, and theme preference.
- Teams with leader/member access, role management, secure expiring invitations, join-by-token, team editing/deletion, project spaces, project membership, and team skill profiles.
- Relational projects, tasks, assignments, priorities, deadlines, comments, progress rollups, and drag-and-drop Kanban updates.
- Gemini AI project planning, task generation, skill/workload-aware assignment suggestions, deadline suggestions, project summaries, risk analysis, and meeting-note extraction.
- AI chat answers from live project/task context. Task creation suggestions and natural-language status, assignment, and deadline changes stay in a review card until a user confirms; the API rechecks authorization when applying each change.
- Calendar agenda/month views, in-app invitation/project/deadline/assignment/comment notifications, reports, charts, CSV export, and PDF export.
- FastAPI OpenAPI docs at `/docs`, Alembic migrations, and deployment templates for Render, Supabase PostgreSQL, and Vercel.

## Architecture

```text
React + Vite (Vercel)
        │ HTTPS / JWT
        ▼
FastAPI API (Render) ─── Gemini Interactions API
        │
        ▼
PostgreSQL (Supabase)
```

The browser only calls the PLANORA API. Database and Gemini credentials stay on the backend. The API enforces project and team access checks for every protected operation.

## Database design

SQLAlchemy models and Alembic migrations define relational tables for users, teams, team memberships, invitations, projects, project memberships, tasks, task comments, task dependencies, milestones, chat conversations, chat messages, notifications, activity logs, and meeting notes. Foreign keys and uniqueness rules protect memberships and user identity. Task deadlines, assignment, progress, and analytics are derived from persisted records.

## AI integration

The FastAPI backend calls Gemini through the official Google GenAI Python SDK and requests schema-constrained JSON for planning, task generation, assignment and deadline suggestions, summaries, risk analysis, and meeting-note extraction. Chat context is built only from projects the signed-in user can access. Creation suggestions and task status, assignee, and deadline changes require an explicit confirmation; the backend revalidates the project, task, member, and caller permissions before writing. Gemini never receives database credentials or executes SQL.

## Local development

### Backend

```powershell
cd backend
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Local development uses SQLite by default. The backend creates its local schema on startup. Add a Gemini API key to `backend/.env` to enable AI endpoints; without it, AI endpoints return a clear `503` response and never fake model output.

### Frontend

```powershell
cd frontend
Copy-Item .env.example .env
npm install
npm run dev
```

Open `http://localhost:5173`. The API defaults to `http://localhost:8000/api`. FastAPI Swagger UI is available at `http://localhost:8000/docs`.

## Environment variables

Backend (`backend/.env`):

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Long random signing secret for access tokens; required in production. |
| `DATABASE_URL` | SQLAlchemy database URL. Use a Supabase PostgreSQL URL in hosted environments. |
| `FRONTEND_ORIGINS` | Comma-separated allowed frontend origins, including the production Vercel URL. |
| `GEMINI_API_KEY` | Backend-only Google AI Studio API key. |
| `GEMINI_MODEL` | Stable Gemini model ID; defaults to `gemini-3.8-flash`. |
| `AI_REQUESTS_PER_MINUTE` | Per-user in-process AI request limit. |

Frontend (`frontend/.env`):

| Variable | Purpose |
| --- | --- |
| `VITE_API_URL` | API base URL including `/api`, for example `https://your-api.onrender.com/api`. |

Never commit `.env` files or put private API keys in `VITE_*` variables.

## Database migrations

The initial Alembic revision creates the relational schema. For a hosted database:

```powershell
cd backend
alembic upgrade head
```

Create future revisions with `alembic revision --autogenerate -m "describe schema change"`, inspect the generated migration, then apply with `alembic upgrade head`. Production startup does not call `create_all`; the Render build command runs migrations before deploying.

## Testing and checks

```powershell
cd backend
pytest
```

```powershell
cd frontend
npm run build
```

## Deploy

1. Create a Supabase PostgreSQL project and obtain its connection string. Use the direct database URL for schema migrations, or a session pooler URL that supports migration transactions. Keep SSL enabled.
2. Push this repository to a Git provider available to your Vercel and Render accounts.
3. In Render, create a Blueprint from `render.yaml`. Set `DATABASE_URL`, `FRONTEND_ORIGINS`, and `GEMINI_API_KEY` as secret environment variables. The blueprint runs Alembic migrations before starting FastAPI.
4. In Vercel, import the `frontend/` directory. Set `VITE_API_URL` to `https://<render-service>.onrender.com/api` and deploy.
5. Set Render `FRONTEND_ORIGINS` to the deployed Vercel origin, redeploy the API, then verify the Vercel app, `https://<render-service>.onrender.com/health`, and API docs at `/docs`.

Vercel supports Vite deployments from a project directory and Render supports native FastAPI services; see the [Vercel Vite guide](https://vercel.com/docs/frameworks/frontend/vite) and [Render FastAPI guide](https://render.com/docs/deploy-fastapi).

## Data and privacy

AI prompts include only the user message and the project/task/member facts needed for the selected action. Google Gemini is called from FastAPI; keys never reach the browser. Meeting notes are stored in the configured database. Review your Google AI Studio data controls and project policy before entering confidential or personal information. User-created tasks, notes, and team/project records are stored in PostgreSQL. Deleting a project deletes its tasks and associated project records.

## Current integration boundaries

- Email delivery/password recovery require an email provider and credentials; invitations produce secure tokens that can be shared manually until email is configured.
- Deployment templates are ready, but hosted deployment requires authenticated access to Git hosting, Vercel, Render, Supabase, and an approved Gemini API key.
- The app includes the core project, team, task, AI, notification, calendar, analytics, and export flows. It does not claim email delivery where no email provider is configured.

## Future enhancements

- Configure verified email delivery for invitations and password recovery.
- Add managed profile-image and project-attachment storage.
- Add richer historical productivity trends and optional push notifications.
- Add calendar-provider synchronization and team-level audit exports.
