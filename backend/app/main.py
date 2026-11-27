from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.database import Base, engine
from app.models import entities  # noqa: F401 - register ORM metadata
from app.api.routes import ai, auth, notifications, projects, tasks, teams, workspace


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Alembic remains the production schema manager; create_all is convenient for local first run.
    if settings.environment == "development":
        Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title=settings.app_name, version="1.0.0", description="AI-powered group project collaboration and task management", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])

for router in [auth.router, teams.router, projects.router, tasks.router, ai.router, notifications.router, workspace.router]:
    app.include_router(router, prefix="/api")


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "service": "planora-api"}

