from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    users: Mapped[list["User"]] = relationship(back_populates="department")
    heads: Mapped[list["DepartmentHead"]] = relationship(back_populates="department")
    staff_positions: Mapped[list["StaffPosition"]] = relationship(back_populates="department")


class StaffPosition(Base):
    """Штатная должность сотрудника (справочник), привязана к отделу.

    Не путать с JobPosition — те используются только в маршрутах согласований PR.
    """

    __tablename__ = "staff_positions"
    __table_args__ = (
        UniqueConstraint("department_id", "title", name="uq_staff_positions_dept_title"),
        Index("idx_staff_positions_department", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    department: Mapped[Department] = relationship(back_populates="staff_positions")
    users: Mapped[list["User"]] = relationship(back_populates="position")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    login: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="employee")
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=True
    )
    position_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("staff_positions.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(128), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    avatar_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    email_notifications: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    department: Mapped[Department | None] = relationship(back_populates="users")
    position: Mapped[StaffPosition | None] = relationship(back_populates="users")
    sessions: Mapped[list["SessionToken"]] = relationship(back_populates="user")


class SessionToken(Base):
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="sessions")


class DepartmentHead(Base):
    __tablename__ = "department_heads"
    __table_args__ = (UniqueConstraint("department_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("departments.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    department: Mapped[Department] = relationship(back_populates="heads")
    user: Mapped[User] = relationship()


class RequestType(Base):
    __tablename__ = "request_types"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    target_department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=True
    )
    form_schema_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    default_sla_hours: Mapped[int] = mapped_column(Integer, default=8)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Request(Base):
    __tablename__ = "requests"
    __table_args__ = (
        Index("idx_requests_status", "status"),
        Index("idx_requests_assignee", "assignee_id", "status"),
        Index("idx_requests_dept", "target_department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    type_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("request_types.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    initiator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    target_department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=False
    )
    assignment_scope: Mapped[str] = mapped_column(String(16), nullable=False, default="department")
    head_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_warning_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    overdue: Mapped[bool] = mapped_column(Boolean, default=False)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    form_data_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    form_schema_snapshot_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    form_schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_response_escalated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sla_escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_rules.id", ondelete="SET NULL"), nullable=True
    )
    linked_doc_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    linked_doc_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    parent_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id"), nullable=True
    )
    parent_stage_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("request_stages.id"), nullable=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    project_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_tasks.id", ondelete="SET NULL"), nullable=True
    )

    request_type: Mapped[RequestType] = relationship()
    watchers: Mapped[list["RequestWatcher"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    checklist: Mapped[list["RequestChecklistItem"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )
    tree_checklist: Mapped[list["RequestTreeChecklistItem"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="RequestTreeChecklistItem.sort_order",
    )
    comments: Mapped[list["RequestComment"]] = relationship(back_populates="request", cascade="all, delete-orphan")
    attachments: Mapped[list["RequestAttachment"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )
    status_history: Mapped[list["RequestStatusHistory"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )
    stages: Mapped[list["RequestStage"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="RequestStage.sort_order",
        foreign_keys="[RequestStage.request_id]",
    )


class RequestStage(Base):
    __tablename__ = "request_stages"
    __table_args__ = (Index("idx_request_stages_request", "request_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delegated_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    request: Mapped[Request] = relationship(back_populates="stages", foreign_keys=[request_id])
    comments: Mapped[list["RequestStageComment"]] = relationship(
        back_populates="stage", cascade="all, delete-orphan", order_by="RequestStageComment.created_at"
    )
    attachments: Mapped[list["RequestStageAttachment"]] = relationship(
        back_populates="stage", cascade="all, delete-orphan", order_by="RequestStageAttachment.created_at"
    )


class RequestStageComment(Base):
    __tablename__ = "request_stage_comments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    stage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("request_stages.id"), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    stage: Mapped[RequestStage] = relationship(back_populates="comments")


class RequestStageAttachment(Base):
    __tablename__ = "request_stage_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    stage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("request_stages.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    stage: Mapped[RequestStage] = relationship(back_populates="attachments")


class RequestWatcher(Base):
    __tablename__ = "request_watchers"
    __table_args__ = (UniqueConstraint("request_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    request: Mapped[Request] = relationship(back_populates="watchers")


class RequestChecklistItem(Base):
    __tablename__ = "request_checklist"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    is_done: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    request: Mapped[Request] = relationship(back_populates="checklist")


class RequestTreeChecklistItem(Base):
    """Древовидный чек-лист для заявок типа «Другое»."""

    __tablename__ = "request_checklist_items"
    __table_args__ = (
        Index("idx_rcl_items_request", "request_id", "sort_order"),
        Index("idx_rcl_items_parent", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("request_checklist_items.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    is_done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    request: Mapped[Request] = relationship(back_populates="tree_checklist")
    parent: Mapped["RequestTreeChecklistItem | None"] = relationship(
        remote_side="RequestTreeChecklistItem.id", back_populates="children"
    )
    children: Mapped[list["RequestTreeChecklistItem"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    comments: Mapped[list["RequestTreeChecklistComment"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="RequestTreeChecklistComment.created_at",
    )
    attachments: Mapped[list["RequestTreeChecklistAttachment"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="RequestTreeChecklistAttachment.created_at",
    )


class RequestTreeChecklistComment(Base):
    __tablename__ = "request_checklist_comments"
    __table_args__ = (Index("idx_rcl_comments_item", "item_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("request_checklist_items.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[RequestTreeChecklistItem] = relationship(back_populates="comments")
    author: Mapped[User] = relationship()


class RequestTreeChecklistAttachment(Base):
    __tablename__ = "request_checklist_attachments"
    __table_args__ = (Index("idx_rcl_attachments_item", "item_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("request_checklist_items.id", ondelete="CASCADE"), nullable=False
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[RequestTreeChecklistItem] = relationship(back_populates="attachments")
    uploaded_by: Mapped[User] = relationship()


class RequestComment(Base):
    __tablename__ = "request_comments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    request: Mapped[Request] = relationship(back_populates="comments")


class RequestAttachment(Base):
    __tablename__ = "request_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    request: Mapped[Request] = relationship(back_populates="attachments")


class RequestStatusHistory(Base):
    __tablename__ = "request_status_history"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    request: Mapped[Request] = relationship(back_populates="status_history")


class SlaRule(Base):
    __tablename__ = "sla_rules"
    __table_args__ = (
        CheckConstraint("limit_hours > 0", name="ck_sla_limit_positive"),
        CheckConstraint("warning_pct > 0 AND warning_pct < 100", name="ck_sla_warning_pct"),
        CheckConstraint("escalation_pct >= 100", name="ck_sla_escalation_pct"),
        Index(
            "uq_sla_type_status",
            "request_type_id",
            "status",
            unique=True,
            postgresql_where=text("request_type_id IS NOT NULL AND status IS NOT NULL"),
        ),
        Index(
            "uq_sla_type_default",
            "request_type_id",
            unique=True,
            postgresql_where=text("request_type_id IS NOT NULL AND status IS NULL"),
        ),
        Index(
            "uq_sla_global_default",
            text("(1)"),
            unique=True,
            postgresql_where=text("request_type_id IS NULL AND status IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    request_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("request_types.id"), nullable=True
    )
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    limit_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    warning_pct: Mapped[int] = mapped_column(Integer, default=75)
    escalation_pct: Mapped[int] = mapped_column(Integer, default=150)
    escalate_to_role: Mapped[str] = mapped_column(String(32), default="management")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("idx_audit_at", "at"),
        Index("idx_audit_actor", "actor_id", "at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    actor_login: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    before_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    meta_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class ChatChannel(Base):
    __tablename__ = "chat_channels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=True
    )
    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("requests.id"), nullable=True)
    entity_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    members: Mapped[list["ChatMember"]] = relationship(back_populates="channel", cascade="all, delete-orphan")
    messages: Mapped[list["ChatMessage"]] = relationship(back_populates="channel", cascade="all, delete-orphan")


class ChatMember(Base):
    __tablename__ = "chat_members"
    __table_args__ = (UniqueConstraint("channel_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("chat_channels.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    channel: Mapped[ChatChannel] = relationship(back_populates="members")


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("chat_channels.id"), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    channel: Mapped[ChatChannel] = relationship(back_populates="messages")
    attachments: Mapped[list["ChatMessageAttachment"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="ChatMessageAttachment.created_at",
    )


class ChatMessageAttachment(Base):
    """Файлы к сообщению чата (заявки, PR, NCR, ЛС)."""

    __tablename__ = "chat_message_attachments"
    __table_args__ = (Index("idx_chat_message_attachments_message", "message_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    message: Mapped[ChatMessage] = relationship(back_populates="attachments")
    uploaded_by: Mapped[User] = relationship()


class UserStatus(Base):
    """Короткий статус сотрудника (как Stories): живёт 24 часа, виден всем."""

    __tablename__ = "user_statuses"
    __table_args__ = (
        Index("idx_user_statuses_expires", "expires_at"),
        Index("idx_user_statuses_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    text: Mapped[str] = mapped_column(String(280), nullable=False)
    mood: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped[User] = relationship()


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("idx_notifications_user", "user_id", "is_read"),
        Index("idx_notifications_user_entity", "user_id", "entity_type", "entity_id", "is_read"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    events: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RequestNumberSeq(Base):
    __tablename__ = "request_number_seq"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, default=0)


class ConferenceBooking(Base):
    """Бронь конференц-зала на интервал времени."""

    __tablename__ = "conference_bookings"
    __table_args__ = (
        Index("idx_conference_start", "start_at"),
        Index("idx_conference_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship()


class Meeting(Base):
    """Собрание: организатор зовёт участников на время и место."""

    __tablename__ = "meetings"
    __table_args__ = (
        Index("idx_meetings_start", "start_at"),
        Index("idx_meetings_organizer", "organizer_id"),
        Index("idx_meetings_reminder", "status", "reminder_sent_at", "start_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    agenda: Mapped[str] = mapped_column(Text, nullable=False, default="")
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # conference — конференц-зал (бронь в его расписании), other — место из поля place.
    place_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="conference")
    place: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    organizer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    conference_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conference_bookings.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="scheduled")
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    organizer: Mapped[User] = relationship()
    booking: Mapped[ConferenceBooking | None] = relationship()
    participants: Mapped[list["MeetingParticipant"]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
    )


class MeetingParticipant(Base):
    __tablename__ = "meeting_participants"
    __table_args__ = (
        UniqueConstraint("meeting_id", "user_id", name="uq_meeting_participant"),
        Index("idx_meeting_participants_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    meeting: Mapped[Meeting] = relationship(back_populates="participants")
    user: Mapped[User] = relationship()


class PersonalTaskCategory(Base):
    __tablename__ = "personal_task_categories"
    __table_args__ = (
        Index("idx_personal_task_categories_user", "user_id"),
        Index("uq_personal_task_category_name", "user_id", "name", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="blue")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship()


class PersonalTask(Base):
    __tablename__ = "personal_tasks"
    __table_args__ = (
        Index("idx_personal_tasks_user", "user_id", "is_done"),
        Index("idx_personal_tasks_user_due", "user_id", "due_at"),
        Index("idx_personal_tasks_user_reminder", "user_id", "reminder_at"),
        Index("idx_personal_tasks_parent", "parent_id"),
        Index("idx_personal_tasks_category", "category_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personal_tasks.id", ondelete="CASCADE"), nullable=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personal_task_categories.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="task")
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    is_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recurrence: Mapped[str] = mapped_column(String(16), default="none")
    color: Mapped[str] = mapped_column(String(16), default="blue")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    visibility: Mapped[str] = mapped_column(String(16), default="private", nullable=False)

    user: Mapped[User] = relationship()
    category: Mapped[PersonalTaskCategory | None] = relationship()
    parent: Mapped["PersonalTask | None"] = relationship(remote_side="PersonalTask.id")
    subtasks: Mapped[list["PersonalTask"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        foreign_keys="PersonalTask.parent_id",
    )
    shares: Mapped[list["PersonalTaskShare"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
    )


class PersonalTaskShare(Base):
    __tablename__ = "personal_task_shares"
    __table_args__ = (
        Index("idx_personal_task_shares_user", "user_id"),
        Index("idx_personal_task_shares_task", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personal_tasks.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    task: Mapped[PersonalTask] = relationship(back_populates="shares")
    user: Mapped[User] = relationship()


class ProjectNumberSeq(Base):
    __tablename__ = "project_number_seq"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, default=0)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        Index("idx_projects_status", "status"),
        Index("idx_projects_owner_dept", "owner_department_id", "status"),
        Index("idx_projects_owner_user", "owner_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(32), nullable=False, default="department")
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="department")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    owner_department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="blue")
    icon: Mapped[str | None] = mapped_column(String(32), nullable=True)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    owner_department: Mapped[Department] = relationship()
    owner_user: Mapped[User] = relationship(foreign_keys=[owner_user_id])
    members: Mapped[list["ProjectMember"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    departments: Mapped[list["ProjectDepartment"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    phases: Mapped[list["ProjectPhase"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectPhase.sort_order"
    )
    tasks: Mapped[list["ProjectTask"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    checklist_items: Mapped[list["ProjectChecklistItem"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectChecklistItem.sort_order",
    )
    plan_blocks: Mapped[list["ProjectPlanBlock"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectPlanBlock.sort_order",
    )
    comments: Mapped[list["ProjectComment"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectComment.created_at"
    )
    activities: Mapped[list["ProjectActivity"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectActivity.created_at.desc()"
    )
    status_history: Mapped[list["ProjectStatusHistory"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ProjectDepartment(Base):
    __tablename__ = "project_departments"
    __table_args__ = (UniqueConstraint("project_id", "department_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("departments.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="contributor")
    coordinator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="departments")
    department: Mapped[Department] = relationship()
    coordinator: Mapped[User | None] = relationship(foreign_keys=[coordinator_user_id])


class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id"), nullable=True
    )
    workload_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="members")
    user: Mapped[User] = relationship()
    department: Mapped[Department | None] = relationship()


class ProjectPhase(Base):
    __tablename__ = "project_phases"
    __table_args__ = (Index("idx_project_phases_project", "project_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    parent_phase_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="planned")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    weight: Mapped[int] = mapped_column(Integer, default=1)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="phases")
    owner_user: Mapped[User | None] = relationship(foreign_keys=[owner_user_id])


class ProjectTask(Base):
    __tablename__ = "project_tasks"
    __table_args__ = (
        Index("idx_project_tasks_project", "project_id", "status"),
        Index("idx_project_tasks_assignee", "assignee_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    phase_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True
    )
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_tasks.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="backlog")
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    checklist: Mapped[list] = mapped_column(JSONB, default=list)
    linked_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requests.id", ondelete="SET NULL"), nullable=True
    )
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="tasks")
    phase: Mapped[ProjectPhase | None] = relationship()
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    reporter: Mapped[User | None] = relationship(foreign_keys=[reporter_id])


class ProjectComment(Base):
    __tablename__ = "project_comments"
    __table_args__ = (
        Index("idx_project_comments_phase", "phase_id"),
        Index("idx_project_comments_task", "task_id"),
        Index("idx_project_comments_parent", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    phase_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_phases.id", ondelete="CASCADE"), nullable=True
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_tasks.id", ondelete="CASCADE"), nullable=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_comments.id", ondelete="CASCADE"), nullable=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="comments")
    author: Mapped[User] = relationship()
    attachments: Mapped[list["ProjectCommentAttachment"]] = relationship(
        back_populates="comment",
        cascade="all, delete-orphan",
        order_by="ProjectCommentAttachment.created_at",
    )


class ProjectCommentAttachment(Base):
    """Файлы к записи ленты или к ответу (несколько на одно сообщение)."""

    __tablename__ = "project_comment_attachments"
    __table_args__ = (Index("idx_project_comment_attachments_comment", "comment_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    comment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_comments.id", ondelete="CASCADE"), nullable=False
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    comment: Mapped[ProjectComment] = relationship(back_populates="attachments")
    uploaded_by: Mapped[User] = relationship()


class ProjectPlanBlock(Base):
    """Крупный блок плана проекта (Проектирование, Закупка…)."""

    __tablename__ = "project_plan_blocks"
    __table_args__ = (Index("idx_plan_blocks_project", "project_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(32), nullable=False, default="teal")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="plan_blocks")
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    checklist_items: Mapped[list["ProjectChecklistItem"]] = relationship(
        back_populates="block", cascade="all, delete-orphan"
    )


class ProjectChecklistItem(Base):
    """Древовидный чек-лист внутри блока плана проекта."""

    __tablename__ = "project_checklist_items"
    __table_args__ = (
        Index("idx_pcl_items_project", "project_id", "sort_order"),
        Index("idx_pcl_items_parent", "parent_id"),
        Index("idx_pcl_items_assignee", "assignee_id"),
        Index("idx_pcl_items_block", "block_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    block_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_plan_blocks.id", ondelete="CASCADE"), nullable=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_checklist_items.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    is_done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="checklist_items")
    block: Mapped[ProjectPlanBlock | None] = relationship(back_populates="checklist_items")
    parent: Mapped["ProjectChecklistItem | None"] = relationship(
        remote_side="ProjectChecklistItem.id", back_populates="children"
    )
    children: Mapped[list["ProjectChecklistItem"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    comments: Mapped[list["ProjectChecklistComment"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="ProjectChecklistComment.created_at",
    )
    attachments: Mapped[list["ProjectChecklistAttachment"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="ProjectChecklistAttachment.created_at",
    )


class ProjectChecklistComment(Base):
    __tablename__ = "project_checklist_comments"
    __table_args__ = (Index("idx_pcl_comments_item", "item_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_checklist_items.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[ProjectChecklistItem] = relationship(back_populates="comments")
    author: Mapped[User] = relationship()


class ProjectChecklistAttachment(Base):
    __tablename__ = "project_checklist_attachments"
    __table_args__ = (Index("idx_pcl_attachments_item", "item_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_checklist_items.id", ondelete="CASCADE"), nullable=False
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[ProjectChecklistItem] = relationship(back_populates="attachments")
    uploaded_by: Mapped[User] = relationship()


class ProjectActivity(Base):
    __tablename__ = "project_activities"
    __table_args__ = (Index("idx_project_activities_project", "project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    meta_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="activities")
    actor: Mapped[User | None] = relationship()


class ProjectStatusHistory(Base):
    __tablename__ = "project_status_history"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="status_history")


class PrNumberSeq(Base):
    """year=0 — глобальный счётчик регистра (P-00043…); старые year-строки не используются."""

    __tablename__ = "pr_number_seq"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class PrCostCode(Base):
    __tablename__ = "pr_cost_codes"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PurchaseRequisition(Base):
    __tablename__ = "purchase_requisitions"
    __table_args__ = (Index("idx_pr_creator", "creator_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    # Совместимость с Excel D6: синхронизируется с number регистра при создании.
    request_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cost_code: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("pr_cost_codes.code", ondelete="SET NULL"), nullable=True
    )
    register_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    register_applicant_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    register_executor_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    from_register_import: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    direct_manager_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    request_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Приоритет бланка инициатора (1 — высший, 3 — низший).
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    urgency_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    urgency_reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    # Новый маршрут: цены заполняет назначенный закупщик до печати офис-менеджером.
    # False сохраняет прежний маршрут у уже созданных PR.
    buyer_sets_prices: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Черновик: убрать PE/PM и/или добавить согласующих (волна вместе с технологом/PM).
    approval_customization_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    direct_manager: Mapped[User | None] = relationship(foreign_keys=[direct_manager_id])
    cost_code_row: Mapped[PrCostCode | None] = relationship(foreign_keys=[cost_code])
    lines: Mapped[list["PurchaseRequisitionLine"]] = relationship(
        back_populates="requisition", cascade="all, delete-orphan", order_by="PurchaseRequisitionLine.sort_order"
    )


class PurchaseRequisitionLine(Base):
    __tablename__ = "purchase_requisition_lines"
    __table_args__ = (Index("idx_pr_lines_pr", "requisition_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    item_name: Mapped[str] = mapped_column(String(512), nullable=False)
    specification: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    quantity: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    price_from: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    price_to: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    product_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    review_decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    procurement_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Логистика после оплаты (чек от буха): оплачено → в пути → забор → таможня → склад
    logistics_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    logistics_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    logistics_eta_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    logistics_reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Временно на статусах оплачено/в пути; при «Забор груза» снимается → снова у закупщика
    logistics_assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    # ТС по позиции: none → pending → approved / rejected; skipped = без ТС, сразу к оплате
    kp_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Обещанный срок доставки (раб. дни) — задаёт закуп при отправке КП; таймер стартует на «В пути»
    delivery_days_after_payment: Mapped[int | None] = mapped_column(Integer, nullable=True)
    log_qty_in_transit: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    log_qty_cargo_pickup: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    log_qty_customs: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    log_qty_warehouse: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)

    requisition: Mapped[PurchaseRequisition] = relationship(back_populates="lines")
    logistics_assignee: Mapped[User | None] = relationship(foreign_keys=[logistics_assignee_id])


class PrKpOffer(Base):
    """ТС закупщика по выбранным позициям: файл и/или ссылка → согласование инициатором."""

    __tablename__ = "pr_kp_offers"
    __table_args__ = (Index("idx_pr_kp_offers_pr", "requisition_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="CASCADE"), nullable=False
    )
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("partners.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    kp_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sent")
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    requisition: Mapped[PurchaseRequisition] = relationship()
    partner: Mapped["Partner | None"] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])
    lines: Mapped[list["PrKpOfferLine"]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )
    attachments: Mapped[list["PrKpOfferAttachment"]] = relationship(
        back_populates="offer", cascade="all, delete-orphan", order_by="PrKpOfferAttachment.created_at"
    )


class PrKpOfferLine(Base):
    __tablename__ = "pr_kp_offer_lines"
    __table_args__ = (UniqueConstraint("offer_id", "line_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    offer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pr_kp_offers.id", ondelete="CASCADE"), nullable=False
    )
    line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisition_lines.id", ondelete="CASCADE"), nullable=False
    )
    # Снимок срока из КП на момент отправки
    delivery_days_after_payment: Mapped[int | None] = mapped_column(Integer, nullable=True)

    offer: Mapped[PrKpOffer] = relationship(back_populates="lines")
    line: Mapped[PurchaseRequisitionLine] = relationship()


class PrKpOfferAttachment(Base):
    __tablename__ = "pr_kp_offer_attachments"
    __table_args__ = (Index("idx_pr_kp_offer_attachments_offer", "offer_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    offer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pr_kp_offers.id", ondelete="CASCADE"), nullable=False
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    offer: Mapped[PrKpOffer] = relationship(back_populates="attachments")


class Partner(Base):
    __tablename__ = "partners"
    __table_args__ = (
        Index("idx_partners_name", "name"),
        Index("idx_partners_status", "is_active", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(128), nullable=True)
    email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    bin_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    iik: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bik: Mapped[str | None] = mapped_column(String(32), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    contacts: Mapped[list["PartnerContact"]] = relationship(
        back_populates="partner", cascade="all, delete-orphan", order_by="PartnerContact.sort_order"
    )
    contracts: Mapped[list["PartnerContract"]] = relationship(
        back_populates="partner", cascade="all, delete-orphan", order_by="PartnerContract.created_at.desc()"
    )


class PartnerContact(Base):
    __tablename__ = "partner_contacts"
    __table_args__ = (Index("idx_partner_contacts_partner", "partner_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    partner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("partners.id", ondelete="CASCADE"), nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(256), nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(128), nullable=True)
    email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    partner: Mapped[Partner] = relationship(back_populates="contacts")


class PartnerContract(Base):
    __tablename__ = "partner_contracts"
    __table_args__ = (Index("idx_partner_contracts_partner", "partner_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    partner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("partners.id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    partner: Mapped[Partner] = relationship(back_populates="contracts")


class JobPosition(Base):
    __tablename__ = "job_positions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    default_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    default_user: Mapped[User | None] = relationship(foreign_keys=[default_user_id])


class ApprovalRouteTemplate(Base):
    __tablename__ = "approval_route_templates"
    __table_args__ = (UniqueConstraint("document_type", name="uq_approval_route_document_type"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    steps: Mapped[list["ApprovalRouteStep"]] = relationship(
        back_populates="template", cascade="all, delete-orphan", order_by="ApprovalRouteStep.sort_order"
    )


class ApprovalRouteStep(Base):
    __tablename__ = "approval_route_steps"
    __table_args__ = (
        UniqueConstraint("template_id", "step_key", name="uq_approval_step_key"),
        Index("idx_approval_steps_template", "template_id", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approval_route_templates.id", ondelete="CASCADE"), nullable=False
    )
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parallel_group: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assignee_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    position_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("job_positions.id"), nullable=True
    )
    excel_name_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    excel_date_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    excel_decision_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    requires_stamp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    requires_attachment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    template: Mapped[ApprovalRouteTemplate] = relationship(back_populates="steps")
    position: Mapped[JobPosition | None] = relationship()


class ApprovalInstance(Base):
    __tablename__ = "approval_instances"
    __table_args__ = (Index("idx_approval_instance_doc", "document_type", "document_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_type: Mapped[str] = mapped_column(String(32), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approval_route_templates.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="in_progress")
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    template: Mapped[ApprovalRouteTemplate] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    tasks: Mapped[list["ApprovalTask"]] = relationship(
        back_populates="instance", cascade="all, delete-orphan", order_by="ApprovalTask.sort_order"
    )


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"
    __table_args__ = (
        Index("idx_approval_tasks_assignee", "assignee_id", "status"),
        Index("idx_approval_tasks_instance", "instance_id", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    instance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approval_instances.id", ondelete="CASCADE"), nullable=False
    )
    route_step_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approval_route_steps.id", ondelete="SET NULL"), nullable=True
    )
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parallel_group: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    signature_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attachment_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attachment_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    excel_name_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    excel_date_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    excel_decision_cell: Mapped[str | None] = mapped_column(String(16), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    instance: Mapped[ApprovalInstance] = relationship(back_populates="tasks")
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    route_step: Mapped[ApprovalRouteStep | None] = relationship()
    attachments: Mapped[list["ApprovalTaskAttachment"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="ApprovalTaskAttachment.created_at"
    )


class ApprovalTaskAttachment(Base):
    __tablename__ = "approval_task_attachments"
    __table_args__ = (Index("idx_approval_task_attachments_task", "task_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approval_tasks.id", ondelete="CASCADE"), nullable=False
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    task: Mapped[ApprovalTask] = relationship(back_populates="attachments")


class PrPayment(Base):
    """Платёжка закупщика по PR: файл платежа (+ опц. договор) → офис-менеджер грузит скан оплаты."""

    __tablename__ = "pr_payments"
    __table_args__ = (Index("idx_pr_payments_pr", "requisition_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="CASCADE"), nullable=False
    )
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("partners.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    accountant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sent")

    payment_path: Mapped[str] = mapped_column(String(512), nullable=False)
    payment_name: Mapped[str] = mapped_column(String(256), nullable=False)
    contract_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    contract_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    receipt_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    receipt_name: Mapped[str | None] = mapped_column(String(256), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    receipt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requisition: Mapped[PurchaseRequisition] = relationship()
    partner: Mapped[Partner | None] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    accountant: Mapped[User | None] = relationship(foreign_keys=[accountant_id])
    lines: Mapped[list["PrPaymentLine"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )
    attachments: Mapped[list["PrPaymentAttachment"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", order_by="PrPaymentAttachment.created_at"
    )


class PrPaymentLine(Base):
    __tablename__ = "pr_payment_lines"
    __table_args__ = (Index("idx_pr_payment_lines_payment", "payment_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pr_payments.id", ondelete="CASCADE"), nullable=False
    )
    line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisition_lines.id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)

    payment: Mapped[PrPayment] = relationship(back_populates="lines")
    line: Mapped[PurchaseRequisitionLine] = relationship()


class PrPaymentAttachment(Base):
    __tablename__ = "pr_payment_attachments"
    __table_args__ = (Index("idx_pr_payment_attachments_payment", "payment_id", "kind", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pr_payments.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    payment: Mapped[PrPayment] = relationship(back_populates="attachments")


class PrChangeRequest(Base):
    """Запрос правки PR: пользователь предлагает замену, админ одобряет или отклоняет."""

    __tablename__ = "pr_change_requests"
    __table_args__ = (
        Index("idx_pr_change_requests_pr", "requisition_id", "status", "created_at"),
        Index("idx_pr_change_requests_status", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requisitions.id", ondelete="CASCADE"), nullable=False
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    change_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    from_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    new_file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    requisition: Mapped[PurchaseRequisition] = relationship()
    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class DocumentEditRequest(Base):
    """Запрос на редактирование документа: инициатор просит, админ одобряет — форма возвращается на доработку."""

    __tablename__ = "document_edit_requests"
    __table_args__ = (
        Index("idx_doc_edit_req_entity", "entity_type", "entity_id", "status"),
        Index("idx_doc_edit_req_status", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_label: Mapped[str | None] = mapped_column(String(256), nullable=True)
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    assigned_approver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])
    assigned_approver: Mapped[User | None] = relationship(foreign_keys=[assigned_approver_id])


class DocumentDeletionRequest(Base):
    """Запрос на удаление документа: пользователь просит, админ одобряет или отклоняет."""

    __tablename__ = "document_deletion_requests"
    __table_args__ = (
        Index("idx_doc_del_req_entity", "entity_type", "entity_id", "status"),
        Index("idx_doc_del_req_status", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_label: Mapped[str | None] = mapped_column(String(256), nullable=True)
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class NcrNumberSeq(Base):
    """Счётчик номеров NCR по году: WT-NCR-26-00125…"""

    __tablename__ = "ncr_number_seq"

    year_yy: Mapped[str] = mapped_column(String(2), primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class NcrReport(Base):
    """Протокол о несоответствии (NCR / ПНС): ОТК → технологи → закрытие ОТК."""

    __tablename__ = "ncr_reports"
    __table_args__ = (
        Index("idx_ncr_status", "status", "updated_at"),
        Index("idx_ncr_creator", "creator_id", "created_at"),
        UniqueConstraint("display_number", name="uq_ncr_display_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    # Пользователь вводит суффикс; полный номер вида WT-NCR-26-0001
    number_suffix: Mapped[str] = mapped_column(String(32), nullable=False)
    display_number: Mapped[str] = mapped_column(String(64), nullable=False)
    year_yy: Mapped[str] = mapped_column(String(2), nullable=False)
    # internal | external — оба идут по маршруту ОТК→технологи→ОТК; kind — метка источника
    ncr_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="internal")
    project_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    product_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    serial_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Наименование поставщика (в основном для внешних NCR; в регистр синхронизируется)
    supplier_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    illustration_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    illustration_name: Mapped[str | None] = mapped_column(String(256), nullable=True)

    # 4. Выявление
    similar_defect: Mapped[str | None] = mapped_column(String(8), nullable=True)  # yes/no
    similar_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detection_stage: Mapped[str | None] = mapped_column(String(256), nullable=True)
    has_tag: Mapped[str | None] = mapped_column(String(8), nullable=True)
    quarantine: Mapped[str | None] = mapped_column(String(8), nullable=True)
    supplier_issue: Mapped[str | None] = mapped_column(String(8), nullable=True)
    car_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    identification_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 4.1 Классификация причин
    cause_operator: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_equipment: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_drawing: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_supplier: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_storage: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_other: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cause_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 5.x технологи
    root_cause_analysis: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrective_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    disp_concession: Mapped[str | None] = mapped_column(String(8), nullable=True)
    disp_concession_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disp_concession_doc: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disp_rework: Mapped[str | None] = mapped_column(String(8), nullable=True)
    disp_rework_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disp_rework_doc: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disp_scrap: Mapped[str | None] = mapped_column(String(8), nullable=True)
    disp_scrap_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disp_scrap_doc: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disp_mfg: Mapped[str | None] = mapped_column(String(8), nullable=True)
    disp_mfg_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disp_mfg_doc: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disp_ecp: Mapped[str | None] = mapped_column(String(8), nullable=True)
    disp_ecp_qty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disp_ecp_doc: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # 6. Закрытие ОТК
    actions_completed: Mapped[str | None] = mapped_column(String(8), nullable=True)
    register_updated: Mapped[str | None] = mapped_column(String(8), nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="tech_assign")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    closer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    tech_assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tech_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tech_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    initiator_edit_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    closer: Mapped[User] = relationship(foreign_keys=[closer_id])
    tech_assignee: Mapped[User | None] = relationship(foreign_keys=[tech_assignee_id])
    attachments: Mapped[list["NcrAttachment"]] = relationship(
        back_populates="ncr", cascade="all, delete-orphan", order_by="NcrAttachment.sort_order"
    )


class NcrAttachment(Base):
    """Фото/иллюстрации к NCR (несколько штук)."""

    __tablename__ = "ncr_attachments"
    __table_args__ = (Index("idx_ncr_attachments_ncr", "ncr_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ncr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    caption: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    ncr: Mapped[NcrReport] = relationship(back_populates="attachments")


class NcrRegisterEntry(Base):
    """Строка единого регистра NCR: старый журнал из Excel и/или NCR из системы."""

    __tablename__ = "ncr_register_entries"
    __table_args__ = (
        UniqueConstraint("year_yy", "number", name="uq_ncr_register_number"),
        Index("idx_ncr_register_date", "entry_date"),
        Index("idx_ncr_register_status", "register_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    year_yy: Mapped[str] = mapped_column(String(2), nullable=False, default="26")
    number: Mapped[str] = mapped_column(String(16), nullable=False)  # 00001
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    product_name: Mapped[str] = mapped_column(Text, nullable=False, default="")  # Продукт / Product
    part_name: Mapped[str] = mapped_column(Text, nullable=False, default="")  # Деталь / Part No
    serial_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    nonconformity: Mapped[str] = mapped_column(Text, nullable=False, default="")
    root_cause: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supplier_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    disposition: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    doc_number: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    register_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    from_import: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    ncr: Mapped[NcrReport | None] = relationship(foreign_keys=[ncr_id])


class MrRequest(Base):
    """Производственное задание (ПЗ / Manufacturing Request)."""

    __tablename__ = "mr_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_mr_number"),
        Index("idx_mr_status", "status", "updated_at"),
        Index("idx_mr_assignee", "assignee_id"),
        Index("idx_mr_ncr", "ncr_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    project_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    cost_code: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("pr_cost_codes.code", ondelete="SET NULL"), nullable=True
    )
    rev: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    basis: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    assignee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True
    )
    initiator_short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    reject_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    initiator_edit_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    om_scan_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    om_scan_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    om_print_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    assignee: Mapped[User] = relationship(foreign_keys=[assignee_id])
    lines: Mapped[list["MrLine"]] = relationship(
        back_populates="mr", cascade="all, delete-orphan", order_by="MrLine.sort_order"
    )
    approvals: Mapped[list["MrApproval"]] = relationship(
        back_populates="mr", cascade="all, delete-orphan"
    )


class MrLine(Base):
    __tablename__ = "mr_lines"
    __table_args__ = (Index("idx_mr_lines_mr", "mr_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    mr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    drawing_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    edition: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    mr: Mapped[MrRequest] = relationship(back_populates="lines")


class MrApproval(Base):
    __tablename__ = "mr_approvals"
    __table_args__ = (
        UniqueConstraint("mr_id", "role", name="uq_mr_approval_role"),
        Index("idx_mr_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    mr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    mr: Mapped[MrRequest] = relationship(back_populates="approvals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class DrRequest(Base):
    """Запрос на разработку КТД (DR / Design Request)."""

    __tablename__ = "dr_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_dr_number"),
        Index("idx_dr_status", "status", "updated_at"),
        Index("idx_dr_creator", "creator_id"),
        Index("idx_dr_ncr", "ncr_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    project_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    cost_code: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("pr_cost_codes.code", ondelete="SET NULL"), nullable=True
    )
    rev: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    has_appendix_a: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    spec_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ncr_ref_text: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    lead_designer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    responsible_designer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    configurator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True
    )
    initiator_short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    revision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    initiator_edit_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    responsible_edit_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    td_scan_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    td_scan_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    lead_designer: Mapped[User | None] = relationship(foreign_keys=[lead_designer_id])
    responsible_designer: Mapped[User | None] = relationship(foreign_keys=[responsible_designer_id])
    configurator: Mapped[User | None] = relationship(foreign_keys=[configurator_id])
    attachments: Mapped[list["DrAttachment"]] = relationship(
        back_populates="dr", cascade="all, delete-orphan", order_by="DrAttachment.sort_order"
    )
    lines: Mapped[list["DrLine"]] = relationship(
        back_populates="dr", cascade="all, delete-orphan", order_by="DrLine.sort_order"
    )
    approvals: Mapped[list["DrApproval"]] = relationship(
        back_populates="dr", cascade="all, delete-orphan"
    )


class DrAttachment(Base):
    __tablename__ = "dr_attachments"
    __table_args__ = (Index("idx_dr_attachments_dr", "dr_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    dr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    caption: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="appendix_a")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    dr: Mapped[DrRequest] = relationship(back_populates="attachments")


class DrLine(Base):
    __tablename__ = "dr_lines"
    __table_args__ = (Index("idx_dr_lines_dr", "dr_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    dr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    drawing_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    division: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    revision: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    checked_note: Mapped[str] = mapped_column(String(256), nullable=False, default="")

    dr: Mapped[DrRequest] = relationship(back_populates="lines")


class DrApproval(Base):
    __tablename__ = "dr_approvals"
    __table_args__ = (
        UniqueConstraint("dr_id", "role", name="uq_dr_approval_role"),
        Index("idx_dr_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    dr_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dr: Mapped[DrRequest] = relationship(back_populates="approvals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class DrawingRequest(Base):
    """Согласование чертежа: конструктор → ведущий → технолог → конфигуратор."""

    __tablename__ = "drawing_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_dwg_number"),
        Index("idx_dwg_status", "status", "updated_at"),
        Index("idx_dwg_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_type: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    tech_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    configurator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    pdf_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pdf_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    creator_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    tech_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    initiator_short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    lead: Mapped[User | None] = relationship(foreign_keys=[lead_id])
    tech: Mapped[User | None] = relationship(foreign_keys=[tech_id])
    configurator: Mapped[User | None] = relationship(foreign_keys=[configurator_id])
    approvals: Mapped[list["DrawingApproval"]] = relationship(
        back_populates="drawing", cascade="all, delete-orphan"
    )
    pdfs: Mapped[list["DrawingPdf"]] = relationship(
        back_populates="drawing", cascade="all, delete-orphan", order_by="DrawingPdf.sort_order"
    )


class DrawingPdf(Base):
    """Файлы чертежа. Раньше был один pdf_path на заявке, теперь их можно несколько."""

    __tablename__ = "drawing_pdfs"
    __table_args__ = (Index("idx_dwg_pdfs_drawing", "drawing_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    drawing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drawing_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    drawing: Mapped[DrawingRequest] = relationship(back_populates="pdfs")


class DrawingApproval(Base):
    __tablename__ = "drawing_approvals"
    __table_args__ = (
        UniqueConstraint("drawing_id", "role", name="uq_dwg_approval_role"),
        Index("idx_dwg_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    drawing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drawing_requests.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    drawing: Mapped[DrawingRequest] = relationship(back_populates="approvals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class RedLineRequest(Base):
    """Red Line: технолог → ведущий конструктор → конфигуратор."""

    __tablename__ = "redline_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_rl_number"),
        Index("idx_rl_status", "status", "updated_at"),
        Index("idx_rl_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_type: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    configurator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    pdf_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pdf_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    creator_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    initiator_short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    lead: Mapped[User | None] = relationship(foreign_keys=[lead_id])
    configurator: Mapped[User | None] = relationship(foreign_keys=[configurator_id])
    approvals: Mapped[list["RedLineApproval"]] = relationship(
        back_populates="redline", cascade="all, delete-orphan"
    )


class RedLineApproval(Base):
    __tablename__ = "redline_approvals"
    __table_args__ = (
        UniqueConstraint("redline_id", "role", name="uq_rl_approval_role"),
        Index("idx_rl_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    redline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("redline_requests.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    redline: Mapped[RedLineRequest] = relationship(back_populates="approvals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class ReworkRequest(Base):
    """Переделка / Rework (RW)."""

    __tablename__ = "rework_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_rw_number"),
        Index("idx_rw_status", "status", "updated_at"),
        Index("idx_rw_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    form_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reference_document: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    product_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    project_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    cost_code: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("pr_cost_codes.code", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    what_to_change: Mapped[str] = mapped_column(Text, nullable=False, default="")
    has_appendix_a: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    otk_head_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    qc_engineer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    pm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    tech_dir_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    workshop_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    master_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True
    )
    initiator_short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    revision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    td_scan_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    td_scan_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    otk_head: Mapped[User | None] = relationship(foreign_keys=[otk_head_id])
    qc_engineer: Mapped[User | None] = relationship(foreign_keys=[qc_engineer_id])
    pm: Mapped[User | None] = relationship(foreign_keys=[pm_id])
    tech_dir: Mapped[User | None] = relationship(foreign_keys=[tech_dir_id])
    workshop: Mapped[User | None] = relationship(foreign_keys=[workshop_id])
    master: Mapped[User | None] = relationship(foreign_keys=[master_id])
    lines: Mapped[list["ReworkLine"]] = relationship(
        back_populates="rework", cascade="all, delete-orphan", order_by="ReworkLine.sort_order"
    )
    attachments: Mapped[list["ReworkAttachment"]] = relationship(
        back_populates="rework", cascade="all, delete-orphan", order_by="ReworkAttachment.sort_order"
    )
    approvals: Mapped[list["ReworkApproval"]] = relationship(
        back_populates="rework", cascade="all, delete-orphan"
    )
    register_entry: Mapped["ReworkRegisterEntry | None"] = relationship(
        back_populates="rework", uselist=False
    )


class ReworkNumberSeq(Base):
    """Глобальный счётчик номеров регистра Rework: R-00001, R-00002…"""

    __tablename__ = "rework_number_seq"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ReworkRegisterEntry(Base):
    """Строка журнала Rework (импорт из Excel и/или связь с CRM-переделкой)."""

    __tablename__ = "rework_register_entries"
    __table_args__ = (
        UniqueConstraint("number", name="uq_rw_register_number"),
        Index("idx_rw_register_date", "entry_date"),
        Index("idx_rw_register_status", "register_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(16), nullable=False)  # 00035
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    product_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    drawing_no: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rev: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    batch_serial: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ncr_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    ecp_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    defect_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    works_done: Mapped[str] = mapped_column(Text, nullable=False, default="")
    executor_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    controller_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    register_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    rework_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rework_requests.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    from_import: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    rework: Mapped["ReworkRequest | None"] = relationship(
        back_populates="register_entry", foreign_keys=[rework_id]
    )


class ReworkLine(Base):
    __tablename__ = "rework_lines"
    __table_args__ = (Index("idx_rw_lines_rw", "rework_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    rework_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rework_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    action: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    assembly_drawing: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    assembly_rev: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    component_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    component_rev: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    completed_prod: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    signed_qc: Mapped[str] = mapped_column(String(256), nullable=False, default="")

    rework: Mapped[ReworkRequest] = relationship(back_populates="lines")


class ReworkAttachment(Base):
    __tablename__ = "rework_attachments"
    __table_args__ = (Index("idx_rw_attachments_rw", "rework_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    rework_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rework_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    caption: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    rework: Mapped[ReworkRequest] = relationship(back_populates="attachments")


class ReworkApproval(Base):
    __tablename__ = "rework_approvals"
    __table_args__ = (
        UniqueConstraint("rework_id", "role", name="uq_rw_approval_role"),
        Index("idx_rw_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    rework_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rework_requests.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    rework: Mapped[ReworkRequest] = relationship(back_populates="approvals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class WhRequest(Base):
    """Запрос материалов со склада (из Rework, мастер → начальник склада)."""

    __tablename__ = "wh_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_wh_number"),
        Index("idx_wh_status", "status", "updated_at"),
        Index("idx_wh_rework", "rework_id"),
        Index("idx_wh_mr", "mr_id"),
        Index("idx_wh_creator", "creator_id"),
        Index("idx_wh_head", "wh_head_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="await_wh_head")
    rework_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rework_requests.id", ondelete="CASCADE"), nullable=True
    )
    mr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=True
    )
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    wh_head_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    issue_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    rework: Mapped["ReworkRequest | None"] = relationship(foreign_keys=[rework_id])
    mr: Mapped["MrRequest | None"] = relationship(foreign_keys=[mr_id])
    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    wh_head: Mapped[User | None] = relationship(foreign_keys=[wh_head_id])
    issuer: Mapped[User | None] = relationship(foreign_keys=[issuer_id])
    lines: Mapped[list["WhLine"]] = relationship(
        back_populates="wh", cascade="all, delete-orphan", order_by="WhLine.sort_order"
    )


class WhLine(Base):
    __tablename__ = "wh_lines"
    __table_args__ = (Index("idx_wh_lines_wh", "wh_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    wh_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wh_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(512), nullable=False, default="")

    wh: Mapped[WhRequest] = relationship(back_populates="lines")


class WhIssueLog(Base):
    """Журнал выдачи со склада: товар, количество, кто забрал (FaceID) и когда."""

    __tablename__ = "wh_issue_log"
    __table_args__ = (
        Index("idx_wh_issue_log_created", "created_at"),
        Index("idx_wh_issue_log_recipient", "recipient_id"),
        Index("idx_wh_issue_log_item", "item_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    item_name: Mapped[str] = mapped_column(String(512), nullable=False)
    qty: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    recipient_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    recipient_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    face_score: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    face_check_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    expect_return: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    returned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    delete_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stock_pile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stock_piles.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    issuer: Mapped[User] = relationship(foreign_keys=[issuer_id])
    stock_pile: Mapped["StockPile | None"] = relationship(foreign_keys=[stock_pile_id])
    recipient: Mapped[User | None] = relationship(foreign_keys=[recipient_id])
    returned_by: Mapped[User | None] = relationship(foreign_keys=[returned_by_id])
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id])


class TsRequest(Base):
    """Заявка в техподдержку."""

    __tablename__ = "ts_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_ts_number"),
        Index("idx_ts_status", "status", "updated_at"),
        Index("idx_ts_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="other")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    admin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    resolution_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    admin: Mapped[User | None] = relationship(foreign_keys=[admin_id])
    photos: Mapped[list["TsPhoto"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="TsPhoto.sort_order"
    )


class TsPhoto(Base):
    """Фото к заявке в техподдержку."""

    __tablename__ = "ts_photos"
    __table_args__ = (Index("idx_ts_photos_request", "ts_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ts_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ts_requests.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    request: Mapped[TsRequest] = relationship(back_populates="photos")


class EcpRequest(Base):
    """Предложение технологического изменения (ECP / ПТИ)."""

    __tablename__ = "ecp_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_ecp_number"),
        Index("idx_ecp_status", "status", "updated_at"),
        Index("idx_ecp_creator", "creator_id"),
        Index("idx_ecp_ncr", "ncr_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    project_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    product: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    component: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    drawing: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    assembly: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    classification: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    proposal: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quality_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    procurement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    pm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    tech_dir_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    quality_quarantine: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    quality_receiving: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    quality_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    quality_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    warehouse_in_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    warehouse_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    warehouse_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    procurement_on_order: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    procurement_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    procurement_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pm_development: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pm_production: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pm_ordering: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pm_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pm_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    td_approved: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    td_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    td_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    ncr: Mapped[NcrReport | None] = relationship(foreign_keys=[ncr_id])
    quality_user: Mapped[User | None] = relationship(foreign_keys=[quality_id])
    warehouse_user: Mapped[User | None] = relationship(foreign_keys=[warehouse_id])
    procurement_user: Mapped[User | None] = relationship(foreign_keys=[procurement_id])
    pm_user: Mapped[User | None] = relationship(foreign_keys=[pm_id])
    tech_dir_user: Mapped[User | None] = relationship(foreign_keys=[tech_dir_id])


class DevconRequest(Base):
    """Бланк допуска / отклонения (Concession / Deviation, DEV-CON)."""

    __tablename__ = "devcon_requests"
    __table_args__ = (
        UniqueConstraint("number", name="uq_devcon_number"),
        Index("idx_devcon_status", "status", "updated_at"),
        Index("idx_devcon_creator", "creator_id"),
        Index("idx_devcon_ncr", "ncr_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    ncr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    project_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    form_rev: Mapped[str] = mapped_column(String(32), nullable=False, default="A")
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    ncr_number: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    drawing_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_no_2: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    contract_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    revision: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    part_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supplier: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    order_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    quantity: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    part_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    batch_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    classification: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    flags: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    reference_docs: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reference_docs_2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    preventive_action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rework_planned_date: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    rework_serial: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    procedure_doc_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    retrofit_ref: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    design_comments: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tech_dir_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    tech_dir_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    tech_dir_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tech_dir_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    pm_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    pm_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pm_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workshop_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    workshop_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    workshop_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    workshop_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    industrial_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    industrial_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    industrial_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    industrial_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    design_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    design_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    design_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    design_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    procurement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    procurement_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    procurement_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    procurement_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    qc_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    qc_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    qc_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    qc_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    ncr: Mapped[NcrReport | None] = relationship(foreign_keys=[ncr_id])
    tech_dir_user: Mapped[User | None] = relationship(foreign_keys=[tech_dir_id])
    pm_user: Mapped[User | None] = relationship(foreign_keys=[pm_id])
    workshop_user: Mapped[User | None] = relationship(foreign_keys=[workshop_id])
    industrial_user: Mapped[User | None] = relationship(foreign_keys=[industrial_id])
    design_user: Mapped[User | None] = relationship(foreign_keys=[design_id])
    procurement_user: Mapped[User | None] = relationship(foreign_keys=[procurement_id])
    qc_user: Mapped[User | None] = relationship(foreign_keys=[qc_id])


class AckSheet(Base):
    """Лист ознакомления с приказом."""

    __tablename__ = "ack_sheets"
    __table_args__ = (
        UniqueConstraint("number", name="uq_ack_number"),
        Index("idx_ack_status", "status", "updated_at"),
        Index("idx_ack_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    order_number: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    order_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    body_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    order_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    order_file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    edit_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    signers: Mapped[list["AckSigner"]] = relationship(
        back_populates="sheet", cascade="all, delete-orphan", order_by="AckSigner.sort_order"
    )
    files: Mapped[list["AckFile"]] = relationship(
        back_populates="sheet", cascade="all, delete-orphan", order_by="AckFile.sort_order"
    )


class AckSigner(Base):
    __tablename__ = "ack_signers"
    __table_args__ = (
        UniqueConstraint("sheet_id", "user_id", name="uq_ack_signer_user"),
        Index("idx_ack_signers_sheet", "sheet_id", "sort_order"),
        Index("idx_ack_signers_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    sheet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ack_sheets.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    job_title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    short_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Ступень лесенки: 1, затем 2 и 2 вместе, затем 3. Следующая ступень после всех на текущей.
    step: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    sheet: Mapped[AckSheet] = relationship(back_populates="signers")
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class AckFile(Base):
    """Файлы листа ознакомления. Их может быть несколько."""

    __tablename__ = "ack_files"
    __table_args__ = (Index("idx_ack_files_sheet", "sheet_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    sheet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ack_sheets.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    sheet: Mapped[AckSheet] = relationship(back_populates="files")


class OtkDatasheetProject(Base):
    """Проект в библиотеке даташитов ОТК."""

    __tablename__ = "otk_datasheet_projects"
    __table_args__ = (Index("idx_otk_ds_projects_name", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    created_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    files: Mapped[list["OtkDatasheetFile"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="OtkDatasheetFile.sort_order"
    )


class OtkDatasheetFile(Base):
    """Файл даташита в проекте ОТК (копия из ознакомления или ручная загрузка)."""

    __tablename__ = "otk_datasheet_files"
    __table_args__ = (
        Index("idx_otk_ds_files_project", "project_id", "sort_order"),
        Index("idx_otk_ds_files_ack", "source_ack_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("otk_datasheet_projects.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    original_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    source_ack_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ack_sheets.id", ondelete="SET NULL"), nullable=True
    )
    source_ack_file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ack_files.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[OtkDatasheetProject] = relationship(back_populates="files")
    uploaded_by: Mapped[User] = relationship(foreign_keys=[uploaded_by_id])


class BomLot(Base):
    __tablename__ = "bom_lots"
    __table_args__ = (Index("idx_bom_lots_sort", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    label: Mapped[str] = mapped_column(String(256), nullable=False)
    platform: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    kits_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_reserve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Позиция → входит в TOTAL QUANTITY; обычный столбец — нет
    is_position: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    base_lot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lots.id", ondelete="SET NULL"), nullable=True
    )
    calc_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    reserve_ratio: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    sheet_col_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    base_lot: Mapped["BomLot | None"] = relationship(remote_side="BomLot.id")
    edit_permissions: Mapped[list["BomColumnPermission"]] = relationship(
        back_populates="lot", cascade="all, delete-orphan"
    )
    view_permissions: Mapped[list["BomColumnViewPermission"]] = relationship(
        back_populates="lot", cascade="all, delete-orphan"
    )


class BomColumnPermission(Base):
    """Отделы, которым разрешено редактировать значения столбца. Пусто = все, кто видит столбец."""

    __tablename__ = "bom_column_permissions"
    __table_args__ = (
        UniqueConstraint("lot_id", "department_id", name="uq_bom_col_perm_lot_dept"),
        Index("idx_bom_col_perm_lot", "lot_id"),
        Index("idx_bom_col_perm_dept", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    lot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lots.id", ondelete="CASCADE"), nullable=False
    )
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )

    lot: Mapped["BomLot"] = relationship(back_populates="edit_permissions")


class BomColumnViewPermission(Base):
    """Отделы, которым столбец виден. Пусто = виден всем с доступом к комплектации.
    Руководство / admin / PM всегда видят все столбцы."""

    __tablename__ = "bom_column_view_permissions"
    __table_args__ = (
        UniqueConstraint("lot_id", "department_id", name="uq_bom_col_view_lot_dept"),
        Index("idx_bom_col_view_lot", "lot_id"),
        Index("idx_bom_col_view_dept", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    lot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lots.id", ondelete="CASCADE"), nullable=False
    )
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )

    lot: Mapped["BomLot"] = relationship(back_populates="view_permissions")


class BomSheetCell(Base):
    """Ячейки Excel-like сетки спецификации поставщика (raw = значение или формула)."""

    __tablename__ = "bom_sheet_cells"
    __table_args__ = (
        UniqueConstraint("supplier_id", "row_index", "col_index", name="uq_bom_sheet_cell"),
        Index("idx_bom_sheet_cells_supplier", "supplier_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    col_index: Mapped[int] = mapped_column(Integer, nullable=False)
    raw: Mapped[str] = mapped_column(Text, nullable=False, default="")
    display: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fill: Mapped[str] = mapped_column(String(16), nullable=False, default="")


class BomSheetHistory(Base):
    """История правок сетки: кто / когда / какие ячейки (до/после)."""

    __tablename__ = "bom_sheet_history"
    __table_args__ = (Index("idx_bom_sheet_history_supplier_created", "supplier_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_login: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    actor_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    cell_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    changes_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BomSupplier(Base):
    __tablename__ = "bom_suppliers"
    __table_args__ = (
        UniqueConstraint("sheet_key", name="uq_bom_suppliers_sheet_key"),
        Index("idx_bom_suppliers_sort", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    sheet_key: Mapped[str] = mapped_column(String(128), nullable=False)
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("partners.id", ondelete="SET NULL"), nullable=True
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    partner: Mapped[Partner | None] = relationship()
    lines: Mapped[list["BomLine"]] = relationship(
        back_populates="supplier", cascade="all, delete-orphan", order_by="BomLine.sort_order"
    )


class BomLine(Base):
    __tablename__ = "bom_lines"
    __table_args__ = (Index("idx_bom_lines_supplier", "supplier_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    description: Mapped[str] = mapped_column(String(1024), nullable=False)
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    supplier_part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    alt_part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    cost_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    purchase_flag: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    unit_price: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    total_qty: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    moq: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    comments: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    supplier: Mapped[BomSupplier] = relationship(back_populates="lines")
    qtys: Mapped[list["BomLineQty"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )


class BomLineQty(Base):
    __tablename__ = "bom_line_qtys"
    __table_args__ = (
        UniqueConstraint("line_id", "lot_id", name="uq_bom_line_qty"),
        Index("idx_bom_line_qtys_lot", "lot_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lines.id", ondelete="CASCADE"), nullable=False
    )
    lot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lots.id", ondelete="CASCADE"), nullable=False
    )
    qty: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    line: Mapped[BomLine] = relationship(back_populates="qtys")
    lot: Mapped[BomLot] = relationship()


class BomCellStatus(Base):
    __tablename__ = "bom_cell_statuses"
    __table_args__ = (
        UniqueConstraint("supplier_id", "lot_id", name="uq_bom_cell_status"),
        Index("idx_bom_cell_statuses_supplier", "supplier_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    lot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bom_lots.id", ondelete="CASCADE"), nullable=False
    )
    status_text: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fill: Mapped[str] = mapped_column(String(16), nullable=False, default="")


class TransferAct(Base):
    """Акт приёма-передачи ТМЦ: техник → нач. цеха + ОТК (параллельно) → склад."""

    __tablename__ = "transfer_acts"
    __table_args__ = (
        UniqueConstraint("number", name="uq_transfer_act_number"),
        Index("idx_transfer_acts_status", "status", "updated_at"),
        Index("idx_transfer_acts_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    form_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    workshop_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    revision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    xlsx_path: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    docx_path: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    workshop_user: Mapped[User | None] = relationship(foreign_keys=[workshop_user_id])
    lines: Mapped[list["TransferActLine"]] = relationship(
        back_populates="act", cascade="all, delete-orphan", order_by="TransferActLine.sort_order"
    )
    approvals: Mapped[list["TransferActApproval"]] = relationship(
        back_populates="act", cascade="all, delete-orphan"
    )


class TransferActLine(Base):
    __tablename__ = "transfer_act_lines"
    __table_args__ = (Index("idx_transfer_act_lines_act", "act_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transfer_acts.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    comments: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    project: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    serial_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    good_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_goods.id", ondelete="SET NULL"), nullable=True
    )

    act: Mapped[TransferAct] = relationship(back_populates="lines")


class TransferActApproval(Base):
    __tablename__ = "transfer_act_approvals"
    __table_args__ = (
        UniqueConstraint("act_id", "role", name="uq_transfer_act_approval_role"),
        Index("idx_transfer_act_approvals_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transfer_acts.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    act: Mapped[TransferAct] = relationship(back_populates="approvals")
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])


class IncomingCheck(Base):
    """Входной контроль ОТК: список передачи материалов на склад."""

    __tablename__ = "incoming_checks"
    __table_args__ = (
        UniqueConstraint("number", name="uq_incoming_check_number"),
        Index("idx_incoming_checks_status", "status", "updated_at"),
        Index("idx_incoming_checks_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    project_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    project_number: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    supplier: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_suppliers.id", ondelete="SET NULL"), nullable=True
    )
    invoice_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    inspection_date: Mapped[date] = mapped_column(Date, nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False, default="")
    warehouse_signer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    warehouse_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    warehouse_signer: Mapped[User | None] = relationship(foreign_keys=[warehouse_signer_id])
    lines: Mapped[list["IncomingCheckLine"]] = relationship(
        back_populates="check", cascade="all, delete-orphan", order_by="IncomingCheckLine.sort_order"
    )


class IncomingCheckLine(Base):
    __tablename__ = "incoming_check_lines"
    __table_args__ = (Index("idx_incoming_check_lines_check", "check_id", "sort_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    check_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incoming_checks.id", ondelete="CASCADE"), nullable=False
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    invoice_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    actual_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    transfer_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    hold_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    good_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_goods.id", ondelete="SET NULL"), nullable=True
    )

    check: Mapped[IncomingCheck] = relationship(back_populates="lines")


class ProductPassport(Base):
    """Паспорт изделия / Production Inspection & Release Record (ОТК)."""

    __tablename__ = "product_passports"
    __table_args__ = (
        UniqueConstraint("number", name="uq_product_passport_number"),
        Index("idx_product_passports_status", "status", "updated_at"),
        Index("idx_product_passports_creator", "creator_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    creator_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    product_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    serial_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    work_order: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_rev: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    inspection_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    mk_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    mk_protocol: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    visual_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    visual_protocol: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    inprocess_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    inprocess_protocol: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    final_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    final_protocol: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    signer_position: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])


class IncomingCheckRegisterEntry(Base):
    """Строка регистра входного контроля: старый журнал Excel и/или позиции из IC."""

    __tablename__ = "incoming_check_register_entries"
    __table_args__ = (
        UniqueConstraint("incoming_check_line_id", name="uq_ic_register_line"),
        Index("idx_ic_register_seq", "seq_no"),
        Index("idx_ic_register_date", "entry_date"),
        Index("idx_ic_register_status", "register_status"),
        Index("idx_ic_register_import_row", "from_import", "source_row"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    seq_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    supplier_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    invoice_no: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    part_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    drawing_spec: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reject_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    ncr_refs: Mapped[str] = mapped_column(Text, nullable=False, default="")
    invoice_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    actual_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    transfer_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    hold_qty: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    has_certificate: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    project: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    inspector_name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    register_status: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    transfer_sheet_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_import: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    incoming_check_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incoming_checks.id", ondelete="SET NULL"), nullable=True
    )
    incoming_check_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incoming_check_lines.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    incoming_check: Mapped[IncomingCheck | None] = relationship(foreign_keys=[incoming_check_id])
    incoming_check_line: Mapped[IncomingCheckLine | None] = relationship(
        foreign_keys=[incoming_check_line_id]
    )


NIL_SUPPLIER_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")


class CatalogSupplier(Base):
    """Общий справочник поставщиков: ОТК, закуп, техник."""

    __tablename__ = "catalog_suppliers"
    __table_args__ = (UniqueConstraint("name_key", name="uq_catalog_supplier_name_key"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    name_key: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CatalogGood(Base):
    """Общий справочник товаров. Остаток живёт отдельно, по поставщику."""

    __tablename__ = "catalog_goods"
    __table_args__ = (Index("idx_catalog_goods_name", "name_key"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(1024), nullable=False)
    part_number: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    part_key: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    name_key: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    unit_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StockPile(Base):
    """Одна куча: товар + поставщик. Пустой поставщик — приход из цеха по акту."""

    __tablename__ = "stock_piles"
    __table_args__ = (
        UniqueConstraint("good_id", "supplier_key", name="uq_stock_pile_good_supplier"),
        Index("idx_stock_piles_good", "good_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    good_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_goods.id"), nullable=False
    )
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_suppliers.id", ondelete="SET NULL"), nullable=True
    )
    supplier_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    free_qty: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False, default=Decimal("0"))
    hold_qty: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False, default=Decimal("0"))
    issued_qty: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False, default=Decimal("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    good: Mapped[CatalogGood] = relationship(foreign_keys=[good_id])
    supplier: Mapped[CatalogSupplier | None] = relationship(foreign_keys=[supplier_id])


class StockMove(Base):
    __tablename__ = "stock_moves"
    __table_args__ = (
        Index("idx_stock_moves_pile", "pile_id", "created_at"),
        Index("idx_stock_moves_source", "source_type", "source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    pile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stock_piles.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False, default=Decimal("0"))
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_number: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    project: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TechProject(Base):
    """Наименования проектов технологов (отдельный список, не Cost Code из PR)."""

    __tablename__ = "tech_projects"
    __table_args__ = (
        UniqueConstraint("name", name="uq_tech_projects_name"),
        Index("idx_tech_projects_active", "is_active", "sort_order", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ShopGood(Base):
    """Вещи цеха: свой список, не общий каталог ОТК и закупа."""

    __tablename__ = "shop_goods"
    __table_args__ = (UniqueConstraint("name_key", name="uq_shop_goods_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    name_key: Mapped[str] = mapped_column(String(512), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShopProject(Base):
    """Проекты цеха для выдачи в работу."""

    __tablename__ = "shop_projects"
    __table_args__ = (UniqueConstraint("name_key", name="uq_shop_projects_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    name_key: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShopIssue(Base):
    """Выдача цеха: кому, что, сколько и на какой проект."""

    __tablename__ = "shop_issues"
    __table_args__ = (
        Index("idx_shop_issues_created", "created_at"),
        Index("idx_shop_issues_project", "project_name"),
        Index("idx_shop_issues_worker", "worker_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    good_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shop_goods.id", ondelete="SET NULL"), nullable=True
    )
    item_name: Mapped[str] = mapped_column(String(512), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shop_projects.id", ondelete="SET NULL"), nullable=True
    )
    project_name: Mapped[str] = mapped_column(String(256), nullable=False)
    worker_face_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    worker_name: Mapped[str] = mapped_column(String(256), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    issuer: Mapped[User] = relationship(foreign_keys=[issuer_id])
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id])

