from __future__ import annotations

import re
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
    CRITICAL = "critical"


class AssignmentScope(str, Enum):
    DEPARTMENT = "department"
    PERSON = "person"


class StageStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    WAITING = "waiting"
    DONE = "done"


class LoginLockoutClear(BaseModel):
    login: str | None = Field(default=None, max_length=128)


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
    first_name: str | None = Field(default=None, min_length=1, max_length=64)
    last_name: str | None = Field(default=None, min_length=1, max_length=64)
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    job_title: str | None = Field(default=None, max_length=128)
    bio: str | None = Field(default=None, max_length=2000)
    email: str | None = Field(default=None, max_length=256)
    email_notifications: bool | None = None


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
    first_name: str = Field(min_length=1, max_length=64)
    last_name: str = Field(min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=128)
    role: Role = Role.EMPLOYEE
    department_id: UUID | None = None
    position_id: UUID | None = None
    job_title: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=256)
    email_notifications: bool = True

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_new_password(value)


class UserUpdate(BaseModel):
    login: str | None = Field(default=None, min_length=1, max_length=64)
    first_name: str | None = Field(default=None, min_length=1, max_length=64)
    last_name: str | None = Field(default=None, min_length=1, max_length=64)
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    job_title: str | None = Field(default=None, max_length=128)
    role: Role | None = None
    department_id: UUID | None = None
    position_id: UUID | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    is_active: bool | None = None
    email: str | None = Field(default=None, max_length=256)
    email_notifications: bool | None = None

    @field_validator("login")
    @classmethod
    def normalize_login(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", value):
            raise ValueError("Логин: латиница, цифры, точка, дефис или подчёркивание")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
        return validate_new_password(value) if value is not None else None


class MailTestRequest(BaseModel):
    to: str | None = Field(default=None, max_length=256)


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


class PartnerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=10_000)
    phone: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=256)
    website: str | None = Field(default=None, max_length=512)
    address: str | None = Field(default=None, max_length=4000)
    bin_code: str | None = Field(default=None, max_length=32)
    bank_name: str | None = Field(default=None, max_length=256)
    iik: str | None = Field(default=None, max_length=64)
    bik: str | None = Field(default=None, max_length=32)
    notes: str | None = Field(default=None, max_length=10_000)
    is_active: bool = True


class PartnerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=10_000)
    phone: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=256)
    website: str | None = Field(default=None, max_length=512)
    address: str | None = Field(default=None, max_length=4000)
    bin_code: str | None = Field(default=None, max_length=32)
    bank_name: str | None = Field(default=None, max_length=256)
    iik: str | None = Field(default=None, max_length=64)
    bik: str | None = Field(default=None, max_length=32)
    notes: str | None = Field(default=None, max_length=10_000)
    is_active: bool | None = None


class PartnerContactCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=256)
    job_title: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=256)
    note: str | None = Field(default=None, max_length=4000)
    is_primary: bool = False
    sort_order: int = Field(default=0, ge=0, le=10000)


class PartnerContactUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=256)
    job_title: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=256)
    note: str | None = Field(default=None, max_length=4000)
    is_primary: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10000)


class PartnerContractCreate(BaseModel):
    number: str = Field(default="", max_length=128)
    title: str | None = Field(default=None, max_length=256)
    signed_at: datetime | None = None
    valid_until: datetime | None = None
    status: str = Field(default="draft", max_length=32)
    notes: str | None = Field(default=None, max_length=10_000)


class PartnerContractUpdate(BaseModel):
    number: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, max_length=256)
    signed_at: datetime | None = None
    valid_until: datetime | None = None
    status: str | None = Field(default=None, max_length=32)
    notes: str | None = Field(default=None, max_length=10_000)


class StaffPositionCreate(BaseModel):
    department_id: UUID
    title: str = Field(min_length=1, max_length=128)
    is_active: bool = True
    sort_order: int = Field(default=0, ge=0, le=10000)


class StaffPositionUpdate(BaseModel):
    department_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=128)
    is_active: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10000)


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
    body: str = Field(default="", max_length=10_000)


class DmCreate(BaseModel):
    user_id: UUID


class AiAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    request_id: str | None = Field(default=None, max_length=64)


class DimashChatCreate(BaseModel):
    title: str = Field(default="Виртуальный Димаш", max_length=128)


class DimashChatMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)


class DimashCadGenerate(BaseModel):
    query: str = Field(min_length=3, max_length=4000)
    chat_id: str | None = Field(default=None, max_length=64)


class DimashAskPage(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    page: str = Field(default="", max_length=256)
    page_title: str | None = Field(default=None, max_length=256)
    context: dict[str, Any] | None = None


class DimashAskCrm(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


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
    visibility: Literal["private", "shared"] = "private"
    shared_user_ids: list[UUID] = Field(default_factory=list)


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
    visibility: Literal["private", "shared"] | None = None
    shared_user_ids: list[UUID] | None = None


class ConferenceBookingCreate(BaseModel):
    day: str = Field(min_length=10, max_length=10)
    start_time: str = Field(min_length=4, max_length=5)
    end_time: str = Field(min_length=4, max_length=5)
    title: str = Field(default="", max_length=256)


class MeetingIn(BaseModel):
    title: str = Field(default="", max_length=256)
    agenda: str = Field(default="", max_length=4000)
    day: str = Field(default="", max_length=10)
    start_time: str = Field(default="", max_length=5)
    end_time: str = Field(default="", max_length=5)
    place_kind: str = Field(default="", max_length=16)
    place: str = Field(default="", max_length=256)
    participant_ids: list[str] = Field(default_factory=list, max_length=300)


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


class ProjectChecklistItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=20_000)
    parent_id: UUID | None = None
    assignee_id: UUID | None = None
    block_id: UUID | None = None


class ProjectChecklistItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=20_000)
    parent_id: UUID | None = None
    assignee_id: UUID | None = None
    block_id: UUID | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)
    is_done: bool | None = None


