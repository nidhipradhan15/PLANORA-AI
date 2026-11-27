from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginInput(BaseModel):
    email: EmailStr
    password: str


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    bio: str | None = Field(default=None, max_length=1500)
    skills: str | None = Field(default=None, max_length=1000)
    theme: str | None = None
    notifications_enabled: bool | None = None


class TeamInput(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    description: str = ""


class TeamRoleInput(BaseModel):
    role: Literal["leader", "member"]


class InviteInput(BaseModel):
    email: EmailStr


class ProjectInput(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    description: str = ""
    category: str = "General"
    status: str = "Planning"
    priority: str = "Medium"
    start_date: date | None = None
    deadline: date | None = None
    team_id: int | None = None


class TaskInput(BaseModel):
    project_id: int
    title: str = Field(min_length=2, max_length=240)
    description: str = ""
    assignee_id: int | None = None
    status: str = "To Do"
    priority: str = "Medium"
    start_date: date | None = None
    deadline: date | None = None
    estimated_effort: int = Field(default=1, ge=1, le=1000)
    actual_effort: int | None = Field(default=None, ge=0, le=1000)


class StatusInput(BaseModel):
    status: str


class AssignmentInput(BaseModel):
    assignee_id: int | None


class CommentInput(BaseModel):
    body: str = Field(min_length=1, max_length=6000)


class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: int | None = None
    project_id: int | None = None


class ChatActionConfirmInput(BaseModel):
    project_id: int
    operation: Literal["update_task_status", "assign_task", "update_task_deadline"]
    task_id: int = Field(ge=1)
    status: Literal["To Do", "In Progress", "In Review", "Completed"] | None = None
    assignee_id: int | None = Field(default=None, ge=1)
    deadline: date | None = None


class PlanInput(BaseModel):
    project_name: str
    description: str
    team_size: int = Field(default=4, ge=1, le=100)
    duration_days: int = Field(default=20, ge=1, le=730)
    deadline: date | None = None


class NotesInput(BaseModel):
    project_id: int
    title: str = "Meeting notes"
    content: str = Field(min_length=10, max_length=30000)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

