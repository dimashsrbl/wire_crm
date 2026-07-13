from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from backend.users import validate_new_password


class Role(str, Enum):
    EMPLOYEE = "employee"
    HEAD = "head"
    MANAGEMENT = "management"
    ADMIN = "admin"


class RequestStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    REVIEW = "review"
    REVISION = "revision"
    COMPLETED = "completed"
    REJECTED = "rejected"
    CLOSED = "closed"


class Priority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class AssignmentScope(str, Enum):
    DEPARTMENT = "department"
    PERSON = "person"


class StageStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    WAITING = "waiting"
    DONE = "done"


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("login")
    @classmethod
    def normalize_login(cls, value: str) -> str:
        value = value.strip().lower()
        if not value:
            raise ValueError("Логин обязателен")
        return value


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    job_title: str | None = Field(default=None, max_length=128)
    bio: str | None = Field(default=None, max_length=2000)


class ProfilePasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return validate_new_password(value)


class UserCreate(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)
    role: Role = Role.EMPLOYEE
    department_id: UUID | None = None

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_new_password(value)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: Role | None = None
    department_id: UUID | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    is_active: bool | None = None

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
        return validate_new_password(value) if value is not None else None


class UserOut(BaseModel):
    id: str
    login: str
    display_name: str
    role: str
    department_id: str | None = None
    is_active: bool = True
    department: dict[str, Any] | None = None


class DepartmentOut(BaseModel):
    id: str
    code: str
    name: str
    head_id: str | None = None
    head_name: str | None = None


class DepartmentHeadUpdate(BaseModel):
    user_id: UUID | None = None


class DepartmentCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=128)
    head_id: UUID | None = None


class DepartmentUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    name: str | None = Field(default=None, min_length=1, max_length=128)
    head_id: UUID | None = None


class RequestTypeCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=256)
    target_department_id: UUID | None = None
    form_schema_json: dict = Field(default_factory=dict)
    default_sla_hours: int = Field(default=8, ge=1, le=8760)


class RequestTypeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    target_department_id: UUID | None = None
    form_schema_json: dict | None = None
    default_sla_hours: int | None = Field(default=None, ge=1, le=8760)
    is_active: bool | None = None


class ChecklistItemIn(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    is_done: bool = False


class RequestCreate(BaseModel):
    type_id: UUID
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=50_000)
    priority: Priority = Priority.NORMAL
    target_department_id: UUID
    assignment_scope: AssignmentScope = AssignmentScope.DEPARTMENT
    assignee_id: UUID | None = None
    due_at: datetime | None = None
    form_data_json: dict = Field(default_factory=dict)
    linked_doc_id: str | None = Field(default=None, max_length=128)
    linked_doc_title: str | None = Field(default=None, max_length=512)
    checklist: list[ChecklistItemIn] = Field(default_factory=list, max_length=200)
    submit: bool = False
    project_id: UUID | None = None
    project_task_id: UUID | None = None


class RequestUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=50_000)
    priority: Priority | None = None
    due_at: datetime | None = None
    assignment_scope: AssignmentScope | None = None
    assignee_id: UUID | None = None
    form_data_json: dict | None = None
    linked_doc_id: str | None = Field(default=None, max_length=128)
    linked_doc_title: str | None = Field(default=None, max_length=512)


class AssignRequest(BaseModel):
    assignee_id: UUID
    due_at: datetime | None = None


class DueDateUpdate(BaseModel):
    due_at: datetime


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class RevisionRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=5000)


class RejectRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=5000)


class SlaRuleCreate(BaseModel):
    request_type_id: UUID | None = None
    status: RequestStatus | None = None
    limit_hours: int = Field(ge=1, le=8760)
    warning_pct: int = Field(default=75, ge=1, le=99)
    escalation_pct: int = Field(default=150, ge=100, le=1000)
    escalate_to_role: Role = Role.MANAGEMENT


class SlaRuleUpdate(BaseModel):
    request_type_id: UUID | None = None
    status: RequestStatus | None = None
    limit_hours: int | None = Field(default=None, ge=1, le=8760)
    warning_pct: int | None = Field(default=None, ge=1, le=99)
    escalation_pct: int | None = Field(default=None, ge=100, le=1000)
    escalate_to_role: Role | None = None


class ChatMessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class DmCreate(BaseModel):
    user_id: UUID


class AiAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    request_id: str | None = Field(default=None, max_length=64)


class NotificationOut(BaseModel):
    id: str
    type: str
    title: str
    body: str
    entity_type: str | None = None
    entity_id: str | None = None
    is_read: bool
    created_at: str


class PersonalTaskCreate(BaseModel):
    kind: Literal["task", "note"] = "task"
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(default="", max_length=50_000)
    due_at: datetime | None = None
    reminder_at: datetime | None = None
    is_pinned: bool = False
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    recurrence: Literal["none", "daily", "weekdays", "weekly", "monthly"] = "none"
    category_id: UUID | None = None
    parent_id: UUID | None = None
    color: Literal["blue", "green", "amber", "rose", "slate"] = "blue"
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)


