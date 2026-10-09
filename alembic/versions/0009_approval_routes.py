"""Configurable approval routes for documents (PR first)."""

from __future__ import annotations

import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql

revision = "0009_approval_routes"
down_revision = "0008_user_first_last_name"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def upgrade() -> None:
    tables = _tables()
    if "job_positions" not in tables:
        op.create_table(
            "job_positions",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("code", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("default_user_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["default_user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("code"),
        )

    if "approval_route_templates" not in _tables():
        op.create_table(
            "approval_route_templates",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_type", sa.String(length=32), nullable=False),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("document_type", name="uq_approval_route_document_type"),
        )

    if "approval_route_steps" not in _tables():
        op.create_table(
            "approval_route_steps",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("step_key", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("parallel_group", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("assignee_mode", sa.String(length=32), nullable=False),
            sa.Column("position_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("excel_name_cell", sa.String(length=16), nullable=True),
            sa.Column("excel_date_cell", sa.String(length=16), nullable=True),
            sa.Column("excel_decision_cell", sa.String(length=16), nullable=True),
            sa.Column("requires_stamp", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.ForeignKeyConstraint(["template_id"], ["approval_route_templates.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["position_id"], ["job_positions.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("template_id", "step_key", name="uq_approval_step_key"),
        )
    if "approval_route_steps" in _tables() and "idx_approval_steps_template" not in _indexes("approval_route_steps"):
        op.create_index("idx_approval_steps_template", "approval_route_steps", ["template_id", "sort_order"])

    if "approval_instances" not in _tables():
        op.create_table(
            "approval_instances",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_type", sa.String(length=32), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="in_progress"),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["template_id"], ["approval_route_templates.id"]),
            sa.ForeignKeyConstraint(["created_by_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
    if "approval_instances" in _tables() and "idx_approval_instance_doc" not in _indexes("approval_instances"):
        op.create_index(
            "idx_approval_instance_doc",
            "approval_instances",
            ["document_type", "document_id", "created_at"],
        )

    if "approval_tasks" not in _tables():
        op.create_table(
            "approval_tasks",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("instance_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("route_step_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("step_key", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("parallel_group", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("assignee_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="waiting"),
            sa.Column("decision", sa.String(length=16), nullable=True),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("signature_path", sa.String(length=512), nullable=True),
            sa.Column("excel_name_cell", sa.String(length=16), nullable=True),
            sa.Column("excel_date_cell", sa.String(length=16), nullable=True),
            sa.Column("excel_decision_cell", sa.String(length=16), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["instance_id"], ["approval_instances.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["route_step_id"], ["approval_route_steps.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["assignee_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
    if "approval_tasks" in _tables():
        indexes = _indexes("approval_tasks")
        if "idx_approval_tasks_assignee" not in indexes:
            op.create_index("idx_approval_tasks_assignee", "approval_tasks", ["assignee_id", "status"])
        if "idx_approval_tasks_instance" not in indexes:
            op.create_index("idx_approval_tasks_instance", "approval_tasks", ["instance_id", "sort_order"])

    bind = op.get_bind()
    has_pr_route = bind.execute(
        text("SELECT 1 FROM approval_route_templates WHERE document_type = 'pr' LIMIT 1")
    ).first()
    if has_pr_route:
        return

    job_positions = sa.table(
        "job_positions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String()),
        sa.column("title", sa.String()),
        sa.column("sort_order", sa.Integer()),
        sa.column("is_active", sa.Boolean()),
    )
    templates = sa.table(
        "approval_route_templates",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("document_type", sa.String()),
        sa.column("name", sa.String()),
        sa.column("is_active", sa.Boolean()),
    )
    steps_t = sa.table(
        "approval_route_steps",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("template_id", postgresql.UUID(as_uuid=True)),
        sa.column("step_key", sa.String()),
        sa.column("title", sa.String()),
        sa.column("sort_order", sa.Integer()),
        sa.column("parallel_group", sa.Integer()),
        sa.column("assignee_mode", sa.String()),
        sa.column("position_id", postgresql.UUID(as_uuid=True)),
        sa.column("excel_name_cell", sa.String()),
        sa.column("excel_date_cell", sa.String()),
        sa.column("excel_decision_cell", sa.String()),
        sa.column("requires_stamp", sa.Boolean()),
        sa.column("is_active", sa.Boolean()),
    )

    existing_positions = {
        row.code: row.id
        for row in bind.execute(text("SELECT id, code FROM job_positions")).mappings()
    }
    pos_ids = {
        "process_engineer": existing_positions.get("process_engineer") or uuid.uuid4(),
        "project_manager": existing_positions.get("project_manager") or uuid.uuid4(),
        "head_of_finance": existing_positions.get("head_of_finance") or uuid.uuid4(),
        "technical_director": existing_positions.get("technical_director") or uuid.uuid4(),
        "ceo": existing_positions.get("ceo") or uuid.uuid4(),
        "procurement": existing_positions.get("procurement") or uuid.uuid4(),
    }
    missing_positions = [
        {"id": pos_ids["process_engineer"], "code": "process_engineer", "title": "Инженер-технолог / Process Engineer", "sort_order": 10, "is_active": True},
        {"id": pos_ids["project_manager"], "code": "project_manager", "title": "Проектный менеджер / Project manager", "sort_order": 20, "is_active": True},
        {"id": pos_ids["head_of_finance"], "code": "head_of_finance", "title": "Начальник финансового департамента / Head of Finance", "sort_order": 30, "is_active": True},
        {"id": pos_ids["technical_director"], "code": "technical_director", "title": "Технический директор / Technical Director", "sort_order": 40, "is_active": True},
        {"id": pos_ids["ceo"], "code": "ceo", "title": "Генеральный директор / CEO", "sort_order": 50, "is_active": True},
        {"id": pos_ids["procurement"], "code": "procurement", "title": "Ответственный специалист по закупкам / Procurement", "sort_order": 60, "is_active": True},
    ]
    op.bulk_insert(
        job_positions,
        [row for row in missing_positions if row["code"] not in existing_positions],
    )

    template_id = uuid.uuid4()
    op.bulk_insert(
        templates,
        [{"id": template_id, "document_type": "pr", "name": "Purchase Requisition", "is_active": True}],
    )

    seed_steps = [
        (10, 10, "originator", "Исполнитель / Originator", "creator", None, "B19", "F19", "G19", False),
        (20, 20, "direct_manager", "Непосредственный руководитель / Direct manager", "direct_manager", None, "B22", "F22", "G22", True),
        (30, 30, "process_engineer", "Инженер-технолог / Process Engineer", "position", "process_engineer", "B25", "F25", "G25", True),
        (30, 30, "project_manager", "Проектный менеджер / Project manager", "position", "project_manager", "B26", "F26", "G26", True),
        (40, 40, "finance", "Начальник финансового департамента", "position", "head_of_finance", "B28", "F28", "G28", True),
        (50, 50, "technical_director", "Технический директор / Technical Director", "position", "technical_director", "B29", "F29", "G29", True),
        (60, 60, "procurement", "Ответственный специалист по закупкам", "manual", "procurement", "B33", "F33", "G33", True),
        (70, 70, "ceo", "Генеральный директор / CEO", "position", "ceo", "B31", "F31", "G31", True),
    ]
    op.bulk_insert(
        steps_t,
        [
            {
                "id": uuid.uuid4(),
                "template_id": template_id,
                "step_key": key,
                "title": title,
                "sort_order": sort_order,
                "parallel_group": parallel_group,
                "assignee_mode": mode,
                "position_id": pos_ids[pos_code] if pos_code else None,
                "excel_name_cell": name_cell,
                "excel_date_cell": date_cell,
                "excel_decision_cell": dec_cell,
                "requires_stamp": stamp,
                "is_active": True,
            }
            for sort_order, parallel_group, key, title, mode, pos_code, name_cell, date_cell, dec_cell, stamp in seed_steps
        ],
    )


def downgrade() -> None:
    op.drop_index("idx_approval_tasks_instance", table_name="approval_tasks")
    op.drop_index("idx_approval_tasks_assignee", table_name="approval_tasks")
    op.drop_table("approval_tasks")
    op.drop_index("idx_approval_instance_doc", table_name="approval_instances")
    op.drop_table("approval_instances")
    op.drop_index("idx_approval_steps_template", table_name="approval_route_steps")
    op.drop_table("approval_route_steps")
    op.drop_table("approval_route_templates")
    op.drop_table("job_positions")