class PlanBlockCreate(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=20_000)
    color: str | None = Field(default=None, max_length=32)


class PlanBlockUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=20_000)
    color: str | None = Field(default=None, max_length=32)
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)


class RequestTreeChecklistItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str = Field(default="", max_length=20_000)
    parent_id: UUID | None = None
    assignee_id: UUID | None = None


class RequestTreeChecklistItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=20_000)
    parent_id: UUID | None = None
    assignee_id: UUID | None = None
    sort_order: int | None = Field(default=None, ge=-100_000, le=100_000)
    is_done: bool | None = None


class RequestTreeChecklistCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class ProjectChecklistCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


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


class PurchaseRequisitionLineIn(BaseModel):
    item_name: str = Field(min_length=1, max_length=512)
    specification: str = Field(default="", max_length=10_000)
    unit: str = Field(default="", max_length=64)
    quantity: str = Field(default="", max_length=64)
    price_from: str = Field(default="", max_length=64)
    price_to: str = Field(default="", max_length=64)
    product_url: str = Field(default="", max_length=1024)


class PrCustomApproverIn(BaseModel):
    user_id: UUID
    job_title: str = Field(default="", max_length=256)
    display_name: str = Field(default="", max_length=256)


class PrApprovalCustomizationIn(BaseModel):
    removed_step_keys: list[str] = Field(default_factory=list, max_length=20)
    custom_approvers: list[PrCustomApproverIn] = Field(default_factory=list, max_length=10)


class PurchaseRequisitionCreate(BaseModel):
    direct_manager_id: UUID | None = None
    request_reason: str = Field(default="", max_length=2000)
    priority: Literal[1, 2, 3] = 2
    register_comment: str = Field(default="", max_length=5000)
    cost_code: str = Field(min_length=1, max_length=64)
    due_date: datetime | None = None
    lines: list[PurchaseRequisitionLineIn] = Field(min_length=1, max_length=500)
    approval_customization: PrApprovalCustomizationIn | None = None


class PurchaseRequisitionUpdate(BaseModel):
    direct_manager_id: UUID | None = None
    request_reason: str | None = Field(default=None, max_length=2000)
    priority: Literal[1, 2, 3] | None = None
    register_comment: str | None = Field(default=None, max_length=5000)
    cost_code: str | None = Field(default=None, max_length=64)
    due_date: datetime | None = None
    lines: list[PurchaseRequisitionLineIn] | None = None
    approval_customization: PrApprovalCustomizationIn | None = None


class PurchaseRequisitionRequestNoUpdate(BaseModel):
    request_no: str = Field(min_length=1, max_length=64)


class PrCostCodeCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    title: str = Field(default="", max_length=256)
    description: str = Field(default="", max_length=10_000)
    is_active: bool = True
    sort_order: int | None = None


class PrCostCodeUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=256)
    description: str | None = Field(default=None, max_length=10_000)
    is_active: bool | None = None
    sort_order: int | None = None


class PrRegisterUpdate(BaseModel):
    number: str | None = Field(default=None, max_length=64)
    cost_code: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    comment: str | None = Field(default=None, max_length=5000)
    applicant: str | None = Field(default=None, max_length=256)
    executor: str | None = Field(default=None, max_length=256)
    status: Literal["draft", "in_approval", "approved", "revision", "rejected", "closed"] | None = None


class PurchaseRequisitionQuantityIn(BaseModel):
    line_id: UUID
    quantity: str = Field(default="", max_length=64)


class PurchaseRequisitionQuantitiesUpdate(BaseModel):
    items: list[PurchaseRequisitionQuantityIn] = Field(min_length=1, max_length=500)


class JobPositionUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=256)
    default_user_id: UUID | None = None
    is_active: bool | None = None
    sort_order: int | None = None


class ApprovalRouteStepUpdate(BaseModel):
    id: UUID
    title: str | None = Field(default=None, max_length=256)
    sort_order: int | None = None
    parallel_group: int | None = None
    assignee_mode: str | None = None
    position_id: UUID | None = None
    excel_name_cell: str | None = Field(default=None, max_length=16)
    excel_date_cell: str | None = Field(default=None, max_length=16)
    excel_decision_cell: str | None = Field(default=None, max_length=16)
    requires_stamp: bool | None = None
    requires_attachment: bool | None = None
    is_active: bool | None = None


class ApprovalRouteStepsUpdate(BaseModel):
    steps: list[ApprovalRouteStepUpdate] = Field(min_length=1, max_length=50)


class PurchaseRequisitionLineReviewIn(BaseModel):
    line_id: UUID
    decision: str | None = Field(default=None, max_length=16)
    comment: str = Field(default="", max_length=2000)


class PurchaseRequisitionLinePriceIn(BaseModel):
    line_id: UUID
    price_to: str = Field(default="", max_length=64)


class ApprovalDecideIn(BaseModel):
    decision: str = Field(min_length=1, max_length=16)
    comment: str = Field(default="", max_length=2000)
    next_assignee_id: UUID | None = None
    urgency_days: int | None = None
    line_reviews: list[PurchaseRequisitionLineReviewIn] | None = None
    line_prices: list[PurchaseRequisitionLinePriceIn] | None = None
    remove_line_ids: list[UUID] | None = None


class ApprovalAssignIn(BaseModel):
    assignee_id: UUID


class AdminSignatureResetIn(BaseModel):
    form_type: str = Field(min_length=2, max_length=8)
    task_id: UUID | None = None
    approval_id: UUID | None = None
    comment: str = Field(default="", max_length=2000)