class PersonalTaskUpdate(BaseModel):
    kind: Literal["task", "note"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=512)
    content: str | None = Field(default=None, max_length=50_000)
    is_done: bool | None = None
    is_pinned: bool | None = None
    due_at: datetime | None = None
    reminder_at: datetime | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    recurrence: Literal["none", "daily", "weekdays", "weekly", "monthly"] | None = None
    category_id: UUID | None = None
    color: Literal["blue", "green", "amber", "rose", "slate"] | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class PersonalTaskCategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    color: Literal["blue", "green", "amber", "rose", "slate"] = "blue"
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)


class PersonalTaskCategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    color: Literal["blue", "green", "amber", "rose", "slate"] | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class PersonalTaskReorderItem(BaseModel):
    id: UUID
    sort_order: int = Field(ge=-100_000, le=100_000)


class PersonalTaskReorder(BaseModel):
    items: list[PersonalTaskReorderItem] = Field(min_length=1, max_length=500)


class RequestStageCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=50_000)


class RequestStageUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=50_000)
    status: StageStatus | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class RequestStageCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class StageDelegateCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=50_000)
    target_department_id: UUID
    assignment_scope: AssignmentScope = AssignmentScope.DEPARTMENT
    assignee_id: UUID | None = None
    due_at: datetime | None = None
    type_id: UUID | None = None


class WatcherCreate(BaseModel):
    user_id: UUID


class ChecklistItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class ChecklistItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    is_done: bool | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=50_000)
    type: Literal["department", "cross_department", "company", "product"] = "department"
    visibility: Literal["department", "cross_department", "company"] | None = None
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    owner_department_id: UUID | None = None
    owner_user_id: UUID | None = None
    product_code: str | None = Field(default=None, max_length=64)
    start_at: datetime | None = None
    due_at: datetime | None = None
    color: Literal["blue", "green", "amber", "rose", "slate"] = "blue"
    icon: str | None = Field(default=None, max_length=32)
    template_code: str | None = Field(default=None, max_length=64)
    settings: dict[str, Any] | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=50_000)
    status: Literal["draft", "planning", "active", "on_hold", "completed", "cancelled", "archived"] | None = None
    status_comment: str | None = Field(default=None, max_length=2000)
    priority: Literal["low", "normal", "high", "critical"] | None = None
    product_code: str | None = Field(default=None, max_length=64)
    start_at: datetime | None = None
    due_at: datetime | None = None
    color: Literal["blue", "green", "amber", "rose", "slate"] | None = None
    icon: str | None = Field(default=None, max_length=32)
    progress_percent: int | None = Field(default=None, ge=0, le=100)


class ProjectMemberCreate(BaseModel):
    user_id: UUID
    role: Literal["owner", "manager", "member", "viewer"] = "member"
    workload_percent: int | None = Field(default=None, ge=0, le=100)


class ProjectMemberUpdate(BaseModel):
    role: Literal["owner", "manager", "member", "viewer"] | None = None
    workload_percent: int | None = Field(default=None, ge=0, le=100)


class ProjectDepartmentCreate(BaseModel):
    department_id: UUID
    role: Literal["contributor", "observer"] = "contributor"
    coordinator_user_id: UUID | None = None


class ProjectPhaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=20_000)
    status: Literal["planned", "active", "done", "blocked"] = "planned"
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)
    weight: int = Field(default=1, ge=1, le=100)
    start_at: datetime | None = None
    due_at: datetime | None = None
    owner_user_id: UUID | None = None


class ProjectPhaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=20_000)
    status: Literal["planned", "active", "done", "blocked"] | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)
    weight: int | None = Field(default=None, ge=1, le=100)
    start_at: datetime | None = None
    due_at: datetime | None = None
    owner_user_id: UUID | None = None
    blocked_reason: str | None = Field(default=None, max_length=5000)


class ProjectPhaseReorderItem(BaseModel):
    id: UUID
    sort_order: int = Field(ge=-100_000, le=100_000)


class ProjectPhaseReorder(BaseModel):
    items: list[ProjectPhaseReorderItem] = Field(min_length=1, max_length=200)


class ProjectTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=20_000)
    status: Literal["backlog", "todo", "in_progress", "review", "done", "cancelled"] = "todo"
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    phase_id: UUID | None = None
    assignee_id: UUID | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)
    checklist: list[dict[str, Any]] | None = None


class ProjectTaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=20_000)
    status: Literal["backlog", "todo", "in_progress", "review", "done", "cancelled"] | None = None
    priority: Literal["low", "normal", "high", "critical"] | None = None
    phase_id: UUID | None = None
    assignee_id: UUID | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)
    checklist: list[dict[str, Any]] | None = None
    blocked_reason: str | None = Field(default=None, max_length=5000)


class ProjectTaskMove(BaseModel):
    status: Literal["backlog", "todo", "in_progress", "review", "done", "cancelled"]
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class ProjectCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class ProjectLinkedRequestCreate(BaseModel):
    type_id: UUID
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=50_000)
    priority: Priority = Priority.NORMAL
    target_department_id: UUID
    assignment_scope: AssignmentScope = AssignmentScope.DEPARTMENT
    assignee_id: UUID | None = None
    due_at: datetime | None = None
    form_data_json: dict = Field(default_factory=dict)
    checklist: list[ChecklistItemIn] = Field(default_factory=list, max_length=200)
    submit: bool = False
    project_task_id: UUID | None = None
